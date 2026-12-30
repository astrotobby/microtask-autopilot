"""HTTPS JSON client limited to the official hosts of AI-permitted task platforms.

Redirects are not followed. Response bodies are size-capped. Secrets are never logged.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlparse

ALLOWED_HOSTS = frozenset({"make.fun", "dealwork.ai", "app.dealwork.ai", "superteam.fun"})
MAX_BYTES = 2 * 1024 * 1024
USER_AGENT = "microtask-autopilot/1.0 (official API only)"


class AgentHttpError(RuntimeError):
    pass


def request_json(method: str, url: str, headers: dict[str, str] | None = None, body: dict[str, Any] | None = None,
                 timeout: int = 30) -> tuple[int, Any]:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS or parsed.username or parsed.password:
        raise AgentHttpError("Only the documented HTTPS API hosts are contacted")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "User-Agent": USER_AGENT, "Accept": "application/json",
        **({"Content-Type": "application/json"} if data else {}),
        **(headers or {}),
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw, status = resp.read(MAX_BYTES + 1), resp.status
    except urllib.error.HTTPError as exc:
        raw, status = exc.read(MAX_BYTES + 1), exc.code
    except urllib.error.URLError as exc:
        raise AgentHttpError(f"Official API request failed: {exc.reason}") from exc
    if len(raw) > MAX_BYTES:
        raise AgentHttpError("Official API response exceeded the size limit")
    if not raw or status == 204:
        return status, None
    try:
        return status, json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise AgentHttpError("Official API response was not JSON") from exc
