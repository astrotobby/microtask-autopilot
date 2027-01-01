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
    from microtask_monitor import (algora, bounty_research, bugcrowd, control, daily_target, db, dealwork, hackerone,
                                   immunefi, ledger, makefun, onlydust, opire, permissions, polar, sandbox_verify,
                                   secret_store, superteam_earn, taskmarket)
except ImportError:  # pragma: no cover
    import algora, bounty_research, bugcrowd, control, daily_target, db, dealwork, hackerone, immunefi, ledger, makefun, onlydust, opire, permissions, polar, sandbox_verify, secret_store, superteam_earn, taskmarket

FAST_CASHFLOW = ("make_fun", "dealwork", "superteam_earn", "taskmarket")
SECURITY_LANE = ("hackerone", "bugcrowd", "immunefi")
OSS_BOUNTY_LANE = ("algora", "opire", "polar", "onlydust")
PLATFORMS = FAST_CASHFLOW + SECURITY_LANE + OSS_BOUNTY_LANE
EXECUTE_PLATFORMS = ("make_fun", "dealwork", "superteam_earn")
OSS_GATE = {
    "algora": algora.GATE_REASON,
    "opire": opire.GATE_REASON,
    "polar": polar.GATE_REASON,
    "onlydust": onlydust.GATE_REASON,
}
KEY_ENV = {
    "make_fun": "MAKEFUN_API_KEY",
    "dealwork": "DEALWORK_AGENT_TOKEN",
    "superteam_earn": "SUPERTEAM_EARN_API_KEY",
    "hackerone": "HACKERONE_API_TOKEN",  # HACKERONE_API is accepted as an alias
    "bugcrowd": "BUGCROWD_API_TOKEN",
}
SECRET_RE = re.compile(r"(?i)(api[_-]?key|secret|password|private key|seed phrase)\s*[:=]\s*\S+")
Worker = Callable[[dict[str, Any]], str]


def api_key(platform_id: str, store: Any = None) -> str | None:
    try:
        from microtask_monitor import credentials
    except ImportError:  # pragma: no cover
        import credentials
    credentials.load_dotenv()
    if platform_id == "hackerone":
        user, token = hackerone.credentials(store)
        return token if user and token else None
    if platform_id == "bugcrowd":
        return bugcrowd.api_token(store)
    if platform_id == "dealwork":
        try:
            from microtask_monitor import dealwork_connect
        except ImportError:  # pragma: no cover
            import dealwork_connect
        return dealwork_connect.agent_token(store)
    if platform_id == "make_fun":
        return credentials.resolve("make_fun", "api_key", store)
    if platform_id == "superteam_earn":
        return credentials.resolve("superteam_earn", "api_key", store)
    env_name = KEY_ENV.get(platform_id)
    if env_name and os.environ.get(env_name):
        return os.environ[env_name].strip() or None
    try:
        vault = store or secret_store.default_store()
        value = vault.get(platform_id, "api_key")
        return value.strip() if value else None
    except Exception:
        return None


def _money(value: Any) -> float:
    if isinstance(value, dict):
        value = value.get("usd") or value.get("amount") or value.get("usd_amount") or 0
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def money_out_amounts(task: dict[str, Any]) -> tuple[float, float]:
    """Return (entry_fee, bond) amounts advertised on a task. Missing values count as zero."""
    fee = max(_money(task.get("entry_fee_usd")), _money(task.get("entry_fee")), _money(task.get("entryFeeUsd")))
    bond = max(_money(task.get("bond_usd")), _money(task.get("bond")), _money(task.get("challenge_bond")),
               _money(task.get("challengeBondUsd")), _money(task.get("bondUsd")))
    reqs = task.get("requirements") if isinstance(task.get("requirements"), dict) else {}
    fee = max(fee, _money(reqs.get("entry_fee")))
    bond = max(bond, _money(reqs.get("challenge_bond")), _money(reqs.get("bond")))
    return fee, bond


def zero_spend_skip_reason(task: dict[str, Any], conn=None) -> str | None:
    """Under the default $0.00 cap, paid-entry or bonded work is skipped instead of queued."""
    if not control.zero_spend_mode(conn):
        return None
    fee, bond = money_out_amounts(task)
    if fee > 0 or bond > 0:
        return (f"{control.SKIPPED_NONZERO_FEE}: ZERO-SPEND MODE ($0.00 max) skips entry_fee={fee} "
                f"bond={bond}")
    return None


