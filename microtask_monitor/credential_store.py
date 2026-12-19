"""Secure local platform account credential helper.

Passwords are stored in this Windows user's Credential Manager. The account inventory
contains only username/login metadata and an opaque reference, never the password.
The agent must still pass the platform's policy gate before using any account session.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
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


class _WindowsCredentialAdapter:
    """Keyring-compatible facade over the project's existing Windows Credential Manager store."""

    def __init__(self, backend):
        self.backend = backend

    @staticmethod
    def _parts(service: str, ref: str) -> tuple[str, str]:
        prefix = SERVICE + ":"
        if service != SERVICE or not ref.startswith(prefix):
            raise ValueError("Invalid credential reference.")
        remainder = ref[len(prefix):]
        platform, sep, username = remainder.partition(":")
        if not sep or not username:
            raise ValueError("Invalid credential reference.")
        platform = _safe_id(platform)
        # Username stays in account metadata; the vault target is opaque and does not expose it.
        digest = hashlib.sha256(username.casefold().encode("utf-8")).hexdigest()[:20]
        vault_platform = re.sub(r"[^a-z0-9_]", "_", platform)
        return vault_platform, f"account_{digest}_password"

    def set_password(self, service: str, ref: str, password: str) -> None:
        platform, name = self._parts(service, ref)
        self.backend.set(platform, name, password)

    def get_password(self, service: str, ref: str) -> str | None:
        platform, name = self._parts(service, ref)
        return self.backend.get(platform, name)

    def delete_password(self, service: str, ref: str) -> None:
        platform, name = self._parts(service, ref)
        self.backend.delete(platform, name)


def _keyring():
    """Return the native Windows vault adapter; never fall back to plaintext files or packages."""
    if os.name != "nt":
        raise RuntimeError("Platform passwords are stored only in this Windows user's Credential Manager.")
    try:
        from microtask_monitor import secret_store
    except ImportError:  # pragma: no cover
        import secret_store
    try:
        backend = secret_store.WindowsCredentialStore()
    except Exception as exc:
        raise RuntimeError(f"Windows Credential Manager is unavailable; refusing to store a password: {exc}") from exc
    return _WindowsCredentialAdapter(backend)


def _ref(platform: str, username: str) -> str:
    return f"{SERVICE}:{platform}:{username}"


def list_account_records() -> list[dict[str, Any]]:
    """Return account metadata only; secret values are never included."""
    return list(_load()["accounts"])


def set_account_values(platform: str, username: str, password: str, *,
                       login_url: str = "", notes: str = "") -> dict[str, Any]:
    """Store one account password in Credential Manager and safe metadata on disk."""
    platform = _safe_id(platform)
    username = str(username or "").strip()
    password = str(password or "")
    if not username:
        raise ValueError("Username/email is required.")
    if not password:
        raise ValueError("Password cannot be empty.")
    if login_url and not str(login_url).startswith("https://"):
        raise ValueError("Login URL must use HTTPS.")
    kr = _keyring()
    ref = _ref(platform, username)
    data = _load()
    records = data["accounts"]
    record = next((x for x in records if x.get("platform_id") == platform and x.get("username") == username), None)
    if record is None:
        record = {"platform_id": platform, "username": username}
        records.append(record)
    old_record = dict(record)
    record.update({
        "login_url": str(login_url or ""),
        "credential_backend": "windows_credential_manager",
        "credential_ref": ref,
        "status": "configured",
        "last_updated_at": datetime.now(timezone.utc).isoformat(),
        "notes": str(notes or ""),
    })
    previous_secret = kr.get_password(SERVICE, ref)
    kr.set_password(SERVICE, ref, password)
    try:
        _save(data)
    except Exception:
        if previous_secret is not None:
            kr.set_password(SERVICE, ref, previous_secret)
        else:
            kr.delete_password(SERVICE, ref)
        if old_record:
            record.clear()
            record.update(old_record)
        raise
    return {k: record.get(k) for k in ("platform_id", "username", "login_url", "status", "last_updated_at")}


def get_account_secret(platform: str, username: str, *, action: str, user_authorized: bool) -> str | None:
    """Retrieve a password only after the platform's action policy and user authorization both pass.

    There is deliberately no un-gated password getter. Website passwords are not API tokens,
    and being present in Windows Credential Manager does not authorize an adapter to log in.
    """
    platform = _safe_id(platform)
    username = str(username or "").strip()
    if not username:
        return None
    try:
        from microtask_monitor import policy
    except ImportError:  # pragma: no cover
        import policy
    decision = policy.check_action(platform, action, user_authorized=user_authorized)
    if not decision.allowed:
        raise PermissionError(f"Credential retrieval blocked for {platform}: {decision.reason}")
    return _keyring().get_password(SERVICE, _ref(platform, username))


def delete_account_values(platform: str, username: str) -> bool:
    platform = _safe_id(platform)
    username = str(username or "").strip()
    if not username:
        raise ValueError("Username/email is required.")
    kr = _keyring()
    ref = _ref(platform, username)
    kr.delete_password(SERVICE, ref)
    data = _load()
    before = len(data["accounts"])
    data["accounts"] = [x for x in data["accounts"] if not (x.get("platform_id") == platform and x.get("username") == username)]
    _save(data)
    return len(data["accounts"]) != before


def set_account(args: argparse.Namespace) -> None:
    platform = _safe_id(args.platform)
    username = args.username.strip()
    password = getpass.getpass("Platform password (hidden): ")
    confirm = getpass.getpass("Confirm password: ")
    if not password or password != confirm:
        raise ValueError("Passwords were empty or did not match.")
    set_account_values(platform, username, password, login_url=args.login_url or "", notes=args.notes or "")
    print(f"Saved {platform} account metadata; password stored in Windows Credential Manager.")


def list_accounts(_: argparse.Namespace) -> None:
    data = _load()
    if not data["accounts"]:
        print("No account records configured.")
        return
    for item in data["accounts"]:
        # Deliberately omit credential values and references.
        print(f'{item.get("platform_id", "?")} | {item.get("username", "?")} | {item.get("status", "unknown")} | {item.get("login_url", "")}')


def delete_account(args: argparse.Namespace) -> None:
    removed = delete_account_values(args.platform, args.username)
    print("Removed saved credential and inventory entry." if removed else "No account metadata was recorded; any matching vault entry was cleared.")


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
