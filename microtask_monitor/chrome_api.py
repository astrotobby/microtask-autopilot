"""HTTP API routes for the Chrome task executor."""
from __future__ import annotations

from typing import Any

from microtask_monitor import chrome_executor as chrome, db, policy
from microtask_monitor.llm_router import LLMRouter


class ChromeApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _router(api, conn) -> LLMRouter:
    db_file = conn.execute("PRAGMA database_list").fetchone()[2]
    return LLMRouter(db_path=db_file, secret_store=api.store)


def _run_id(value: str) -> str:
    value = str(value or "")
    if not value or len(value) > 64 or any(c not in "0123456789abcdef-" for c in value.lower()):
        raise ValueError("Invalid Chrome task run ID.")
    return value


def route(api, conn, method: str, rest: list[str], query: dict, body: dict) -> dict[str, Any]:
    try:
        return _route(api, conn, method, rest, query, body)
    except policy.PermissionDenied:
        raise
    except chrome.ChromeExecutorError as exc:
        raise ChromeApiError(409, str(exc)) from None
    except ValueError as exc:
        raise ChromeApiError(400, str(exc)) from None


def _route(api, conn, method: str, rest: list[str], query: dict, body: dict) -> dict[str, Any]:
    n = len(rest)
    head = rest[0] if rest else ""

    if method == "GET" and n == 0:
        caps = policy.load_capabilities()
        eligible = []
        for platform_id in caps:
            decision = policy.check_action(
                platform_id, "browser_task_execution", caps=caps, user_authorized=True
            )
            if decision.allowed:
                eligible.append(platform_id)
        return {
            "ok": True,
            "browser": chrome.status(),
            "platform_count": len(caps),
            "browser_execution_platforms": eligible,
            "browser_execution_ready": bool(eligible),
            "note": "Platform rules are enforced individually before tab inspection, task execution, or submission.",
        }

    if method == "POST" and rest == ["connect"]:
        return {"ok": True, **chrome.connect()}


    if method == "POST" and rest == ["disconnect"]:
        return {"ok": True, **chrome.disconnect()}

    if method == "GET" and rest == ["tools"]:
        instance = chrome.client()
        if not chrome.status().get("running"):
            raise ValueError("Connect the Playwright extension first.")
        tools = [
            {"name": item.get("name"), "description": str(item.get("description", ""))[:300]}
            for item in instance.list_tools()
            if item.get("name") not in chrome.BLOCKED_TOOLS
        ]
        return {"ok": True, "tools": tools}

    if method == "GET" and rest == ["tabs"]:
        platform_id = str((query or {}).get("platform_id", [""])[0] if isinstance((query or {}).get("platform_id"), list) else (query or {}).get("platform_id", ""))
        if not platform_id:
            raise ValueError("platform_id is required.")
        return {"ok": True, **chrome.list_tabs(platform_id)}

    if method == "GET" and rest == ["snapshot"]:
        platform_id = str((query or {}).get("platform_id", [""])[0] if isinstance((query or {}).get("platform_id"), list) else (query or {}).get("platform_id", ""))
        if not platform_id:
            raise ValueError("platform_id is required.")
        return {"ok": True, **chrome.snapshot(platform_id)}

    if method == "GET" and rest == ["runs"]:
        return {"ok": True, "runs": chrome.list_runs(conn)}

    if method == "POST" and rest == ["runs"]:
        run = chrome.create_run(
            conn,
            platform_id=str(body.get("platform_id", "")),
            title=str(body.get("title", "")),
            instructions=str(body.get("instructions", "")),
            task_url=str(body.get("task_url", "")),
            external_id=str(body.get("external_id", "")),
        )
        return {"ok": True, "run": run}

    if n == 2 and head == "runs":
        run_id = _run_id(rest[1])
        if method == "GET":
            run = chrome.get_run(conn, run_id)
            if not run:
                raise ChromeApiError(404, "Chrome task run not found.")
            return {"ok": True, "run": run}

    if n == 3 and head == "runs" and method == "POST":
        run_id = _run_id(rest[1])
        action = rest[2]
        if action == "run":
            return {"ok": True, "result": chrome.run_task(conn, run_id, _router(api, conn))}
        if action == "submit":
            return {"ok": True, "result": chrome.finalize_submission_with_router(
                conn, run_id, _router(api, conn)
            )}
        if action == "pause":
            run = chrome.get_run(conn, run_id)
            if not run:
                raise ValueError("Chrome task run not found.")
            if run["status"] not in {"queued", "running", "quality_review"}:
                raise ValueError("This Chrome run cannot be paused in its current state.")
            conn.execute(
                "UPDATE chrome_task_runs SET status='paused',updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (run_id,),
            )
            conn.commit()
            return {"ok": True, "status": "paused"}

    raise ChromeApiError(404, f"No such Chrome endpoint: {method} /api/chrome/{'/'.join(rest)}")
