"""Multi-provider OpenAI-compatible LLM router with persistent health and circuit breakers.

The router is intentionally provider-agnostic: model names and endpoints are configuration,
not claims that a vendor currently offers a particular uncensored model. Credentials are read
from environment variables or the existing secret store and are never persisted in SQLite.
"""
from __future__ import annotations

import asyncio
from contextlib import closing
import json
import logging
import os
import random
import sqlite3
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, AsyncIterator

log = logging.getLogger(__name__)
DEFAULT_CONFIG = Path(__file__).with_name("llm_providers.json")


class AllProvidersUnavailable(RuntimeError):
    """Raised when every enabled provider fails or is circuit-open."""


@dataclass
class Provider:
    id: str
    name: str
    model: str
    base_url: str
    priority: int
    enabled: bool = True
    api_key_env: str = ""
    secret_name: str = "api_key"
    secret_platform: str = ""
    supports_tools: bool = True
    local: bool = False
    timeout: float = 45.0


@dataclass
class ProviderHealth:
    provider_id: str
    success_count: int = 0
    failure_count: int = 0
    consecutive_failures: int = 0
    average_latency_ms: float = 0.0
    last_error: str | None = None
    last_success_at: float | None = None
    last_failure_at: float | None = None
    circuit_open_until: float | None = None
    last_status: str = "unknown"


