"""Import user-copied worker tasks into the local autopilot without contacting any platform.

Usage:
    py -3 import_marketplace_tasks.py
    py -3 import_marketplace_tasks.py path/to/your-tasks.json

Input schema:
{
  "batches": [
    {
      "platform_id": "microworkers",
      "tasks": [
        {
          "id": "platform-task-id",
          "title": "Task title",
          "url": "https://...",
          "instructions": "Full task instructions copied by the account holder",
          "reward": 0.50,
          "reward_net": 0.45,
          "currency": "USD",
          "deadline": "2026-12-15T12:00:00Z",
          "allowed_countries": ["KE"],
          "ai_use": "unknown",
          "ai_source": ""
        }
      ]
    }
  ]
}

This script is offline-only. It never opens a browser, logs in, accepts tasks,
executes work, fabricates proof, or submits anything. The existing capability
engine determines what local processing is permitted for each platform/task.
"""
from __future__ import annotations
import json
import sys
from pathlib import Path

from microtask_monitor import db, discovery, lifecycle

ROOT = Path(__file__).resolve().parent
DEFAULT_INPUT = ROOT / "data" / "manual" / "marketplace_tasks.json"
ALLOWED_PLATFORMS = {"microworkers", "sproutgigs", "rapidworkers"}


def main() -> int:
    source = Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else DEFAULT_INPUT
    if not source.is_absolute():
        source = (Path.cwd() / source).resolve()
    if not source.is_file():
        print(f"Input file not found: {source}")
        return 2
    try:
        payload = json.loads(source.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        print(f"Could not read valid JSON: {exc}")
        return 2
    batches = payload.get("batches") if isinstance(payload, dict) else None
    if not isinstance(batches, list):
        print("Expected a JSON object containing a 'batches' array.")
        return 2

    total_created = total_duplicates = total_skipped = 0
    with db.connect() as conn:
        for batch_number, batch in enumerate(batches, 1):
            if not isinstance(batch, dict):
                print(f"Batch {batch_number}: skipped (not an object)")
                total_skipped += 1
                continue
            platform_id = str(batch.get("platform_id") or "").strip().lower()
            tasks = batch.get("tasks")
            if platform_id not in ALLOWED_PLATFORMS:
                print(f"Batch {batch_number}: skipped (platform must be one of {sorted(ALLOWED_PLATFORMS)})")
                total_skipped += len(tasks) if isinstance(tasks, list) else 1
                continue
            if not isinstance(tasks, list):
                print(f"Batch {batch_number} ({platform_id}): skipped (tasks must be an array)")
                total_skipped += 1
                continue
            adapter = discovery.ManualImportAdapter(platform_id)
            result = adapter.import_records(conn, tasks)
            total_created += result["created"]
            total_duplicates += result["duplicates"]
            total_skipped += len(result["skipped"])
            print(f"\n{platform_id}: created={result['created']}, duplicates={result['duplicates']}, skipped={len(result['skipped'])}")
            for reason in result["skipped"]:
                print(f"  SKIPPED: {reason}")
            for assignment_id in result["assignment_ids"]:
                view = lifecycle.view(conn, assignment_id)
                intel = view.get("intel") or {}
                print(json.dumps({
                    "assignment_id": assignment_id,
                    "title": view["title"],
                    "state": view["state"],
                    "hold": view.get("hold"),
                    "eligibility": lifecycle.eligibility(view),
                    "automation_class": intel.get("automation_class"),
                    "automation_reasons": intel.get("reasons"),
                    "ai_use": view.get("ai_use")
                }, ensure_ascii=False, default=str))
        conn.commit()

    print("\nTOTALS")
    print(json.dumps({
        "created": total_created,
        "duplicates": total_duplicates,
        "skipped": total_skipped,
        "input_file": str(source),
        "platform_actions_performed": 0,
        "proofs_submitted": 0
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
