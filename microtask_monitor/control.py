"""Owner-approved standing mandate, automation settings, emergency stop and resource limits.

The owner has authorized unattended earning operations by default. The engine must not ask for
per-task human approval. The mandate does not override a platform's explicit automation rules,
task-specific AI restrictions, account security checks, or legal/personal attestations.
Everything is stored in SQLite (sync_state), never in the browser.
"""
from __future__ import annotations

import ctypes
import os
import shutil
from pathlib import Path
from typing import Any

try:
    from microtask_monitor import db
except ImportError:  # pragma: no cover
    import db

CATEGORIES = ("software_development", "coding_debugging", "data_processing", "spreadsheet_processing", "data_annotation", "image_labeling",
              "video_annotation", "text_classification", "writing", "technical_writing", "ai_evaluation", "llm_evaluation", "prompt_engineering",
              "content_creation", "translation", "transcription", "research", "survey", "usability_testing", "voice_recording", "video_recording",
              "physical_capture", "social_engagement", "administrative", "other")
# Categories that are a person's own experience or presence: they can never be put on the permitted list.
HUMAN_ONLY_CATEGORIES = frozenset({"survey", "usability_testing", "voice_recording", "video_recording", "physical_capture", "social_engagement"})
DEFAULTS: dict[str, Any] = {
    "auto_execute": True,                  # owner standing mandate: execute eligible tasks without per-task approval
    "ai_runs_preauthorized": True,         # owner standing mandate for AI runs where the task/platform permits AI
    "auto_approve_clean_qa": True,         # auto-package only when every objective QA check passes
    "permitted_categories": [c for c in CATEGORIES if c not in HUMAN_ONLY_CATEGORIES],
    "excluded_task_types": [],
    "max_concurrency": 4,
    "max_task_value_usd": 50.0,
    "min_hourly_rate_usd": 0.0,
    "max_daily_execution_minutes": 240,
    "min_free_disk_mb": 1024,
    "min_free_memory_mb": 512,
    "job_timeout_seconds": 1800,
    "retention_days": 30,
    "auto_submit_platforms": {},           # enable automatically only for platforms verified at level 5
    "paused": False,
    "owner_shorts_enabled": False,         # owner lane: your own Shorts service fulfils its Whop orders by itself
    "owner_outreach_enabled": False,       # owner lane: find podcast buyers and email them a free sample (approved templates only)
    "email_import_enabled": True,          # read exported .eml notification files from data/email_inbox (local only)
    "email_monitor_enabled": False,        # read your own Gmail inbox READ-ONLY for platform notifications (uses the stored app password)
    "employer_auto_reply_enabled": False,  # factual replies in matched job threads only; assessments and sensitive topics are held
    "min_reward_usd": 0.0,                 # opportunities paying less are "not economically worthwhile"
    "max_daily_tasks": 20,                 # cap on new executions started per day
    "preferred_platforms": [],             # ranked higher when everything else is equal
    "preferred_categories": [],
    "max_daily_operating_cost_usd": 0.0,   # 0.0 = $0/day: $0-cost deterministic work and public discovery stay allowed; any paid-cost execution is blocked
    "planning_cost_per_ai_run_usd": 0.0,   # ranking estimate only; never written to the cost ledger
    "daily_earnings_target_usd": 10.0,     # recorded received USD payments only; advertised rewards never count
}
_LIMITS = {"max_concurrency": (1, 4), "max_task_value_usd": (0, 100000), "min_hourly_rate_usd": (0, 10000), "max_daily_execution_minutes": (0, 1440),
           "min_free_disk_mb": (100, 1_000_000), "min_free_memory_mb": (64, 1_000_000), "job_timeout_seconds": (60, 14400), "retention_days": (1, 3650),
           "min_reward_usd": (0, 100000), "max_daily_tasks": (0, 500),
           "max_daily_operating_cost_usd": (0, 100000), "planning_cost_per_ai_run_usd": (0, 10000),
           "daily_earnings_target_usd": (0, 100000)}
ZERO_SPEND_BADGE = "ZERO-SPEND MODE ($0.00 max)"
SKIPPED_NONZERO_FEE = "skipped_nonzero_fee"


class ControlError(ValueError):
    pass


