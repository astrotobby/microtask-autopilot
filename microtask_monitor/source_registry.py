"""Public source registry and bounded fetch boundary.

Only explicitly configured public HTTPS endpoints are fetched. Redirects are revalidated,
robots.txt is respected by default, response bodies are bounded, and each source has a
cooldown. This module does not access logged-in pages, cookies, or private platform APIs.
"""
from __future__ import annotations

import ipaddress
import os
import json
import re
import socket
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse, urlunparse
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser

USER_AGENT = "MicrotaskOpportunityMonitor/3.0 (+public-feed-reader)"
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TIMEOUT_SECONDS = 15
MAX_RESPONSE_BYTES = 2_000_000
MAX_ROBOTS_BYTES = 512_000
MAX_JSON_ITEMS = 500
ROBOTS_TTL_SECONDS = 3600
STATE_PATH = Path(os.environ.get("AUTOPILOT_SOURCE_STATE_PATH") or
                  (ROOT / "microtask_monitor" / "cache" / "source_registry_state.json"))

_LOCK = threading.Lock()
_LAST_FETCH_BY_SOURCE: dict[str, float] = {}
_LAST_FETCH_BY_HOST: dict[str, float] = {}
_ROBOTS_CACHE: dict[str, tuple[float, RobotFileParser]] = {}


class SourceRegistryError(ValueError):
    """The source is invalid, blocked, too large, or temporarily rate-limited."""


class SourceRateLimited(SourceRegistryError):
    """A source cooldown has not elapsed."""


class _SafeRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_public_https_url(newurl, resolve_dns=True)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def validate_public_https_url(url: str, *, resolve_dns: bool = False) -> str:
    """Reject URL credentials, non-HTTPS schemes, local names and private IP destinations."""
    parsed = urlparse(str(url or ""))
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise SourceRegistryError("Only absolute HTTPS URLs are allowed for public sources")
    if parsed.username or parsed.password or parsed.port not in (None, 443):
        raise SourceRegistryError("URL credentials and non-standard ports are not allowed")
    host = parsed.hostname.casefold().rstrip(".")
    if host in {"localhost", "localhost.localdomain"} or host.endswith((".localhost", ".local", ".internal", ".lan")):
        raise SourceRegistryError("Local and private hostnames are blocked")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise SourceRegistryError("Private, loopback, link-local and reserved IP addresses are blocked")
    if resolve_dns and address is None:
        try:
            records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise SourceRegistryError(f"Source hostname could not be resolved: {host}") from exc
        resolved = {entry[4][0] for entry in records}
        if not resolved or any(not ipaddress.ip_address(value.split("%", 1)[0]).is_global for value in resolved):
            raise SourceRegistryError("Source hostname resolves to a private or reserved network address")
    return host


def _read_limited(response, limit: int) -> bytes:
    header_size = response.headers.get("Content-Length")
    if header_size:
        try:
            if int(header_size) > limit:
                raise SourceRegistryError(f"Source response exceeds the {limit}-byte limit")
        except ValueError:
            pass
    data = response.read(limit + 1)
    if len(data) > limit:
        raise SourceRegistryError(f"Source response exceeds the {limit}-byte limit")
    return data


