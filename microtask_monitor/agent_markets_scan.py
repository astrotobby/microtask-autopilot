"""Public read-only scan of dealwork.ai, Superteam Earn and make.fun.

Prints paying agent-permitted jobs. Secrets are never printed. This command does not bid,
submit, spend, or claim a reward.
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any

try:
    from microtask_monitor import agent_earn, db, secret_store
except ImportError:  # pragma: no cover
    import agent_earn, db, secret_store


def render(report: dict[str, Any]) -> str:
    lines = [
        f"Checked at {report.get('checked_at')}",
        "Paying agent-permitted jobs: " + ("yes" if report.get("any_paying_agent_permitted") else "none open right now"),
    ]
    for platform_id, block in (report.get("platforms") or {}).items():
        lines.append(
            f"{platform_id}: open={block.get('open')} paying_agent_permitted={block.get('paying_agent_permitted')} "
            f"key_present={'yes' if block.get('key_present') else 'no'}"
        )
        claim = block.get("claim")
        if isinstance(claim, dict):
            lines.append(f"  claim: {'claimed' if claim.get('claimed') else 'not claimed'} — {claim.get('reason')}")
        for job in block.get("jobs") or []:
            if job.get("fit"):
                lines.append(f"  TAKE {job.get('external_id')}: {job.get('title')} ({job.get('reward')})")
            elif platform_id != "make_fun":
                lines.append(f"  skip {job.get('external_id')}: {job.get('fit_reason')}")
    if report.get("errors"):
        lines.append("Errors: " + json.dumps(report["errors"], ensure_ascii=False))
    return secret_store.redact("\n".join(lines))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan AI-permitted task markets for paying jobs")
    parser.add_argument("--json", action="store_true", help="Print the full JSON report")
    parser.add_argument("--queue", action="store_true", help="Also write discovered jobs into the local database")
    parser.add_argument("--db", default=str(db.DB_PATH))
    args = parser.parse_args(argv)
    report = agent_earn.live_scan()
    if args.queue:
        conn = db.connect(args.db)
        try:
            report["queued"] = agent_earn.scan_and_queue(conn)
        finally:
            conn.close()
    text = json.dumps(report, ensure_ascii=False, indent=2) if args.json else render(report)
    sys.stdout.write(secret_store.redact(text) + "\n")
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