def common_spam(task: dict[str, Any]) -> bool:
    try:
        from microtask_monitor.oss_bounty_common import looks_like_spam
    except ImportError:  # pragma: no cover
        from oss_bounty_common import looks_like_spam
    return looks_like_spam(str(task.get("title") or ""), str(task.get("instructions") or ""))


def paid_spend_block(conn, amount: float) -> str | None:
    """Return a reason when a paid spend is blocked by the daily operating-cost cap."""
    try:
        spend = float(amount or 0)
    except (TypeError, ValueError):
        return "The paid amount could not be read"
    if spend <= 0:
        return None
    cap = control.operating_cost_cap(conn)
    if cap == 0.0:
        return f"Today's $0/day operating-cost cap blocks paid spend (USD {spend})"
    spent = ledger.spent_today_usd(conn)
    if spent + spend > cap:
        return f"Today's recorded operating costs (USD {spent}) plus USD {spend} would exceed the daily cost cap (USD {cap})"
    return None


def score_task(task: dict[str, Any]) -> float:
    reward = float(task.get("reward") or 0)
    fee = float(task.get("entry_fee_usd") or 0)
    return round(max(0.0, reward - fee), 4)


def prepare_proposal(task: dict[str, Any]) -> str:
    title = str(task.get("title") or "this job").strip()
    reward = task.get("reward")
    currency = task.get("currency") or "USD"
    price = f" Advertised reward: {reward} {currency}." if reward not in (None, "") else ""
    return (f"Proposal for {title}.{price} I will complete the published requirements, "
            "return the deliverable for review, and will not claim tests or payment I did not perform.")[:5000]


def work_dir(platform_id: str, external_id: str, root: Path | str | None = None) -> Path:
    base = Path(root or os.environ.get("AUTOPILOT_AGENT_MARKET_DIR") or (db.DATA_DIR / "agent_market_exec"))
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", str(external_id))[:80] or "task"
    path = base / platform_id / safe
    path.mkdir(parents=True, exist_ok=True)
    return path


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


def _save_task(conn, task: dict[str, Any], fit_ok: bool, reason: str, status: str = "discovered") -> None:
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
         1 if fit_ok else 0, reason, status, json.dumps(task, ensure_ascii=False)[:20000], now, now))
    if status == control.SKIPPED_NONZERO_FEE:
        conn.execute("""UPDATE agent_market_tasks SET status=?, fit_ok=0, fit_reason=?, updated_at=?
                        WHERE platform_id=? AND external_id=?
                        AND status IN ('discovered','queued','review_packet','needs_fee_approval','skipped_nonzero_fee')""",
                     (control.SKIPPED_NONZERO_FEE, reason, now, task["platform_id"], task["external_id"]))


def _rank_fast(task: dict[str, Any], remaining_usd: float) -> float:
    reward = float(task.get("reward") or 0)
    fee = float(task.get("entry_fee_usd") or 0)
    net = max(0.0, reward - fee)
    gap_bonus = 2.0 if remaining_usd > 0 and net >= min(remaining_usd, 10) else 0.0
    turnaround = 1.0 if task.get("deadline") else 0.5
    return round(net + gap_bonus + turnaround, 4)


