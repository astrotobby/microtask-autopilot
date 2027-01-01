"""Unified credential loader for the seven earning markets and the LLM router.

Resolution order for every secret: process environment, a local ``.env`` file, then the
OS credential vault (Windows Credential Manager targets ``MicrotaskAutopilot/<platform>/<name>``).
Values are never logged, written to SQLite, or returned by HTTP endpoints. Callers that only
need presence should use ``present``.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

try:
    from microtask_monitor import secret_store
except ImportError:  # pragma: no cover
    import secret_store

ROOT = Path(__file__).resolve().parents[1]
_DOTENV_LOADED = False

# Canonical lookup: env names, then vault (platform, secret name) aliases.
SPECS: dict[str, dict[str, Any]] = {
    "make_fun": {
        "api_key": {
            "env": ("MAKEFUN_API_KEY",),
            "vault": (("make_fun", "api_key"), ("makefun", "api_key")),
        },
    },
    "dealwork": {
        "api_key": {
            "env": ("DEALWORK_AGENT_TOKEN", "DEALWORK_API_KEY"),
            "vault": (("dealwork", "api_key"), ("dealwork", "agent_token")),
        },
    },
    "superteam_earn": {
        "api_key": {
            "env": ("SUPERTEAM_EARN_API_KEY",),
            "vault": (("superteam_earn", "api_key"),),
        },
    },
    "taskmarket": {
        "api_key": {
            "env": ("TASKMARKET_API_KEY",),
            "vault": (("taskmarket", "api_key"),),
        },
    },
    "hackerone": {
        "api_username": {
            "env": ("HACKERONE_API_USERNAME",),
            "vault": (("hackerone", "api_username"),),
        },
        "api_token": {
            "env": ("HACKERONE_API_TOKEN", "HACKERONE_API"),
            "vault": (("hackerone", "api_token"), ("hackerone", "api")),
        },
    },
    "bugcrowd": {
        "api_token": {
            "env": ("BUGCROWD_API_TOKEN",),
            "vault": (("bugcrowd", "api_token"),),
        },
    },
    "immunefi": {
        "handle": {
            "env": ("IMMUNEFI_HANDLE",),
            "vault": (("immunefi", "handle"),),
        },
    },
    "github": {
        "token": {
            "env": ("GITHUB_TOKEN", "GH_TOKEN"),
            "vault": (("github", "token"),),
        },
    },
    "opentrain_ai": {
        "api_key": {
            "env": ("OPENTRAIN_API_KEY",),
            "vault": (("opentrain_ai", "api_key"),),
        },
    },
    "llm_openrouter_saved": {
        "api_key": {
            "env": ("OPENROUTER_API_KEY",),
            "vault": (("llm_openrouter_saved", "api_key"),),
        },
    },
    "llm_gemini": {
        "api_key": {
            "env": ("GEMINI_API_KEY",),
            "vault": (("llm_gemini", "api_key"),),
        },
    },
}

STORE_TARGETS = {
    ("make_fun", "api_key"): "makefun/api_key",
    ("dealwork", "api_key"): "dealwork/api_key",
    ("superteam_earn", "api_key"): "superteam_earn/api_key",
    ("taskmarket", "api_key"): "taskmarket/api_key",
    ("hackerone", "api_username"): "hackerone/api_username",
    ("hackerone", "api_token"): "hackerone/api_token",
    ("bugcrowd", "api_token"): "bugcrowd/api_token",
    ("immunefi", "handle"): "immunefi/handle",
    ("github", "token"): "github/token",
    ("llm_openrouter_saved", "api_key"): "llm_openrouter_saved/api_key",
}


def load_dotenv(paths: list[Path] | None = None) -> list[str]:
    """Load KEY=VALUE pairs from local env files. Existing process values win. Values stay in memory."""
    global _DOTENV_LOADED
    if os.environ.get("AUTOPILOT_SKIP_DOTENV") == "1":
        return []
    loaded: list[str] = []
    for path in paths or (ROOT / ".env", ROOT / ".env.local"):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            if not key or key in os.environ:
                continue
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
                value = value[1:-1]
            os.environ[key] = value
            loaded.append(key)
    _DOTENV_LOADED = True
    return loaded


def _vault(store: Any = None):
    if store is not None:
        return store
    try:
        return secret_store.default_store()
    except Exception:
        return None


def resolve(platform_id: str, name: str, store: Any = None) -> str | None:
    """Return a secret or None. Never raises for a missing vault."""
    load_dotenv()
    spec = (SPECS.get(platform_id) or {}).get(name)
    if not spec:
        return None
    for env_name in spec.get("env") or ():
        value = (os.environ.get(env_name) or "").strip()
        if value:
            return value
    vault = _vault(store)
    if vault is None:
        return None
    for vault_platform, vault_name in spec.get("vault") or ():
        try:
            value = vault.get(vault_platform, vault_name)
        except Exception:
            value = None
        if value and str(value).strip():
            return str(value).strip()
    return None


def present(platform_id: str, name: str, store: Any = None) -> bool:
    return bool(resolve(platform_id, name, store))


def store_command(platform_id: str, name: str) -> str:
    target = STORE_TARGETS.get((platform_id, name), f"{platform_id}/{name}")
    platform, secret = target.split("/", 1)
    return f"py -3 -m microtask_monitor.doctor --store {platform}/{secret}"


def llm_openrouter_key(store: Any = None) -> str | None:
    return resolve("llm_openrouter_saved", "api_key", store)


def platform_ready(platform_id: str, store: Any = None) -> dict[str, bool]:
    names = list((SPECS.get(platform_id) or {}).keys())
    return {name: present(platform_id, name, store) for name in names}
