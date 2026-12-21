"""Local platform connections: dedicated browser profiles you sign in to yourself, and a status registry with NO secrets.

How connecting works:
1. ``open_login`` opens the official sign-in URL in the existing Google Chrome Default profile. It does not create
   another profile, start Edge, or add remote-debugging/headless/automation flags. Existing legacy per-platform profile
   folders are left untouched as backups.
2. Only one platform login may be in progress at a time. Finish and confirm it (or disconnect it) before opening the next.
3. You sign in yourself, completing any CAPTCHA, MFA, identity check or KYC personally.
4. You press "I'm signed in". The status is "connected (confirmed by you)": this program cannot and does not verify a
   signed-in session for platforms whose terms do not permit automated access.
5. After ``SESSION_CHECK_DAYS`` without a fresh confirmation, the connection shows as needing a check. If a session
   expires or a human step appears, the status becomes ``needs_user_action`` and any authenticated adapter must stop.

Whether the program may DO anything in a connected account is decided by ``policy.check_action`` and the platform's
verified terms (``access_class``). Today no platform is classified ``browser_automation_permitted``.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

try:
    from microtask_monitor import db, policy
    from microtask_monitor.secret_store import redact
except ImportError:  # pragma: no cover
    import db, policy
    from secret_store import redact

ROOT = Path(__file__).resolve().parents[1]
PROFILES_DIR = ROOT / "data" / "browser-profiles"
PLATFORMS_PATH = ROOT / "microtask_monitor" / "platforms.json"
SESSION_CHECK_DAYS = 7
HUMAN_STEPS = {"captcha": "CAPTCHA", "mfa": "two-factor / one-time code", "identity_verification": "identity verification",
               "kyc": "KYC", "terms": "terms or agreement", "other": "a required human step"}
LOGIN_FALLBACK = {"handshake_ai": "https://joinhandshake.com/ai/opportunities/"}


class ConnectionError_(ValueError):
    pass


class SessionRequired(RuntimeError):
    """Raised when an authenticated step needs a live, user-confirmed session (or a human step) first."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def login_url(platform_id: str) -> str | None:
    try:
        data = json.loads(PLATFORMS_PATH.read_text(encoding="utf-8"))
        for p in data["platforms"]:
            if p["id"] == platform_id and p.get("official_url"):
                return p["official_url"]
    except (OSError, ValueError, KeyError):
        pass
    return LOGIN_FALLBACK.get(platform_id)


def _row(conn, pid: str) -> dict[str, Any]:
    r = conn.execute("SELECT * FROM platform_connections WHERE platform_id=?", (pid,)).fetchone()
    return dict(r) if r else {"platform_id": pid, "status": "not_connected", "required_action": None, "human_step": None,
                               "last_checked_at": None, "last_success_at": None, "profile_dir": None, "note": None}


def _save(conn, pid: str, **fields: Any) -> None:
    cur = _row(conn, pid)
    cur.update({k: (redact(v) if isinstance(v, str) and k in ("required_action", "note", "human_step") else v) for k, v in fields.items()})
    cur["updated_at"] = _now().isoformat()
    conn.execute("""INSERT INTO platform_connections(platform_id,status,required_action,human_step,last_checked_at,last_success_at,profile_dir,note,updated_at)
                    VALUES(:platform_id,:status,:required_action,:human_step,:last_checked_at,:last_success_at,:profile_dir,:note,:updated_at)
                    ON CONFLICT(platform_id) DO UPDATE SET status=excluded.status, required_action=excluded.required_action, human_step=excluded.human_step,
                    last_checked_at=excluded.last_checked_at, last_success_at=excluded.last_success_at, profile_dir=excluded.profile_dir,
                    note=excluded.note, updated_at=excluded.updated_at""", cur)


def _record(pid: str, caps: dict | None = None) -> dict[str, Any]:
    caps = policy.load_capabilities() if caps is None else caps
    rec = caps.get(pid)
    if not rec:
        raise ConnectionError_(f"Unknown platform '{pid}'")
    return rec


