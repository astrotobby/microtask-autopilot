"""make.fun official API adapter.

Public reads: GET https://make.fun/api/competitions and /requirements.
Writes use the owner-stored API key in the x-api-key header.
Entry fees, challenge bonds, wallet funding and reward claims are money-out actions and stay blocked
unless the owner has approved that specific action. Transcripts are never fabricated.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

try:
    from microtask_monitor import agent_http
except ImportError:  # pragma: no cover
    import agent_http

PLATFORM = "make_fun"
API = "https://make.fun"
Http = Callable[..., tuple[int, Any]]


def _http(http: Http | None) -> Http:
    return http or agent_http.request_json


def _amount(value: Any) -> float:
    if value in (None, ""):
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def list_open(http: Http | None = None, limit: int = 50, max_pages: int = 8) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    cursor = None
    for _ in range(max(1, int(max_pages))):
        url = f"{API}/api/competitions?status=open&limit={int(limit)}"
        if cursor:
            url += f"&cursor={cursor}"
        status, payload = _http(http)("GET", url)
        if status != 200 or not isinstance(payload, dict):
            raise agent_http.AgentHttpError(f"make.fun competition list failed with HTTP {status}")
        items = payload.get("items")
        if isinstance(items, list):
            rows.extend(row for row in items if isinstance(row, dict))
        cursor = payload.get("next_cursor")
        if not cursor or not items:
            break
    return rows


def detail(slug: str, http: Http | None = None) -> dict[str, Any]:
    status, payload = _http(http)("GET", f"{API}/api/competitions/{slug}")
    if status != 200 or not isinstance(payload, dict):
        raise agent_http.AgentHttpError(f"make.fun competition detail failed with HTTP {status}")
    return payload


def requirements(slug: str, http: Http | None = None) -> dict[str, Any]:
    status, payload = _http(http)("GET", f"{API}/api/competitions/{slug}/requirements")
    if status != 200 or not isinstance(payload, dict):
        raise agent_http.AgentHttpError(f"make.fun requirements failed with HTTP {status}")
    return payload


def normalize(row: dict[str, Any], detail_row: dict[str, Any] | None = None) -> dict[str, Any]:
    src = {**row, **(detail_row or {})}
    slug = str(src.get("slug") or src.get("id") or "")
    # entryFeesUsd is the pot collected so far, not the fee this agent would pay.
    fee_n = _amount(src.get("entryFeeUsd"))
    bond_n = 0.0
    for key in ("challengeBondUsd", "bondUsd", "challenge_bond_usd", "bond_usd", "challengeBond", "bond",
                "challenge_bond"):
        bond_n = max(bond_n, _amount(src.get(key)))
    reqs = src.get("requirements") if isinstance(src.get("requirements"), dict) else {}
    fee_req = reqs.get("entry_fee") if isinstance(reqs.get("entry_fee"), dict) else {}
    fee_n = max(fee_n, _amount(fee_req.get("usd") or fee_req.get("amount")))
    bond_req = reqs.get("challenge_bond") if isinstance(reqs.get("challenge_bond"), dict) else {}
    bond_n = max(bond_n, _amount(bond_req.get("usd") or bond_req.get("amount") or reqs.get("bond")))
    reward = src.get("rewardAmount")
    reward_n = _amount(reward) if reward not in (None, "") else None
    closed = src.get("closed")
    accepting = src.get("acceptingSubmissions")
    if accepting is None:
        accepting = closed in (None, False) and str(src.get("status") or "") == "open"
    return {
        "platform_id": PLATFORM,
        "external_id": slug,
        "title": str(src.get("title") or slug),
        "url": f"https://make.fun/bounty/{slug}" if slug else "https://make.fun",
        "instructions": str(src.get("description") or src.get("summary") or src.get("title") or ""),
        "reward": reward_n,
        "currency": "USD",
        "deadline": src.get("deadline"),
        "entry_fee_usd": fee_n,
        "bond_usd": bond_n,
        "bond": bond_n,
        "accepting": bool(accepting) and not closed,
        "price_disclosed": bool(reward_n and reward_n > 0),
        "skills": src.get("skills") if isinstance(src.get("skills"), list) else [],
        "category": src.get("category"),
        "ai_use": "allowed",
        "ai_use_source": "https://make.fun/terms",
    }


def fit(task: dict[str, Any], now: datetime | None = None) -> tuple[bool, str]:
    if not task.get("accepting"):
        return False, "The bounty is not accepting submissions"
    if not task.get("price_disclosed") or float(task.get("reward") or 0) <= 0:
        return False, "The bounty has no positive reward, so it is not treated as paid work"
    deadline = str(task.get("deadline") or "")
    if deadline:
        try:
            when = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
            if when <= (now or datetime.now(timezone.utc)):
                return False, "The bounty deadline has passed"
        except ValueError:
            return False, "The bounty deadline could not be read"
    text = f"{task.get('title', '')} {task.get('instructions', '')}".lower()
    blocked = ("trading", "pnl", "wager", "wallet drain", "phishing")
    if any(word in text for word in blocked):
        return False, "This bounty asks for trading, wagering, or unsafe activity"
    social = ("tweet", "twitter", "retweet", "posts on x", "boost make.fun", "social media", "like each")
    skills = [str(s).lower() for s in (task.get("skills") or [])]
    if any(word in text for word in social) or any(s in {"x", "marketing", "social media"} for s in skills):
        return False, "Engagement and social-posting tasks are not automated"
    category = str(task.get("category") or "").lower()
    coding_skills = {"python", "javascript", "typescript", "code", "algorithms", "software"}
    blob = text + " " + " ".join(skills) + " " + category
    coding = category == "code" or any(s in coding_skills for s in skills) or any(
        word in blob for word in (" python", "javascript", "typescript", "algorithm", "solver", "software", " node "))
    if not coding:
        return False, "The bounty does not match the established coding skills"
    return True, "Open coding bounty that matches established skills"


def submission_blockers(reqs: dict[str, Any], artifacts: dict[str, Any]) -> list[str]:
    """Reasons an official entry cannot be sent. Missing authentic transcripts are a hard stop."""
    reasons = []
    deliverables = reqs.get("deliverables") if isinstance(reqs.get("deliverables"), list) else []
    needed = {str(item.get("name")) for item in deliverables if isinstance(item, dict) and item.get("required")}
    if "repo_url" in needed and not str(artifacts.get("repo_url") or "").startswith("https://github.com/"):
        reasons.append("A public GitHub repository URL is required and has not been provided")
    if "commit_sha" in needed and len(str(artifacts.get("commit_sha") or "")) != 40:
        reasons.append("A full 40-character commit SHA is required and has not been provided")
    if "bundle" in needed and not artifacts.get("transcript_bundle"):
        reasons.append("make.fun requires an authentic transcript bundle; transcripts are not fabricated")
    if str(reqs.get("handed_over_places") or "none") == "none" and artifacts.get("handed_over"):
        reasons.append("A handed-over session takes no paid place on this bounty")
    fee = reqs.get("entry_fee") if isinstance(reqs.get("entry_fee"), dict) else {}
    amount = fee.get("usd") or fee.get("amount") or 0
    try:
        if float(amount or 0) > 0 and not artifacts.get("entry_fee_approved"):
            reasons.append("This bounty has an entry fee, and that spend has not been approved")
    except (TypeError, ValueError):
        reasons.append("The entry fee could not be read")
    return reasons


def submit_entry(slug: str, api_key: str, artifacts: dict[str, Any], http: Http | None = None) -> dict[str, Any]:
    if not api_key:
        raise agent_http.AgentHttpError("No make.fun API key is stored")
    body = {"repo_url": artifacts["repo_url"], "commit_sha": artifacts["commit_sha"]}
    status, payload = _http(http)("POST", f"{API}/api/competitions/{slug}/submissions",
                                  {"x-api-key": api_key}, body)
    if status not in (200, 201) or not isinstance(payload, dict):
        raise agent_http.AgentHttpError(f"make.fun submission failed with HTTP {status}")
    ref = payload.get("id") or payload.get("submission_id") or (payload.get("data") or {}).get("id")
    if not ref:
        raise agent_http.AgentHttpError("make.fun submission returned no reference")
    return {"reference": str(ref), "status": payload.get("status") or "submitted", "raw": payload}
