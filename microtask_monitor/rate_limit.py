"""In-process request rate limiting for the local dashboard and cloud admin surfaces.

The limiter is a token bucket keyed by caller identity. It never talks to the network
and never stores secrets. Health checks stay unlimited so a watchdog can still probe
a busy process.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any


class RateLimiter:
    def __init__(self, rate_per_minute: float, burst: float):
        if rate_per_minute <= 0 or burst <= 0:
            raise ValueError("rate_per_minute and burst must be positive")
        self.rate_per_second = float(rate_per_minute) / 60.0
        self.burst = float(burst)
        self._lock = threading.Lock()
        self._buckets: dict[str, tuple[float, float]] = {}

    def allow(self, key: str = "global", now: float | None = None) -> bool:
        stamp = time.monotonic() if now is None else float(now)
        ident = str(key or "global")[:120]
        with self._lock:
            tokens, last = self._buckets.get(ident, (self.burst, stamp))
            tokens = min(self.burst, tokens + max(0.0, stamp - last) * self.rate_per_second)
            if tokens < 1.0:
                self._buckets[ident] = (tokens, stamp)
                return False
            self._buckets[ident] = (tokens - 1.0, stamp)
            return True

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


def disabled() -> bool:
    return os.environ.get("AUTOPILOT_NO_RATE_LIMIT") == "1"


LOCAL_WRITE_LIMITER = RateLimiter(rate_per_minute=180, burst=60)
CLOUD_ADMIN_LIMITER = RateLimiter(rate_per_minute=30, burst=10)


def allow_local_write(client: str = "loopback") -> bool:
    return True if disabled() else LOCAL_WRITE_LIMITER.allow(client)


def allow_cloud_admin(client: str = "admin") -> bool:
    return True if disabled() else CLOUD_ADMIN_LIMITER.allow(client)


def snapshot() -> dict[str, Any]:
    return {
        "local_write_per_minute": 180,
        "local_write_burst": 60,
        "cloud_admin_per_minute": 30,
        "cloud_admin_burst": 10,
        "disabled": disabled(),
    }