def blocked_reason(rec: dict[str, Any]) -> str | None:
    if (rec.get("country_eligibility") or {}).get("kenya") == "unsupported":
        return "Kenya is listed as unsupported by this platform: do not connect or apply."
    return None


def automation_level(rec: dict[str, Any]) -> str:
    access = rec.get("access_class") or "prohibited_or_unverified"
    allowed = [a for a in sorted(policy.AUTHENTICATED) if a in rec.get("permitted_automation", [])] if access == "browser_automation_permitted" else []
    if access == "official_api_permitted" and rec.get("api_account_access"):
        return "Official API with your own authorization (" + ", ".join(rec["api_account_access"]) + "). Everything else is done by you."
    return {"official_api_permitted": "Official public API (read-only listings). Everything in your account is done by you.",
            "browser_automation_permitted": "Browser automation permitted for: " + (", ".join(allowed) or "nothing yet"),
            "human_assisted_only": "Human-assisted only: you act in your account; this program prepares and tracks.",
            "prohibited_or_unverified": "Automation prohibited or not verified: manual use only."}[access]


def status(conn, pid: str, caps: dict | None = None, now: datetime | None = None) -> dict[str, Any]:
    rec = _record(pid, caps)
    row = _row(conn, pid)
    now = now or _now()
    shown, action = row["status"], row["required_action"]
    blocked = blocked_reason(rec)
    if blocked:
        shown, action = "blocked", blocked
    elif shown == "connected_user_confirmed" and row.get("verified_by") == "api":
        shown = "connected_verified"                 # the platform's documented API answered your authorization
    elif shown == "connected_user_confirmed":
        last = datetime.fromisoformat(row["last_success_at"]) if row["last_success_at"] else None
        if not last or now - last > timedelta(days=SESSION_CHECK_DAYS):
            shown, action = "check_due", f"Open the login window and confirm you are still signed in (last confirmed {(row['last_success_at'] or 'never')[:10]})."
    elif shown == "not_connected":
        action = action or "Open the login window and sign in yourself."
    return {"platform_id": pid, "name": rec.get("name", pid), "status": shown, "stored_status": row["status"], "required_action": action,
            "human_step": row["human_step"], "last_checked_at": row["last_checked_at"], "last_success_at": row["last_success_at"],
            "access_class": rec.get("access_class"), "access_note": rec.get("access_note"), "automation_level": automation_level(rec),
            "login_url": login_url(pid), "profile_exists": bool(row["profile_dir"] and Path(row["profile_dir"]).exists()),
            "verified_evidence": ("api_check" if row.get("verified_by") == "api" else "user_confirmation") if row["status"] == "connected_user_confirmed" else None,
            "verified_by": row.get("verified_by"), "verified_at": row.get("verified_at"), "verified_detail": row.get("verified_detail"),
            "scopes": json.loads(row.get("scopes") or "[]"), "permission_class": policy.permission_class(rec)}


CONNECTION_STATES = ("NOT_CONNECTED", "LOGIN_REQUIRED", "USER_AUTHENTICATION_REQUIRED", "CONNECTED", "CONNECTION_EXPIRED",
                     "REAUTHENTICATION_REQUIRED", "AUTOMATION_NOT_PERMITTED", "POLICY_UNVERIFIED", "DISABLED")


