"""Daily earnings target progress from recorded received payments only.

Advertised rewards are never counted. Operating costs use recorded USD costs. The default
target is 10 USD per day. The default operating-cost cap remains 0 USD per day.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

try:
    from microtask_monitor import control, db, ledger
except ImportError:  # pragma: no cover
    import control, db, ledger

ROOT = Path(__file__).resolve().parents[1]
PROFILE_PATH = ROOT / "microtask_monitor" / "profile.json"
DEFAULT_TARGET = 10.0


def configured_target(conn=None) -> float:
    if conn is not None:
        settings = control.settings(conn)
        if settings.get("daily_earnings_target_usd") is not None:
            try:
                return max(0.0, float(settings["daily_earnings_target_usd"]))
            except (TypeError, ValueError):
                pass
    try:
        profile = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
        if profile.get("daily_earnings_target_usd") is not None:
            return max(0.0, float(profile["daily_earnings_target_usd"]))
    except (OSError, ValueError, TypeError):
        pass
    return DEFAULT_TARGET


def _usd_received_on(conn, day: str) -> float:
    row = conn.execute(
        "SELECT SUM(amount) FROM payments WHERE received_date=? AND currency='USD'", (day,)
    ).fetchone()
    return round(float(row[0] or 0), 4)


def progress(conn, today: str | None = None) -> dict[str, Any]:
    today = today or date.today().isoformat()
    target = configured_target(conn)
    received = _usd_received_on(conn, today)
    remaining = round(max(0.0, target - received), 4)
    surplus = round(max(0.0, received - target), 4)
    days = [(date.fromisoformat(today) - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
    series = [{"date": d, "received_usd": _usd_received_on(conn, d)} for d in days]
    rolling = round(sum(item["received_usd"] for item in series) / 7.0, 4)
    streak = 0
    cursor = date.fromisoformat(today)
    while True:
        if _usd_received_on(conn, cursor.isoformat()) + 1e-9 >= target:
            streak += 1
            cursor -= timedelta(days=1)
        else:
            break
        if streak > 3660:
            break
    costs_today = ledger.spent_today_usd(conn, today)
    net = round(received - costs_today, 4)
    spend = control.zero_spend_status(conn)
    cap = float(spend["max_daily_operating_cost_usd"])
    return {
        "ok": True,
        "date": today,
        "daily_earnings_target_usd": target,
        "received_usd_today": received,
        "remaining_usd": remaining,
        "surplus_usd": surplus,
        "hit_target": received + 1e-9 >= target,
        "rolling_7_day_average_usd": rolling,
        "days_hit_streak": streak,
        "operating_costs_usd_today": costs_today,
        "net_pnl_usd_today": net,
        "max_daily_operating_cost_usd": cap,
        "zero_spend": spend,
        "series_7_day": series,
        "note": "Progress uses recorded USD payments only. Advertised rewards are not income.",
    }