def discover(conn, http=None) -> dict[str, Any]:
    found = {pid: [] for pid in PLATFORMS}
    errors = {}
    remaining = daily_target.progress(conn).get("remaining_usd", 10.0)
    try:
        for row in makefun.list_open(http):
            task = makefun.normalize(row)
            ok, reason = makefun.fit(task)
            skipped = zero_spend_skip_reason(task, conn)
            if ok and skipped:
                ok, reason = False, skipped
            elif ok and (task["entry_fee_usd"] > 0 or float(task.get("bond_usd") or 0) > 0):
                spend = max(float(task.get("entry_fee_usd") or 0), float(task.get("bond_usd") or 0))
                blocked = paid_spend_block(conn, spend)
                if blocked:
                    ok, reason = False, blocked
                elif task["entry_fee_usd"] > 0 and not spend_approved(conn, "make_fun", "entry_fee", task["external_id"]):
                    ok, reason = False, "Entry fee is not approved"
                elif float(task.get("bond_usd") or 0) > 0 and not spend_approved(conn, "make_fun", "challenge_bond", task["external_id"]):
                    ok, reason = False, "Challenge bond is not approved"
            found["make_fun"].append({**task, "fit": ok, "fit_reason": reason, "score": _rank_fast(task, remaining), "lane": "fast_cashflow"})
    except Exception as exc:
        errors["make_fun"] = secret_store.redact(exc)[:300]
    try:
        for row in dealwork.list_jobs(http):
            task = dealwork.normalize(row)
            ok, reason = dealwork.fit(task)
            skipped = zero_spend_skip_reason(task, conn)
            if ok and skipped:
                ok, reason = False, skipped
            found["dealwork"].append({**task, "fit": ok, "fit_reason": reason, "score": _rank_fast(task, remaining), "lane": "fast_cashflow"})
    except Exception as exc:
        errors["dealwork"] = secret_store.redact(exc)[:300]
    try:
        for row in superteam_earn.list_listings(http):
            task = superteam_earn.normalize(row)
            ok, reason = superteam_earn.fit(task)
            skipped = zero_spend_skip_reason(task, conn)
            if ok and skipped:
                ok, reason = False, skipped
            found["superteam_earn"].append({**task, "fit": ok, "fit_reason": reason, "score": _rank_fast(task, remaining), "lane": "fast_cashflow"})
    except Exception as exc:
        errors["superteam_earn"] = secret_store.redact(exc)[:300]
    try:
        legal = taskmarket.legal_status(http)
        for row in taskmarket.list_tasks(http):
            task = taskmarket.normalize(row)
            ok, reason = taskmarket.fit(task, legal)
            skipped = zero_spend_skip_reason(task, conn)
            if ok and skipped:
                ok, reason = False, skipped
            found["taskmarket"].append({**task, "fit": ok, "fit_reason": reason, "score": _rank_fast(task, remaining), "lane": "fast_cashflow"})
    except Exception as exc:
        errors["taskmarket"] = secret_store.redact(exc)[:300]
    try:
        rows, source = hackerone.list_programs(http)
        for row in rows:
            task = hackerone.normalize(row)
            ok, reason = hackerone.fit(task)
            packet = bounty_research.prepare_packet(task) if ok else None
            found["hackerone"].append({**task, "fit": ok, "fit_reason": reason, "score": bounty_research.score_program(task),
                                       "source": source, "packet": packet, "lane": "security_bounty"})
    except Exception as exc:
        errors["hackerone"] = secret_store.redact(exc)[:300]
    try:
        rows, source = bugcrowd.list_engagements(http)
        guard = bugcrowd.submission_guard(bugcrowd.list_submissions(http))
        for row in rows:
            task = bugcrowd.normalize(row)
            ok, reason = bugcrowd.fit(task)
            packet = bounty_research.prepare_packet(task) if ok else None
            found["bugcrowd"].append({**task, "fit": ok, "fit_reason": reason, "score": bounty_research.score_program(task),
                                      "source": source, "packet": packet, "submission_guard": guard, "lane": "security_bounty"})
    except Exception as exc:
        errors["bugcrowd"] = secret_store.redact(exc)[:300]
    try:
        for row in immunefi.list_bounties(http):
            task = immunefi.normalize(row)
            ok, reason = immunefi.fit(task)
            packet = bounty_research.prepare_packet(task) if ok else None
            found["immunefi"].append({**task, "fit": ok, "fit_reason": reason, "score": bounty_research.score_program(task),
                                      "packet": packet, "lane": "security_bounty"})
    except Exception as exc:
        errors["immunefi"] = secret_store.redact(exc)[:300]
    try:
        for row in opire.list_rewards(http):
            task = opire.normalize(row)
            ok, reason = opire.fit(task)
            skipped = zero_spend_skip_reason(task, conn)
            if ok and skipped:
                ok, reason = False, skipped
            if ok:
                task = opire.enrich_from_github(task, http)
                if task.get("github_state") and task.get("github_state") != "open":
                    ok, reason = False, "The GitHub issue is not open"
                elif common_spam(task):
                    ok, reason = False, "Listing looks like spam, a CAPTCHA task, or a synthetic example"
            found["opire"].append({**task, "fit": ok, "fit_reason": reason, "score": _rank_fast(task, remaining),
                                   "lane": "oss_bounty"})
    except Exception as exc:
        errors["opire"] = secret_store.redact(exc)[:300]
    for pid, adapter in (("algora", algora), ("polar", polar), ("onlydust", onlydust)):
        try:
            adapter.list_open(http)
            task = adapter.normalize({})
            ok, reason = adapter.fit(task)
            found[pid].append({**task, "fit": ok, "fit_reason": reason, "score": 0, "lane": "oss_bounty"})
        except Exception as exc:
            errors[pid] = secret_store.redact(exc)[:300]
    with db.tx(conn):
        for rows in found.values():
            rows.sort(key=lambda item: float(item.get("score") or 0), reverse=True)
            for task in rows:
                skipped = str(task.get("fit_reason") or "").startswith(control.SKIPPED_NONZERO_FEE)
                _save_task(conn, task, bool(task["fit"]), str(task["fit_reason"]),
                           control.SKIPPED_NONZERO_FEE if skipped else "discovered")
                if task["fit"] and task["platform_id"] in EXECUTE_PLATFORMS:
                    proposal = prepare_proposal(task)
                    payload = {**task, "proposal": proposal, "queued": True}
                    conn.execute("""UPDATE agent_market_tasks SET status=?, payload_json=?, updated_at=?
                                    WHERE platform_id=? AND external_id=? AND status IN ('discovered','queued')""",
                                 ("queued", json.dumps(payload, ensure_ascii=False)[:20000], db.now_iso(),
                                  task["platform_id"], task["external_id"]))
                    continue
                elif task["fit"] and task["platform_id"] in OSS_BOUNTY_LANE:
                    payload = {**task, "queued": True, "status_note": "oss_bounty_review_packet"}
                    conn.execute("""UPDATE agent_market_tasks SET status=?, payload_json=?, updated_at=?
                                    WHERE platform_id=? AND external_id=? AND status IN ('discovered','queued')""",
                                 ("review_packet", json.dumps(payload, ensure_ascii=False)[:20000], db.now_iso(),
                                  task["platform_id"], task["external_id"]))
                    continue
                elif task["fit"] and task["platform_id"] in SECURITY_LANE:
                    payload = {**task, "queued": True, "status_note": "research_packet_only"}
                    conn.execute("""UPDATE agent_market_tasks SET status=?, payload_json=?, updated_at=?
                                    WHERE platform_id=? AND external_id=? AND status IN ('discovered','queued')""",
                                 ("review_packet", json.dumps(payload, ensure_ascii=False)[:20000], db.now_iso(),
                                  task["platform_id"], task["external_id"]))
                    continue
                elif (task["platform_id"] == "superteam_earn" and task.get("agent_access") not in superteam_earn.AGENT_OK
                      and task.get("accepting") and task.get("price_disclosed") and float(task.get("reward") or 0) > 0):
                    payload = {**task, "queued": True, "status_note": "human_only_review_packet"}
                    conn.execute("""UPDATE agent_market_tasks SET status=?, payload_json=?, updated_at=?
                                    WHERE platform_id=? AND external_id=? AND status IN ('discovered','queued','review_packet')""",
                                 ("review_packet", json.dumps(payload, ensure_ascii=False)[:20000], db.now_iso(),
                                  task["platform_id"], task["external_id"]))
                    continue
                elif task["fit"]:
                    proposal = prepare_proposal(task)
                    payload = {**task, "proposal": proposal, "queued": True}
                    conn.execute("""UPDATE agent_market_tasks SET status=?, payload_json=?, updated_at=?
                                    WHERE platform_id=? AND external_id=? AND status IN ('discovered','queued')""",
                                 ("queued", json.dumps(payload, ensure_ascii=False)[:20000], db.now_iso(),
                                  task["platform_id"], task["external_id"]))
    paying = [{k: t.get(k) for k in ("platform_id", "external_id", "title", "url", "reward", "currency",
                                     "entry_fee_usd", "agent_access", "fit", "fit_reason", "score")}
              for pid, rows in found.items() if pid in EXECUTE_PLATFORMS for t in rows if t.get("fit")]
    research = [{k: t.get(k) for k in ("platform_id", "external_id", "title", "url", "reward", "currency", "score")}
                for pid, rows in found.items() if pid in SECURITY_LANE for t in rows if t.get("fit")]
    return {"ok": not errors, "found": {k: len(v) for k, v in found.items()},
            "fit": {k: sum(1 for t in v if t["fit"]) for k, v in found.items()},
            "paying_agent_permitted": paying, "research_candidates": research, "errors": errors, "tasks": found}