def connection_state(conn, pid: str, caps: dict | None = None, now: datetime | None = None) -> dict[str, Any]:
    """The connection in the engine's vocabulary. ``session`` says whether you are signed in; ``automation`` says, separately,
    whether the program may act in the account. CONNECTED never implies that automation is permitted: ``state`` is the
    combination a control screen should show."""
    try:
        from microtask_monitor import permissions
    except ImportError:  # pragma: no cover
        import permissions
    st = status(conn, pid, caps, now)
    row = _row(conn, pid)
    shown = st["status"]
    if shown == "blocked":
        session = "DISABLED"
    elif shown in ("connected_verified", "connected_user_confirmed"):
        session = "CONNECTED"
    elif shown == "check_due":
        session = "REAUTHENTICATION_REQUIRED"
    elif shown == "login_in_progress" or (shown == "needs_user_action" and row["human_step"]):
        session = "USER_AUTHENTICATION_REQUIRED"
    elif shown == "needs_user_action":
        session = "CONNECTION_EXPIRED"
    elif row["profile_dir"] or row["last_checked_at"]:
        session = "LOGIN_REQUIRED"                   # you connected before and signed out / disconnected
    else:
        session = "NOT_CONNECTED"
    prof = permissions.profile(pid, caps) or {"actions": {}, "level": 0}
    account = (prof["actions"].get("account_monitoring") or {}).get("result", "unverified")
    if permissions.suspension(conn, pid, "account_monitoring"):
        automation = "POLICY_UNVERIFIED"
    elif account == "permitted":
        automation = "AUTOMATION_PERMITTED"
    elif account == "prohibited" or "AUTOMATION_PROHIBITED" in ((caps or policy.load_capabilities()).get(pid, {}).get("levels") or []):
        automation = "AUTOMATION_NOT_PERMITTED"
    elif st["access_class"] == "human_assisted_only":
        automation = "AUTOMATION_NOT_PERMITTED"
    else:
        automation = "POLICY_UNVERIFIED"
    state = session if session != "CONNECTED" or automation == "AUTOMATION_PERMITTED" else automation
    return {**st, "session": session, "automation": automation, "state": state, "level": prof["level"],
            "note": "Signed in is not permission: the program acts in an account only where the platform's terms were verified to allow it."}


def list_states(conn, caps: dict | None = None) -> list[dict[str, Any]]:
    caps = policy.load_capabilities() if caps is None else caps
    return [connection_state(conn, pid, caps) for pid in caps]


def list_status(conn, caps: dict | None = None) -> list[dict[str, Any]]:
    caps = policy.load_capabilities() if caps is None else caps
    return [status(conn, pid, caps) for pid in caps]


def prune_unregistered(conn) -> dict[str, int]:
    """Remove session/health state for platforms no longer in the active registry; preserve earning history."""
    active = set(policy.load_capabilities())
    rows = conn.execute("SELECT platform_id FROM platform_connections").fetchall()
    stale = [str(row["platform_id"]) for row in rows if row["platform_id"] not in active]
    removed = 0
    with db.tx(conn):
        if stale:
            marks = ",".join("?" for _ in stale)
            removed = conn.execute(f"DELETE FROM platform_connections WHERE platform_id IN ({marks})", tuple(stale)).rowcount
        for state_name in ("discovery_health", "eligibility_monitors"):
            state = db.get_state(conn, state_name, {}) or {}
            cleaned = {k: v for k, v in state.items() if k in active}
            if len(cleaned) != len(state):
                db.set_state(conn, state_name, cleaned)
    return {"connection_rows_removed": removed, "retired_ids": len(stale)}


# ------------------------------------------------------------------------------------------- browser profile
def chrome_default_profile_dir() -> Path:
    """Return the existing Google Chrome Default profile; never create an alternate profile."""
    local = os.environ.get("LOCALAPPDATA")
    base = Path(local) if local else Path.home() / "AppData" / "Local"
    return base / "Google" / "Chrome" / "User Data" / "Default"


