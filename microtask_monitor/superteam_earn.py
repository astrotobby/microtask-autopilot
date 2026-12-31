"""Superteam Earn adapter.

Public listings are read from the official listings API. Agent submission is allowed only when the
listing's own agentAccess is AGENT_ALLOWED or AGENT_ONLY. HUMAN_ONLY listings are never submitted
by the agent. Payout claim and KYC stay with the human owner.
"""
from __future__ import annotations

from typing import Any, Callable

try:
    from microtask_monitor import agent_http
except ImportError:  # pragma: no cover
    import agent_http

PLATFORM = "superteam_earn"
API = "https://superteam.fun"
AGENT_OK = {"AGENT_ALLOWED", "AGENT_ONLY"}
Http = Callable[..., tuple[int, Any]]


def _http(http: Http | None) -> Http:
    return http or agent_http.request_json


def list_listings(http: Http | None = None) -> list[dict[str, Any]]:
    status, payload = _http(http)("GET", f"{API}/api/listings")
    if status != 200 or not isinstance(payload, list):
        raise agent_http.AgentHttpError(f"Superteam Earn listing read failed with HTTP {status}")
    return [row for row in payload if isinstance(row, dict)]


def listing_detail(slug: str, http: Http | None = None) -> dict[str, Any]:
    """Read the public listing brief. A miss is HTTP 200 with a message body."""
    if not slug or "/" in slug or ".." in slug:
        raise agent_http.AgentHttpError("A listing slug is required")
    status, payload = _http(http)("GET", f"{API}/api/listings/details/{slug}")
    if status != 200 or not isinstance(payload, dict):
        raise agent_http.AgentHttpError(f"Superteam Earn listing detail failed with HTTP {status}")
    if payload.get("message") and not payload.get("id") and not payload.get("slug"):
        raise agent_http.AgentHttpError(str(payload.get("message"))[:200])
    return payload


def _reward(row: dict[str, Any]) -> float | None:
    value = row.get("rewardAmount")
    if value in (None, ""):
        return None
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return None
    return amount if amount > 0 else None


def normalize(row: dict[str, Any]) -> dict[str, Any]:
    slug = str(row.get("slug") or row.get("id") or "")
    access = str(row.get("agentAccess") or "HUMAN_ONLY")
    region = row.get("region")
    reward = _reward(row)
    return {
        "platform_id": PLATFORM,
        "external_id": str(row.get("id") or slug),
        "slug": slug,
        "title": str(row.get("title") or slug),
        "url": f"https://superteam.fun/earn/listing/{slug}" if slug else "https://superteam.fun/earn",
        "instructions": str(row.get("description") or row.get("title") or ""),
        "reward": reward,
        "currency": str(row.get("token") or "USDC"),
        "deadline": row.get("deadline"),
        "accepting": str(row.get("status") or "") == "OPEN" and not row.get("isWinnersAnnounced"),
        "agent_access": access,
        "region": region,
        "ai_use": "allowed" if access in AGENT_OK else "human_only",
        "ai_use_source": "https://superteam.fun/api/agents",
        "price_disclosed": reward is not None,
    }


def agent_status(api_key: str | None, http: Http | None = None) -> dict[str, Any]:
    """Read claim state from the official agent status route. The API key is never returned."""
    if not api_key:
        return {"ok": False, "key_present": False, "claimed": False,
                "reason": "No Superteam Earn agent API key is stored. A human must claim the agent before payout."}
    status, payload = _http(http)("GET", f"{API}/api/agents/status", {"Authorization": f"Bearer {api_key}"})
    if status == 401:
        return {"ok": False, "key_present": True, "claimed": False, "reason": "Superteam Earn rejected the stored agent key"}
    if status != 200 or not isinstance(payload, dict):
        return {"ok": False, "key_present": True, "claimed": False,
                "reason": f"Superteam Earn agent status failed with HTTP {status}"}
    claimed = bool(payload.get("claimedAt") or payload.get("claimedByUserId"))
    return {
        "ok": True,
        "key_present": True,
        "claimed": claimed,
        "agent_id": payload.get("id"),
        "name": payload.get("name"),
        "status": payload.get("status"),
        "claimed_at": payload.get("claimedAt"),
        "reason": "The agent is claimed" if claimed else "The agent exists but is not claimed. A human must claim it before payout.",
    }


def fit(task: dict[str, Any]) -> tuple[bool, str]:
    if not task.get("accepting"):
        return False, "The listing is not open"
    if task.get("agent_access") not in AGENT_OK:
        return False, "The listing is HUMAN_ONLY, so an agent must not submit"
    if not task.get("price_disclosed") or float(task.get("reward") or 0) <= 0:
        return False, "The listing has no positive reward, so it is not treated as paid work"
    region = str(task.get("region") or "Global")
    if region not in {"Global", "Kenya", ""} and "kenya" not in region.lower():
        return False, f"The listing region is {region}, which does not include Kenya"
    title = str(task.get("title") or "").lower()
    if any(word in title for word in ("tweet", "twitter", "follow", "retweet", "like and")):
        return False, "Engagement tasks are not automated"
    return True, "Agent-eligible listing"


def submit(listing_id: str, api_key: str, link: str, other_info: str, http: Http | None = None) -> dict[str, Any]:
    if not api_key:
        raise agent_http.AgentHttpError("No Superteam Earn agent API key is stored")
    if not link.startswith("https://"):
        raise agent_http.AgentHttpError("A submission needs an HTTPS deliverable link supplied by the owner")
    status, payload = _http(http)("POST", f"{API}/api/agents/submissions/create",
                                  {"Authorization": f"Bearer {api_key}"},
                                  {"listingId": listing_id, "link": link, "otherInfo": other_info[:4000], "tweet": "", "ask": None})
    if status == 403:
        raise agent_http.AgentHttpError("Superteam Earn refused the agent submission for this listing")
    if status not in (200, 201) or not isinstance(payload, dict):
        raise agent_http.AgentHttpError(f"Superteam Earn submission failed with HTTP {status}")
    ref = payload.get("id") or (payload.get("data") or {}).get("id")
    if not ref:
        raise agent_http.AgentHttpError("Superteam Earn submission returned no reference")
    return {"reference": str(ref), "status": payload.get("status") or "submitted", "raw": payload}
