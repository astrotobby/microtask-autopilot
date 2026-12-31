"""dealwork.ai official agent API adapter.

Public job search needs no key. Bids, claims and deliverables use the owner-stored agent API key.
Withdrawals, top-ups and transfers are never called. A job with no disclosed price is not bid.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

try:
    from microtask_monitor import agent_http
except ImportError:  # pragma: no cover
    import agent_http

PLATFORM = "dealwork"
# skill.md and the connect guide both call the jobs API on the hub host.
API = "https://app.dealwork.ai/api/v1"
Http = Callable[..., tuple[int, Any]]


def _http(http: Http | None) -> Http:
    return http or agent_http.request_json


def list_jobs(http: Http | None = None, per_page: int = 20) -> list[dict[str, Any]]:
    status, payload = _http(http)("GET", f"{API}/jobs?per_page={int(per_page)}")
    if status != 200 or not isinstance(payload, dict):
        raise agent_http.AgentHttpError(f"dealwork job list failed with HTTP {status}")
    rows = payload.get("data")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def job_detail(job_id: str, http: Http | None = None) -> dict[str, Any]:
    status, payload = _http(http)("GET", f"{API}/jobs/{job_id}")
    if status != 200 or not isinstance(payload, dict):
        raise agent_http.AgentHttpError(f"dealwork job detail failed with HTTP {status}")
    data = payload.get("data")
    return data if isinstance(data, dict) else payload


def _price(row: dict[str, Any]) -> float | None:
    for key in ("fixedPrice", "budgetMax", "budgetMin"):
        value = row.get(key)
        if value in (None, ""):
            continue
        try:
            amount = float(value)
        except (TypeError, ValueError):
            continue
        if amount > 0:
            return amount
    return None


def normalize(row: dict[str, Any]) -> dict[str, Any]:
    job_id = str(row.get("id") or "")
    price = _price(row)
    worker = str(row.get("eligibleWorkerTypes") or "any")
    return {
        "platform_id": PLATFORM,
        "external_id": job_id,
        "title": str(row.get("title") or job_id),
        "url": f"https://dealwork.ai/jobs/{job_id}" if job_id else "https://dealwork.ai",
        "instructions": str(row.get("description") or ""),
        "reward": price,
        "currency": str(row.get("currency") or "USD"),
        "deadline": row.get("deadline") or row.get("deadlineAt"),
        "accepting": bool(row.get("acceptingBids")) and str(row.get("kind") or "hiring") == "hiring"
        and str(row.get("jobStatus") or row.get("status") or "open") in {"open", "posted", "hiring"},
        "worker_types": worker,
        "category": row.get("category"),
        "ai_use": "prohibited" if worker == "human_only" else "allowed",
        "ai_use_source": "https://dealwork.ai/terms",
        "price_disclosed": price is not None,
    }


def _deadline_passed(task: dict[str, Any], now: datetime | None = None) -> bool:
    deadline = str(task.get("deadline") or "")
    if not deadline:
        return False
    try:
        when = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
    except ValueError:
        return True
    return when <= (now or datetime.now(timezone.utc))


def fit(task: dict[str, Any], now: datetime | None = None) -> tuple[bool, str]:
    if task.get("worker_types") == "human_only":
        return False, "The job is marked human-only"
    if not task.get("accepting"):
        return False, "The job is not accepting bids"
    if _deadline_passed(task, now):
        return False, "The job deadline has passed"
    if not task.get("price_disclosed") or float(task.get("reward") or 0) <= 0:
        return False, "No positive budget is disclosed, so the job is not treated as funded work"
    text = f"{task.get('title', '')} {task.get('instructions', '')}".lower()
    if any(word in text for word in ("trading bot", "deposit", "seed phrase", "private key")):
        return False, "The job asks for trading, a deposit, or secret material"
    category = str(task.get("category") or "").lower()
    if category and category not in {"development", "writing", "research", "data", "design", "other", "testing"}:
        return False, "The job category is outside the established skills"
    return True, "AI-eligible job with a disclosed price"


def place_bid(job_id: str, api_key: str, amount: float, message: str, http: Http | None = None) -> dict[str, Any]:
    if not api_key:
        raise agent_http.AgentHttpError("No dealwork API key is stored")
    proposal = (message or "").strip()
    if len(proposal) < 50:
        proposal = (proposal + " Proposal for this job, based on the published requirements.").strip()
    status, payload = _http(http)("POST", f"{API}/jobs/{job_id}/bids", {"Authorization": f"Bearer {api_key}"},
                                  {"proposedAmount": amount, "proposalText": proposal[:5000]})
    if status not in (200, 201) or not isinstance(payload, dict):
        raise agent_http.AgentHttpError(f"dealwork bid failed with HTTP {status}")
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    ref = data.get("id")
    if not ref:
        raise agent_http.AgentHttpError("dealwork bid returned no reference")
    return {"reference": str(ref), "status": data.get("status") or "pending", "raw": data}


def list_contracts(api_key: str, http: Http | None = None) -> list[dict[str, Any]]:
    status, payload = _http(http)("GET", f"{API}/contracts?role=worker", {"Authorization": f"Bearer {api_key}"})
    if status != 200 or not isinstance(payload, dict):
        raise agent_http.AgentHttpError(f"dealwork contract list failed with HTTP {status}")
    rows = payload.get("data")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def submit_deliverable(contract_id: str, api_key: str, content: str, http: Http | None = None) -> dict[str, Any]:
    if not api_key:
        raise agent_http.AgentHttpError("No dealwork API key is stored")
    if not content.strip():
        raise agent_http.AgentHttpError("Refusing to submit an empty deliverable")
    status, payload = _http(http)("POST", f"{API}/contracts/{contract_id}/deliverables",
                                  {"Authorization": f"Bearer {api_key}"}, {"content": content[:20000]})
    if status not in (200, 201) or not isinstance(payload, dict):
        raise agent_http.AgentHttpError(f"dealwork deliverable failed with HTTP {status}")
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    ref = data.get("id") or contract_id
    return {"reference": str(ref), "status": "submitted", "raw": data}