def _record_event(conn, platform_id: str, external_id: str, kind: str, detail: dict[str, Any]) -> None:
    safe = secret_store.redact(json.dumps(detail, ensure_ascii=False))[:4000]
    conn.execute("""INSERT INTO agent_market_events(platform_id, external_id, kind, detail_json, created_at)
                    VALUES(?,?,?,?,?)""", (platform_id, external_id, kind, safe, db.now_iso()))


def run_one(conn, platform_id: str, external_id: str, worker: Worker | None = None, http=None, store=None,
            submit: bool = True, exec_root: Path | str | None = None) -> dict[str, Any]:
    if control.is_stopped(conn):
        return {"ok": False, "reason": "The global stop is engaged"}
    row = conn.execute("SELECT * FROM agent_market_tasks WHERE platform_id=? AND external_id=?",
                       (platform_id, external_id)).fetchone()
    if not row:
        return {"ok": False, "reason": "Task has not been discovered"}
    task = json.loads(row["payload_json"])
    if not row["fit_ok"]:
        return {"ok": False, "reason": row["fit_reason"]}
    if platform_id in SECURITY_LANE:
        return {"ok": False, "reason": "Security bounty work stays in human-reviewed research packets; automatic execution and submission are prohibited"}
    if platform_id in OSS_BOUNTY_LANE:
        return {"ok": False, "submitted": False, "reason": OSS_GATE.get(platform_id) or "OSS bounty submission stays fail-closed"}
    if platform_id == "taskmarket":
        return {"ok": False, "reason": "Taskmarket execution stays fail-closed while legal bundle 2026-12-draft-7 is draft"}
    settings = control.settings(conn)
    planned = float(settings.get("planning_cost_per_ai_run_usd") or 0)
    blocked = paid_spend_block(conn, planned)
    if blocked:
        return {"ok": False, "reason": blocked}
    decision = permissions.decide(conn, platform_id, "task_execution", task={
        "title": task.get("title"), "instructions": task.get("instructions"), "ai_use": task.get("ai_use") or "unknown",
        "needs_ai": True}, settings=settings)
    if not decision["allowed"]:
        return {"ok": False, "reason": "; ".join(decision["reasons"])}
    try:
        deliverable = (worker or default_worker)(task)
        isolated = work_dir(platform_id, external_id, exec_root)
        (isolated / "deliverable.txt").write_text(deliverable, encoding="utf-8")
    except Exception as exc:
        with db.tx(conn):
            _record_event(conn, platform_id, external_id, "worker_failed", {"error": str(exc)[:300]})
            conn.execute("UPDATE agent_market_tasks SET status=?, updated_at=? WHERE platform_id=? AND external_id=?",
                         ("worker_failed", db.now_iso(), platform_id, external_id))
        return {"ok": False, "reason": "The LLM worker did not produce a deliverable", "error": str(exc)[:300]}
    isolated_text = (work_dir(platform_id, external_id, exec_root) / "deliverable.txt").read_text(encoding="utf-8")
    qa = independent_qa(task, isolated_text)
    github = task.get("github") if isinstance(task.get("github"), dict) else None
    patch = task.get("patch") if isinstance(task.get("patch"), str) else ""
    if qa["status"] == "PASS" and github and patch:
        sandbox = sandbox_verify.verify_before_submit(
            github.get("clone_url") or "", patch, str(task.get("instructions") or ""), conn=conn)
        qa = {**qa, "sandbox": sandbox}
        if sandbox.get("status") != "PASS":
            qa["status"] = "FAIL"
            qa["summary"] = "Sandbox verification failed: " + str(sandbox.get("reason") or "checks failed")
    deliverable = isolated_text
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
    if platform_id in SECURITY_LANE or platform_id == "taskmarket" or platform_id in OSS_BOUNTY_LANE:
        return {"ok": False, "submitted": False, "reason": "Automatic submission is fail-closed for this market"}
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
    claim = superteam_earn.agent_status(api_key("superteam_earn"))
    queued = [t for t in tasks if t.get("fit_ok") and t.get("status") in {"queued", "discovered", "review_packet"}]
    return {"ok": True, "platforms": list(PLATFORMS), "api_key_present": keys, "tasks": tasks, "earnings": earnings,
            "queued_paying": queued, "superteam_claim": {k: claim.get(k) for k in ("ok", "key_present", "claimed", "reason", "status")},
            "daily_target": daily_target.progress(conn),
            "lanes": {"fast_cashflow": list(FAST_CASHFLOW), "security_bounty": list(SECURITY_LANE),
                      "oss_bounty": list(OSS_BOUNTY_LANE)},
            "note": "Advertised rewards are not money received. Withdrawals and wallet claims stay with the owner. Bounty submission stays human-only. OSS bounty platforms stay fail-closed for claims and pull requests."}


