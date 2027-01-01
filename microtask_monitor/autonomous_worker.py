"""End-to-end autonomous execution and human-review packet pipeline for the seven markets.

Lane 1 runs agent-permitted work on make.fun, dealwork.ai and Superteam Earn
(AGENT_ONLY / AGENT_ALLOWED) through official APIs after QA. Taskmarket stays fail-closed
while legal bundle 2026-12-draft-7 is draft.

Lane 2 never auto-submits. Superteam HUMAN_ONLY listings and bounty programs become
submission-ready review packets for the owner. HUMAN_ONLY API enforcement is not bypassed.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable

try:
    from microtask_monitor import (agent_earn, bounty_research, control, credentials, daily_target, db,
                                   dealwork, makefun, permissions, secret_store, superteam_earn, taskmarket)
except ImportError:  # pragma: no cover
    import agent_earn, bounty_research, control, credentials, daily_target, db, dealwork, makefun, permissions, secret_store, superteam_earn, taskmarket

Worker = Callable[[dict[str, Any]], str]
LANE1 = ("make_fun", "dealwork", "superteam_earn")
LANE2_HUMAN = ("superteam_earn",)
LANE2_BOUNTY = ("hackerone", "bugcrowd", "immunefi")
OSS_BOUNTY = ("algora", "opire", "polar", "onlydust")


def payout_effort_roi(task: dict[str, Any]) -> float:
    reward = float(task.get("reward") or 0)
    text = f"{task.get('title') or ''} {task.get('instructions') or ''}"
    hours = 1.0 + min(8.0, len(text) / 800.0)
    if any(word in text.lower() for word in ("audit", "smart contract", "solidity", "research")):
        hours += 2.0
    return round(reward / max(hours, 0.5), 4)


def deterministic_solve(task: dict[str, Any]) -> str | None:
    """Local code tools for a few well-specified coding tasks. Returns None when the task is not one of them."""
    title = str(task.get("title") or "")
    instructions = str(task.get("instructions") or "")
    blob = f"{title}\n{instructions}".lower()
    if "reverse the lines" in blob or "reverse lines" in blob:
        return (
            f"Deliverable for {title}.\n"
            "Python solver that reverses the lines of a file:\n\n"
            "```python\n"
            "from pathlib import Path\n"
            "import sys\n"
            "path = Path(sys.argv[1])\n"
            "lines = path.read_text(encoding='utf-8').splitlines()\n"
            "path.write_text('\\n'.join(reversed(lines)) + ('\\n' if lines else ''), encoding='utf-8')\n"
            "```\n"
        )
    if "csv" in blob and any(word in blob for word in ("clean", "cleaner", "column")):
        return (
            f"Deliverable for {title}.\n"
            "Python CSV cleaner that keeps the header and strips empty columns:\n\n"
            "```python\n"
            "import csv, sys\n"
            "rows = list(csv.reader(sys.stdin))\n"
            "if not rows:\n"
            "    raise SystemExit(0)\n"
            "width = max(len(r) for r in rows)\n"
            "keep = [i for i in range(width) if any((r[i] if i < len(r) else '').strip() for r in rows)]\n"
            "writer = csv.writer(sys.stdout)\n"
            "for row in rows:\n"
            "    writer.writerow([(row[i] if i < len(row) else '') for i in keep])\n"
            "```\n"
        )
    return None


def hybrid_solver(task: dict[str, Any], worker: Worker | None = None, conn=None) -> str:
    local = deterministic_solve(task)
    if local:
        return local
    if conn is not None:
        settings = control.settings(conn)
        planned = float(settings.get("planning_cost_per_ai_run_usd") or 0)
        blocked = agent_earn.paid_spend_block(conn, planned)
        if blocked:
            raise RuntimeError(blocked)
    return (worker or agent_earn.default_worker)(task)


def _save_packet(conn, packet: dict[str, Any]) -> None:
    now = db.now_iso()
    conn.execute(
        """INSERT INTO review_packets(platform_id, external_id, lane, title, url, status, packet_json, created_at, updated_at)
           VALUES(?,?,?,?,?,?,?,?,?)
           ON CONFLICT(platform_id, external_id) DO UPDATE SET lane=excluded.lane, title=excluded.title, url=excluded.url,
           status=excluded.status, packet_json=excluded.packet_json, updated_at=excluded.updated_at""",
        (packet["platform_id"], packet["external_id"], packet["lane"], packet.get("title") or packet["external_id"],
         packet.get("url"), packet.get("status") or "ready_for_owner",
         json.dumps(packet, ensure_ascii=False)[:40000], now, now))


def list_packets(conn, limit: int = 50) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT platform_id, external_id, lane, title, url, status, packet_json, updated_at FROM review_packets ORDER BY updated_at DESC LIMIT ?",
        (int(limit),)).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        try:
            item["packet"] = json.loads(item.pop("packet_json"))
        except (TypeError, ValueError, json.JSONDecodeError):
            item["packet"] = {}
        out.append(item)
    return out


def fetch_superteam_brief(task: dict[str, Any], http=None) -> dict[str, Any]:
    slug = str(task.get("slug") or "")
    if not slug:
        return task
    try:
        detail = superteam_earn.listing_detail(slug, http)
    except Exception:
        return task
    merged = superteam_earn.normalize({**task, **detail, "id": task.get("external_id") or detail.get("id"),
                                       "slug": slug, "agentAccess": detail.get("agentAccess") or task.get("agent_access")})
    return {**task, **merged, "instructions": merged.get("instructions") or task.get("instructions")}


def human_only_packet(task: dict[str, Any], deliverable: str) -> dict[str, Any]:
    url = str(task.get("url") or "https://superteam.fun/earn")
    return {
        "platform_id": "superteam_earn",
        "external_id": task["external_id"],
        "lane": "human_only_deliverable",
        "title": task.get("title"),
        "url": url,
        "submission_url": url,
        "reward_advertised": task.get("reward"),
        "currency": task.get("currency"),
        "agent_access": task.get("agent_access") or "HUMAN_ONLY",
        "roi": payout_effort_roi(task),
        "deliverable": deliverable,
        "form_answers": {
            "link": "",
            "otherInfo": deliverable[:4000],
            "tweet": "",
            "ask": None,
            "note": "Paste a public HTTPS deliverable link before you submit. The agent does not submit HUMAN_ONLY listings.",
        },
        "checklist": [
            "Read the full brief and confirm Kenya / region eligibility on the listing.",
            "Review the drafted deliverable and edit anything that is not your own work product.",
            "Host the deliverable at a public HTTPS URL if the form asks for a link.",
            "Submit yourself on Superteam Earn. The agent API rejects HUMAN_ONLY listings.",
        ],
        "automatic_submission": False,
        "status": "ready_for_owner",
    }


def security_packet(program: dict[str, Any], http=None) -> dict[str, Any]:
    packet = bounty_research.prepare_packet(program)
    target = packet.get("target") or ""
    scope = bounty_research.is_target_in_scope(program, target) if target else packet.get("scope_check")
    recon = bounty_research.read_only_recon(program, target, http) if target else {
        "ok": False, "reason": "No in-scope asset recorded", "notes": []}
    assets = packet.get("assets_in_scope") or []
    github = [a for a in assets if "github.com" in str(a).lower()]
    packet.update({
        "lane": "security_research",
        "scope_check": scope,
        "scope_proof": scope,
        "read_only_recon": recon,
        "reproduction_scaffold": (
            "1. Confirm the target is listed in the program scope.\n"
            "2. Reproduce only on a local fork or the program's approved environment.\n"
            "3. Record the exact input, observed output, and why the impact is in scope.\n"
            "4. Do not test live mainnet, public testnet, or out-of-scope hosts."
        ),
        "reproduction_steps": packet.get("reproduction_steps") or (
            "Scaffold only. A human must run a local reproduction and replace this text with verified steps."
        ),
        "impact_notes": (
            f"Advertised maximum: {program.get('reward')} {program.get('currency') or 'USD'}. "
            "Impact is unconfirmed until a human validates a runnable PoC."
        ),
        "impact_proof": packet.get("impact_proof") or "Impact is not yet verified.",
        "submission_url": program.get("url"),
        "public_github_repos": github[:10],
        "priority": "immunefi_smart_contract" if program.get("platform_id") == "immunefi" and github else "web_or_api_scope",
        "automatic_submission": False,
        "status": "ready_for_owner",
        "roi": payout_effort_roi(program),
    })
    packet["quality_gate"] = bounty_research.anti_slop_gate(packet)
    packet["quality_gate"]["submission_allowed"] = False
    return packet


def _queue_fee_approval(conn, task: dict[str, Any]) -> dict[str, Any]:
    packet = {
        "platform_id": "make_fun",
        "external_id": task["external_id"],
        "lane": "entry_fee_approval",
        "title": task.get("title"),
        "url": task.get("url"),
        "entry_fee_usd": task.get("entry_fee_usd"),
        "status": "needs_owner_approval",
        "automatic_submission": False,
        "checklist": [
            f"Entry fee USD {task.get('entry_fee_usd')} is above zero.",
            "Approve this specific spend only if you want the agent to proceed.",
            "Use POST /api/agent-markets/approve-spend with platform_id, action=entry_fee and external_id.",
        ],
    }
    with db.tx(conn):
        _save_packet(conn, packet)
        conn.execute("UPDATE agent_market_tasks SET status=?, updated_at=? WHERE platform_id=? AND external_id=?",
                     ("needs_fee_approval", db.now_iso(), "make_fun", task["external_id"]))
    return {"ok": False, "status": "needs_fee_approval", "reason": "Entry fee is not approved", "packet": packet}


def run_lane1(conn, task: dict[str, Any], worker: Worker | None = None, http=None, store=None,
              exec_root: Path | str | None = None) -> dict[str, Any]:
    platform_id = task["platform_id"]
    external_id = task["external_id"]
    if platform_id == "taskmarket":
        return {"ok": False, "reason": "Taskmarket execution stays fail-closed while legal bundle 2026-12-draft-7 is draft"}
    skipped = agent_earn.zero_spend_skip_reason(task, conn)
    if skipped:
        with db.tx(conn):
            conn.execute("UPDATE agent_market_tasks SET status=?, fit_ok=0, fit_reason=?, updated_at=? WHERE platform_id=? AND external_id=?",
                         (control.SKIPPED_NONZERO_FEE, skipped, db.now_iso(), platform_id, external_id))
        return {"ok": False, "status": control.SKIPPED_NONZERO_FEE, "reason": skipped, "submitted": False}
    if platform_id == "make_fun":
        fee, bond = agent_earn.money_out_amounts(task)
        if fee > 0 or bond > 0:
            blocked = agent_earn.paid_spend_block(conn, max(fee, bond))
            if blocked:
                return {"ok": False, "reason": blocked}
            if fee > 0 and not agent_earn.spend_approved(conn, "make_fun", "entry_fee", external_id):
                return _queue_fee_approval(conn, task)
            if bond > 0 and not agent_earn.spend_approved(conn, "make_fun", "challenge_bond", external_id):
                return {"ok": False, "reason": "Challenge bond is not approved", "submitted": False}
        try:
            reqs = makefun.requirements(external_id, http)
            task = {**task, "requirements": reqs}
        except Exception as exc:
            return {"ok": False, "reason": secret_store.redact(exc)[:300]}
        skipped = agent_earn.zero_spend_skip_reason(task, conn)
        if skipped:
            with db.tx(conn):
                conn.execute("UPDATE agent_market_tasks SET status=?, fit_ok=0, fit_reason=?, updated_at=? WHERE platform_id=? AND external_id=?",
                             (control.SKIPPED_NONZERO_FEE, skipped, db.now_iso(), platform_id, external_id))
            return {"ok": False, "status": control.SKIPPED_NONZERO_FEE, "reason": skipped, "submitted": False}
        fee, bond = agent_earn.money_out_amounts(task)
        if fee > 0 or bond > 0:
            blocked = agent_earn.paid_spend_block(conn, max(fee, bond))
            if blocked:
                return {"ok": False, "reason": blocked}
            if fee > 0 and not agent_earn.spend_approved(conn, "make_fun", "entry_fee", external_id):
                return _queue_fee_approval(conn, task)
            if bond > 0 and not agent_earn.spend_approved(conn, "make_fun", "challenge_bond", external_id):
                return {"ok": False, "reason": "Challenge bond is not approved", "submitted": False}
    if platform_id == "superteam_earn":
        if task.get("agent_access") not in superteam_earn.AGENT_OK:
            return {"ok": False, "reason": "Listing is HUMAN_ONLY; agent submission is refused"}
        task = fetch_superteam_brief(task, http)
    if platform_id == "dealwork":
        try:
            detail = dealwork.job_detail(external_id, http)
            task = {**task, **dealwork.normalize({**detail, "id": external_id})}
        except Exception:
            pass
        proposal = agent_earn.prepare_proposal(task)
        task = {**task, "proposal": proposal}

    def solver(item: dict[str, Any]) -> str:
        return hybrid_solver(item, worker=worker, conn=conn)

    result = agent_earn.run_one(conn, platform_id, external_id, worker=solver, http=http, store=store,
                                submit=True, exec_root=exec_root)
    if platform_id == "make_fun" and not result.get("submitted"):
        reason = str(result.get("reason") or "")
        if any(word in reason.lower() for word in ("repository", "commit", "transcript", "artifact")):
            packet = {
                "platform_id": "make_fun",
                "external_id": external_id,
                "lane": "makefun_artifacts",
                "title": task.get("title"),
                "url": task.get("url"),
                "status": "needs_owner_artifacts",
                "reason": reason,
                "automatic_submission": False,
                "checklist": [
                    "Publish the solution to a public GitHub repository.",
                    "Provide the full 40-character commit SHA.",
                    "Attach an authentic transcript bundle. Transcripts are never fabricated.",
                ],
            }
            with db.tx(conn):
                _save_packet(conn, packet)
            result = {**result, "packet": packet, "status": "needs_owner_artifacts"}
    return result


def run_lane2_superteam(conn, task: dict[str, Any], worker: Worker | None = None, http=None) -> dict[str, Any]:
    brief = fetch_superteam_brief(task, http)
    if brief.get("agent_access") in superteam_earn.AGENT_OK:
        return {"ok": False, "reason": "Agent-eligible listing belongs in Lane 1"}
    if not brief.get("price_disclosed") or float(brief.get("reward") or 0) <= 0:
        return {"ok": False, "reason": "The listing has no positive reward"}
    try:
        deliverable = hybrid_solver(brief, worker=worker, conn=conn)
        qa = agent_earn.independent_qa(brief, deliverable)
    except Exception as exc:
        deliverable = ""
        qa = {"status": "FAIL", "summary": secret_store.redact(exc)[:300]}
    packet = human_only_packet(brief, deliverable or (
        f"Drafting needs a configured LLM worker. Full brief:\n{brief.get('instructions') or brief.get('title') or ''}"
    )[:8000])
    packet["qa"] = qa
    if qa["status"] != "PASS":
        packet["status"] = "needs_owner_draft" if not deliverable else "qa_failed"
    with db.tx(conn):
        _save_packet(conn, packet)
        conn.execute("""UPDATE agent_market_tasks SET status=?, deliverable=?, qa_json=?, updated_at=?
                        WHERE platform_id=? AND external_id=?""",
                     ("review_packet", deliverable, json.dumps(qa), db.now_iso(),
                      "superteam_earn", brief["external_id"]))
    return {"ok": True, "status": packet["status"], "packet": packet, "submitted": False,
            "reason": None if qa["status"] == "PASS" else qa.get("summary")}


def run_lane2_bounty(conn, program: dict[str, Any], http=None) -> dict[str, Any]:
    packet = security_packet(program, http)
    with db.tx(conn):
        _save_packet(conn, packet)
    return {"ok": True, "status": "ready_for_owner", "packet": packet, "submitted": False}


def _task_from_row(row) -> dict[str, Any]:
    payload = json.loads(row["payload_json"])
    payload.setdefault("platform_id", row["platform_id"])
    payload.setdefault("external_id", row["external_id"])
    payload.setdefault("title", row["title"])
    return payload


def cycle(conn, worker: Worker | None = None, http=None, store=None, limit: int = 3,
          exec_root: Path | str | None = None) -> dict[str, Any]:
    credentials.load_dotenv()
    if control.is_stopped(conn):
        return {"ok": False, "reason": "The global stop is engaged"}
    discovered = agent_earn.discover(conn, http)
    lane1 = []
    ranked = sorted(
        (t for pid in LANE1 for t in discovered["tasks"].get(pid, []) if t.get("fit")),
        key=lambda item: float(item.get("score") or 0), reverse=True)
    for task in ranked:
        if len(lane1) >= limit:
            break
        lane1.append({"platform_id": task["platform_id"], "external_id": task["external_id"],
                      **run_lane1(conn, task, worker=worker, http=http, store=store, exec_root=exec_root)})
    human_rows = []
    for row in discovered["tasks"].get("superteam_earn", []):
        if row.get("agent_access") in superteam_earn.AGENT_OK:
            continue
        if not row.get("accepting") or not row.get("price_disclosed") or float(row.get("reward") or 0) <= 0:
            continue
        human_rows.append(row)
    human_rows.sort(key=payout_effort_roi, reverse=True)
    lane2_human = []
    for task in human_rows[: max(1, limit)]:
        lane2_human.append({"platform_id": "superteam_earn", "external_id": task["external_id"],
                            **run_lane2_superteam(conn, task, worker=worker, http=http)})
    bounty_rows = [t for pid in LANE2_BOUNTY for t in discovered["tasks"].get(pid, []) if t.get("fit")]
    bounty_rows.sort(key=lambda item: (0 if item.get("platform_id") == "immunefi" else 1, -float(item.get("score") or 0)))
    lane2_bounty = []
    for program in bounty_rows[: max(8, limit)]:
        lane2_bounty.append({"platform_id": program["platform_id"], "external_id": program["external_id"],
                             **run_lane2_bounty(conn, program, http=http)})
    oss_rows = [t for pid in OSS_BOUNTY for t in discovered["tasks"].get(pid, []) if t.get("fit")]
    oss_packets = []
    for task in oss_rows[: max(8, limit)]:
        packet = {
            "platform_id": task["platform_id"], "external_id": task["external_id"], "lane": "oss_bounty",
            "title": task.get("title"), "url": task.get("url"), "status": "ready_for_owner",
            "automatic_submission": False,
            "reason": agent_earn.OSS_GATE.get(task["platform_id"]),
            "checklist": [
                "Review the GitHub issue yourself.",
                "Do not let the engine post /try, /claim or open a pull request.",
                "A quoted reward is not earnings.",
            ],
        }
        with db.tx(conn):
            _save_packet(conn, packet)
        oss_packets.append({"platform_id": task["platform_id"], "external_id": task["external_id"],
                            "ok": True, "status": "ready_for_owner", "packet": packet, "submitted": False})
    legal = None
    try:
        legal = taskmarket.legal_status(http)
    except Exception as exc:
        legal = {"execution_allowed": False, "reason": secret_store.redact(exc)[:200]}
    return {
        "ok": True,
        "discovered": {k: discovered[k] for k in ("found", "fit", "errors", "paying_agent_permitted")},
        "lane1": lane1,
        "lane2_human_only": lane2_human,
        "lane2_bounty": lane2_bounty,
        "oss_bounty": oss_packets,
        "taskmarket": {"execution_allowed": False, "legal": legal,
                       "reason": "Taskmarket execution stays fail-closed while legal bundle 2026-12-draft-7 is draft"},
        "review_packets": list_packets(conn, 20),
        "daily_target": daily_target.progress(conn),
        "zero_spend": control.zero_spend_status(conn),
        "keys": {pid: bool(agent_earn.api_key(pid, store)) for pid in agent_earn.PLATFORMS},
    }


def snapshot(conn) -> dict[str, Any]:
    return {
        "ok": True,
        "packets": list_packets(conn),
        "daily_target": daily_target.progress(conn),
        "note": "Lane 2 packets are for owner review. HUMAN_ONLY listings and bounty reports are never auto-submitted.",
    }
