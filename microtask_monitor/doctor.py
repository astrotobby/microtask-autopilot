"""Preflight doctor for the seven earning markets, the LLM router and payout readiness.

Prints LIVE, READ-ONLY or NEEDS KEY for each check. Secret values are never printed.
Missing Windows Credential Manager entries include the exact hidden-prompt store command.
"""
from __future__ import annotations

import argparse
import getpass
import json
import sys
from typing import Any

try:
    from microtask_monitor import (algora, control, credentials, daily_target, db, github_pr, onlydust,
                                   opire, polar, secret_store, superteam_earn)
except ImportError:  # pragma: no cover
    import algora, control, credentials, daily_target, db, github_pr, onlydust, opire, polar, secret_store, superteam_earn

STATUSES = ("LIVE", "READ-ONLY", "NEEDS KEY")


def _item(name: str, status: str, note: str, store_command: str | None = None, **extra: Any) -> dict[str, Any]:
    if status not in STATUSES:
        raise ValueError("Unknown doctor status")
    row = {"id": name, "status": status, "note": note, "store_command": store_command}
    row.update(extra)
    return row


def report(conn=None, store: Any = None, http=None) -> dict[str, Any]:
    credentials.load_dotenv()
    make_key = credentials.present("make_fun", "api_key", store)
    deal_key = credentials.present("dealwork", "api_key", store)
    super_key = credentials.present("superteam_earn", "api_key", store)
    h1_user = credentials.present("hackerone", "api_username", store)
    h1_token = credentials.present("hackerone", "api_token", store)
    bc_token = credentials.present("bugcrowd", "api_token", store)
    immuno_handle = credentials.present("immunefi", "handle", store)
    openrouter = credentials.present("llm_openrouter_saved", "api_key", store)
    gemini = credentials.present("llm_gemini", "api_key", store)
    platforms = [
        _item("make_fun", "LIVE" if make_key else "READ-ONLY",
              "Official API key stored; execution and submission can run after QA." if make_key
              else "Public discovery works. Store the make.fun API key to submit entries.",
              None if make_key else credentials.store_command("make_fun", "api_key"),
              key_present=make_key),
        _item("dealwork", "LIVE" if deal_key else "READ-ONLY",
              "Agent credential stored; bids and deliverables can be sent after QA." if deal_key
              else "Public job discovery works. Store the dealwork agent credential to bid.",
              None if deal_key else credentials.store_command("dealwork", "api_key"),
              key_present=deal_key),
        _item("superteam_earn", "LIVE" if super_key else "READ-ONLY",
              "Agent API key stored. HUMAN_ONLY listings still need a person to submit." if super_key
              else "Public listings can be read. Store the Superteam Earn agent key for AGENT_ONLY / AGENT_ALLOWED submissions.",
              None if super_key else credentials.store_command("superteam_earn", "api_key"),
              key_present=super_key),
        _item("taskmarket", "READ-ONLY",
              "Discovery stays on. Execution and submission stay fail-closed while legal bundle 2026-12-draft-7 is draft.",
              None, key_present=credentials.present("taskmarket", "api_key", store)),
        _item("hackerone", "LIVE" if h1_user and h1_token else "READ-ONLY",
              "Hacker API credentials stored; authenticated program reads are available. Report submission stays human-only."
              if h1_user and h1_token else
              "Public directory is used. Store the HackerOne API username and HACKERONE_API_TOKEN (or HACKERONE_API) for authenticated reads.",
              None if h1_user and h1_token else credentials.store_command("hackerone", "api_token"),
              key_present=bool(h1_user and h1_token)),
        _item("bugcrowd", "LIVE" if bc_token else "READ-ONLY",
              "Hacker API credential stored; authenticated engagement reads are available. Submission stays human-only."
              if bc_token else
              "Public engagements catalog is used. Store a read-scoped Bugcrowd API credential for authenticated reads.",
              None if bc_token else credentials.store_command("bugcrowd", "api_token"),
              key_present=bc_token),
        _item("immunefi", "READ-ONLY",
              "Public bounty catalog needs no key. Optional handle is stored." if immuno_handle
              else "Public bounty catalog needs no key. Optional handle can be stored for payout identity.",
              None if immuno_handle else credentials.store_command("immunefi", "handle"),
              key_present=immuno_handle),
        _item("opire", "READ-ONLY",
              "Public rewards list can be read. " + opire.GATE_REASON,
              None, key_present=False, lane="oss_bounty", automatic_submission=False),
        _item("algora", "READ-ONLY", algora.GATE_REASON, None, key_present=False,
              lane="oss_bounty", automatic_submission=False),
        _item("polar", "READ-ONLY", polar.GATE_REASON, None, key_present=False,
              lane="oss_bounty", automatic_submission=False),
        _item("onlydust", "READ-ONLY", onlydust.GATE_REASON, None, key_present=False,
              lane="oss_bounty", automatic_submission=False),
    ]
    github = github_pr.github_auth_status()
    llm_live = openrouter or gemini
    llm = _item("llm_router", "LIVE" if llm_live else "NEEDS KEY",
                "A hosted LLM key is stored. Free-first routing still respects the daily operating-cost cap."
                if llm_live else
                "No OpenRouter or Gemini key is stored. Deterministic solvers can still run; LLM drafting needs a key.",
                None if llm_live else credentials.store_command("llm_openrouter_saved", "api_key"),
                openrouter_present=openrouter, gemini_present=gemini)
    claim = {"claimed": False, "reason": "No Superteam Earn agent key is stored"}
    if super_key:
        try:
            claim = superteam_earn.agent_status(credentials.resolve("superteam_earn", "api_key", store), http)
        except Exception as exc:
            claim = {"claimed": False, "reason": secret_store.redact(exc)[:200]}
    payout = {
        "status": "READ-ONLY",
        "kenya_cashout_confirmed": False,
        "superteam_agent_claimed": bool(claim.get("claimed")),
        "note": "A quoted reward is not earnings. Kenya cash-out stays unverified until the live account confirms a payout rail. Superteam payout needs a human-claimed agent.",
        "claim_reason": claim.get("reason"),
    }
    target = None
    if conn is not None:
        try:
            target = daily_target.progress(conn)
        except Exception:
            target = None
    needs_key = [row["id"] for row in platforms + [llm] if row["status"] == "NEEDS KEY"]
    spend = control.zero_spend_status(conn)
    return {
        "ok": True,
        "platforms": platforms,
        "llm_router": llm,
        "payout": payout,
        "daily_target": target,
        "needs_key": needs_key,
        "zero_spend": spend,
        "max_daily_operating_cost_usd": spend["max_daily_operating_cost_usd"],
        "github_auth": {"ok": bool(github.get("ok")), "source": github.get("source"), "reason": github.get("reason")},
        "lanes": {
            "autonomous": ["make_fun", "dealwork", "superteam_earn"],
            "recon_or_draft": ["taskmarket", "hackerone", "bugcrowd", "immunefi"],
            "oss_bounty_fail_closed": ["opire", "algora", "polar", "onlydust"],
        },
        "note": "Credential values are never printed. LIVE means a stored credential answered or is present for authenticated work. OSS bounty platforms are discovered or gated; they are not fully autonomous.",
    }


