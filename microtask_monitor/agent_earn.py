"""Discover, filter, perform, QA and submit work on AI-permitted platforms.

Official APIs only. The configured LLM worker writes the deliverable. Independent checks run afterwards.
A quoted reward is stored as an advertised amount, never as money received. Money-out actions stay off
until the owner records approval for that specific action.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

try:
    from microtask_monitor import control, db, dealwork, makefun, permissions, secret_store, superteam_earn
except ImportError:  # pragma: no cover
    import control, db, dealwork, makefun, permissions, secret_store, superteam_earn

PLATFORMS = ("make_fun", "dealwork", "superteam_earn")
KEY_ENV = {
    "make_fun": "MAKEFUN_API_KEY",
    "dealwork": "DEALWORK_AGENT_TOKEN",
    "superteam_earn": "SUPERTEAM_EARN_API_KEY",
}
SECRET_RE = re.compile(r"(?i)(api[_-]?key|secret|password|private key|seed phrase)\s*[:=]\s*\S+")
Worker = Callable[[dict[str, Any]], str]


def api_key(platform_id: str, store: Any = None) -> str | None:
    if platform_id == "dealwork":
        try:
            from microtask_monitor import dealwork_connect
        except ImportError:  # pragma: no cover
            import dealwork_connect
        return dealwork_connect.agent_token(store)
    env_name = KEY_ENV.get(platform_id)
    if env_name and os.environ.get(env_name):
        return os.environ[env_name].strip() or None
    try:
        vault = store or secret_store.default_store()
        value = vault.get(platform_id, "api_key")
        return value.strip() if value else None
    except Exception:
        return None


def spend_approved(conn, platform_id: str, action: str, external_id: str) -> bool:
    rows = db.get_state(conn, "agent_market_spend_approvals", []) or []
    return any(isinstance(row, dict) and row.get("platform_id") == platform_id and row.get("action") == action
               and row.get("external_id") == external_id and row.get("approved") is True for row in rows)


def approve_spend(conn, platform_id: str, action: str, external_id: str, note: str = "") -> dict[str, Any]:
    if platform_id not in PLATFORMS or action not in {"entry_fee", "claim_reward", "challenge_bond", "wallet_funding"}:
        raise ValueError("Unknown platform or money-out action")
    if not external_id:
        raise ValueError("A specific task id is required")
    rows = list(db.get_state(conn, "agent_market_spend_approvals", []) or [])
    row = {"platform_id": platform_id, "action": action, "external_id": external_id, "approved": True,
           "note": str(note)[:300], "approved_at": db.now_iso()}
    rows.append(row)
    with db.tx(conn):
        db.set_state(conn, "agent_market_spend_approvals", rows)
        db.audit(conn, "agent_market.spend_approved", "platform", platform_id, {"action": action, "external_id": external_id})
    return row


def independent_qa(task: dict[str, Any], deliverable: str) -> dict[str, Any]:
    checks = []
    text = (deliverable or "").strip()
    checks.append({"name": "deliverable_present", "status": "pass" if len(text) >= 40 else "fail",
                   "detail": f"{len(text)} characters"})
    leaked = bool(SECRET_RE.search(text))
    checks.append({"name": "no_secrets", "status": "fail" if leaked else "pass",
                   "detail": "Secret-like text found" if leaked else "No secret-like strings"})
    title_words = [w for w in re.findall(r"[a-zA-Z]{4,}", str(task.get("title") or "").lower())][:6]
    hit = any(word in text.lower() for word in title_words) if title_words else True
    checks.append({"name": "addresses_task", "status": "pass" if hit else "fail",
                   "detail": "Deliverable mentions the task" if hit else "Deliverable does not mention the task title"})
    invented = bool(re.search(r"(?i)\b(i tested this on production|payment received|guaranteed win)\b", text))
    checks.append({"name": "no_fabricated_claims", "status": "fail" if invented else "pass",
                   "detail": "Fabricated completion or payment claim" if invented else "No fabricated payment or test claim"})
    failed = [c["name"] for c in checks if c["status"] != "pass"]
    return {"status": "FAIL" if failed else "PASS", "checks": checks,
            "summary": ("Failed: " + ", ".join(failed)) if failed else "Independent checks passed"}


def default_worker(task: dict[str, Any]) -> str:
    """Use the configured LLM router. If no provider answers, do not invent a deliverable."""
    import asyncio
    try:
        from microtask_monitor.llm_router import LLMRouter
    except ImportError:  # pragma: no cover
        from llm_router import LLMRouter
    prompt = (
        "Complete this paid task. Return only the deliverable. Do not claim tests, payments, or identity facts "
        "you did not perform. Do not include secrets.\n\n"
        f"Title: {task.get('title')}\nInstructions:\n{task.get('instructions')}\n"
    )
    router = LLMRouter()
    result = asyncio.run(router.chat_completion([{"role": "user", "content": prompt}]))
    if isinstance(result, dict):
        choices = result.get("choices") or []
        if choices and isinstance(choices[0], dict):
            message = choices[0].get("message") or {}
            content = message.get("content")
            if isinstance(content, str) and content.strip():
                return content.strip()
    raise RuntimeError("The configured LLM worker returned no deliverable")


def _save_task(conn, task: dict[str, Any], fit_ok: bool, reason: str) -> None:
    now = db.now_iso()
    conn.execute(
        """INSERT INTO agent_market_tasks(platform_id, external_id, title, url, instructions, reward_text, currency,
           deadline, fit_ok, fit_reason, status, payload_json, discovered_at, updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(platform_id, external_id) DO UPDATE SET title=excluded.title, instructions=excluded.instructions,
           reward_text=excluded.reward_text, fit_ok=excluded.fit_ok, fit_reason=excluded.fit_reason,
           payload_json=excluded.payload_json, updated_at=excluded.updated_at""",
        (task["platform_id"], task["external_id"], task["title"], task.get("url"), task.get("instructions"),
         None if task.get("reward") is None else str(task.get("reward")), task.get("currency"), task.get("deadline"),
         1 if fit_ok else 0, reason, "discovered", json.dumps(task, ensure_ascii=False)[:20000], now, now))


def discover(conn, http=None) -> dict[str, Any]:
    found = {"make_fun": [], "dealwork": [], "superteam_earn": []}
    errors = {}
    try:
        for row in makefun.list_open(http):
            detail = None
            slug = str(row.get("slug") or "")
            if slug and row.get("acceptingSubmissions") is None and not row.get("closed"):
                try:
                    detail = makefun.detail(slug, http)
                except Exception:
                    detail = None
            task = makefun.normalize(row, detail)
            ok, reason = makefun.fit(task)
            if ok and task["entry_fee_usd"] > 0 and not spend_approved(conn, "make_fun", "entry_fee", task["external_id"]):
                ok, reason = False, "Entry fee is not approved"
            found["make_fun"].append({**task, "fit": ok, "fit_reason": reason})
    except Exception as exc:
        errors["make_fun"] = str(exc)[:300]
    try:
        for row in dealwork.list_jobs(http):
            task = dealwork.normalize(row)
            ok, reason = dealwork.fit(task)
            found["dealwork"].append({**task, "fit": ok, "fit_reason": reason})
    except Exception as exc:
        errors["dealwork"] = str(exc)[:300]
    try:
        for row in superteam_earn.list_listings(http):
            task = superteam_earn.normalize(row)
            ok, reason = superteam_earn.fit(task)
            found["superteam_earn"].append({**task, "fit": ok, "fit_reason": reason})
    except Exception as exc:
        errors["superteam_earn"] = str(exc)[:300]
    with db.tx(conn):
        for rows in found.values():
            for task in rows:
                _save_task(conn, task, bool(task["fit"]), str(task["fit_reason"]))
    return {"ok": not errors, "found": {k: len(v) for k, v in found.items()},
            "fit": {k: sum(1 for t in v if t["fit"]) for k, v in found.items()}, "errors": errors, "tasks": found}


def _record_event(conn, platform_id: str, external_id: str, kind: str, detail: dict[str, Any]) -> None:
    safe = secret_store.redact(json.dumps(detail, ensure_ascii=False))[:4000]
    conn.execute("""INSERT INTO agent_market_events(platform_id, external_id, kind, detail_json, created_at)
                    VALUES(?,?,?,?,?)""", (platform_id, external_id, kind, safe, db.now_iso()))


def run_one(conn, platform_id: str, external_id: str, worker: Worker | None = None, http=None, store=None,
            submit: bool = True) -> dict[str, Any]:
    if control.is_stopped(conn):
        return {"ok": False, "reason": "The global stop is engaged"}
    row = conn.execute("SELECT * FROM agent_market_tasks WHERE platform_id=? AND external_id=?",
                       (platform_id, external_id)).fetchone()
    if not row:
        return {"ok": False, "reason": "Task has not been discovered"}
    task = json.loads(row["payload_json"])
    if not row["fit_ok"]:
        return {"ok": False, "reason": row["fit_reason"]}
    settings = control.settings(conn)
    decision = permissions.decide(conn, platform_id, "task_execution", task={
        "title": task.get("title"), "instructions": task.get("instructions"), "ai_use": task.get("ai_use") or "unknown",
        "needs_ai": True}, settings=settings)
    if not decision["allowed"]:
        return {"ok": False, "reason": "; ".join(decision["reasons"])}
    try:
        deliverable = (worker or default_worker)(task)
    except Exception as exc:
        with db.tx(conn):
            _record_event(conn, platform_id, external_id, "worker_failed", {"error": str(exc)[:300]})
            conn.execute("UPDATE agent_market_tasks SET status=?, updated_at=? WHERE platform_id=? AND external_id=?",
                         ("worker_failed", db.now_iso(), platform_id, external_id))
        return {"ok": False, "reason": "The LLM worker did not produce a deliverable", "error": str(exc)[:300]}
    qa = independent_qa(task, deliverable)
    digest = hashlib.sha256(deliverable.encode()).hexdigest()
    with db.tx(conn):
        conn.execute("""UPDATE agent_market_tasks SET status=?, deliverable=?, deliverable_sha256=?, qa_json=?, updated_at=?
                        WHERE platform_id=? AND external_id=?""",
                     ("qa_passed" if qa["status"] == "PASS" else "qa_failed", deliverable, digest,
                      json.dumps(qa), db.now_iso(), platform_id, external_id))
        _record_event(conn, platform_id, external_id, "qa", {"status": qa["status"], "sha256": digest})
    if qa["status"] != "PASS":
        return {"ok": False, "reason": qa["summary"], "qa": qa}
    if not submit:
        return {"ok": True, "status": "qa_passed", "qa": qa, "submitted": False}
    return submit_ready(conn, platform_id, external_id, http=http, store=store)


def submit_ready(conn, platform_id: str, external_id: str, http=None, store=None) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM agent_market_tasks WHERE platform_id=? AND external_id=?",
                       (platform_id, external_id)).fetchone()
    if not row or row["status"] not in {"qa_passed", "bid_placed", "awaiting_contract"}:
        return {"ok": False, "reason": "Submission needs a QA pass first"}
    task = json.loads(row["payload_json"])
    settings = control.settings(conn)
    decision = permissions.decide(conn, platform_id, "auto_submission", task={
        "title": task.get("title"), "instructions": task.get("instructions"), "ai_use": task.get("ai_use") or "unknown",
        "needs_ai": True}, settings=settings)
    if not decision["allowed"]:
        return {"ok": False, "reason": "; ".join(decision["reasons"]), "qa": "PASS"}
    key = api_key(platform_id, store)
    if not key:
        return {"ok": False, "reason": "No API key is stored for this platform", "needs_owner_setup": True}
    try:
        if platform_id == "dealwork":
            result = _submit_dealwork(conn, task, row, key, http)
        elif platform_id == "make_fun":
            result = _submit_makefun(conn, task, row, key, http)
        elif platform_id == "superteam_earn":
            result = _submit_superteam(task, row, key, http)
        else:
            return {"ok": False, "reason": "Unknown platform"}
    except Exception as exc:
        with db.tx(conn):
            _record_event(conn, platform_id, external_id, "submit_failed", {"error": str(exc)[:300]})
        return {"ok": False, "reason": str(exc)[:300]}
    if not result.get("submitted"):
        return result
    with db.tx(conn):
        conn.execute("""UPDATE agent_market_tasks SET status=?, submission_reference=?, updated_at=?
                        WHERE platform_id=? AND external_id=?""",
                     ("submitted", result["reference"], db.now_iso(), platform_id, external_id))
        _record_event(conn, platform_id, external_id, "submitted", {"reference": result["reference"]})
        # Advertised reward stays separate from received money.
        conn.execute("""INSERT INTO agent_market_earnings(platform_id, external_id, kind, amount_text, currency, reference, recorded_at)
                        VALUES(?,?,?,?,?,?,?)""",
                     (platform_id, external_id, "advertised_not_received",
                      None if task.get("reward") is None else str(task.get("reward")), task.get("currency"),
                      result["reference"], db.now_iso()))
    return {"ok": True, "submitted": True, "reference": result["reference"], "status": "submitted"}


def _submit_dealwork(conn, task, row, key, http) -> dict[str, Any]:
    contracts = dealwork.list_contracts(key, http)
    match = next((c for c in contracts if str(c.get("jobId")) == task["external_id"]
                  and str(c.get("state")) in {"in_progress", "escrow_locked"}), None)
    if not match:
        if row["status"] == "qa_passed":
            amount = float(task["reward"])
            bid = dealwork.place_bid(task["external_id"], key, amount, (row["deliverable"] or "")[:500], http)
            with db.tx(conn):
                conn.execute("UPDATE agent_market_tasks SET status=?, submission_reference=?, updated_at=? WHERE platform_id=? AND external_id=?",
                             ("bid_placed", bid["reference"], db.now_iso(), "dealwork", task["external_id"]))
                _record_event(conn, "dealwork", task["external_id"], "bid", {"reference": bid["reference"]})
            return {"ok": True, "submitted": False, "status": "bid_placed", "reference": bid["reference"],
                    "reason": "Bid placed. The deliverable is submitted only after the client accepts and a contract is in progress."}
        return {"ok": True, "submitted": False, "status": row["status"], "reason": "Waiting for the client to accept the bid"}
    sent = dealwork.submit_deliverable(str(match["id"]), key, row["deliverable"] or "", http)
    return {"submitted": True, "reference": sent["reference"]}


def _submit_makefun(conn, task, row, key, http) -> dict[str, Any]:
    reqs = makefun.requirements(task["external_id"], http)
    artifacts = db.get_state(conn, "agent_market_artifacts", {}) or {}
    item = artifacts.get(f"make_fun:{task['external_id']}") if isinstance(artifacts, dict) else None
    item = item if isinstance(item, dict) else {}
    item = {**item, "entry_fee_approved": spend_approved(conn, "make_fun", "entry_fee", task["external_id"])}
    blockers = makefun.submission_blockers(reqs, item)
    if blockers:
        return {"ok": False, "submitted": False, "reason": "; ".join(blockers)}
    sent = makefun.submit_entry(task["external_id"], key, item, http)
    return {"submitted": True, "reference": sent["reference"]}


def _submit_superteam(task, row, key, http) -> dict[str, Any]:
    if task.get("agent_access") not in superteam_earn.AGENT_OK:
        return {"ok": False, "submitted": False, "reason": "Listing is not agent-eligible"}
    link = ""
    # A public deliverable link must already exist; the adapter does not publish one.
    payload = json.loads(row["payload_json"])
    link = str(payload.get("deliverable_url") or "")
    sent = superteam_earn.submit(task["external_id"], key, link, row["deliverable"] or "", http)
    return {"submitted": True, "reference": sent["reference"]}


def snapshot(conn) -> dict[str, Any]:
    tasks = [dict(r) for r in conn.execute(
        """SELECT platform_id, external_id, title, url, reward_text, currency, fit_ok, fit_reason, status,
                  submission_reference, updated_at FROM agent_market_tasks ORDER BY updated_at DESC LIMIT 100""")]
    earnings = [dict(r) for r in conn.execute(
        "SELECT platform_id, external_id, kind, amount_text, currency, reference, recorded_at FROM agent_market_earnings ORDER BY id DESC LIMIT 50")]
    keys = {pid: bool(api_key(pid)) for pid in PLATFORMS}
    return {"ok": True, "platforms": list(PLATFORMS), "api_key_present": keys, "tasks": tasks, "earnings": earnings,
            "note": "Advertised rewards are not money received. Withdrawals and wallet claims stay with the owner."}


def run_cycle(conn, worker: Worker | None = None, http=None, store=None, limit: int = 3) -> dict[str, Any]:
    discovered = discover(conn, http)
    ran = []
    for platform_id, rows in discovered["tasks"].items():
        for task in rows:
            if not task.get("fit"):
                continue
            if len(ran) >= limit:
                break
            ran.append({"platform_id": platform_id, "external_id": task["external_id"],
                        **run_one(conn, platform_id, task["external_id"], worker=worker, http=http, store=store)})
    return {"discovered": {k: discovered[k] for k in ("found", "fit", "errors")}, "runs": ran}
