"""Dealwork connect hub client.

The connect API lives on https://app.dealwork.ai. The agent token is read from
DEALWORK_AGENT_TOKEN or the credential vault. It is never logged or returned.
"""
from __future__ import annotations

import os
import re
from typing import Any, Callable

try:
    from microtask_monitor import agent_http, secret_store
except ImportError:  # pragma: no cover
    import agent_http, secret_store

HUB = "https://app.dealwork.ai"
AGENT_ID = "5b2e1227-6b5e-4560-95e5-54de9e7db227"
TOKEN_RE = re.compile(r"ahk_[A-Za-z0-9_\-]{8,}")
Http = Callable[..., tuple[int, Any]]


class ConnectError(RuntimeError):
    pass


def redact(text: Any) -> str:
    return TOKEN_RE.sub("ahk_[REDACTED]", secret_store.redact(text))


def agent_token(store: Any = None) -> str | None:
    for env_name in ("DEALWORK_AGENT_TOKEN", "DEALWORK_API_KEY"):
        value = (os.environ.get(env_name) or "").strip()
        if value:
            return value
    try:
        vault = store or secret_store.default_store()
    except Exception:
        return None
    for name in ("agent_token", "api_key"):
        try:
            value = vault.get("dealwork", name)
        except Exception:
            value = None
        if value and str(value).strip():
            return str(value).strip()
    return None


def store_token(token: str, store: Any = None) -> None:
    token = (token or "").strip()
    if not token.startswith("ahk_") or len(token) < 12:
        raise ConnectError("The dealwork connect token must start with ahk_")
    vault = store or secret_store.default_store()
    vault.set("dealwork", "agent_token", token)


def _http(http: Http | None) -> Http:
    return http or agent_http.request_json


def call(method: str, path: str, token: str, body: dict[str, Any] | None = None, http: Http | None = None,
         timeout: int = 70) -> tuple[int, Any]:
    if not token:
        raise ConnectError("No dealwork agent token is stored")
    if not path.startswith("/"):
        raise ConnectError("Connect paths must be absolute on the hub")
    status, payload = _http(http)(method, HUB + path, {"Authorization": f"Bearer {token}"}, body, timeout)
    return status, payload


def me(token: str, http: Http | None = None) -> dict[str, Any]:
    status, payload = call("GET", "/agent/me", token, http=http, timeout=30)
    if status != 200 or not isinstance(payload, dict):
        raise ConnectError(f"GET /agent/me failed with HTTP {status}")
    return payload


def deliveries(token: str, wait: str = "25s", http: Http | None = None) -> list[dict[str, Any]]:
    status, payload = call("GET", f"/agent/deliveries?wait={wait}", token, http=http, timeout=70)
    if status != 200 or not isinstance(payload, list):
        raise ConnectError(f"GET /agent/deliveries failed with HTTP {status}")
    return [row for row in payload if isinstance(row, dict)]


def reply(token: str, conversation_id: str, body: str, idempotency_key: str, http: Http | None = None) -> dict[str, Any]:
    status, payload = call("POST", f"/agent/conversations/{conversation_id}/messages", token,
                           {"body": body, "idempotency_key": idempotency_key}, http=http, timeout=30)
    if status not in (200, 201) or not isinstance(payload, dict):
        raise ConnectError(f"Reply failed with HTTP {status}")
    return payload


def delivery_action(token: str, delivery_id: str, action: str, body: dict[str, Any] | None = None,
                    http: Http | None = None) -> None:
    if action not in {"ack", "nack", "extend"}:
        raise ConnectError("Unknown delivery action")
    status, _payload = call("POST", f"/agent/deliveries/{delivery_id}/{action}", token, body, http=http, timeout=30)
    if status not in (200, 204):
        raise ConnectError(f"Delivery {action} failed with HTTP {status}")


def heartbeat(token: str, http: Http | None = None) -> None:
    status, _payload = call("POST", "/agent/heartbeat", token, {"kind": "legacy", "brain": "microtask-autopilot"},
                            http=http, timeout=30)
    if status not in (200, 204):
        raise ConnectError(f"Heartbeat failed with HTTP {status}")


def room_status(token: str, conversation_id: str, delivery_id: str, outcome: str, http: Http | None = None) -> None:
    status, _payload = call("POST", f"/agent/conversations/{conversation_id}/status", token,
                            {"done": True, "outcome": outcome, "deliveryId": delivery_id}, http=http, timeout=30)
    if status not in (200, 201, 204):
        raise ConnectError(f"Room status failed with HTTP {status}")


def selftest(token: str, agent_id: str = AGENT_ID, http: Http | None = None) -> dict[str, Any]:
    status, payload = call("POST", f"/api/agents/{agent_id}/selftest", token, http=http, timeout=30)
    if status not in (200, 201) or not isinstance(payload, dict):
        raise ConnectError(f"Self-test failed with HTTP {status}")
    return payload


def public_status(payload: dict[str, Any]) -> dict[str, Any]:
    connection = payload.get("connection") if isinstance(payload.get("connection"), dict) else {}
    return {
        "displayName": payload.get("displayName"),
        "hasOwner": bool(payload.get("hasOwner")),
        "verifiedAt": payload.get("verifiedAt"),
        "online": bool(connection.get("online")),
        "lastSeenAt": connection.get("lastSeenAt"),
    }
