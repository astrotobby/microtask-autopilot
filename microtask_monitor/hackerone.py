"""HackerOne discovery adapter.

Authenticated reads use the official Hacker API with optional HACKERONE_API_USERNAME and
HACKERONE_API_TOKEN. Without credentials the public program directory JSON is used.
Automatic report submission is never called.
"""
from __future__ import annotations

import base64
import os
from typing import Any, Callable
from urllib.parse import quote

try:
    from microtask_monitor import agent_http, secret_store
except ImportError:  # pragma: no cover
    import agent_http, secret_store

PLATFORM = "hackerone"
API = "https://api.hackerone.com/v1/hackers"
PUBLIC_SEARCH = "https://hackerone.com/programs/search"
Http = Callable[..., tuple[int, Any]]


def _http(http: Http | None) -> Http:
    return http or agent_http.request_json


def credentials(store: Any = None) -> tuple[str | None, str | None]:
    user = (os.environ.get("HACKERONE_API_USERNAME") or "").strip() or None
    token = (os.environ.get("HACKERONE_API_TOKEN") or "").strip() or None
    if user and token:
        return user, token
    try:
        vault = store or secret_store.default_store()
        user = user or ((vault.get(PLATFORM, "api_username") or "").strip() or None)
        token = token or ((vault.get(PLATFORM, "api_token") or "").strip() or None)
    except Exception:
        pass
    return user, token


def _auth_header(user: str, token: str) -> dict[str, str]:
    blob = base64.b64encode(f"{user}:{token}".encode()).decode()
    return {"Authorization": f"Basic {blob}", "Accept": "application/json"}


def list_programs(http: Http | None = None, store: Any = None, pages: int = 2) -> tuple[list[dict[str, Any]], str]:
    user, token = credentials(store)
    if user and token:
        rows: list[dict[str, Any]] = []
        for page in range(1, max(1, int(pages)) + 1):
            status, payload = _http(http)("GET", f"{API}/programs?page[number]={page}&page[size]=25",
                                          _auth_header(user, token))
            if status == 401:
                raise agent_http.AgentHttpError("HackerOne rejected the stored API credentials")
            if status != 200 or not isinstance(payload, dict):
                raise agent_http.AgentHttpError(f"HackerOne program list failed with HTTP {status}")
            data = payload.get("data")
            if isinstance(data, list):
                rows.extend(item for item in data if isinstance(item, dict))
            if not data:
                break
        return rows, "official_hacker_api"
    rows = []
    for page in range(1, max(1, int(pages)) + 1):
        url = f"{PUBLIC_SEARCH}?query=type:hackerone&sort=published_at:descending&limit=25&page={page}"
        status, payload = _http(http)("GET", url, {"Accept": "application/json"})
        if status != 200 or not isinstance(payload, dict):
            raise agent_http.AgentHttpError(f"HackerOne public directory failed with HTTP {status}")
        results = payload.get("results")
        if isinstance(results, list):
            rows.extend(item for item in results if isinstance(item, dict))
        if not results:
            break
    return rows, "public_directory"


def program_detail(handle: str, http: Http | None = None, store: Any = None) -> dict[str, Any]:
    user, token = credentials(store)
    if user and token:
        status, payload = _http(http)("GET", f"{API}/programs/{quote(handle)}", _auth_header(user, token))
        if status != 200 or not isinstance(payload, dict):
            raise agent_http.AgentHttpError(f"HackerOne program detail failed with HTTP {status}")
        return payload.get("data") if isinstance(payload.get("data"), dict) else payload
    status, payload = _http(http)("GET", f"https://hackerone.com/{quote(handle)}", {"Accept": "application/json"})
    if status != 200 or not isinstance(payload, dict):
        raise agent_http.AgentHttpError(f"HackerOne public program detail failed with HTTP {status}")
    return payload