def find_browser() -> str | None:
    """Find Google Chrome only. Edge and alternate browser profiles are intentionally not used."""
    candidates = [
        shutil.which("chrome.exe"),
        shutil.which("chrome"),
        str(Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe"),
        str(Path(os.environ.get("PROGRAMFILES(X86)", "C:/Program Files (x86)")) / "Google" / "Chrome" / "Application" / "chrome.exe"),
        str(Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "Google" / "Chrome" / "Application" / "chrome.exe"),
    ]
    return next((c for c in candidates if c and os.path.isfile(c)), None)


def browser_command(browser: str, profile: Path | None, url: str) -> list[str]:
    """Open the official HTTPS URL in the existing default Chrome session, without profile/debug flags."""
    if not url.startswith("https://"):
        raise ConnectionError_("Only https sign-in pages are opened")
    return [browser, url]


def open_login(conn, pid: str, caps: dict | None = None, profiles_dir: Path | None = None, launcher=subprocess.Popen,
               browser: str | None = None) -> dict[str, Any]:
    rec = _record(pid, caps)
    if blocked_reason(rec):
        raise ConnectionError_(blocked_reason(rec))
    url = login_url(pid)
    if not url:
        raise ConnectionError_("No official sign-in URL is recorded for this platform")
    browser = browser or find_browser()
    if not browser:
        raise ConnectionError_("Google Chrome was not found")

    # Production uses the existing Default profile. profiles_dir is only a test seam;
    # it is not passed to Chrome and no alternate profile directory is created.
    profile = Path(profiles_dir) if profiles_dir is not None else chrome_default_profile_dir()

    # Reserve the single login slot transactionally before launching Chrome. This prevents
    # two rapid UI/API requests from opening parallel platform login tabs.
    duplicate_request = False
    with db.tx(conn):
        active = conn.execute(
            "SELECT platform_id FROM platform_connections WHERE status='login_in_progress' ORDER BY updated_at DESC LIMIT 1"
        ).fetchone()
        if active:
            active_pid = str(active["platform_id"])
            if active_pid == pid:
                duplicate_request = True
            else:
                active_name = _record(active_pid, caps).get("name", active_pid)
                raise ConnectionError_(
                    f"Finish and confirm the {active_name} sign-in first, or disconnect that in-progress login, before opening another platform."
                )
        else:
            _save(conn, pid, status="login_in_progress", profile_dir=str(profile), last_checked_at=_now().isoformat(),
                  required_action="Sign in yourself in the existing Chrome window (complete any CAPTCHA/MFA yourself), then use the signed-in confirmation.",
                  human_step=None)
            db.audit(conn, "connection.open_login", "platform", pid)

    if duplicate_request:
        return status(conn, pid, caps)

    try:
        launcher(browser_command(browser, profile, url))
    except Exception as exc:
        with db.tx(conn):
            _save(conn, pid, status="not_connected", last_checked_at=_now().isoformat(),
                  required_action=f"Google Chrome could not be opened: {str(exc)[:180]}. Retry the official sign-in.",
                  human_step=None)
            db.audit(conn, "connection.launch_failed", "platform", pid)
        raise ConnectionError_("Google Chrome could not be opened. Check that Chrome is installed and running for your Windows user.") from exc
    return status(conn, pid, caps)

def confirm_signed_in(conn, pid: str, confirmed_by_user: bool, caps: dict | None = None) -> dict[str, Any]:
    rec = _record(pid, caps)
    if confirmed_by_user is not True:
        raise ConnectionError_("Only you can confirm that you are signed in (confirmed_by_user=true)")
    if blocked_reason(rec):
        raise ConnectionError_(blocked_reason(rec))
    stamp = _now().isoformat()
    with db.tx(conn):
        _save(conn, pid, status="connected_user_confirmed", last_success_at=stamp, last_checked_at=stamp, required_action=None, human_step=None,
              note="Confirmed by you; not verified automatically.")
        conn.execute("UPDATE platform_connections SET verified_by='user', verified_at=?, verified_detail=NULL WHERE platform_id=?", (stamp, pid))
        db.audit(conn, "connection.confirmed", "platform", pid)
    return status(conn, pid, caps)


def mark_api_verified(conn, pid: str, detail: str, scopes: list[str] | None = None, caps: dict | None = None) -> dict[str, Any]:
    """Record a connection that was PROVEN by a successful call to the platform's documented API (never by a statement)."""
    rec = _record(pid, caps)
    if rec.get("access_class") != "official_api_permitted":
        raise ConnectionError_(f"{pid} has no documented API for account access: it cannot be verified this way")
    if blocked_reason(rec):
        raise ConnectionError_(blocked_reason(rec))
    stamp = _now().isoformat()
    with db.tx(conn):
        _save(conn, pid, status="connected_user_confirmed", last_success_at=stamp, last_checked_at=stamp, required_action=None, human_step=None,
              note="Verified by an authorized call to the platform's documented API.")
        conn.execute("UPDATE platform_connections SET verified_by='api', verified_at=?, verified_detail=?, scopes=? WHERE platform_id=?",
                     (stamp, redact(detail)[:300], json.dumps(scopes or []), pid))
        db.audit(conn, "connection.api_verified", "platform", pid, {"scopes": scopes or []}, actor="system")
    return status(conn, pid, caps)


def clear_verification(conn, pid: str, reason: str, caps: dict | None = None) -> dict[str, Any]:
    """An API authorization expired or was revoked: the connection is no longer verified and needs you."""
    _record(pid, caps)
    with db.tx(conn):
        _save(conn, pid, status="needs_user_action", human_step=None, last_checked_at=_now().isoformat(), required_action=redact(reason)[:300])
        conn.execute("UPDATE platform_connections SET verified_by=NULL, verified_at=NULL, verified_detail=NULL, scopes=NULL WHERE platform_id=?", (pid,))
        db.audit(conn, "connection.verification_cleared", "platform", pid, actor="system")
    return status(conn, pid, caps)


def harden_profile_dir(profile: Path) -> bool:
    """Windows: restrict the dedicated browser profile folder to your own account (no inherited access for other users)."""
    if os.name != "nt":
        return False
    user = os.environ.get("USERNAME")
    if not user:
        return False
    try:
        r = subprocess.run(["icacls", str(profile), "/inheritance:r", "/grant:r", f"{user}:(OI)(CI)F"], capture_output=True, timeout=20)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def report_human_step(conn, pid: str, kind: str, caps: dict | None = None) -> dict[str, Any]:
    _record(pid, caps)
    if kind not in HUMAN_STEPS:
        raise ConnectionError_(f"Unknown human step '{kind}'")
    with db.tx(conn):
        _save(conn, pid, status="needs_user_action", human_step=kind, last_checked_at=_now().isoformat(),
              required_action=f"Complete the {HUMAN_STEPS[kind]} yourself in the browser window. This program never bypasses it. Then confirm you are signed in.")
        db.audit(conn, "connection.human_step", "platform", pid, {"kind": kind})
    return status(conn, pid, caps)


def report_expired(conn, pid: str, caps: dict | None = None) -> dict[str, Any]:
    _record(pid, caps)
    with db.tx(conn):
        _save(conn, pid, status="needs_user_action", last_checked_at=_now().isoformat(), human_step=None,
              required_action="Your session expired. Open the login window and sign in again; paused work resumes after you confirm.")
        db.audit(conn, "connection.expired", "platform", pid)
    return status(conn, pid, caps)


def disconnect(conn, pid: str, caps: dict | None = None) -> dict[str, Any]:
    _record(pid, caps)
    with db.tx(conn):
        _save(conn, pid, status="not_connected", last_success_at=None, human_step=None,
              required_action="Disconnected. To remove the saved browser session too, sign out in the login window or delete the profile folder.")
        conn.execute("UPDATE platform_connections SET verified_by=NULL, verified_at=NULL, verified_detail=NULL, scopes=NULL WHERE platform_id=?", (pid,))
        db.audit(conn, "connection.disconnect", "platform", pid)
    return status(conn, pid, caps)


def require_session(conn, pid: str, action: str, user_authorized: bool, caps: dict | None = None) -> dict[str, Any]:
    """The single gate every authenticated adapter must pass: policy permission, your authorization, then a live session."""
    caps = policy.load_capabilities() if caps is None else caps
    decision = policy.check_action(pid, action, caps=caps, user_authorized=user_authorized)
    if not decision.allowed:
        raise policy.PermissionDenied(f"Blocked: {decision.reason}")
    st = status(conn, pid, caps)
    if st["status"] not in ("connected_user_confirmed", "connected_verified"):
        raise SessionRequired(st["required_action"] or "Sign in first")
    return st