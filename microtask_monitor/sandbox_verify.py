"""Isolated verify-before-submit loop for GitHub coding bounties.

A temporary workspace is created, the target repository is shallow-cloned, a feature
branch is created, the patch is applied, and the repository's own tests or linters run
under timeouts. Failed checks may retry a bounded self-fix through the free-first LLM
router. A pull request is never opened from this module. Temp directories are always
removed.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable

try:
    from microtask_monitor import control, oss_bounty_common as common, secret_store
except ImportError:  # pragma: no cover
    import control, oss_bounty_common as common, secret_store

Fixer = Callable[[dict[str, Any]], str]
CLONE_TIMEOUT = 60
TEST_TIMEOUT = 90
MAX_OUTPUT = 80_000
MAX_DIFF_BYTES = 200_000
MAX_RETRIES = 2
SAFE_REPO_RE = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?$")
SECRET_RE = re.compile(r"(?i)(api[_-]?key|secret|password|private key|ghp_[A-Za-z0-9]{20,}|github_pat_)")


class SandboxError(RuntimeError):
    pass


def _run(args: list[str], cwd: Path, timeout: int, env: dict[str, str] | None = None) -> dict[str, Any]:
    merged = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "PYTHONDONTWRITEBYTECODE": "1",
              "npm_config_fund": "false", "npm_config_audit": "false", **(env or {})}
    try:
        proc = subprocess.run(args, cwd=str(cwd), capture_output=True, text=True, timeout=timeout,
                              env=merged, check=False)
    except subprocess.TimeoutExpired as exc:
        return {"ok": False, "code": None, "stdout": (exc.stdout or "")[-MAX_OUTPUT:],
                "stderr": f"Timed out after {timeout}s", "timed_out": True, "cmd": args}
    except OSError as exc:
        return {"ok": False, "code": None, "stdout": "", "stderr": str(exc)[:400], "timed_out": False, "cmd": args}
    stdout = (proc.stdout or "")[-MAX_OUTPUT:]
    stderr = (proc.stderr or "")[-MAX_OUTPUT:]
    return {"ok": proc.returncode == 0, "code": proc.returncode, "stdout": stdout, "stderr": stderr,
            "timed_out": False, "cmd": args}


def detect_checks(repo: Path) -> list[list[str]]:
    checks: list[list[str]] = []
    if (repo / "pytest.ini").exists() or (repo / "pyproject.toml").exists() or (repo / "tests").is_dir():
        checks.append(["python3", "-m", "pytest", "-q"])
        checks.append(["python3", "-m", "unittest", "discover", "-q"])
    elif list(repo.glob("test_*.py")) or list(repo.glob("*_test.py")):
        checks.append(["python3", "-m", "unittest", "discover", "-q"])
    package = repo / "package.json"
    if package.exists():
        text = package.read_text(encoding="utf-8", errors="replace")
        runner = "pnpm" if (repo / "pnpm-lock.yaml").exists() else "npm"
        if '"test"' in text:
            checks.append([runner, "test", "--silent"] if runner == "npm" else [runner, "test"])
        if '"lint"' in text:
            checks.append([runner, "run", "lint"] if runner == "npm" else [runner, "lint"])
    if (repo / "go.mod").exists():
        checks.append(["go", "test", "./..."])
    if (repo / "Cargo.toml").exists():
        checks.append(["cargo", "test", "--offline"])
    if (repo / "Makefile").exists() and not checks:
        checks.append(["make", "test"])
    # Keep the first matching Python runner only: pytest if available, else unittest.
    pruned: list[list[str]] = []
    saw_python = False
    for cmd in checks:
        if cmd[:3] == ["python3", "-m", "pytest"] or cmd[:3] == ["python3", "-m", "unittest"]:
            if saw_python:
                continue
            saw_python = True
        pruned.append(cmd)
    return pruned


def _clean_diff(diff: str) -> tuple[bool, str]:
    text = diff or ""
    if not text.strip():
        return False, "The diff is empty"
    if len(text.encode("utf-8")) > MAX_DIFF_BYTES:
        return False, "The diff exceeds the size cap"
    if SECRET_RE.search(text):
        return False, "The diff contains secret-like text"
    if "GIT binary patch" in text:
        return False, "Binary patches are rejected"
    return True, "Diff is non-empty and clean"


def _apply_patch(repo: Path, patch: str) -> dict[str, Any]:
    patch_path = repo / ".autopilot-sandbox.patch"
    patch_path.write_text(patch, encoding="utf-8")
    applied = _run(["git", "apply", "--whitespace=nowarn", str(patch_path)], repo, 20)
    try:
        patch_path.unlink()
    except OSError:
        pass
    return applied


def _default_fixer(context: dict[str, Any]) -> str:
    """Ask the free-first router for a replacement unified diff. Never invent a patch locally."""
    import asyncio
    try:
        from microtask_monitor.llm_router import LLMRouter
    except ImportError:  # pragma: no cover
        from llm_router import LLMRouter
    prompt = (
        "The repository tests failed after the current patch. Return ONLY a unified diff that "
        "fixes the failure. Do not include secrets. Do not claim tests passed.\n\n"
        f"Issue:\n{context.get('issue') or ''}\n\n"
        f"Current diff:\n{context.get('diff') or ''}\n\n"
        f"Test output:\n{context.get('output') or ''}\n"
    )
    router = LLMRouter()
    result = asyncio.run(router.chat_completion([{"role": "user", "content": prompt}]))
    if isinstance(result, dict):
        choices = result.get("choices") or []
        if choices and isinstance(choices[0], dict):
            content = (choices[0].get("message") or {}).get("content")
            if isinstance(content, str) and content.strip():
                text = content.strip()
                if text.startswith("```"):
                    text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
                return text
    raise SandboxError("The free-first LLM router returned no repair patch")


def verify_before_submit(repo_url: str, patch: str, issue: str = "", *,
                         source_path: Path | str | None = None, fixer: Fixer | None = None,
                         max_retries: int = MAX_RETRIES, conn=None,
                         clone_timeout: int = CLONE_TIMEOUT, test_timeout: int = TEST_TIMEOUT) -> dict[str, Any]:
    """Clone, patch, test, optionally self-fix, and fail closed unless verification passes."""
    evidence: dict[str, Any] = {
        "status": "FAIL", "submitted": False, "attempts": [], "checks": [],
        "diff": "", "cleaned": False, "reason": "",
    }
    if conn is not None and control.zero_spend_mode(conn):
        planned = float(control.settings(conn).get("planning_cost_per_ai_run_usd") or 0)
        if planned > 0:
            evidence["reason"] = "ZERO-SPEND MODE blocks a paid self-fix run"
            return evidence
    workspace = Path(tempfile.mkdtemp(prefix="autopilot-sandbox-"))
    repo = workspace / "repo"
    try:
        if source_path:
            src = Path(source_path)
            if not src.is_dir():
                raise SandboxError("Local fixture repository is missing")
            shutil.copytree(src, repo)
        else:
            if not SAFE_REPO_RE.match(str(repo_url or "").strip()):
                raise SandboxError("Only https://github.com/<owner>/<repo> clones are allowed")
            cloned = _run(["git", "clone", "--depth", "1", "--", repo_url, str(repo)], workspace, clone_timeout)
            evidence["attempts"].append({"step": "clone", **{k: cloned[k] for k in ("ok", "code", "timed_out")}})
            if not cloned["ok"]:
                raise SandboxError(secret_store.redact(cloned["stderr"] or "Clone failed")[:300])
        branch = _run(["git", "checkout", "-b", "autopilot/verify-before-submit"], repo, 15)
        if not branch["ok"]:
            # Fixture copies may not be git repos yet.
            init = _run(["git", "init"], repo, 15)
            _run(["git", "config", "user.email", "autopilot@local"], repo, 10)
            _run(["git", "config", "user.name", "autopilot"], repo, 10)
            _run(["git", "add", "-A"], repo, 15)
            _run(["git", "commit", "-m", "sandbox baseline"], repo, 15)
            branch = _run(["git", "checkout", "-b", "autopilot/verify-before-submit"], repo, 15)
            if not init["ok"] or not branch["ok"]:
                raise SandboxError("Could not create a clean feature branch")
        current_patch = patch
        retries = max(0, min(int(max_retries), MAX_RETRIES))
        last_output = ""
        for attempt in range(retries + 1):
            _run(["git", "reset", "--hard", "HEAD"], repo, 15)
            _run(["git", "clean", "-fd"], repo, 15)
            applied = _apply_patch(repo, current_patch)
            evidence["attempts"].append({"step": "apply", "attempt": attempt, "ok": applied["ok"]})
            if not applied["ok"]:
                last_output = applied["stderr"] or applied["stdout"]
                evidence["reason"] = "Patch did not apply cleanly"
            else:
                commands = detect_checks(repo)
                if not commands:
                    evidence["reason"] = "No repository test or lint command was detected"
                    last_output = evidence["reason"]
                    break
                check_rows = []
                failed = False
                for cmd in commands:
                    result = _run(cmd, repo, test_timeout)
                    missing_pytest = (cmd[:3] == ["python3", "-m", "pytest"]
                                      and "No module named pytest" in (result["stderr"] + result["stdout"]))
                    if missing_pytest:
                        cmd = ["python3", "-m", "unittest", "discover", "-q"]
                        result = _run(cmd, repo, test_timeout)
                    check_rows.append({"cmd": cmd, "ok": result["ok"], "code": result["code"],
                                       "timed_out": result["timed_out"],
                                       "output": secret_store.redact((result["stdout"] + "\n" + result["stderr"])[-4000:])})
                    if not result["ok"]:
                        failed = True
                        last_output = check_rows[-1]["output"]
                        break
                evidence["checks"] = check_rows
                diff = _run(["git", "diff", "--", "."], repo, 15)
                evidence["diff"] = diff["stdout"]
                clean, why = _clean_diff(evidence["diff"])
                if not failed and clean:
                    evidence.update({"status": "PASS", "reason": "Repository checks passed and the diff is clean",
                                     "cleaned": True})
                    return evidence
                evidence["reason"] = why if not failed else "Repository tests or linters failed"
            if attempt >= retries:
                break
            repair = fixer or _default_fixer
            try:
                current_patch = repair({"issue": issue, "diff": evidence.get("diff") or current_patch,
                                        "output": last_output, "attempt": attempt + 1})
            except Exception as exc:
                evidence["reason"] = "Self-fix failed closed: " + secret_store.redact(exc)[:240]
                break
        evidence["status"] = "FAIL"
        evidence["submitted"] = False
        return evidence
    except Exception as exc:
        evidence["status"] = "FAIL"
        evidence["reason"] = secret_store.redact(exc)[:300]
        return evidence
    finally:
        shutil.rmtree(workspace, ignore_errors=True)
        evidence["cleaned"] = not workspace.exists()
