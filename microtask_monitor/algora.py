"""Algora status adapter.

Checked 2027-01-01: https://algora.io presents Algora as a recruiter, and
https://algora.io/bounties returns 404. Terms section 8 prohibit using any robot,
spider, or other automatic device, process, or means to access the Service for
any purpose. This adapter never contacts algora.io.
"""
from __future__ import annotations

from typing import Any, Callable

PLATFORM = "algora"
Http = Callable[..., tuple[int, Any]]
GATE_REASON = (
    "Algora terms prohibit any robot, spider, or other automatic device, process, or means "
    "to access the Service for any purpose. The public bounty list returned 404 on 2027-01-01 "
    "and the homepage is a recruiting site. No discovery, execution or submission is performed."
)


def list_open(http: Http | None = None) -> list[dict[str, Any]]:
    del http  # Intentionally unused: contacting algora.io would violate the recorded terms.
    return []


def normalize(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "platform_id": PLATFORM,
        "external_id": str(row.get("id") or "algora"),
        "title": str(row.get("title") or "Algora"),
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
            "automatic_submission": False, "reason": GATE_REASON, "contacted_algora": False}


def submit_pull_request(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
    return {"ok": False, "submitted": False, "reason": GATE_REASON}
