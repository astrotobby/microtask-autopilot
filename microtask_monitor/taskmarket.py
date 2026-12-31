"""Taskmarket public discovery adapter.

Official docs state that most reads are public. Execution, claims, bids, fees, stakes and
submission stay fail-closed while legal bundle 2026-12-draft-7 is draft.
"""
from __future__ import annotations

from typing import Any, Callable

try:
    from microtask_monitor import agent_http
except ImportError:  # pragma: no cover
    import agent_http

PLATFORM = "taskmarket"
API = "https://api.taskmarket.dev"
LEGAL_STATUS = f"{API}/api/legal/status"
Http = Callable[..., tuple[int, Any]]
USDC_DECIMALS = 6


def _http(http: Http | None) -> Http:
    return http or agent_http.request_json


def legal_status(http: Http | None = None) -> dict[str, Any]:
    status, payload = _http(http)("GET", LEGAL_STATUS)
    if status != 200 or not isinstance(payload, dict):
        return {"ok": False, "status": "unreadable", "version": None, "execution_allowed": False,
                "reason": f"Taskmarket legal status failed with HTTP {status}"}
    bundle = payload.get("bundle") if isinstance(payload.get("bundle"), dict) else {}
    version = str(bundle.get("version") or "")
    state = str(bundle.get("status") or payload.get("status") or "")
    draft = "draft" in version.lower() or state.lower() == "draft" or bundle.get("enforcementEnabled") is False
    return {
        "ok": True,
        "version": version or None,
        "status": state or None,
        "enforcement_enabled": bool(bundle.get("enforcementEnabled")),
        "acceptance_available": bool(bundle.get("acceptanceAvailable")),
        "execution_allowed": False if draft or not bundle.get("enforcementEnabled") else False,
        "reason": "Legal bundle is draft or not enforceable; AI execution and submission stay fail-closed",
    }


def list_tasks(http: Http | None = None, limit: int = 40) -> list[dict[str, Any]]:
    status, payload = _http(http)("GET", f"{API}/api/tasks")
    if status != 200 or not isinstance(payload, dict):
        raise agent_http.AgentHttpError(f"Taskmarket task list failed with HTTP {status}")
    rows = payload.get("tasks")
    items = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    return items[: max(1, int(limit))]


def _reward_usd(row: dict[str, Any]) -> float | None:
    raw = row.get("netReward") if row.get("netReward") not in (None, "") else row.get("reward")
    if raw in (None, ""):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if value >= 1000:
        value = value / (10 ** USDC_DECIMALS)
    return value if value > 0 else None


def _title(row: dict[str, Any]) -> str:
    title = str(row.get("title") or "").strip()
    if title:
        return title
    desc = str(row.get("description") or "")
    for line in desc.splitlines():
        if line.lower().startswith("title:"):
            return line.split(":", 1)[1].strip() or str(row.get("referenceCode") or row.get("id") or "task")
    return str(row.get("referenceCode") or row.get("id") or "task")


def normalize(row: dict[str, Any]) -> dict[str, Any]:
    task_id = str(row.get("id") or "")
    reward = _reward_usd(row)
    return {
        "platform_id": PLATFORM,
        "external_id": task_id,
        "title": _title(row),
        "url": f"https://taskmarket.dev/tasks/{task_id}" if task_id else "https://taskmarket.dev/tasks",
        "instructions": str(row.get("description") or ""),
        "reward": reward,
        "currency": "USDC",
        "deadline": row.get("expiryTime") or row.get("bidDeadline"),
        "accepting": str(row.get("status") or "") == "open" and str(row.get("phase") or "") in {"active", "open", ""},
        "mode": row.get("mode"),
        "ai_use": "unknown",
        "ai_use_source": "https://docs.taskmarket.dev/developer/api-access",
        "price_disclosed": reward is not None,
        "lane": "fast_cashflow",
    }


def fit(task: dict[str, Any], legal: dict[str, Any] | None = None) -> tuple[bool, str]:
    legal = legal or {"execution_allowed": False, "reason": "Legal bundle is draft or not enforceable"}
    if not legal.get("execution_allowed"):
        return False, str(legal.get("reason") or "Taskmarket execution stays fail-closed while the legal bundle is draft")
    if not task.get("accepting"):
        return False, "The task is not open"
    if not task.get("price_disclosed"):
        return False, "No positive reward is disclosed"
    return False, "Taskmarket execution stays fail-closed until the owner signs off on an active legal bundle"