def settings(conn) -> dict[str, Any]:
    saved = db.get_state(conn, "autonomy_settings", {}) or {}
    # The previous release defaulted to a single worker. The owner has now explicitly asked for
    # concurrent execution, so migrate only the legacy default (1) to the four-worker ceiling.
    # Any non-default custom value is preserved; the migration marker makes this one-time.
    if not db.get_state(conn, "autonomy_parallelism_v2_migrated", False):
        if "max_concurrency" not in saved or saved.get("max_concurrency") == 1:
            saved["max_concurrency"] = 4
        with db.tx(conn):
            db.set_state(conn, "autonomy_settings", saved)
            db.set_state(conn, "autonomy_parallelism_v2_migrated", True)
    merged = {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS}}
    if merged.get("max_daily_operating_cost_usd") is None:
        merged["max_daily_operating_cost_usd"] = 0.0
    return merged


def operating_cost_cap(conn=None) -> float:
    """Daily USD operating-cost cap. Missing or unreadable values default to 0.0."""
    if conn is None:
        return 0.0
    raw = settings(conn).get("max_daily_operating_cost_usd")
    if raw is None:
        return 0.0
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return 0.0


def zero_spend_mode(conn=None) -> bool:
    return operating_cost_cap(conn) == 0.0


def zero_spend_status(conn=None) -> dict[str, Any]:
    cap = operating_cost_cap(conn)
    active = cap == 0.0
    return {
        "active": active,
        "max_daily_operating_cost_usd": cap,
        "badge": ZERO_SPEND_BADGE if active else f"OPERATING-COST CAP (${cap:.2f} max)",
        "note": "Earn-only: paid entry fees, bonds and other money-out actions stay blocked while the cap is $0.00."
        if active else
        "The owner raised the daily operating-cost cap. Specific money-out actions still need a recorded approval.",
    }


def update_settings(conn, changes: dict[str, Any]) -> dict[str, Any]:
    """Validate strictly and persist. Unknown keys and out-of-range values are rejected, not silently dropped."""
    if not isinstance(changes, dict):
        raise ControlError("Settings must be an object")
    cur = settings(conn)
    for key, value in changes.items():
        if key not in DEFAULTS:
            raise ControlError(f"Unknown setting '{key}'")
        if isinstance(DEFAULTS[key], bool):
            if not isinstance(value, bool):
                raise ControlError(f"'{key}' must be true or false")
        elif key in _LIMITS:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ControlError(f"'{key}' must be a number")
            lo, hi = _LIMITS[key]
            if not lo <= value <= hi:
                raise ControlError(f"'{key}' must be between {lo} and {hi}")
            value = int(value) if isinstance(DEFAULTS[key], int) else float(value)
        elif key == "preferred_categories":
            if not isinstance(value, list) or any(v not in CATEGORIES for v in value):
                raise ControlError("'preferred_categories' must be a list of known task categories")
            value = sorted(set(value))
        elif key == "preferred_platforms":
            try:
                from microtask_monitor import policy as _policy
            except ImportError:  # pragma: no cover
                import policy as _policy
            known = set(_policy.load_capabilities())
            if not isinstance(value, list) or any(v not in known for v in value):
                raise ControlError("'preferred_platforms' must be a list of registered platform ids")
            value = sorted(set(value))
        elif key in ("permitted_categories", "excluded_task_types"):
            if not isinstance(value, list) or any(v not in CATEGORIES for v in value):
                raise ControlError(f"'{key}' must be a list of known task categories")
            human = sorted(set(value) & HUMAN_ONLY_CATEGORIES)
            if key == "permitted_categories" and human:
                raise ControlError("These categories need a real person and can never be automated: " + ", ".join(human))
            value = sorted(set(value))
        elif key == "auto_submit_platforms":
            try:
                from microtask_monitor import permissions
            except ImportError:  # pragma: no cover
                import permissions
            if not isinstance(value, dict) or any(not isinstance(v, bool) for v in value.values()):
                raise ControlError("'auto_submit_platforms' must map platform ids to true/false")
            for pid, on in value.items():
                prof = permissions.profile(pid)
                if prof is None:
                    raise ControlError(f"Unknown platform '{pid}'")
                if on and prof["actions"]["auto_submission"]["result"] != "permitted":
                    raise ControlError(f"Automatic submission cannot be enabled for {prof['name']}: it is {prof['actions']['auto_submission']['result'].replace('_', ' ')} there")
        cur[key] = value
    with db.tx(conn):
        db.set_state(conn, "autonomy_settings", cur)
        db.audit(conn, "control.settings", "settings", "autonomy", {k: changes[k] for k in changes})
    return cur


