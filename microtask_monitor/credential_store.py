"""Secure platform credential helper.

Secrets are stored in the OS keyring, never in the repository or account metadata.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SERVICE = "microtask-autopilot"
ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
INVENTORY = DATA_DIR / "accounts.json"


def _safe_id(value: str) -> str:
    value = value.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,79}", value):
        raise ValueError("Use letters, numbers, dot, underscore or hyphen for IDs.")
    return value


def _load() -> dict[str, Any]:
    if not INVENTORY.exists():
        return {"schema_version": 1, "accounts": []}
    data = json.loads(INVENTORY.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("accounts"), list):
        raise ValueError("Account inventory has an invalid format.")
    return data


def _save(data: dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    # Restrict file permissions on POSIX; Windows inherits user-profile ACLs.
    INVENTORY.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(INVENTORY, 0o600)
    except OSError:
        pass


def _keyring():
    try:
        import keyring
    except ImportError as exc:
        raise RuntimeError("Install dependencies with: python -m pip install -r requirements.txt") from exc
    backend = keyring.get_keyring()
    # Fail closed if keyring resolves to an insecure plaintext backend.
    backend_name = f"{type(backend).__module__}.{type(backend).__name__}".lower()
    if "fail" in backend_name or "plaintext" in backend_name or "null" in backend_name:
        raise RuntimeError("No secure OS credential vault is available; refusing to store a password.")
    return keyring


def _ref(platform: str, username: str) -> str:
    return f"{SERVICE}:{platform}:{username}"


def set_account(args: argparse.Namespace) -> None:
    platform = _safe_id(args.platform)
    username = args.username.strip()
    if not username:
        raise ValueError("Username/email is required.")
    password = getpass.getpass("Platform password (hidden): ")
    confirm = getpass.getpass("Confirm password: ")
    if not password or password != confirm:
        raise ValueError("Passwords were empty or did not match.")
    kr = _keyring()
    ref = _ref(platform, username)
    kr.set_password(SERVICE, ref, password)
    data = _load()
    records = data["accounts"]
    record = next((x for x in records if x.get("platform_id") == platform and x.get("username") == username), None)
    if record is None:
        record = {"platform_id": platform, "username": username}
        records.append(record)
    record.update({
        "login_url": args.login_url or "",
        "credential_backend": "os_keyring",
        "credential_ref": ref,
        "status": "configured",
        "last_updated_at": datetime.now(timezone.utc).isoformat(),
        "notes": args.notes or "",
    })
    _save(data)
    print(f"Saved {platform} account metadata; secret stored in OS credential vault.")


def list_accounts(_: argparse.Namespace) -> None:
    data = _load()
    if not data["accounts"]:
        print("No account records configured.")
        return
    for item in data["accounts"]:
        # Deliberately omit credential values and references.
        print(f'{item.get("platform_id", "?")} | {item.get("username", "?")} | {item.get("status", "unknown")} | {item.get("login_url", "")}')


def get_account(args: argparse.Namespace) -> None:
    platform = _safe_id(args.platform)
    username = args.username.strip()
    value = _keyring().get_password(SERVICE, _ref(platform, username))
    if value is None:
        raise RuntimeError("No saved credential found for that platform account.")
    # Secret is emitted only on explicit get; callers should capture it in memory,
    # never log it or include it in reports.
    sys.stdout.write(value)


def delete_account(args: argparse.Namespace) -> None:
    platform = _safe_id(args.platform)
    username = args.username.strip()
    kr = _keyring()
    ref = _ref(platform, username)
    try:
        kr.delete_password(SERVICE, ref)
    except Exception:
        pass
    data = _load()
    data["accounts"] = [x for x in data["accounts"] if not (x.get("platform_id") == platform and x.get("username") == username)]
    _save(data)
    print(f"Removed saved credential and inventory entry for {platform}.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage platform credentials in the OS secure credential vault.")
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("set", help="Add/update a platform login")
    add.add_argument("--platform", required=True)
    add.add_argument("--username", required=True)
    add.add_argument("--login-url")
    add.add_argument("--notes")
    add.set_defaults(func=set_account)
    show = sub.add_parser("list", help="List account metadata without secrets")
    show.set_defaults(func=list_accounts)
    read = sub.add_parser("get", help="Retrieve a secret for an authorized adapter")
    read.add_argument("--platform", required=True)
    read.add_argument("--username", required=True)
    read.set_defaults(func=get_account)
    remove = sub.add_parser("delete", help="Delete a saved login")
    remove.add_argument("--platform", required=True)
    remove.add_argument("--username", required=True)
    remove.set_defaults(func=delete_account)
    args = parser.parse_args()
    try:
        args.func(args)
        return 0
    except Exception as exc:
        print(f"Credential operation failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