def render(payload: dict[str, Any]) -> str:
    spend = payload.get("zero_spend") or {}
    badge = spend.get("badge") or control.ZERO_SPEND_BADGE
    lines = ["Microtask Autopilot doctor", badge, payload.get("note") or "Credential values are never printed."]
    if spend.get("note"):
        lines.append(str(spend["note"]))
    for row in payload.get("platforms") or []:
        lines.append(f"{row['id']}: {row['status']} — {row['note']}")
        if row.get("store_command"):
            lines.append(f"  store: {row['store_command']}")
            lines.append("")
    llm = payload.get("llm_router") or {}
    lines.append(f"llm_router: {llm.get('status')} — {llm.get('note')}")
    if llm.get("store_command"):
        lines.append(f"  store: {llm['store_command']}")
        lines.append("")
    payout = payload.get("payout") or {}
    lines.append(f"payout: {payout.get('status')} — {payout.get('note')}")
    target = payload.get("daily_target") or {}
    if target:
        lines.append(
            f"$10/day recorded progress: received ${float(target.get('received_usd_today') or 0):.2f}, "
            f"remaining ${float(target.get('remaining_usd') or 0):.2f}"
        )
    return "\n".join(lines)


def store_secret(platform_id: str, name: str, value: str | None = None, store: Any = None) -> str:
    secret_store.target(platform_id, name)
    secret = (value if value is not None else getpass.getpass("Secret (hidden): ")).strip()
    if not secret:
        raise ValueError("The secret was empty")
    vault = store or secret_store.default_store()
    vault.set(platform_id, name, secret)
    return secret_store.target(platform_id, name)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check earning-market credentials without printing secrets")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--db", default=str(db.DB_PATH))
    parser.add_argument("--store", nargs="+", metavar="PLATFORM/NAME",
                        help="Store a secret in Windows Credential Manager with a hidden prompt")
    args = parser.parse_args(argv)
    if args.store:
        raw = args.store[0] if len(args.store) == 1 else "/".join(args.store[:2])
        if "/" not in raw:
            sys.stderr.write("Use --store platform/name, for example --store dealwork/api_key\n")
            return 2
        platform_id, name = raw.split("/", 1)
        try:
            target = store_secret(platform_id, name)
        except Exception as exc:
            sys.stderr.write(secret_store.redact(f"Nothing stored: {exc}") + "\n")
            return 1
        sys.stdout.write(f"Stored securely as {target}. The secret was not displayed.\n")
        return 0
    conn = None
    try:
        conn = db.connect(args.db)
        payload = report(conn)
    except Exception:
        payload = report(None)
    finally:
        if conn is not None:
            conn.close()
    text = json.dumps(payload, ensure_ascii=False, indent=2) if args.json else render(payload)
    sys.stdout.write(text + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
