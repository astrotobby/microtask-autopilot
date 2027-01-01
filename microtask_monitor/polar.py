"""Polar status adapter.

Checked 2027-01-01: Polar is a merchant-of-record payments platform.
https://polar.sh/docs/features/issue-funding returns 404, and the current docs
index lists no issue-funding or bounty feature. This adapter does not invent a
funding API and does not treat Polar checkout as an earning rail.
"""
from __future__ import annotations

from typing import Any, Callable

PLATFORM = "polar"
Http = Callable[..., tuple[int, Any]]
GATE_REASON = (
    "Polar removed issue funding. polar.sh/docs/features/issue-funding returned 404 on "
    "2027-01-01, and the current API is a merchant-of-record payments API with no funded "
    "GitHub-issue bounty endpoint. Polar is not an autonomous earning platform."
)


def list_open(http: Http | None = None) -> list[dict[str, Any]]:
    del http
    return []


def normalize(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "platform_id": PLATFORM,
        "external_id": str(row.get("id") or "polar"),
        "title": str(row.get("title") or "Polar"),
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
