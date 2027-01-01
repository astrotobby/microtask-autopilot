"""Opire public bounty discovery.

The live rewards list is read from the unauthenticated public endpoint
GET https://api.opire.dev/rewards. Official docs describe finding bounties and
claiming them with a GitHub pull request plus `/claim`. Terms last updated
2024-08-24 do not explicitly permit AI-agent automation, so execution, `/try`,
`/claim` and pull-request submission stay fail-closed. Claimer usernames are
dropped and never stored.
"""
from __future__ import annotations

from typing import Any, Callable

try:
    from microtask_monitor import agent_http, oss_bounty_common as common
except ImportError:  # pragma: no cover
    import agent_http, oss_bounty_common as common

PLATFORM = "opire"
API = "https://api.opire.dev/rewards"
Http = Callable[..., tuple[int, Any]]
GATE_REASON = (
    "Opire terms last updated 2024-08-24 do not explicitly permit AI-agent automation. "
    "Public discovery is allowed. `/try`, `/claim` and pull-request submission stay with the owner."
)


def list_rewards(http: Http | None = None) -> list[dict[str, Any]]:
    status, payload = common.http_or_default(http)("GET", API)
    if status != 200 or not isinstance(payload, list):
        raise agent_http.AgentHttpError(f"Opire rewards list failed with HTTP {status}")
    return [row for row in payload if isinstance(row, dict)]


def normalize(row: dict[str, Any]) -> dict[str, Any]:
    issue = common.parse_github_issue(str(row.get("url") or ""))
    reward = common.money(row.get("pendingPrice") or row.get("price") or row.get("reward"))
    fee, bond = common.advertised_fee_or_bond(row)
    title = str(row.get("title") or "Opire bounty").strip()[:300]
    project = row.get("project") if isinstance(row.get("project"), dict) else {}
    public = project.get("isPublic")
    languages = [str(item) for item in (row.get("programmingLanguages") or []) if item][:12]
    return {
        "platform_id": PLATFORM,
        "external_id": str(row.get("id") or (issue or {}).get("html_url") or title)[:120],
        "title": title,
        "url": (issue or {}).get("html_url") or str(row.get("url") or ""),
        "instructions": title,
        "reward": reward,
        "currency": "USD",
        "entry_fee_usd": fee,
        "bond_usd": bond,
        "github": issue,
        "languages": languages,
        "public_repo": public is not False,
        "accepting": True,
        "price_disclosed": reward > 0,
        "ai_use": "unknown",
        "lane": "oss_bounty",
        "automatic_submission": False,
        "claimer_count": len(row.get("claimerUsers") or []) if isinstance(row.get("claimerUsers"), list) else 0,
    }


def fit(task: dict[str, Any]) -> tuple[bool, str]:
    if not task.get("github"):
        return False, "The reward is not a public GitHub issue URL"
    if not task.get("public_repo"):
        return False, "Private repositories are skipped"
    if common.looks_like_spam(str(task.get("title") or ""), str(task.get("instructions") or "")):
        return False, "Listing looks like spam, a CAPTCHA task, or a synthetic example"
    if float(task.get("reward") or 0) <= 0:
        return False, "The listing has no positive USD reward"
    if float(task.get("entry_fee_usd") or 0) > 0 or float(task.get("bond_usd") or 0) > 0:
        return False, "ZERO-SPEND MODE skips any listing with a fee, stake or bond"
    return True, "Public GitHub issue bounty with a disclosed USD reward; owner review required"


def enrich_from_github(task: dict[str, Any], http: Http | None = None) -> dict[str, Any]:
    issue = task.get("github")
    if not isinstance(issue, dict):
        return task
    try:
        payload = common.fetch_github_issue(issue, http)
    except Exception:
        return task
    body = str(payload.get("body") or "")[:8000]
    title = str(payload.get("title") or task.get("title") or "")[:300]
    state = str(payload.get("state") or "")
    merged = {**task, "title": title or task["title"], "instructions": body or task.get("instructions"),
              "github_state": state}
    if state and state != "open":
        merged["accepting"] = False
    return merged


def submit_claim(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
    return {"ok": False, "submitted": False, "reason": GATE_REASON}


def submit_pull_request(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
    return {"ok": False, "submitted": False, "reason": GATE_REASON}
