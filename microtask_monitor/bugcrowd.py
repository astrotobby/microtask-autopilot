"""Bugcrowd discovery adapter.

Authenticated reads use the official Hacker API v1 with optional BUGCROWD_API_TOKEN.
Without a token the public engagements catalog is used. Automatic submission is never called.
Submission-limit guardrails are computed from read-only submission status.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

try:
    from microtask_monitor import agent_http, secret_store
except ImportError:  # pragma: no cover
    import agent_http, secret_store

PLATFORM = "bugcrowd"
API = "https://hacker-api.bugcrowd.com"
PUBLIC = "https://bugcrowd.com/engagements.json"
Http = Callable[..., tuple[int, Any]]
NEW_ACCOUNT_AWAITING_LIMIT = 1
LIMITED_PER_7_DAYS = 6


def _http(http: Http | None) -> Http:
    return http or agent_http.request_json


def api_token(store: Any = None) -> str | None:
    token = (os.environ.get("BUGCROWD_API_TOKEN") or "").strip() or None
    if token:
        return token
    try:
        vault = store or secret_store.default_store()
        value = vault.get(PLATFORM, "api_token")
        return value.strip() if value else None
    except Exception:
        return None


def _auth_header(token: str) -> dict[str, str]:
    value = token if token.lower().startswith("token ") else f"Token {token}"
    return {"Authorization": value, "Accept": "application/json"}


def list_engagements(http: Http | None = None, store: Any = None, pages: int = 2) -> tuple[list[dict[str, Any]], str]:
    token = api_token(store)
    if token:
        rows: list[dict[str, Any]] = []
        offset = 0
        for _ in range(max(1, int(pages))):
            status, payload = _http(http)("GET", f"{API}/v1/engagements?limit=50&offset={offset}", _auth_header(token))
            if status == 401:
                raise agent_http.AgentHttpError("Bugcrowd rejected the stored API token")
            if status != 200 or not isinstance(payload, dict):
                raise agent_http.AgentHttpError(f"Bugcrowd engagement list failed with HTTP {status}")
            data = payload.get("data")
            batch = [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []
            rows.extend(batch)
            pagination = payload.get("pagination") if isinstance(payload.get("pagination"), dict) else {}
            if not batch or not pagination.get("has_more"):
                break
            offset += len(batch)
        return rows, "official_hacker_api"
    rows = []
    for page in range(1, max(1, int(pages)) + 1):
        url = f"{PUBLIC}?category=bug_bounty&sort_by=promoted&sort_direction=desc&page={page}"
        status, payload = _http(http)("GET", url)
        if status != 200 or not isinstance(payload, dict):
            raise agent_http.AgentHttpError(f"Bugcrowd public catalog failed with HTTP {status}")
        batch = payload.get("engagements")
        items = [item for item in batch if isinstance(item, dict)] if isinstance(batch, list) else []
        rows.extend(items)
        if not items:
            break
    return rows, "public_catalog"


def engagement_scope(engagement_id: str, http: Http | None = None, store: Any = None) -> dict[str, Any] | None:
    token = api_token(store)
    if not token:
        return None
    status, payload = _http(http)("GET", f"{API}/v1/engagements/{engagement_id}/scope", _auth_header(token))
    if status != 200 or not isinstance(payload, dict):
        return None
    return payload.get("data") if isinstance(payload.get("data"), dict) else payload


def list_submissions(http: Http | None = None, store: Any = None) -> list[dict[str, Any]]:
    token = api_token(store)
    if not token:
        return []
    status, payload = _http(http)("GET", f"{API}/v1/submissions?limit=100", _auth_header(token))
    if status != 200 or not isinstance(payload, dict):
        return []
    data = payload.get("data")
    return [row for row in data if isinstance(row, dict)] if isinstance(data, list) else []


def submission_guard(submissions: list[dict[str, Any]], now: datetime | None = None) -> dict[str, Any]:
    """Fail-closed guardrails. This never submits; it only reports whether a human submission would be blocked."""
    now = now or datetime.now(timezone.utc)
    awaiting = [s for s in submissions if str(s.get("state") or "") in {"new", "nue", "unresolved"} or s.get("needs_action")]
    recent = []
    for row in submissions:
        stamp = str(row.get("created_at") or row.get("last_activity_at") or "")
        try:
            when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError:
            continue
        if when >= now - timedelta(days=7):
            recent.append(row)
    blocked = []
    if len(awaiting) >= NEW_ACCOUNT_AWAITING_LIMIT:
        blocked.append("New or limited accounts may have only 1 submission awaiting review")
    if len(recent) >= LIMITED_PER_7_DAYS:
        blocked.append("Limited accounts may submit at most 6 reports per rolling 7 days")
    return {
        "awaiting_review": len(awaiting),
        "submitted_last_7_days": len(recent),
        "blocked": bool(blocked),
        "reasons": blocked,
        "automatic_submission": False,
    }


def _reward_max(summary: Any) -> float | None:
    if isinstance(summary, dict):
        text = str(summary.get("maxReward") or summary.get("summary") or "")
    else:
        text = str(summary or "")
    digits = "".join(ch if ch.isdigit() or ch == "." else " " for ch in text.replace(",", ""))
    amounts = [float(part) for part in digits.split() if part.replace(".", "", 1).isdigit()]
    return max(amounts) if amounts else None


def normalize(row: dict[str, Any], scope: dict[str, Any] | None = None) -> dict[str, Any]:
    attrs = row.get("attributes") if isinstance(row.get("attributes"), dict) else row
    engagement_id = str(row.get("id") or attrs.get("code") or attrs.get("briefUrl") or attrs.get("name") or "")
    brief = str(attrs.get("briefUrl") or "")
    reward = _reward_max(attrs.get("rewardSummary") or attrs.get("reward_summary"))
    access = str(attrs.get("accessStatus") or attrs.get("state") or "open")
    return {
        "platform_id": PLATFORM,
        "external_id": engagement_id,
        "title": str(attrs.get("name") or engagement_id),
        "url": f"https://bugcrowd.com{brief}" if brief.startswith("/") else (brief or "https://bugcrowd.com/engagements"),
        "instructions": str(attrs.get("tagline") or attrs.get("description") or ""),
        "reward": reward,
        "currency": "USD",
        "access_status": access,
        "is_private": bool(attrs.get("isPrivate")),
        "scope": scope,
        "ai_use": "human_verified_only",
        "ai_use_source": "https://docs.bugcrowd.com/researchers/onboarding/ai-privacy-security/",
        "price_disclosed": reward is not None and reward > 0,
        "lane": "security_bounty",
        "automatic_submission": False,
    }


def fit(task: dict[str, Any]) -> tuple[bool, str]:
    if str(task.get("access_status") or "").lower() not in {"open", "public", ""}:
        return False, "The engagement is not open"
    if task.get("is_private"):
        return False, "Private engagements need an invitation"
    if not task.get("price_disclosed"):
        return False, "No cash bounty range is disclosed"
    return True, "Paying public engagement; research packet only, human submission required"


def submit_report(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
    return {"ok": False, "submitted": False,
            "reason": "Bugcrowd automatic submission is prohibited. Human verification and submission-limit guardrails apply."}