def _open_bytes(url: str, *, timeout: int, limit: int, allow_missing: bool = False) -> bytes:
    validate_public_https_url(url, resolve_dns=True)
    request = Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/rss+xml, application/atom+xml, application/json, application/xml, text/plain;q=0.8, */*;q=0.5",
    })
    opener = build_opener(_SafeRedirectHandler())
    try:
        with opener.open(request, timeout=timeout) as response:
            final_url = response.geturl()
            validate_public_https_url(final_url, resolve_dns=True)
            return _read_limited(response, limit)
    except HTTPError as exc:
        if allow_missing and exc.code in (404, 410):
            return b""
        if exc.code in (401, 403):
            raise SourceRegistryError("Source denied public access (HTTP authentication or access restriction)") from exc
        raise SourceRegistryError(f"Source returned HTTP {exc.code}") from exc
    except URLError as exc:
        raise SourceRegistryError(f"Source request failed: {exc.reason}") from exc
    except TimeoutError as exc:
        raise SourceRegistryError("Source request timed out") from exc


def _robots_parser(url: str, *, timeout: int) -> RobotFileParser:
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    now = time.monotonic()
    with _LOCK:
        cached = _ROBOTS_CACHE.get(host)
        if cached and now - cached[0] < ROBOTS_TTL_SECONDS:
            return cached[1]
    robots_url = urlunparse((parsed.scheme, parsed.netloc, "/robots.txt", "", "", ""))
    raw = _open_bytes(robots_url, timeout=timeout, limit=MAX_ROBOTS_BYTES, allow_missing=True)
    parser = RobotFileParser()
    parser.set_url(robots_url)
    parser.parse(raw.decode("utf-8", errors="replace").splitlines())
    with _LOCK:
        _ROBOTS_CACHE[host] = (now, parser)
    return parser


def _check_cooldown(feed: dict[str, Any], now: float | None = None) -> None:
    source_id = str(feed.get("id") or feed.get("url") or feed.get("name") or "unnamed")
    interval = max(0, min(86400, int(feed.get("rate_limit_seconds", 300))))
    host = (urlparse(str(feed.get("url") or "")).hostname or "").casefold()
    host_interval = max(0.0, min(30.0, float(feed.get("host_rate_limit_seconds", 0))))
    # Wall-clock timestamps survive short-lived scanner processes and scheduled-run restarts.
    stamp = time.time() if now is None else now
    with _LOCK:
        try:
            state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            stored = state.get("last_fetch_by_source") or {}
            stored_hosts = state.get("last_fetch_by_host") or {}
        except (OSError, ValueError, AttributeError):
            stored, stored_hosts = {}, {}
        last = _LAST_FETCH_BY_SOURCE.get(source_id)
        try:
            persisted = float(stored.get(source_id)) if stored.get(source_id) is not None else None
        except (TypeError, ValueError):
            persisted = None
        if last is None or (persisted is not None and persisted > last):
            last = persisted
        if last is not None and stamp - last < interval:
            wait = max(1, int(interval - (stamp - last)))
            raise SourceRateLimited(f"Source cooldown active; retry in about {wait} seconds")

        if host and host_interval:
            last_host = _LAST_FETCH_BY_HOST.get(host)
            try:
                persisted_host = float(stored_hosts.get(host)) if stored_hosts.get(host) is not None else None
            except (TypeError, ValueError):
                persisted_host = None
            if last_host is None or (persisted_host is not None and persisted_host > last_host):
                last_host = persisted_host
            if last_host is not None and stamp - last_host < host_interval:
                wait = max(0.0, host_interval - (stamp - last_host))
                if now is not None:
                    raise SourceRateLimited(f"Host cooldown active; retry in about {wait:.1f} seconds")
                # Public providers with shared per-IP quotas require spacing across different
                # query URLs too, not merely per-feed IDs. Wait here before issuing the request.
                time.sleep(wait)
                stamp = time.time()
            _LAST_FETCH_BY_HOST[host] = stamp
            stored_hosts[host] = stamp

        _LAST_FETCH_BY_SOURCE[source_id] = stamp
        stored[source_id] = stamp
        try:
            STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
            temporary = STATE_PATH.with_suffix(STATE_PATH.suffix + ".tmp")
            temporary.write_text(json.dumps({"last_fetch_by_source": stored,
                                             "last_fetch_by_host": stored_hosts}, indent=2), encoding="utf-8")
            temporary.replace(STATE_PATH)
        except OSError:
            # A read-only/serverless runtime still keeps the in-process limiter.
            pass


def fetch_source(feed: dict[str, Any]) -> bytes:
    """Fetch one manifest entry after URL, robots, rate and response-size checks."""
    url = str(feed.get("url") or "")
    validate_public_https_url(url, resolve_dns=True)
    timeout = max(1, min(30, int(feed.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS))))
    limit = max(1024, min(MAX_RESPONSE_BYTES, int(feed.get("max_bytes", MAX_RESPONSE_BYTES))))
    if feed.get("respect_robots", True):
        parser = _robots_parser(url, timeout=timeout)
        if not parser.can_fetch(USER_AGENT, url):
            raise SourceRegistryError("robots.txt disallows this public feed for the configured user agent")
    _check_cooldown(feed)
    return _open_bytes(url, timeout=timeout, limit=limit)


def _path_value(record: dict[str, Any], dotted_path: str) -> Any:
    current: Any = record
    for part in str(dotted_path or "").split("."):
        if not part:
            continue
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return None
    return current


def _display_value(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return ", ".join(str(part).strip() for part in value if str(part).strip())[:500]
    if value is None or isinstance(value, (dict, bool)):
        return ""
    return str(value).strip()[:500]


def parse_json_entries(raw: bytes, feed: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize a public JSON feed using an explicit dotted-path field map."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise SourceRegistryError("JSON source returned invalid UTF-8 JSON") from exc
    items_path = feed.get("items_path", "items")
    rows = _path_value(data, items_path)
    if not isinstance(rows, list):
        raise SourceRegistryError(f"JSON source items_path '{items_path}' did not resolve to a list")
    fields = feed.get("field_map") or {
        "title": "title", "url": "url", "summary": "description", "published": "published"
    }
    output = []
    for row in rows[:MAX_JSON_ITEMS]:
        if not isinstance(row, dict):
            continue
        title = _path_value(row, fields.get("title", "title"))
        url = _path_value(row, fields.get("url", "url"))
        if not isinstance(title, str) or not title.strip() or not isinstance(url, str):
            continue
        if urlparse(url).scheme.lower() != "https" or not urlparse(url).hostname:
            continue
        salary = _display_value(_path_value(row, fields.get("salary", "")))
        currency = _display_value(_path_value(row, fields.get("currency", "")))
        salary_min = _path_value(row, fields.get("salary_min", ""))
        salary_max = _path_value(row, fields.get("salary_max", ""))
        period = _display_value(_path_value(row, fields.get("salary_period", "")))
        if not salary and (salary_min is not None or salary_max is not None):
            lo = _display_value(salary_min)
            hi = _display_value(salary_max)
            amount = lo if lo and lo == hi else f"{lo}-{hi}" if lo and hi else lo or hi
            salary = " ".join(p for p in (currency, amount, period) if p)
        output.append({
            "source": feed.get("name") or feed.get("id") or "Public JSON source",
            "source_category": feed.get("category", "unspecified"),
            "title": title.strip()[:300],
            "url": url.strip()[:1000],
            "summary": _display_value(_path_value(row, fields.get("summary", "description")))[:1200],
            "published": _display_value(_path_value(row, fields.get("published", "published")))[:100],
            "external_id": _display_value(_path_value(row, fields.get("id", "id")))[:200] or None,
            "location": _display_value(_path_value(row, fields.get("location", ""))) or None,
            "company": _display_value(_path_value(row, fields.get("company", ""))) or None,
            "category": _display_value(_path_value(row, fields.get("category", ""))) or None,
            "employment_type": _display_value(_path_value(row, fields.get("employment_type", ""))) or None,
            "payment_display": salary or None,
            "remote_source": bool(feed.get("remote_source", False)),
        })
    return output