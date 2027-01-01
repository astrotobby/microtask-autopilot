"""Shared helpers for GitHub-issue open-source bounty platforms.

Discovery stays read-only. Claim comments, pull requests and payouts stay fail-closed
unless a platform's current terms explicitly permit automation. Listing text is untrusted.
"""
from __future__ import annotations

import os
import re
from typing import Any, Callable
from urllib.parse import urlparse

try:
    from microtask_monitor import agent_http, credentials
except ImportError:  # pragma: no cover
    import agent_http, credentials

Http = Callable[..., tuple[int, Any]]
GITHUB_ISSUE_RE = re.compile(
    r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/issues/(\d+)/?$", re.I)
SPAM_RE = re.compile(
    r"(?i)\b(example:|auto[- ]?solve|hcaptcha|recaptcha|captcha|seller bond|"
    r"claim it when nothing arrives|get[- ]rich|airdrop)\b")
FEE_KEYS = ("entry_fee", "entry_fee_usd", "entryFeeUsd", "bond", "bond_usd", "stake", "deposit", "fee")


def http_or_default(http: Http | None) -> Http:
    return http or agent_http.request_json


def github_headers() -> dict[str, str]:
    """Optional GitHub token raises the public API rate limit. The value is never logged."""
    credentials.load_dotenv()
    token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if not token:
        try:
            token = (credentials.resolve("github", "token") or "").strip()
        except Exception:
            token = ""
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def github_token_present() -> bool:
    return "Authorization" in github_headers()


def parse_github_issue(url: str) -> dict[str, str] | None:
    match = GITHUB_ISSUE_RE.match(str(url or "").strip())
    if not match:
        return None
    owner, repo, number = match.group(1), match.group(2), match.group(3)
    if owner in {".", ".."} or repo in {".", ".."}:
        return None
    return {"owner": owner, "repo": repo, "number": number,
            "clone_url": f"https://github.com/{owner}/{repo}.git",
            "html_url": f"https://github.com/{owner}/{repo}/issues/{number}"}


def money(value: Any) -> float:
    if isinstance(value, dict):
        unit = str(value.get("unit") or "").upper()
        raw = value.get("value") if "value" in value else value.get("amount") or value.get("usd")
        try:
            amount = float(raw or 0)
        except (TypeError, ValueError):
            return 0.0
        if unit in {"USD_CENT", "CENTS", "USDCENT"}:
            return round(amount / 100.0, 4)
        return amount
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def advertised_fee_or_bond(row: dict[str, Any]) -> tuple[float, float]:
    fee = 0.0
    bond = 0.0
    for key in FEE_KEYS:
        amount = money(row.get(key))
        if key in {"bond", "bond_usd", "stake"}:
            bond = max(bond, amount)
        elif key in {"deposit"}:
            bond = max(bond, amount)
        else:
            fee = max(fee, amount)
    return fee, bond


def looks_like_spam(title: str, body: str = "") -> bool:
    return bool(SPAM_RE.search(f"{title}\n{body}"))


def fetch_github_issue(issue: dict[str, str], http: Http | None = None) -> dict[str, Any]:
    url = f"https://api.github.com/repos/{issue['owner']}/{issue['repo']}/issues/{issue['number']}"
    status, payload = http_or_default(http)("GET", url, headers=github_headers())
    if status != 200 or not isinstance(payload, dict):
        raise agent_http.AgentHttpError(f"GitHub issue read failed with HTTP {status}")
    if payload.get("pull_request"):
        raise agent_http.AgentHttpError("The GitHub URL is a pull request, not an issue")
    repo = payload.get("repository") if isinstance(payload.get("repository"), dict) else {}
    if repo.get("private") is True or str(repo.get("visibility") or "public") != "public":
        raise agent_http.AgentHttpError("Private repositories are not cloned")
    return payload


def closed_platform_task(platform_id: str, reason: str) -> dict[str, Any]:
    return {
        "platform_id": platform_id,
        "external_id": f"{platform_id}-unavailable",
        "title": f"{platform_id} is not an open earning rail",
        "url": "",
        "instructions": reason,
        "reward": 0,
        "currency": "USD",
        "entry_fee_usd": 0,
        "bond_usd": 0,
        "fit": False,
        "fit_reason": reason,
        "accepting": False,
        "price_disclosed": False,
        "lane": "oss_bounty",
        "automatic_submission": False,
    }


def host_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower()
