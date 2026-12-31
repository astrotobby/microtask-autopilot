"""Read-only zero-spend 7-market scan and review-packet generation.

Runs public discovery, skips any bounty or task with an entry fee or bond above zero, and
writes owner review packets. Does not bid, submit, spend, claim a reward, or print secrets.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

try:
    from microtask_monitor import (agent_earn, autonomous_worker, control, credentials, db, doctor,
                                   secret_store, superteam_earn)
except ImportError:  # pragma: no cover
    import agent_earn, autonomous_worker, control, credentials, db, doctor, secret_store, superteam_earn

ROOT = Path(__file__).resolve().parents[1]


def _safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _safe(v) for k, v in value.items()
                if str(k).lower() not in {"api_key", "token", "password", "secret", "authorization"}}
    if isinstance(value, list):
        return [_safe(item) for item in value]
    if isinstance(value, str):
        return secret_store.redact(value)
    return value


def render_packets_markdown(packets: list[dict[str, Any]], scan: dict[str, Any], spend: dict[str, Any]) -> str:
    lines = [
        "# Zero-spend review packets",
        "",
        spend.get("badge") or control.ZERO_SPEND_BADGE,
        "",
        "Read-only cycle. No money left the account. Unverified submissions were not sent.",
        f"Paying agent-permitted jobs: {len(scan.get('paying_agent_permitted') or [])}",
        f"Bounty research candidates: {scan.get('research_candidates') or 0}",
        f"Skipped paid-entry or bonded work: {scan.get('skipped_nonzero_fee') or 0}",
        f"Review packets: {len(packets)}",
        "",
    ]
    if not packets:
        lines.append("No review packets were generated.")
        return "\n".join(lines) + "\n"
    for item in packets:
        packet = item.get("packet") if isinstance(item.get("packet"), dict) else item
        lines.extend([
            f"## {packet.get('title') or item.get('title') or item.get('external_id')}",
            f"- Platform: {item.get('platform_id') or packet.get('platform_id')}",
            f"- Lane: {item.get('lane') or packet.get('lane')}",
            f"- Status: {item.get('status') or packet.get('status')}",
            f"- URL: {item.get('url') or packet.get('url') or ''}",
            f"- Automatic submission: {bool(packet.get('automatic_submission'))}",
            "",
        ])
    return secret_store.redact("\n".join(lines)) + "\n"


def render_summary(scan: dict[str, Any], packets: list[dict[str, Any]], doctor_payload: dict[str, Any],
                   skipped_rows: list[dict[str, Any]]) -> str:
    spend = doctor_payload.get("zero_spend") or scan.get("zero_spend") or control.zero_spend_status(None)
    lines = [
        "# Zero-spend market scan",
        "",
        f"**{spend.get('badge') or control.ZERO_SPEND_BADGE}**",
        "",
        "This run was read-only: no money out, no unverified submissions, and secret values were not printed.",
        "",
        f"- Doctor platforms checked: {len(doctor_payload.get('platforms') or [])}",
        f"- Paying agent-permitted jobs: {len(scan.get('paying_agent_permitted') or [])}",
        f"- Bounty research candidates: {scan.get('research_candidates') or 0}",
        f"- Skipped as `skipped_nonzero_fee`: {len(skipped_rows) or scan.get('skipped_nonzero_fee') or 0}",
        f"- Review packets: {len(packets)}",
        "",
        "## Markets",
    ]
    for platform_id, block in (scan.get("platforms") or {}).items():
        lines.append(
            f"- `{platform_id}`: open={block.get('open')} paying={block.get('paying_agent_permitted')} "
            f"research={block.get('research_candidates', 0)} skipped_nonzero_fee={block.get('skipped_nonzero_fee', 0)}"
        )
    if skipped_rows:
        lines.extend(["", "## Skipped paid-entry or bonded work"])
        for row in skipped_rows[:40]:
            lines.append(f"- `{row.get('platform_id')}` `{row.get('external_id')}`: {row.get('fit_reason')}")
    if scan.get("errors"):
        lines.extend(["", "## Scan errors", "```", json.dumps(scan.get("errors"), ensure_ascii=False), "```"])
    return secret_store.redact("\n".join(lines)) + "\n"


def run_cycle(conn, http=None, store=None, worker=None, limit: int = 8) -> dict[str, Any]:
    """Discover under zero-spend rules and draft review packets. Never submits or spends."""
    credentials.load_dotenv()
    discovered = agent_earn.discover(conn, http)
    human_rows = []
    for row in discovered["tasks"].get("superteam_earn", []):
        if row.get("agent_access") in superteam_earn.AGENT_OK:
            continue
        if not row.get("accepting") or not row.get("price_disclosed") or float(row.get("reward") or 0) <= 0:
            continue
        if agent_earn.zero_spend_skip_reason(row, conn):
            continue
        human_rows.append(row)
    human_rows.sort(key=autonomous_worker.payout_effort_roi, reverse=True)
    for task in human_rows[: max(1, limit)]:
        autonomous_worker.run_lane2_superteam(conn, task, worker=worker, http=http)
    bounty_rows = [t for pid in autonomous_worker.LANE2_BOUNTY for t in discovered["tasks"].get(pid, []) if t.get("fit")]
    bounty_rows.sort(key=lambda item: (0 if item.get("platform_id") == "immunefi" else 1, -float(item.get("score") or 0)))
    for program in bounty_rows[: max(8, limit)]:
        if agent_earn.zero_spend_skip_reason(program, conn):
            continue
        autonomous_worker.run_lane2_bounty(conn, program, http=http)
    skipped = []
    for pid, rows in discovered["tasks"].items():
        for task in rows:
            if str(task.get("fit_reason") or "").startswith(control.SKIPPED_NONZERO_FEE):
                skipped.append({"platform_id": pid, "external_id": task.get("external_id"),
                                "title": task.get("title"), "fit_reason": task.get("fit_reason"),
                                "entry_fee_usd": task.get("entry_fee_usd"), "bond_usd": task.get("bond_usd")})
    packets = autonomous_worker.list_packets(conn, 50)
    return {
        "ok": True,
        "discovered": {k: discovered[k] for k in ("found", "fit", "errors", "paying_agent_permitted")},
        "skipped_nonzero_fee": skipped,
        "review_packets": packets,
        "zero_spend": control.zero_spend_status(conn),
        "submitted": False,
        "spent": False,
    }


def write_artifacts(out_dir: Path, scan: dict[str, Any], cycle: dict[str, Any], doctor_payload: dict[str, Any]) -> dict[str, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    packets = cycle.get("review_packets") or []
    skipped = cycle.get("skipped_nonzero_fee") or []
    spend = cycle.get("zero_spend") or doctor_payload.get("zero_spend") or control.zero_spend_status(None)
    files = {
        "scan": out_dir / "scan.json",
        "packets_json": out_dir / "review_packets.json",
        "packets_md": out_dir / "review_packets.md",
        "summary": out_dir / "summary.md",
        "doctor": out_dir / "doctor.json",
    }
    files["scan"].write_text(json.dumps(_safe(scan), ensure_ascii=False, indent=2), encoding="utf-8")
    files["packets_json"].write_text(json.dumps(_safe(packets), ensure_ascii=False, indent=2), encoding="utf-8")
    files["packets_md"].write_text(render_packets_markdown(packets, scan, spend), encoding="utf-8")
    files["summary"].write_text(render_summary(scan, packets, doctor_payload, skipped), encoding="utf-8")
    files["doctor"].write_text(json.dumps(_safe(doctor_payload), ensure_ascii=False, indent=2), encoding="utf-8")
    return {key: str(path) for key, path in files.items()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Zero-spend 7-market scan and review-packet generation")
    parser.add_argument("--out-dir", default=str(ROOT / "data" / "zero_spend_scan"))
    parser.add_argument("--db", default="")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    os.environ.setdefault("AUTOPILOT_NO_NOTIFY", "1")
    credentials.load_dotenv()
    db_path = Path(args.db) if args.db else Path(args.out_dir) / "scan.sqlite3"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = db.connect(db_path)
    try:
        doctor_payload = doctor.report(conn)
        scan = agent_earn.live_scan()
        cycle = run_cycle(conn)
        paths = write_artifacts(Path(args.out_dir), scan, cycle, doctor_payload)
        summary = Path(paths["summary"]).read_text(encoding="utf-8")
        step = os.environ.get("GITHUB_STEP_SUMMARY")
        if step:
            with open(step, "a", encoding="utf-8") as handle:
                handle.write(summary)
        payload = {"ok": True, "artifacts": paths, "zero_spend": cycle["zero_spend"],
                   "skipped_nonzero_fee": len(cycle["skipped_nonzero_fee"]),
                   "review_packets": len(cycle["review_packets"]), "submitted": False, "spent": False}
        text = json.dumps(payload, ensure_ascii=False, indent=2) if args.json else summary
        sys.stdout.write(secret_store.redact(text) + ("" if text.endswith("\n") else "\n"))
        return 0 if scan.get("ok") or scan.get("platforms") else 1
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
