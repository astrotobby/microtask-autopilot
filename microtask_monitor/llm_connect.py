"""Store hosted LLM provider keys in the existing OS-protected credential vault.

Usage: py -3 -m microtask_monitor.llm_connect deepseek_v41_flash_uncensored
The key is entered with a hidden prompt and never printed or written to config/SQLite.
"""
from __future__ import annotations

import getpass
import json
import sys
from pathlib import Path
from typing import Any

from microtask_monitor import secret_store
from microtask_monitor.llm_router import DEFAULT_CONFIG


def store_provider_key(provider_id: str, value: str, store: Any = None) -> str:
    config = json.loads(Path(DEFAULT_CONFIG).read_text(encoding="utf-8"))
    providers = {p["id"]: p for p in config.get("providers", [])}
    provider = providers.get(provider_id)
    if not provider or provider.get("local") or not provider.get("api_key_env"):
        raise ValueError("Choose a configured hosted provider ID.")
    if not value.strip():
        raise ValueError("API key is empty.")
    store = store or secret_store.default_store()
    vault_id = provider.get("secret_platform") or ("llm_" + provider_id)
    store.set(vault_id, "api_key", value.strip())
    return secret_store.target(vault_id, "api_key")


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("Usage: py -3 -m microtask_monitor.llm_connect <provider_id>")
        print("Provider IDs:")
        for item in config.get("providers", []):
            if not item.get("local") and item.get("api_key_env"):
                print("  " + item["id"])
        return 2
    try:
        value = getpass.getpass("Provider API key (hidden): ")
        target = store_provider_key(args[0], value)
    except (ValueError, secret_store.SecretStoreUnavailable) as exc:
        print(f"Nothing stored: {exc}")
        return 1
    print(f"Stored securely in Windows Credential Manager as {target}. The key was not displayed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