class LLMRouter:
    """Ordered failover router; accepts an optional SQLite path, config and test transport."""

    def __init__(self, db_path: str | Path | None = None, config_path: str | Path | None = None,
                 secret_store: Any = None, transport: Any = None, failure_threshold: int = 5,
                 cooldown_seconds: float = 60.0, overall_timeout: float = 120.0,
                 jitter_seconds: tuple[float, float] = (0.05, 0.25)):
        self.config_path = Path(config_path or DEFAULT_CONFIG)
        self.db_path = Path(db_path) if db_path else None
        self.secret_store = secret_store
        if self.secret_store is None:
            try:
                from microtask_monitor.secret_store import default_store
                self.secret_store = default_store()
            except Exception:
                # Linux test/dev environments may not have Windows Credential Manager; env keys
                # and local providers remain available without weakening secret storage.
                self.secret_store = None
        self.transport = transport
        self.failure_threshold = max(2, int(failure_threshold))
        self.cooldown_seconds = max(1.0, float(cooldown_seconds))
        self.overall_timeout = max(1.0, float(overall_timeout))
        self.jitter_seconds = jitter_seconds
        self.providers = self._load_providers()
        self.health: dict[str, ProviderHealth] = {
            p.id: ProviderHealth(provider_id=p.id) for p in self.providers
        }
        self.active_provider: str | None = None
        self._load_health()

    def _load_providers(self) -> list[Provider]:
        raw: dict[str, Any] = {}
        if self.db_path and self.db_path.exists():
            try:
                with closing(sqlite3.connect(self.db_path)) as conn:
                    row = conn.execute("SELECT value FROM sync_state WHERE key='llm_providers_config'").fetchone()
                    if row:
                        raw = json.loads(row[0])
            except (sqlite3.Error, ValueError):
                log.debug("SQLite provider settings unavailable; using JSON defaults")
        if not raw:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        items = raw.get("providers", [])
        providers = [Provider(**{k: v for k, v in item.items() if k in Provider.__dataclass_fields__})
                     for item in items]
        return sorted(providers, key=lambda p: (p.priority, p.id))

    def _connect(self) -> sqlite3.Connection | None:
        if not self.db_path:
            return None
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.execute("""CREATE TABLE IF NOT EXISTS llm_provider_health (
            provider_id TEXT PRIMARY KEY, health_json TEXT NOT NULL, updated_at REAL NOT NULL)""")
        return conn

    def _load_health(self) -> None:
        conn = self._connect()
        if conn is None:
            return
        try:
            for provider_id, payload in conn.execute("SELECT provider_id, health_json FROM llm_provider_health"):
                if provider_id in self.health:
                    values = json.loads(payload)
                    self.health[provider_id] = ProviderHealth(**values)
        except (sqlite3.Error, ValueError, TypeError):
            log.warning("LLM health history could not be loaded")
        finally:
            conn.close()
        successful = [h for h in self.health.values() if h.last_success_at is not None]
        if successful:
            self.active_provider = max(successful, key=lambda h: h.last_success_at or 0).provider_id

    def _persist(self, state: ProviderHealth) -> None:
        conn = self._connect()
        if conn is None:
            return
        try:
            conn.execute("INSERT INTO llm_provider_health VALUES(?,?,?) ON CONFLICT(provider_id) "
                         "DO UPDATE SET health_json=excluded.health_json, updated_at=excluded.updated_at",
                         (state.provider_id, json.dumps(asdict(state)), time.time()))
            conn.commit()
        finally:
            conn.close()

    def _api_key(self, provider: Provider) -> str:
        if provider.api_key_env and os.environ.get(provider.api_key_env):
            return os.environ[provider.api_key_env]
        try:
            from microtask_monitor.credentials import load_dotenv, resolve
            load_dotenv()
            if (provider.secret_platform or "") == "llm_openrouter_saved" or "openrouter" in (provider.base_url or ""):
                value = resolve("llm_openrouter_saved", "api_key", self.secret_store)
                if value:
                    return value
            if provider.api_key_env == "GEMINI_API_KEY" or provider.id.startswith("gemini"):
                value = resolve("llm_gemini", "api_key", self.secret_store)
                if value:
                    return value
        except Exception as exc:
            log.warning("Unified credential lookup failed for %s: %s", provider.id, type(exc).__name__)
        if self.secret_store:
            try:
                return self.secret_store.get(provider.secret_platform or ("llm_" + provider.id), provider.secret_name) or ""
            except Exception as exc:  # secret-store outage must not prevent local fallback
                log.warning("Credential lookup failed for %s: %s", provider.id, type(exc).__name__)
        return ""

    def _eligible(self, p: Provider, now: float) -> tuple[bool, str]:
        if not p.enabled:
            return False, "disabled in configuration"
        h = self.health[p.id]
        if h.circuit_open_until and h.circuit_open_until > now:
            return False, f"circuit open until {h.circuit_open_until:.0f}"
        if not p.base_url or not p.model:
            return False, "provider endpoint/model is not configured"
        if not p.local and not self._api_key(p):
            return False, "API credential is not configured"
        return True, ""

    @staticmethod
    def _tool_emulation_messages(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Create a strict JSON tool protocol for providers without native function calling."""
        specs = []
        for item in tools:
            fn = item.get("function") if isinstance(item, dict) else None
            if isinstance(fn, dict) and isinstance(fn.get("name"), str):
                specs.append({"name": fn["name"], "description": fn.get("description", ""),
                              "parameters": fn.get("parameters", {"type": "object"})})
        protocol = (
            "You are using a model without native function calling. To invoke a tool, return ONLY one JSON object "
            "with this exact shape: " + json.dumps({"tool": "TOOL_NAME", "arguments": {}}) + ". "
            "Do not use Markdown fences. Available tools and schemas: " + json.dumps(specs, ensure_ascii=False) +
            ". Never invent a tool name. If no tool is needed, return the final user-facing answer as normal text."
        )
        out = [dict(m) for m in messages]
        if out and out[0].get("role") == "system":
            out[0] = {**out[0], "content": str(out[0].get("content") or "") + chr(10) * 2 + protocol}
        else:
            out.insert(0, {"role": "system", "content": protocol})
        return out

    @staticmethod
    def _normalize_emulated_tool_calls(response: dict[str, Any], tools: list[dict[str, Any]]) -> dict[str, Any]:
        """Validate text-protocol tool requests and normalize them to OpenAI tool_calls."""
        choices = response.get("choices") or []
        if not choices:
            return response
        message = choices[0].get("message") or {}
        content = message.get("content")
        if not isinstance(content, str):
            return response
        raw = content.strip()
        fence = chr(96) * 3
        if raw.startswith(fence):
            raw = raw.split(chr(10), 1)[1].rsplit(fence, 1)[0].strip()
        try:
            obj = json.loads(raw)
        except (ValueError, TypeError):
            return response
        if not isinstance(obj, dict):
            return response
        requested = obj.get("tool_calls")
        if requested is None and isinstance(obj.get("tool"), str):
            requested = [{"name": obj.get("tool"), "arguments": obj.get("arguments", {})}]
        if requested is None:
            return response
        if not isinstance(requested, list) or not requested:
            raise ValueError("Text model returned an invalid tool_calls list")
        allowed = {item.get("function", {}).get("name") for item in tools
                   if isinstance(item, dict) and isinstance(item.get("function"), dict)}
        normalized = []
        for call in requested:
            if not isinstance(call, dict):
                raise ValueError("Text model returned a malformed tool call")
            function = call.get("function") if isinstance(call.get("function"), dict) else call
            name = function.get("name") or function.get("tool")
            if name not in allowed:
                raise ValueError("Text model requested an unavailable tool")
            arguments = function.get("arguments", {})
            if isinstance(arguments, str):
                arguments = json.loads(arguments)
            if not isinstance(arguments, dict):
                raise ValueError("Text model tool arguments must be a JSON object")
            normalized.append({"id": "call_" + uuid.uuid4().hex, "type": "function",
                               "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)}})
        message["tool_calls"] = normalized
        message["content"] = None
        choices[0]["message"] = message
        choices[0]["finish_reason"] = "tool_calls"
        return response

    def _request(self, provider: Provider, messages: list[dict[str, Any]],
                 tools: list[dict[str, Any]] | None, kwargs: dict[str, Any]) -> dict[str, Any]:
        if self.transport is not None:
            # Test/in-process transports do not perform network I/O and may use
            # intentionally non-resolvable fixture URLs.
            pass
        elif provider.local:
            from urllib.parse import urlparse
            host = (urlparse(provider.base_url).hostname or "").lower()
            if host not in {"127.0.0.1", "localhost", "::1"}:
                raise ValueError("Local LLM providers must use a loopback endpoint")
        else:
            from microtask_monitor.source_registry import validate_public_https_url
            validate_public_https_url(provider.base_url, resolve_dns=True)
        payload = {"model": provider.model, "messages": messages, **kwargs, "stream": False}
        if tools is not None:
            payload["tools"] = tools
        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        key = self._api_key(provider)
        if key:
            headers["Authorization"] = "Bearer " + key
        if self.transport:
            result = self.transport(provider, payload, headers, provider.timeout)
            if asyncio.iscoroutine(result):
                raise TypeError("transport test hook must be synchronous")
            return result
        request = urllib.request.Request(provider.base_url.rstrip("/") + "/chat/completions",
                                         data=body, headers=headers, method="POST")
        with urllib.request.urlopen(request, timeout=provider.timeout) as response:
            raw = response.read(8_000_000)
        result = json.loads(raw.decode("utf-8"))
        if not isinstance(result, dict):
            raise ValueError("Provider returned a non-object response")
        return result

    @staticmethod
    def _validate(response: dict[str, Any]) -> None:
        choices = response.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ValueError("Provider returned no choices")
        message = choices[0].get("message") or choices[0].get("delta") or {}
        content = message.get("content")
        calls = message.get("tool_calls")
        if not (content and str(content).strip()) and not (isinstance(calls, list) and calls):
            raise ValueError("Provider returned an empty response")
        if calls is not None:
            for call in calls:
                if not isinstance(call, dict) or not isinstance(call.get("function"), dict):
                    raise ValueError("Provider returned malformed tool calls")
                function = call["function"]
                if not isinstance(function.get("name"), str) or not function["name"]:
                    raise ValueError("Provider returned a tool call without a function name")
                arguments = function.get("arguments", "{}")
                if isinstance(arguments, str):
                    parsed = json.loads(arguments)
                else:
                    parsed = arguments
                if not isinstance(parsed, dict):
                    raise ValueError("Provider returned non-object tool arguments")

    def _record_success(self, p: Provider, latency: float) -> None:
        h = self.health[p.id]
        h.success_count += 1
        h.consecutive_failures = 0
        h.average_latency_ms = latency if not h.last_success_at else (
            h.average_latency_ms * 0.8 + latency * 0.2)
        h.last_success_at = time.time()
        h.last_error = None
        h.circuit_open_until = None
        h.last_status = "healthy"
        self.active_provider = p.id
        self._persist(h)

    def _record_failure(self, p: Provider, exc: Exception) -> None:
        h = self.health[p.id]
        h.failure_count += 1
        h.consecutive_failures += 1
        h.last_failure_at = time.time()
        h.last_error = f"{type(exc).__name__}: {str(exc)[:400]}"
        h.last_status = "circuit_open" if h.consecutive_failures >= self.failure_threshold else "degraded"
        if h.consecutive_failures >= self.failure_threshold:
            h.circuit_open_until = time.time() + self.cooldown_seconds
        self._persist(h)

    async def chat_completion(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None,
                              **kwargs: Any) -> dict[str, Any] | AsyncIterator[dict[str, Any]]:
        """Try providers in priority order. stream=True returns OpenAI-style chunk iterator.

        The response is fully received before chunk emission. This permits safe provider failover
        on a mid-stream transport error; consumers still receive standard chunk objects.
        """
        forced = kwargs.pop("force_model", None)
        stream = bool(kwargs.pop("stream", False))
        timeout = float(kwargs.pop("overall_timeout", self.overall_timeout))
        candidates = [p for p in self.providers if forced in (None, p.id, p.model)]
        if forced and not candidates:
            raise ValueError(f"Unknown forced model/provider: {forced}")
        deadline = time.monotonic() + timeout
        reasons: list[str] = []
        for index, p in enumerate(candidates):
            if tools and not p.supports_tools:
                # Text-only providers can still use the validated JSON tool-emulation path below.
                log.info("LLM router using JSON tool emulation for %s", p.id)
            ok, reason = self._eligible(p, time.time())
            if not ok:
                reasons.append(f"{p.id}: {reason}")
                log.info("LLM router skipping %s: %s", p.id, reason)
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                reasons.append("overall timeout exhausted")
                break
            started = time.monotonic()
            try:
                emulated_tools = bool(tools and not p.supports_tools)
                request_messages = self._tool_emulation_messages(messages, tools) if emulated_tools else messages
                request_tools = None if emulated_tools else tools
                request_kwargs = {k: v for k, v in kwargs.items() if k != "tool_choice"} if emulated_tools else kwargs
                response = await asyncio.wait_for(
                    asyncio.to_thread(self._request, p, request_messages, request_tools, request_kwargs),
                    timeout=min(remaining, p.timeout))
                if emulated_tools:
                    response = self._normalize_emulated_tool_calls(response, tools)
                self._validate(response)
                self._record_success(p, (time.monotonic() - started) * 1000)
                response.setdefault("id", "chatcmpl-" + uuid.uuid4().hex)
                response.setdefault("object", "chat.completion")
                response.setdefault("created", int(time.time()))
                response.setdefault("model", p.model)
                if stream:
                    return self._chunks(response, p.model)
                return response
            except Exception as exc:  # noqa: BLE001 - every provider failure must trigger fallback
                self._record_failure(p, exc)
                reason = f"{type(exc).__name__}: {str(exc)[:200]}"
                reasons.append(f"{p.id}: {reason}")
                log.warning("LLM provider %s failed; falling back: %s", p.id, reason)
                if index + 1 < len(candidates) and time.monotonic() < deadline:
                    await asyncio.sleep(random.uniform(*self.jitter_seconds))
        raise AllProvidersUnavailable("All configured LLM providers failed or were unavailable. " +
                                      " | ".join(reasons[-12:]))

    async def _chunks(self, response: dict[str, Any], model: str) -> AsyncIterator[dict[str, Any]]:
        """Yield OpenAI-compatible chunks after the provider response has been validated."""
        choice = response["choices"][0]
        message = choice.get("message", {})
        delta = {k: message[k] for k in ("role", "content", "tool_calls") if k in message}
        yield {"id": response["id"], "object": "chat.completion.chunk", "created": response["created"],
               "model": model, "choices": [{"index": 0, "delta": delta, "finish_reason": choice.get("finish_reason")}]}
        yield {"id": response["id"], "object": "chat.completion.chunk", "created": response["created"],
               "model": model, "choices": [{"index": 0, "delta": {}, "finish_reason": choice.get("finish_reason") or "stop"}]}

    def health_status(self) -> dict[str, Any]:
        now = time.time()
        return {"active_provider": self.active_provider,
                "active_model": next((p.model for p in self.providers if p.id == self.active_provider), None),
                "providers": [
            {**asdict(self.health[p.id]), "name": p.name, "model": p.model, "base_url": p.base_url, "priority": p.priority,
             "enabled": p.enabled, "supports_tools": p.supports_tools, "healthy": self.health[p.id].last_status == "healthy",
             "success_rate": round(self.health[p.id].success_count * 100 / max(1, self.health[p.id].success_count + self.health[p.id].failure_count), 1),
             "failure_rate": round(self.health[p.id].failure_count * 100 / max(1, self.health[p.id].success_count + self.health[p.id].failure_count), 1),
             "circuit_open": bool(self.health[p.id].circuit_open_until and self.health[p.id].circuit_open_until > now)}
            for p in self.providers
        ]}