# ------------------------------------------------------------------------------------------- global stop / pause
def kill_state(conn) -> dict[str, Any]:
    return db.get_state(conn, "kill_switch", {}) or {"engaged": False}


def is_stopped(conn) -> bool:
    return bool(kill_state(conn).get("engaged"))


def engage_stop(conn, reason: str = "Stopped by you", actor: str = "user") -> dict[str, Any]:
    """Emergency stop: nothing new starts, running jobs are asked to pause at their next checkpoint, and work claims are released.

    Idempotent. It never deletes anything; press Resume to continue.
    """
    with db.tx(conn):
        db.set_state(conn, "kill_switch", {"engaged": True, "reason": str(reason)[:300], "at": db.now_iso(), "by": actor})
        paused = conn.execute("UPDATE execution_jobs SET pause_requested=1 WHERE status='running'").rowcount
        conn.execute("UPDATE assignments SET claimed_by=NULL, claim_until=NULL WHERE claimed_by IS NOT NULL")
        db.audit(conn, "control.stop", "system", "kill_switch", {"reason": str(reason)[:300], "jobs_asked_to_pause": paused}, actor=actor)
    return {**kill_state(conn), "jobs_asked_to_pause": paused}


def release_stop(conn, confirmed_by_user: bool) -> dict[str, Any]:
    if confirmed_by_user is not True:
        raise ControlError("Only you can release the global stop (confirmed_by_user=true)")
    with db.tx(conn):
        db.set_state(conn, "kill_switch", {"engaged": False, "released_at": db.now_iso()})
        db.audit(conn, "control.resume", "system", "kill_switch")
    return kill_state(conn)


def may_run(conn) -> tuple[bool, str]:
    """Whether the engine may start new work right now."""
    if is_stopped(conn):
        return False, "The global stop is engaged: " + (kill_state(conn).get("reason") or "")
    if settings(conn)["paused"]:
        return False, "Automation is paused in your settings"
    return True, ""


# ------------------------------------------------------------------------------------------- local resources
def free_memory_mb() -> float | None:
    if os.name == "nt":
        class _Mem(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        m = _Mem()
        m.dwLength = ctypes.sizeof(_Mem)
        try:
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                return m.ullAvailPhys / 1048576
        except (OSError, AttributeError):
            return None
        return None
    try:
        return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 1048576
    except (ValueError, OSError, AttributeError):
        return None


def resources(conn, base: Path | None = None, probe: dict[str, float] | None = None) -> dict[str, Any]:
    """Free disk and memory against your limits. ``probe`` lets tests supply readings."""
    s = settings(conn)
    base = Path(base or db.DATA_DIR)
    try:
        disk = (probe or {}).get("disk_mb", shutil.disk_usage(base if base.exists() else base.parent).free / 1048576)
    except OSError:
        disk = None
    mem = (probe or {}).get("memory_mb", free_memory_mb())
    problems = []
    if disk is not None and disk < s["min_free_disk_mb"]:
        problems.append(f"Only {disk:.0f} MB of disk is free (your limit is {s['min_free_disk_mb']} MB)")
    if mem is not None and mem < s["min_free_memory_mb"]:
        problems.append(f"Only {mem:.0f} MB of memory is free (your limit is {s['min_free_memory_mb']} MB)")
    return {"ok": not problems, "free_disk_mb": None if disk is None else round(disk), "free_memory_mb": None if mem is None else round(mem),
            "cpu_count": os.cpu_count(), "problems": problems}


def view(conn) -> dict[str, Any]:
    ok, why = may_run(conn)
    return {"settings": settings(conn), "kill_switch": kill_state(conn), "may_run": ok, "blocked_reason": why or None,
            "resources": resources(conn), "categories": list(CATEGORIES), "human_only_categories": sorted(HUMAN_ONLY_CATEGORIES),
            "limits": {k: list(v) for k, v in _LIMITS.items()}}
