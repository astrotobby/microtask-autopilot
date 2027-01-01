"""HTTPS JSON client limited to the official hosts of AI-permitted task platforms and bounty catalogs.

Redirects are not followed. Response bodies are size-capped. Secrets are never logged.
IP-literal hosts, credentials in the URL, and non-HTTPS schemes are rejected (SSRF fail-closed).
"""
from __future__ import annotations

import ipaddress
import json
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlparse

ALLOWED_HOSTS = frozenset({
    "make.fun", "dealwork.ai", "app.dealwork.ai", "superteam.fun",
    "api.taskmarket.dev", "taskmarket.dev",
    "api.hackerone.com", "hackerone.com",
    "hacker-api.bugcrowd.com", "hacker-api.eu.bugcrowd.net", "bugcrowd.com",
    "immunefi.com", "api.github.com", "api.opire.dev",
})
MAX_BYTES = 2 * 1024 * 1024
HOST_MAX_BYTES = {"immunefi.com": 12 * 1024 * 1024}
USER_AGENT = "microtask-autopilot/1.0 (official API only)"


class AgentHttpError(RuntimeError):
    pass


def _reject_ssrf(url: str) -> None:
    parsed = urlparse(url)
    host = (parsed.hostname or "").strip().lower()
    if parsed.scheme != "https" or not host or parsed.username or parsed.password:
        raise AgentHttpError("Only the documented HTTPS API hosts are contacted")
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise AgentHttpError("Local hosts are not contacted")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise AgentHttpError("IP-literal hosts are not contacted")
    if host not in ALLOWED_HOSTS:
        raise AgentHttpError("Only the documented HTTPS API hosts are contacted")


def request_json(method: str, url: str, headers: dict[str, str] | None = None, body: dict[str, Any] | None = None,
                 timeout: int = 30) -> tuple[int, Any]:
    _reject_ssrf(url)
    parsed = urlparse(url)
    limit = HOST_MAX_BYTES.get(parsed.hostname or "", MAX_BYTES)
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "User-Agent": USER_AGENT, "Accept": "application/json",
        **({"Content-Type": "application/json"} if data else {}),
        **(headers or {}),
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw, status = resp.read(limit + 1), resp.status
    except urllib.error.HTTPError as exc:
        raw, status = exc.read(limit + 1), exc.code
    except urllib.error.URLError as exc:
        raise AgentHttpError(f"Official API request failed: {exc.reason}") from exc
    if len(raw) > limit:
        raise AgentHttpError("Official API response exceeded the size limit")
    if not raw or status == 204:
        return status, None
    try:
        return status, json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise AgentHttpError("Official API response was not JSON") from exc
