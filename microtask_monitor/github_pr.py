"""GitHub pull-request helper. Fail-closed without credentials or permission.

This module never stores tokens. Submission stays blocked unless the caller has
already passed the permission gate, sandbox verification, and GitHub auth checks.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from typing import Any

try:
    from microtask_monitor import oss_bounty_common as common, secret_store
except ImportError:  # pragma: no cover
    import oss_bounty_common as common, secret_store


def github_auth_status() -> dict[str, Any]:
    if common.github_token_present():
        return {"ok": True, "source": "token", "reason": "A GitHub token is present"}
    gh = shutil.which("gh")
    if not gh:
        return {"ok": False, "source": None, "reason": "No GITHUB_TOKEN/GH_TOKEN and gh is not installed"}
    try:
        proc = subprocess.run([gh, "auth", "status"], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "source": "gh", "reason": secret_store.redact(exc)[:200]}
    if proc.returncode == 0:
        return {"ok": True, "source": "gh", "reason": "gh auth is present"}
    return {"ok": False, "source": "gh", "reason": "gh is installed but not authenticated"}


def submit_verified_pr(*_args: Any, verified: dict[str, Any] | None = None, **_kwargs: Any) -> dict[str, Any]:
    """Open a pull request only after sandbox PASS. Callers must still pass the permission gate."""
    if not verified or verified.get("status") != "PASS":
        return {"ok": False, "submitted": False, "reason": "Sandbox verification did not pass"}
    auth = github_auth_status()
    if not auth["ok"]:
        return {"ok": False, "submitted": False, "reason": auth["reason"], "needs_owner_setup": True}
    if os.environ.get("AUTOPILOT_ALLOW_GITHUB_PR") != "1":
        return {"ok": False, "submitted": False,
                "reason": "GitHub pull-request submission stays fail-closed until the owner sets AUTOPILOT_ALLOW_GITHUB_PR=1 and the platform permission gate allows it"}
    return {"ok": False, "submitted": False,
            "reason": "Automatic GitHub pull-request submission is not enabled for the current platform permission record"}
