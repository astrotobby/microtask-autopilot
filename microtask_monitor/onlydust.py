"""OnlyDust status adapter.

Checked 2027-01-01: https://app.onlydust.com/ says "OnlyDust Has Closed".
The platform is not an earning rail. This adapter does not scrape the closed app
and does not submit contributions.
"""
from __future__ import annotations

from typing import Any, Callable

PLATFORM = "onlydust"
Http = Callable[..., tuple[int, Any]]
GATE_REASON = (
    "OnlyDust has closed. https://app.onlydust.com/ displayed a service-discontinued "
    "notice on 2027-01-01. There is no live funded-issue board to discover or submit to."
)


def list_open(http: Http | None = None) -> list[dict[str, Any]]:
    del http
    return []


def normalize(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "platform_id": PLATFORM,
        "external_id": str(row.get("id") or "onlydust"),
        "title": str(row.get("title") or "OnlyDust"),
        "url": "",
        "instructions": GATE_REASON,
        "reward": 0,
        "currency": "USD",
        "entry_fee_usd": 0,
        "bond_usd": 0,
        "accepting": False,
        "price_disclosed": False,
        "lane": "oss_bounty",
        "automatic_submission": False,
    }


def fit(_task: dict[str, Any]) -> tuple[bool, str]:
    return False, GATE_REASON


def status() -> dict[str, Any]:
    return {"platform_id": PLATFORM, "open": 0, "execution_allowed": False,
            "automatic_submission": False, "reason": GATE_REASON}


def submit_pull_request(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
    return {"ok": False, "submitted": False, "reason": GATE_REASON}