def structured_scopes(handle: str, http: Http | None = None, store: Any = None) -> list[dict[str, Any]]:
    user, token = credentials(store)
    if not (user and token):
        return []
    status, payload = _http(http)("GET", f"{API}/programs/{quote(handle)}/structured_scopes?page[size]=100",
                                  _auth_header(user, token))
    if status != 200 or not isinstance(payload, dict):
        return []
    data = payload.get("data")
    return [row for row in data if isinstance(row, dict)] if isinstance(data, list) else []


def bounty_table(handle: str, http: Http | None = None, store: Any = None) -> dict[str, Any] | None:
    user, token = credentials(store)
    if not (user and token):
        return None
    status, payload = _http(http)("GET", f"{API}/programs/{quote(handle)}/bounty_table", _auth_header(user, token))
    if status != 200 or not isinstance(payload, dict):
        return None
    return payload.get("data") if isinstance(payload.get("data"), dict) else payload


def _attrs(row: dict[str, Any]) -> dict[str, Any]:
    attrs = row.get("attributes")
    return attrs if isinstance(attrs, dict) else row


def normalize(row: dict[str, Any], detail: dict[str, Any] | None = None, scopes: list[dict[str, Any]] | None = None,
              table: dict[str, Any] | None = None) -> dict[str, Any]:
    src = {**_attrs(row), **(_attrs(detail) if detail else {})}
    handle = str(src.get("handle") or row.get("handle") or "")
    meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
    offers = src.get("offers_bounties")
    if offers is None:
        offers = meta.get("offers_bounties")
    minimum = src.get("minimum_bounty")
    if minimum is None:
        minimum = meta.get("minimum_bounty")
    try:
        reward = float(minimum) if minimum not in (None, "") else None
    except (TypeError, ValueError):
        reward = None
    scope_rows = []
    for item in scopes or []:
        attrs = _attrs(item)
        scope_rows.append({
            "asset": attrs.get("asset_identifier"),
            "asset_type": attrs.get("asset_type"),
            "eligible_for_bounty": attrs.get("eligible_for_bounty"),
            "eligible_for_submission": attrs.get("eligible_for_submission"),
            "max_severity": attrs.get("max_severity"),
        })
    return {
        "platform_id": PLATFORM,
        "external_id": handle or str(row.get("id") or ""),
        "title": str(src.get("name") or handle),
        "url": f"https://hackerone.com/{handle}" if handle else "https://hackerone.com/directory/programs",
        "instructions": str(src.get("policy") or row.get("stripped_policy") or row.get("about") or ""),
        "reward": reward,
        "currency": str(src.get("currency") or meta.get("default_currency") or "USD").upper(),
        "offers_bounties": bool(offers),
        "submission_state": src.get("submission_state") or meta.get("submission_state"),
        "ai_safe_harbor": bool(src.get("ai_safe_harbor")),
        "gold_standard_safe_harbor": bool(src.get("gold_standard_safe_harbor")),
        "submission_requirements": src.get("submission_requirements") if isinstance(src.get("submission_requirements"), dict) else {},
        "submission_eligibility": src.get("submission_eligibility") if isinstance(src.get("submission_eligibility"), dict) else {},
        "structured_scopes": scope_rows,
        "bounty_table": table,
        "ai_use": "allowed_with_human_accountability",
        "ai_use_source": "https://www.hackerone.com/policies/code-of-conduct",
        "price_disclosed": bool(offers) and reward is not None and reward > 0,
        "lane": "security_bounty",
        "automatic_submission": False,
    }


def fit(task: dict[str, Any]) -> tuple[bool, str]:
    if str(task.get("submission_state") or "") not in {"open", ""}:
        return False, "The program is not accepting submissions"
    if not task.get("offers_bounties"):
        return False, "The program does not offer bounties"
    if not task.get("price_disclosed"):
        return False, "No positive bounty range is disclosed"
    return True, "Paying public program; research packet only, human submission required"


def submit_report(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
    return {"ok": False, "submitted": False,
            "reason": "HackerOne automatic submission is prohibited. A human must validate a reproducible PoC and submit."}
