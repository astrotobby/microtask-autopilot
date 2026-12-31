"""Immunefi public bounty catalog adapter.

Unauthenticated read-only JSON from the official public catalog. AI-generated report
submission and automatic submission stay fail-closed. Testing on live mainnet or public
testnet is never performed.
"""
from __future__ import annotations

from typing import Any, Callable
from urllib.parse import urlparse

try:
    from microtask_monitor import agent_http
except ImportError:  # pragma: no cover
    import agent_http

PLATFORM = "immunefi"
CATALOG = "https://immunefi.com/public-api/bounties.json"
Http = Callable[..., tuple[int, Any]]


def _http(http: Http | None) -> Http:
    return http or agent_http.request_json


def list_bounties(http: Http | None = None) -> list[dict[str, Any]]:
    parsed = urlparse(CATALOG)
    if parsed.scheme != "https" or parsed.hostname != "immunefi.com":
        raise agent_http.AgentHttpError("Immunefi catalog host is not the official HTTPS endpoint")
    status, payload = _http(http)("GET", CATALOG)
    if status != 200:
        raise agent_http.AgentHttpError(f"Immunefi public catalog failed with HTTP {status}")
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("bounties", "data", "programs"):
            rows = payload.get(key)
            if isinstance(rows, list):
                return [row for row in rows if isinstance(row, dict)]
    raise agent_http.AgentHttpError("Immunefi public catalog was not a JSON list")


def normalize(row: dict[str, Any]) -> dict[str, Any]:
    slug = str(row.get("slug") or "")
    try:
        reward = float(row.get("maxBounty")) if row.get("maxBounty") not in (None, "") else None
    except (TypeError, ValueError):
        reward = None
    assets = []
    for item in row.get("assets") or []:
        if isinstance(item, dict):
            assets.append({
                "url": item.get("url"),
                "type": item.get("type"),
                "description": item.get("description"),
                "isSafeHarbor": item.get("isSafeHarbor"),
            })
    paused = bool(row.get("isPaused"))
    ended = bool(row.get("endDate"))
    return {
        "platform_id": PLATFORM,
        "external_id": slug or str(row.get("project") or ""),
        "title": str(row.get("project") or slug),
        "url": f"https://immunefi.com/bug-bounty/{slug}/" if slug else "https://immunefi.com/bug-bounty/",
        "instructions": str(row.get("programOverview") or row.get("description") or ""),
        "reward": reward if reward and reward > 0 else None,
        "currency": "USD",
        "rewards_token": row.get("rewardsToken"),
        "kyc": bool(row.get("kyc")),
        "invite_only": bool(row.get("inviteOnly")),
        "ecosystem": row.get("ecosystem") if isinstance(row.get("ecosystem"), list) else [],
        "language": row.get("language") if isinstance(row.get("language"), list) else [],
        "assets": assets,
        "poc_rules": row.get("pocPerTypeAndSeverity") if isinstance(row.get("pocPerTypeAndSeverity"), list) else [],
        "rewards": row.get("rewards") if isinstance(row.get("rewards"), list) else [],
        "updated": row.get("updatedDate"),
        "paused": paused,
        "ended": ended,
        "ai_use": "prohibited_for_raw_ai_reports",
        "ai_use_source": "https://immunefi.com/rules/",
        "price_disclosed": bool(reward and reward > 0),
        "lane": "security_bounty",
        "automatic_submission": False,
    }


def fit(task: dict[str, Any]) -> tuple[bool, str]:
    if task.get("paused") or task.get("ended"):
        return False, "The program is paused or ended"
    if task.get("invite_only"):
        return False, "The program is invite-only"
    if not task.get("price_disclosed"):
        return False, "No positive maximum bounty is disclosed"
    return True, "Paying public program; human-verified local-fork PoC and human submission required"


def submit_report(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
    return {"ok": False, "submitted": False,
            "reason": "Immunefi prohibits AI-generated or scanner reports and automatic submission. A human must submit a verified runnable PoC."}