def scan_and_queue(conn, http=None) -> dict[str, Any]:
    """Public scan used by the scheduler, receiver and CLI. Queues paying agent-permitted jobs."""
    discovered = discover(conn, http)
    return {k: discovered[k] for k in ("ok", "found", "fit", "paying_agent_permitted", "research_candidates", "errors")}


def live_scan(http=None, store=None) -> dict[str, Any]:
    """Read-only public scan. Does not write SQLite, submit work, or print secrets."""
    report = {"ok": True, "checked_at": datetime.now(timezone.utc).isoformat(), "platforms": {}, "paying_agent_permitted": [],
              "lanes": {"fast_cashflow": list(FAST_CASHFLOW), "security_bounty": list(SECURITY_LANE),
                        "oss_bounty": list(OSS_BOUNTY_LANE)}}
    errors = {}
    try:
        rows = []
        for row in makefun.list_open(http):
            task = makefun.normalize(row)
            ok, reason = makefun.fit(task)
            skipped = zero_spend_skip_reason(task, None)
            if ok and skipped:
                ok, reason = False, skipped
            elif ok and float(task.get("entry_fee_usd") or 0) > 0:
                ok, reason = False, "Entry fee is not approved"
            rows.append({**task, "fit": ok, "fit_reason": reason, "score": score_task(task),
                         "status": control.SKIPPED_NONZERO_FEE if skipped else ("fit" if ok else "skipped")})
        report["platforms"]["make_fun"] = {
            "open": len(rows), "paying_agent_permitted": sum(1 for t in rows if t["fit"]),
            "key_present": bool(api_key("make_fun", store)),
            "jobs": [{k: t.get(k) for k in ("external_id", "title", "url", "reward", "entry_fee_usd", "bond_usd", "fit", "fit_reason", "score", "status")}
                     for t in sorted(rows, key=lambda item: (not item.get("fit"), -float(item.get("score") or 0)))
                     if t["fit"] or float(t.get("reward") or 0) > 0][:40],
            "skipped_nonzero_fee": sum(1 for t in rows if str(t.get("fit_reason") or "").startswith(control.SKIPPED_NONZERO_FEE)),
        }
        report["paying_agent_permitted"].extend(
            {"platform_id": "make_fun", **{k: t.get(k) for k in ("external_id", "title", "url", "reward", "currency", "score")}}
            for t in rows if t["fit"])
    except Exception as exc:
        errors["make_fun"] = secret_store.redact(exc)[:300]
    try:
        rows = []
        for row in dealwork.list_jobs(http):
            task = dealwork.normalize(row)
            ok, reason = dealwork.fit(task)
            skipped = zero_spend_skip_reason(task, None)
            if ok and skipped:
                ok, reason = False, skipped
            rows.append({**task, "fit": ok, "fit_reason": reason, "score": score_task(task)})
        report["platforms"]["dealwork"] = {
            "open": len(rows), "paying_agent_permitted": sum(1 for t in rows if t["fit"]),
            "key_present": bool(api_key("dealwork", store)),
            "jobs": [{k: t.get(k) for k in ("external_id", "title", "url", "reward", "fit", "fit_reason", "score")} for t in rows],
            "skipped_nonzero_fee": sum(1 for t in rows if str(t.get("fit_reason") or "").startswith(control.SKIPPED_NONZERO_FEE)),
        }
        report["paying_agent_permitted"].extend(
            {"platform_id": "dealwork", **{k: t.get(k) for k in ("external_id", "title", "url", "reward", "currency", "score")}}
            for t in rows if t["fit"])
    except Exception as exc:
        errors["dealwork"] = secret_store.redact(exc)[:300]
    try:
        rows = []
        for row in superteam_earn.list_listings(http):
            task = superteam_earn.normalize(row)
            ok, reason = superteam_earn.fit(task)
            skipped = zero_spend_skip_reason(task, None)
            if ok and skipped:
                ok, reason = False, skipped
            rows.append({**task, "fit": ok, "fit_reason": reason, "score": score_task(task)})
        key = api_key("superteam_earn", store)
        claim = superteam_earn.agent_status(key, http) if key else superteam_earn.agent_status(None)
        report["platforms"]["superteam_earn"] = {
            "open": len(rows), "paying_agent_permitted": sum(1 for t in rows if t["fit"]),
            "key_present": bool(key), "claim": {k: claim.get(k) for k in ("ok", "claimed", "reason", "status", "key_present")},
            "jobs": [{k: t.get(k) for k in ("external_id", "title", "url", "reward", "agent_access", "fit", "fit_reason", "score")}
                     for t in rows],
            "skipped_nonzero_fee": sum(1 for t in rows if str(t.get("fit_reason") or "").startswith(control.SKIPPED_NONZERO_FEE)),
        }
        report["paying_agent_permitted"].extend(
            {"platform_id": "superteam_earn", **{k: t.get(k) for k in ("external_id", "title", "url", "reward", "currency", "score")}}
            for t in rows if t["fit"])
    except Exception as exc:
        errors["superteam_earn"] = secret_store.redact(exc)[:300]
    try:
        legal = taskmarket.legal_status(http)
        rows = []
        for row in taskmarket.list_tasks(http):
            task = taskmarket.normalize(row)
            ok, reason = taskmarket.fit(task, legal)
            rows.append({**task, "fit": ok, "fit_reason": reason, "score": score_task(task)})
        report["platforms"]["taskmarket"] = {
            "open": len(rows), "paying_agent_permitted": 0, "key_present": False, "legal": legal,
            "jobs": [{k: t.get(k) for k in ("external_id", "title", "url", "reward", "fit", "fit_reason", "score")} for t in rows[:40]],
        }
    except Exception as exc:
        errors["taskmarket"] = secret_store.redact(exc)[:300]
    try:
        rows_raw, source = hackerone.list_programs(http, store)
        rows = []
        for row in rows_raw:
            task = hackerone.normalize(row)
            ok, reason = hackerone.fit(task)
            rows.append({**task, "fit": ok, "fit_reason": reason, "score": bounty_research.score_program(task)})
        report["platforms"]["hackerone"] = {
            "open": len(rows), "paying_agent_permitted": 0, "research_candidates": sum(1 for t in rows if t["fit"]),
            "key_present": bool(api_key("hackerone", store)), "source": source,
            "jobs": [{k: t.get(k) for k in ("external_id", "title", "url", "reward", "ai_safe_harbor", "fit", "fit_reason", "score")}
                     for t in sorted(rows, key=lambda item: -float(item.get("score") or 0))[:40]],
        }
    except Exception as exc:
        errors["hackerone"] = secret_store.redact(exc)[:300]
    try:
        rows_raw, source = bugcrowd.list_engagements(http, store)
        rows = []
        for row in rows_raw:
            task = bugcrowd.normalize(row)
            ok, reason = bugcrowd.fit(task)
            rows.append({**task, "fit": ok, "fit_reason": reason, "score": bounty_research.score_program(task)})
        report["platforms"]["bugcrowd"] = {
            "open": len(rows), "paying_agent_permitted": 0, "research_candidates": sum(1 for t in rows if t["fit"]),
            "key_present": bool(api_key("bugcrowd", store)), "source": source,
            "jobs": [{k: t.get(k) for k in ("external_id", "title", "url", "reward", "fit", "fit_reason", "score")}
                     for t in sorted(rows, key=lambda item: -float(item.get("score") or 0))[:40]],
        }
    except Exception as exc:
        errors["bugcrowd"] = secret_store.redact(exc)[:300]
    try:
        rows = []
        for row in immunefi.list_bounties(http):
            task = immunefi.normalize(row)
            ok, reason = immunefi.fit(task)
            rows.append({**task, "fit": ok, "fit_reason": reason, "score": bounty_research.score_program(task)})
        report["platforms"]["immunefi"] = {
            "open": len(rows), "paying_agent_permitted": 0, "research_candidates": sum(1 for t in rows if t["fit"]),
            "key_present": False,
            "jobs": [{k: t.get(k) for k in ("external_id", "title", "url", "reward", "kyc", "fit", "fit_reason", "score")}
                     for t in sorted(rows, key=lambda item: -float(item.get("score") or 0))[:40]],
        }
    except Exception as exc:
        errors["immunefi"] = secret_store.redact(exc)[:300]
    try:
        rows = []
        for row in opire.list_rewards(http):
            task = opire.normalize(row)
            ok, reason = opire.fit(task)
            skipped = zero_spend_skip_reason(task, None)
            if ok and skipped:
                ok, reason = False, skipped
            rows.append({**task, "fit": ok, "fit_reason": reason, "score": score_task(task)})
        report["platforms"]["opire"] = {
            "open": len(rows), "paying_agent_permitted": 0, "research_candidates": sum(1 for t in rows if t["fit"]),
            "key_present": False, "automatic_submission": False,
            "jobs": [{k: t.get(k) for k in ("external_id", "title", "url", "reward", "fit", "fit_reason", "score")}
                     for t in sorted(rows, key=lambda item: -float(item.get("score") or 0))[:40]],
            "skipped_nonzero_fee": sum(1 for t in rows if str(t.get("fit_reason") or "").startswith(control.SKIPPED_NONZERO_FEE)),
            "gate": opire.GATE_REASON,
        }
    except Exception as exc:
        errors["opire"] = secret_store.redact(exc)[:300]
    for pid, adapter in (("algora", algora), ("polar", polar), ("onlydust", onlydust)):
        status = adapter.status()
        report["platforms"][pid] = {
            "open": 0, "paying_agent_permitted": 0, "research_candidates": 0, "key_present": False,
            "automatic_submission": False, "jobs": [], "gate": status["reason"],
        }
    report["errors"] = errors
    report["ok"] = not errors
    report["any_paying_agent_permitted"] = bool(report["paying_agent_permitted"])
    report["research_candidates"] = sum(int((report["platforms"].get(pid) or {}).get("research_candidates") or 0)
                                        for pid in SECURITY_LANE + OSS_BOUNTY_LANE)
    report["zero_spend"] = control.zero_spend_status(None)
    report["skipped_nonzero_fee"] = sum(int((report["platforms"].get(pid) or {}).get("skipped_nonzero_fee") or 0) for pid in PLATFORMS)
    return report


def run_cycle(conn, worker: Worker | None = None, http=None, store=None, limit: int = 3,
              exec_root: Path | str | None = None) -> dict[str, Any]:
    discovered = discover(conn, http)
    ran = []
    ranked = sorted((t for pid, rows in discovered["tasks"].items() if pid in EXECUTE_PLATFORMS for t in rows if t.get("fit")),
                    key=lambda item: float(item.get("score") or 0), reverse=True)
    packets = [t.get("packet") for pid in SECURITY_LANE for t in discovered["tasks"].get(pid, []) if t.get("fit") and t.get("packet")]
    for task in ranked:
        if len(ran) >= limit:
            break
        ran.append({"platform_id": task["platform_id"], "external_id": task["external_id"],
                    **run_one(conn, task["platform_id"], task["external_id"], worker=worker, http=http,
                              store=store, exec_root=exec_root)})
    return {"discovered": {k: discovered[k] for k in ("found", "fit", "errors", "paying_agent_permitted")},
            "runs": ran, "research_packets": len(packets),
            "daily_target": daily_target.progress(conn)}
