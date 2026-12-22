"""Specialist workers and AI tool runners for the execution engine.

Two kinds of worker:
* deterministic local workers (no AI): ``DataWorker`` applies a spec you supply to CSV data;
* agent workers (software, writing, evaluation, content, automation): use Claude Code, Codex CLI or OpenCode
  inside the isolated workspace, with an optional loopback-only Qwen API fallback that has workspace-scoped file tools.

Agent workers are only ever started when AI help is recorded as permitted for the task AND you approved that run.
Nothing here contacts a work platform. The Qwen adapter only connects to a validated loopback model endpoint.
"""
from __future__ import annotations

import csv
import asyncio
import hashlib
import io
import json
import logging
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


class WorkerError(RuntimeError):
    pass


class Stopped(Exception):
    """Raised when you paused or cancelled a running job."""


@dataclass
class RunResult:
    returncode: int
    output: str


# ------------------------------------------------------------------------------------------- runners
def _clean_env() -> dict[str, str]:
    drop = re.compile(r"(GITHUB|GH)_TOKEN|PASSWORD|SECRET|COOKIE|SESSION_TOKEN", re.I)
    # Variables of a Claude Code session that launched this process must not leak into the child tool,
    # or it behaves as a nested session of the parent instead of using your own sign-in.
    session = re.compile(r"^(CLAUDECODE|CLAUDE_CODE_[A-Z_]+|CLAUDE_PID|CLAUDE_AGENT_SDK_[A-Z_]+|CLAUDE_EFFORT|CLAUDE_PREVIEW_[A-Z_]+)$")
    return {k: v for k, v in os.environ.items() if not drop.search(k) and not session.match(k)}


def claude_env(env: dict[str, str]) -> dict[str, str]:
    """Claude Code only works against Anthropic. A machine-wide ANTHROPIC_BASE_URL that points elsewhere (e.g. a Gemini
    endpoint) would make every run fail, so for the Claude runner such overrides are dropped and your own Claude sign-in is used."""
    base = env.get("ANTHROPIC_BASE_URL", "")
    m = re.match(r"^[a-z]+://([^/:?#]+)", base.strip().lower())
    host = m.group(1) if m else ""
    if base and not (host == "anthropic.com" or host.endswith(".anthropic.com")):
        env = {k: v for k, v in env.items() if k not in ("ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_MODEL")}
    model = env.get("ANTHROPIC_MODEL", "").strip().lower()
    if model and not re.match(r"^(claude|opus|sonnet|haiku|fable|default|best)", model):     # e.g. gemini-2.5-flash
        env = {k: v for k, v in env.items() if k != "ANTHROPIC_MODEL"}
    return env


CLAUDE_TOOLS = ["Read", "Write", "Edit", "Glob", "Grep", "Bash(python:*)", "Bash(py:*)", "Bash(node:*)", "Bash(npm test:*)"]

RUNNER_KINDS = ("claude", "codex", "opencode")
OPENCODE_MODEL_DEFAULT = "opencode/deepseek-v4.1-flash-free"
OPENCODE_TASK_FILE = ".opencode-task.md"
# The workspace-local policy is loaded last, so it overrides any config found in an ancestor directory.
# Everything is denied unless listed: files only inside the job workspace, no web, no browser, no questions.
# The narrow shell prefixes mirror what the Claude runner already allows (python/py/node and npm test).
OPENCODE_PERMISSIONS = [
    {"action": "*", "resource": "*", "effect": "deny"},
    {"action": "read", "resource": "*", "effect": "allow"},
    {"action": "edit", "resource": "*", "effect": "allow"},
    {"action": "glob", "resource": "*", "effect": "allow"},
    {"action": "grep", "resource": "*", "effect": "allow"},
    {"action": "shell", "resource": "python *", "effect": "allow"},
    {"action": "shell", "resource": "py *", "effect": "allow"},
    {"action": "shell", "resource": "node *", "effect": "allow"},
    {"action": "shell", "resource": "npm test *", "effect": "allow"},
    {"action": "read", "resource": "*.env", "effect": "deny"},
    {"action": "read", "resource": "*.env.*", "effect": "deny"},
]


def opencode_executable() -> str | None:
    """Find the OpenCode CLI. Only an explicit path or the app's own install folder is used; nothing is guessed."""
    override = os.environ.get("AUTOPILOT_OPENCODE_BIN", "").strip()
    if override and Path(override).is_file():
        return override
    exe = shutil.which("opencode")
    if exe:
        return exe
    appdata = os.environ.get("APPDATA")
    roots = [Path(appdata) / "ai.opencode.desktop" / "cli"] if appdata else []
    found: list[Path] = []
    for root in roots:
        try:
            if root.is_dir():
                found += [p for p in root.glob("*/opencode-cli.exe") if p.is_file()]
        except OSError:
            continue
    if not found:
        return None
    found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return str(found[0])


def _end(proc: subprocess.Popen) -> None:
    """Stop a runner and its children, so a timed-out or cancelled job leaves no process behind."""
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, check=False)
        except OSError:
            pass
    else:
        proc.kill()
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            pass


class CliRunner:
    """Runs a local AI CLI non-interactively inside a workspace. Claude/Codex get the prompt on stdin; OpenCode reads it from a file in the workspace."""

    def __init__(self, kind: str, executable: str, model: str | None = None):
        self.kind, self.executable = kind, executable
        self.name = kind
        self.model = model or os.environ.get("AUTOPILOT_OPENCODE_MODEL", "").strip() or OPENCODE_MODEL_DEFAULT

    def command(self, cwd: Path) -> list[str]:
        if self.kind == "claude":
            return [self.executable, "-p", "--permission-mode", "acceptEdits", "--output-format", "text", "--allowedTools", *CLAUDE_TOOLS]
        if self.kind == "opencode":
            # --standalone keeps the run out of the shared app server; --archived keeps it out of session lists;
            # --auto only approves what the workspace policy does not deny.
            return [self.executable, "run", "--standalone", "--archived", "--auto", "--model", self.model]
        return [self.executable, "exec", "--sandbox", "workspace-write", "--skip-git-repo-check", "-C", str(cwd), "-"]

    def _prepare_opencode(self, prompt: str, cwd: Path) -> str:
        if os.environ.get("AUTOPILOT_ALLOW_PAID_RUNNER") != "1" and not self.model.rsplit("/", 1)[-1].endswith("-free"):
            raise WorkerError(f"The OpenCode runner is limited to free models; '{self.model}' is not one. Set AUTOPILOT_ALLOW_PAID_RUNNER=1 to opt in to paid usage.")
        policy = cwd / ".opencode" / "opencode.json"
        policy.parent.mkdir(parents=True, exist_ok=True)
        policy.write_text(json.dumps({"$schema": "https://opencode.ai/config.json", "permissions": OPENCODE_PERMISSIONS}, indent=2), encoding="utf-8")
        (cwd / OPENCODE_TASK_FILE).write_text(prompt, encoding="utf-8")
        return (f"Read the file {OPENCODE_TASK_FILE} in this workspace and carry out its instructions exactly. It contains your role, "
                f"the rules and the real task. Work only inside this workspace; put every deliverable in output/.")

    def run(self, prompt: str, cwd: Path, timeout: int, should_stop: Callable[[], str | None], log: Callable[[str], None]) -> RunResult:
        cwd = Path(cwd)
        args = self.command(cwd)
        if self.kind == "opencode":
            args.append(self._prepare_opencode(prompt, cwd))
        proc = subprocess.Popen(args, cwd=str(cwd), stdin=subprocess.PIPE if self.kind != "opencode" else subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env=claude_env(_clean_env()) if self.kind == "claude" else _clean_env(),
                                text=True, encoding="utf-8", errors="replace")
        if self.kind != "opencode":
            try:
                proc.stdin.write(prompt)
                proc.stdin.close()
            except OSError:
                pass
        chunks: list[str] = []
        import threading
        reader = threading.Thread(target=lambda: chunks.extend(iter(proc.stdout.readline, "")), daemon=True)
        reader.start()
        started = time.monotonic()
        while proc.poll() is None:
            if time.monotonic() - started > timeout:
                _end(proc)
                raise WorkerError(f"The {self.kind} run exceeded the {timeout}s time limit and was stopped")
            why = should_stop()
            if why:
                _end(proc)
                raise Stopped(why)
            time.sleep(1.0)
        reader.join(5)
        return RunResult(proc.returncode, "".join(chunks))


def opencode_model() -> str:
    """Resolve the free-first model without inheriting a paid global OpenCode selection."""
    override = os.environ.get("AUTOPILOT_OPENCODE_MODEL", "").strip()
    if override:
        model = override
    else:
        model = ""
        try:
            home = Path.home()
        except (RuntimeError, OSError):
            home = Path(os.environ.get("USERPROFILE") or os.environ.get("HOME") or Path.cwd())
        config_override = os.environ.get("OPENCODE_CONFIG", "").strip()
        config_path = Path(config_override) if config_override else home / ".config" / "opencode" / "opencode.json"
        try:
            config = json.loads(config_path.read_text(encoding="utf-8-sig"))
            if isinstance(config, dict) and isinstance(config.get("model"), str):
                model = config["model"].strip()
        except (OSError, ValueError, TypeError):
            pass
        model = model or OPENCODE_MODEL_DEFAULT
    if os.environ.get("AUTOPILOT_ALLOW_PAID_RUNNER") != "1" and not model.rsplit("/", 1)[-1].endswith("-free"):
        return OPENCODE_MODEL_DEFAULT
    return model



class LocalQwenRunner:
    """Loopback-only OpenAI-compatible Qwen runner with workspace-scoped file tools.

    It can inspect task inputs and write deliverables, but it cannot run shell commands,
    access the public network, or write outside output/.
    """

    name = "local-qwen"
    kind = "qwen"

    TOOL_DEFINITIONS = [
        {"type": "function", "function": {
            "name": "list_files", "description": "List workspace files, optionally under a relative directory.",
            "parameters": {"type": "object", "properties": {"path": {"type": "string", "default": "."}},
                           "required": [], "additionalProperties": False}}},
        {"type": "function", "function": {
            "name": "read_file", "description": "Read a UTF-8 text file in the workspace (never secrets or environment files).",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                           "required": ["path"], "additionalProperties": False}}},
        {"type": "function", "function": {
            "name": "write_output", "description": "Write a UTF-8 deliverable under output/. Path is relative to output/.",
            "parameters": {"type": "object", "properties": {
                "path": {"type": "string"}, "content": {"type": "string"}},
                "required": ["path", "content"], "additionalProperties": False}}},
    ]

    def __init__(self, base_url: str, api_key: str, model: str, max_tokens: int = 768):
        parsed = urllib.parse.urlsplit(base_url.strip())
        if (parsed.scheme not in {"http", "https"} or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or parsed.path.rstrip("/") != "/v1"):
            raise ValueError("Local Qwen must use a loopback-only /v1 endpoint.")
        if not api_key.strip() or not model.strip():
            raise ValueError("Local Qwen API key and model are required.")
        self.endpoint = base_url.rstrip("/") + "/chat/completions"
        self.api_key, self.model = api_key.strip(), model.strip()
        self.max_tokens = max(128, min(int(max_tokens), 2048))

    @classmethod
    def from_environment(cls):
        base_url = os.environ.get("AUTOPILOT_LLAMACPP_URL", "").strip()
        api_key = os.environ.get("AUTOPILOT_LLAMACPP_API_KEY") or os.environ.get("QWEN_LOCAL_API_KEY", "")
        model = os.environ.get("AUTOPILOT_LLAMACPP_MODEL", "qwen3-0.6b")
        if not base_url or not api_key:
            return None
        try:
            return cls(base_url, api_key, model,
                       int(os.environ.get("AUTOPILOT_LOCAL_QWEN_MAX_TOKENS", "768")))
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _inside(base: Path, relative: str) -> Path:
        raw = str(relative or "").strip().replace("\\", "/")
        if not raw or raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
            raise ValueError("Use a non-empty relative workspace path.")
        parts = [part for part in raw.split("/") if part not in ("", ".")]
        if any(part == ".." for part in parts):
            raise ValueError("Parent-directory traversal is not allowed.")
        candidate = (base / Path(*parts)).resolve()
        if candidate != base and base not in candidate.parents:
            raise ValueError("Path escapes the assignment workspace.")
        return candidate

    @staticmethod
    def _is_secret_path(path: Path) -> bool:
        return any(part.lower() in {".git", ".opencode", "__pycache__"} or
                   part.lower() == ".env" or part.lower().startswith(".env.")
                   for part in path.parts)

    def _execute_tool(self, name: str, args: dict[str, Any], cwd: Path) -> dict[str, Any]:
        base = Path(cwd).resolve()
        if name == "list_files":
            relative = args.get("path", ".")
            folder = base if relative == "." else self._inside(base, relative)
            if self._is_secret_path(folder) or not folder.is_dir():
                raise ValueError("Directory is unavailable.")
            found = []
            for item in sorted(folder.rglob("*")):
                if len(found) >= 200:
                    break
                if item.is_file() and not item.is_symlink() and not self._is_secret_path(item):
                    found.append(item.relative_to(base).as_posix())
            return {"files": found, "truncated": len(found) >= 200}

        if name == "read_file":
            target = self._inside(base, args.get("path", ""))
            if self._is_secret_path(target) or target.is_symlink() or not target.is_file():
                raise ValueError("File is unavailable.")
            if target.stat().st_size > 1_000_000:
                raise ValueError("File exceeds the 1 MB read limit.")
            return {"path": target.relative_to(base).as_posix(),
                    "content": target.read_text(encoding="utf-8", errors="replace")}

        if name == "write_output":
            relative = str(args.get("path", "")).strip().replace("\\", "/")
            if relative.startswith("output/"):
                relative = relative[len("output/"):]
            output = base / "output"
            if output.is_symlink():
                raise ValueError("Output directory symlinks are not allowed.")
            output.mkdir(parents=True, exist_ok=True)
            output_base = output.resolve()
            target = self._inside(output_base, relative)
            if target == output_base or target.is_symlink():
                raise ValueError("Choose a new file path inside output/.")
            content = args.get("content")
            if not isinstance(content, str) or len(content.encode("utf-8")) > 1_000_000:
                raise ValueError("Output content must be text no larger than 1 MB.")
            target.parent.mkdir(parents=True, exist_ok=True)
            if output_base not in target.parent.resolve().parents and target.parent.resolve() != output_base:
                raise ValueError("Output path escapes output/.")
            target.write_text(content, encoding="utf-8")
            return {"written": target.relative_to(output_base).as_posix(),
                    "bytes": len(content.encode("utf-8"))}

        raise ValueError("Unknown tool.")

    def _chat(self, messages: list[dict[str, Any]], timeout: float) -> dict[str, Any]:
        body = json.dumps({
            "model": self.model, "messages": messages, "tools": self.TOOL_DEFINITIONS,
            "tool_choice": "auto", "temperature": 0.2, "max_tokens": self.max_tokens,
        }).encode("utf-8")
        request = urllib.request.Request(
            self.endpoint, data=body, method="POST",
            headers={"Authorization": f"Bearer {self.api_key}",
                     "Content-Type": "application/json", "Accept": "application/json"})
        with urllib.request.urlopen(request, timeout=max(1.0, timeout)) as response:
            payload = response.read(2_000_000)
        result = json.loads(payload.decode("utf-8"))
        if not isinstance(result, dict) or not result.get("choices"):
            raise WorkerError("Local Qwen returned an invalid chat-completions response.")
        return result

    def run(self, prompt: str, cwd: Path, timeout: int,
            should_stop: Callable[[], str | None], log: Callable[[str], None]) -> RunResult:
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": (
                "You are a workspace-only task worker. Read the task instructions and input files. "
                "Use list_files and read_file to inspect them, then write every final deliverable with write_output. "
                "You have no shell or network tools. Never claim a test was run. Keep file output accurate and complete."
            )},
            {"role": "user", "content": prompt},
        ]
        started = time.monotonic()
        transcript: list[str] = []
        tool_count = 0
        for turn in range(10):
            why = should_stop()
            if why:
                raise Stopped(why)
            remaining = timeout - (time.monotonic() - started)
            if remaining <= 0:
                raise WorkerError("Local Qwen exceeded the assignment time limit.")
            try:
                response = self._chat(messages, min(45.0, remaining))
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
                raise WorkerError(f"Local Qwen API request failed: {type(exc).__name__}: {str(exc)[:200]}") from exc
            message = response["choices"][0].get("message") or {}
            calls = message.get("tool_calls") or []
            content = message.get("content")
            if content:
                transcript.append(str(content))
            if calls:
                messages.append({"role": "assistant", "content": content, "tool_calls": calls})
                for call in calls:
                    tool_count += 1
                    if tool_count > 16:
                        raise WorkerError("Local Qwen exceeded the 16-tool-call limit.")
                    call_id = call.get("id", f"qwen-tool-{tool_count}")
                    function = call.get("function") or {}
                    try:
                        arguments = function.get("arguments", "{}")
                        if isinstance(arguments, str):
                            arguments = json.loads(arguments)
                        if not isinstance(arguments, dict):
                            raise ValueError("Tool arguments must be a JSON object.")
                        result = self._execute_tool(function.get("name", ""), arguments, Path(cwd))
                        tool_result = {"ok": True, **result}
                    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
                        tool_result = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
                    messages.append({"role": "tool", "tool_call_id": call_id,
                                     "content": json.dumps(tool_result, ensure_ascii=False)})
                    log(f"Local Qwen tool: {function.get('name', 'unknown')} ({'ok' if tool_result.get('ok') else 'blocked/error'}).")
                continue
            output = Path(cwd) / "output"
            if output.is_dir() and any(p.is_file() and not p.is_symlink() for p in output.rglob("*")):
                return RunResult(0, "\n".join(transcript)[-200000:])
            messages.extend([
                {"role": "assistant", "content": content or ""},
                {"role": "user", "content": "Create the requested final deliverable now. Use write_output to save it under output/."},
            ])
        return RunResult(1, "\n".join(transcript)[-200000:] or "Local Qwen did not create a deliverable.")


class HybridRunner:
    """Execute with the free local model first; use paid providers only after explicit opt-in."""

    name = "hybrid"

    def __init__(self, runners: list[Any]):
        if not runners:
            raise ValueError("HybridRunner needs at least one runner")
        self.runners = runners
        self.kind = getattr(runners[0], "kind", "opencode")

    @staticmethod
    def _clear_output(cwd: Path) -> None:
        base = Path(cwd).resolve()
        raw_output = base / "output"
        if raw_output.is_symlink():
            raw_output.unlink()
            raw_output.mkdir(parents=True, exist_ok=True)
            return
        output = raw_output.resolve()
        if base not in output.parents:
            raise WorkerError("Assignment output directory escapes the workspace.")
        if output.exists():
            shutil.rmtree(output)
        output.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _output_snapshot(cwd: Path) -> dict[str, str]:
        output = Path(cwd) / "output"
        if output.is_symlink() or not output.is_dir():
            return {}
        snapshot = {}
        for item in output.rglob("*"):
            if not item.is_file() or item.is_symlink() or "__pycache__" in item.parts or ".pytest_cache" in item.parts:
                continue
            try:
                digest = hashlib.sha256(item.read_bytes()).hexdigest()
                snapshot[item.relative_to(output).as_posix()] = digest
            except OSError:
                continue
        return snapshot

    @classmethod
    def _has_deliverables(cls, cwd: Path, before: dict[str, str] | None = None) -> bool:
        current = cls._output_snapshot(cwd)
        if before is None:
            return bool(current)
        return any(path not in before or before[path] != digest for path, digest in current.items())

    def run(self, prompt: str, cwd: Path, timeout: int, should_stop, log) -> RunResult:
        started = time.monotonic()
        failures: list[str] = []
        for index, runner in enumerate(self.runners):
            why = should_stop()
            if why:
                raise Stopped(why)
            remaining = timeout - int(time.monotonic() - started)
            if remaining <= 0:
                break
            label = getattr(runner, "kind", getattr(runner, "name", type(runner).__name__))
            if index:
                self._clear_output(cwd)
                log(f"Free-first worker failed; attempting explicitly configured fallback {label}.")
            try:
                output_before = self._output_snapshot(cwd)
                result = runner.run(prompt, cwd, remaining, should_stop, log)
                if result.returncode == 0 and self._has_deliverables(cwd, output_before):
                    if index:
                        log(f"Fallback {label} produced deliverables.")
                    return result
                if result.returncode == 0:
                    failures.append(f"{label} returned success but created no deliverables")
                else:
                    failures.append(f"{label} exited {result.returncode}: {result.output[-250:]}")
            except Stopped:
                raise
            except Exception as exc:
                failures.append(f"{label}: {type(exc).__name__}: {str(exc)[:250]}")
                log(f"{label} failed: {type(exc).__name__}; checking configured fallback.")
        raise WorkerError("All configured AI workers failed or produced no deliverable: " + " | ".join(failures))


def available_runner(preferred: str | None = None) -> CliRunner | HybridRunner | None:
    runtime = os.environ.get("AUTOPILOT_RUNTIME", "").strip().lower()
    if runtime == "cloud":
        # Cloud execution remains opt-in and needs a dedicated API credential.
        if os.environ.get("AUTOPILOT_ENABLE_CLOUD_AI", "").lower() not in {"1", "true", "yes", "on"}:
            return None
        if not os.environ.get("CODEX_API_KEY") or not shutil.which("codex"):
            return None
        return CliRunner("codex", shutil.which("codex"))

    strategy = os.environ.get("AUTOPILOT_AI_STRATEGY", "hybrid").strip().lower()
    if strategy == "hybrid":
        runners: list[Any] = []
        # The multi-provider router is first when explicitly enabled; its own ordered
        # provider list handles hosted -> local fallback while retaining workspace tools.
        routed = MultiModelRouterRunner.from_environment()
        if routed is not None:
            runners.append(routed)
        opencode = opencode_executable()
        if opencode:
            models = [opencode_model()]
            raw_fallbacks = os.environ.get("AUTOPILOT_OPENCODE_FALLBACK_MODELS", "")
            for model in raw_fallbacks.replace(";", ",").split(","):
                model = model.strip()
                if model and (os.environ.get("AUTOPILOT_ALLOW_PAID_RUNNER") == "1" or model.rsplit("/", 1)[-1].endswith("-free")):
                    if model not in models:
                        models.append(model)
            runners.extend(CliRunner("opencode", opencode, model=model) for model in models)

        # Optional local Qwen is free and loopback-only. It is a fallback, never a public API destination.
        local_qwen = LocalQwenRunner.from_environment()
        if local_qwen is not None:
            runners.append(local_qwen)

        paid_enabled = os.environ.get("AUTOPILOT_ALLOW_PAID_RUNNER") == "1"
        if paid_enabled:
            # The Bedrock runner is a local optional fallback, never the default in the $0 profile.
            if os.environ.get("AWS_BEARER_TOKEN_BEDROCK"):
                from microtask_monitor.bedrock_runner import BedrockRunner
                runners.append(BedrockRunner())
            codex_key = os.environ.get("CODEX_API_KEY")
            codex = shutil.which("codex")
            if codex_key and codex:
                runners.append(CliRunner("codex", codex))
            anthropic_key = os.environ.get("ANTHROPIC_API_KEY")
            claude = shutil.which("claude")
            if anthropic_key and claude:
                runners.append(CliRunner("claude", claude))
        return HybridRunner(runners) if runners else None

    order = [preferred] if preferred in RUNNER_KINDS else []
    wanted = os.environ.get("AUTOPILOT_AI_RUNNER", "").strip().lower()
    if wanted in RUNNER_KINDS and wanted not in order:
        order.append(wanted)
    order += [kind for kind in ("claude", "codex", "opencode") if kind not in order]
    for kind in order:
        executable = opencode_executable() if kind == "opencode" else shutil.which(kind)
        if executable:
            return CliRunner(kind, executable, model=opencode_model()) if kind == "opencode" else CliRunner(kind, executable)
    return None


class MultiModelRouterRunner(LocalQwenRunner):
    """Workspace-scoped tool runner backed by the ordered multi-provider LLM router."""

    name = "multi-model-router"
    kind = "llm_router"

    def __init__(self, router: Any, max_tokens: int = 768):
        self.router = router
        self.max_tokens = max(128, min(int(max_tokens), 2048))
        self.api_key = "local-router"
        self.model = "multi-provider"
        self.endpoint = ""

    @classmethod
    def from_environment(cls):
        enabled = os.environ.get("AUTOPILOT_LLM_ROUTER_ENABLED", "").lower() in {"1", "true", "yes", "on"}
        try:
            from microtask_monitor import db
            if not enabled:
                with db.session() as conn:
                    enabled = bool(db.get_state(conn, "llm_router_enabled", False))
            if not enabled:
                return None
            from microtask_monitor.llm_router import LLMRouter
            router = LLMRouter(db_path=db.DB_PATH)
            # Do not activate a router with no configured hosted endpoint and no available local model.
            if not any(p.enabled and p.base_url and p.model and (p.local or router._api_key(p)) for p in router.providers):
                return None
            return cls(router, int(os.environ.get("AUTOPILOT_LOCAL_QWEN_MAX_TOKENS", "768")))
        except Exception as exc:
            logging.getLogger(__name__).warning("Multi-model router unavailable: %s", type(exc).__name__)
            return None

    def _chat(self, messages: list[dict[str, Any]], timeout: float) -> dict[str, Any]:
        try:
            return asyncio.run(self.router.chat_completion(
                messages, tools=self.TOOL_DEFINITIONS, tool_choice="auto",
                temperature=0.2, max_tokens=self.max_tokens, overall_timeout=timeout))
        except Exception as exc:
            raise WorkerError(f"Multi-model router failed: {type(exc).__name__}: {str(exc)[:300]}") from exc


# ------------------------------------------------------------------------------------------- workers
RULES = """RULES (non-negotiable):
- Work ONLY inside this folder. Read input/ and INSTRUCTIONS.md; write every deliverable into output/.
- Follow the instructions exactly. If something is ambiguous or impossible, say so in output/NOTES.md instead of guessing.
- Never invent facts, sources, test results, data, credentials, identities or work history. Never claim a test passed unless you ran it.
- Do not contact any work platform, do not log in anywhere, do not submit anything. Do not write secrets into files.
- Finish by writing output/NOTES.md: what you did, assumptions, anything you could not verify, and how to run any tests."""

GUIDE = {
    "software": "Write clean, working code for the task. Include automated tests in output/tests/ (unittest or the language's standard runner) and run them yourself; report the real result in NOTES.md.",
    "writing": "Produce the requested text in Markdown. Match requested length, tone and structure. List every source you actually used with its URL in a 'Sources' section; mark any claim you could not support.",
    "evaluation": "Evaluate each item against the stated rubric. Output a JSON or CSV file with one row per item (id, scores per criterion, short rationale). Be consistent and justify each judgement from the item itself.",
    "content": "Produce the requested scripts/captions/asset lists as plain text or Markdown files that respect every stated limit (length, format, language). List required visual assets explicitly.",
    "automation": "Produce the workflow as an importable file (n8n/Make JSON). Use placeholders for credentials (never real secrets). Describe a safe way to test it in NOTES.md.",
    "research": "Research the question using real, reachable public sources. Write the findings in Markdown with a '## Sources' section listing every source's full https URL (at least two independent sites). Attribute each factual claim to its source; say plainly where sources disagree or where you found nothing reliable. Never invent a source, quote or figure.",
    "data": "Process the supplied data exactly as the instructions describe and write the result files to output/. Record row counts before and after in NOTES.md.",
}


class Worker:
    name = "worker"
    work_types: tuple[str, ...] = ()

    def requires_ai(self, job: dict[str, Any], paths: dict[str, Path]) -> bool:
        return True

    def preflight(self, job: dict[str, Any], paths: dict[str, Path]) -> str | None:
        if job["work_type"] == "unknown":
            return "The work type is unclear: choose one so the right specialist is used."
        if job["ai_policy"] == "prohibited" and self.requires_ai(job, paths):
            return "AI help is prohibited for this work, and this specialist needs AI. Do the work yourself, or use a deterministic spec (data work)."
        if self.requires_ai(job, paths) and job["ai_policy"] == "unknown":
            return "Record whether AI help is permitted (and where the rules say so) before AI can work on this."
        return None

    def run(self, job, paths, runner, log, should_stop) -> dict[str, Any]:
        raise NotImplementedError


class AgentWorker(Worker):
    def __init__(self, name: str, work_type: str):
        self.name, self.work_types = name, (work_type,)

    def prompt(self, job: dict[str, Any], paths: dict[str, Path]) -> str:
        feedback = paths["logs"] / "qa_feedback.txt"
        extra = ""
        if feedback.exists():
            extra = "\n\nA previous attempt FAILED independent quality checks. Fix exactly these problems:\n" + feedback.read_text(encoding="utf-8")[:4000]
        inputs = [p.name for p in sorted(paths["input"].glob("*"))] if paths["input"].exists() else []
        return (f"You are the {self.name} for a paid remote-work assignment.\n\nTitle: {job['title']}\nWork type: {job['work_type']}\n"
                f"Input files: {', '.join(inputs) or 'none'}\n\n{GUIDE.get(job['work_type'], '')}\n\n{RULES}\n\n"
                f"INSTRUCTIONS (from the user, copied from their account):\n{job['instructions']}{extra}\n")

    def run(self, job, paths, runner, log, should_stop) -> dict[str, Any]:
        runner = runner or available_runner()
        if runner is None:
            raise WorkerError("No local AI tool is available. Install/sign in to OpenCode and verify a free model, or explicitly enable and configure a paid fallback.")
        timeout = int(os.environ.get("AUTOPILOT_EXEC_TIMEOUT", "1800"))
        prompt = self.prompt(job, paths)
        paths["logs"].mkdir(parents=True, exist_ok=True)
        (paths["logs"] / f"prompt-attempt-{job['attempts']}.md").write_text(prompt, encoding="utf-8")
        log(f"Running {getattr(runner, 'name', 'AI tool')} in the workspace (time limit {timeout}s)")
        result = runner.run(prompt, paths["base"], timeout, should_stop, log)
        (paths["logs"] / f"agent-attempt-{job['attempts']}.log").write_text(result.output[-200000:], encoding="utf-8")
        if result.returncode != 0:
            raise WorkerError(f"The AI tool exited with code {result.returncode}. See logs/agent-attempt-{job['attempts']}.log (tail: {result.output[-300:].strip()})")
        made = [p for p in paths["output"].rglob("*") if p.is_file()]
        if not made:
            raise WorkerError("The AI tool finished but wrote nothing to output/")
        return {"summary": f"{getattr(runner, 'name', 'AI tool')} produced {len(made)} file(s)"}


# ---- deterministic data worker -------------------------------------------------------------------
def load_spec(paths: dict[str, Path]) -> dict[str, Any] | None:
    f = paths["input"] / "spec.json"
    if f.is_symlink() or not f.exists():
        return None
    try:
        spec = json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        return {"_error": "spec.json is not valid JSON"}
    return spec if isinstance(spec, dict) else {"_error": "spec.json must be an object"}


def _workspace_file(folder: Path, value: Any, default: str | None = None) -> Path:
    name = str(value or default or "")
    candidate = Path(name)
    if not name or candidate.is_absolute() or any(part == ".." for part in candidate.parts):
        raise WorkerError("Data specification paths must stay inside the job workspace")
    target = (folder / candidate).resolve(strict=False)
    base = folder.resolve()
    if target != base and base not in target.parents:
        raise WorkerError("Data specification path escapes the job workspace")
    current = base
    for part in candidate.parts:
        current = current / part
        if current.is_symlink():
            raise WorkerError("Symlinks are not allowed in data-worker paths")
    return target


def _case(value: str, mode: str) -> str:
    return {"lower": value.lower(), "upper": value.upper(), "title": value.title()}.get(mode, value)


class DataWorker(Worker):
    name = "data worker"
    work_types = ("data",)

    def requires_ai(self, job, paths) -> bool:
        spec = load_spec(paths)
        return not (spec and "_error" not in spec)

    def preflight(self, job, paths) -> str | None:
        spec = load_spec(paths)
        if spec is None:
            return super().preflight(job, paths) or None
        if "_error" in spec:
            return spec["_error"]
        try:
            src = _workspace_file(paths["input"], spec.get("input"))
        except WorkerError:
            src = paths["input"] / "__invalid__"
        if not spec.get("input") or not src.is_file() or src.is_symlink():
            return f"spec.json names input '{spec.get('input')}' which is not among the uploaded files."
        return None

    def run(self, job, paths, runner, log, should_stop) -> dict[str, Any]:
        spec = load_spec(paths)
        if not spec or "_error" in spec:
            return AgentWorker("data worker (AI)", "data").run(job, paths, runner, log, should_stop)
        src = _workspace_file(paths["input"], spec["input"])
        if not src.is_file() or src.is_symlink():
            raise WorkerError("The data input is missing or is a symlink")
        with open(src, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            fields = reader.fieldnames or []
            rows = list(reader)
        total_in = len(rows)
        log(f"Read {total_in} rows from {src.name}")
        trim, case = spec.get("trim", True), spec.get("case", {})
        required, dedupe = spec.get("required", []), spec.get("dedupe_on", [])
        kept, rejected, seen, dropped_empty, dupes = [], [], set(), 0, 0
        for n, row in enumerate(rows):
            if n % 500 == 0:
                why = should_stop()
                if why:
                    raise Stopped(why)
            clean = {k: ((v or "").strip() if trim else (v or "")) for k, v in row.items() if k is not None}
            if spec.get("drop_empty_rows", True) and not any(clean.values()):
                dropped_empty += 1
                continue
            for col, mode in case.items():
                if col in clean:
                    clean[col] = _case(clean[col], mode)
            missing = [c for c in required if not clean.get(c)]
            if missing:
                rejected.append({**clean, "_reason": "missing " + ",".join(missing)})
                continue
            if dedupe:
                key = tuple(clean.get(c, "").lower() for c in dedupe)
                if key in seen:
                    dupes += 1
                    rejected.append({**clean, "_reason": "duplicate of " + "/".join(dedupe)})
                    continue
                seen.add(key)
            cat = spec.get("categorize")
            if cat:
                text = clean.get(cat.get("from", ""), "").lower()
                clean[cat["column"]] = next((label for label, kws in cat.get("rules", {}).items() if any(k.lower() in text for k in kws)), cat.get("default", "uncategorized"))
            kept.append(clean)
        columns = spec.get("columns") or (fields + ([spec["categorize"]["column"]] if spec.get("categorize") and spec["categorize"]["column"] not in fields else []))
        out = _workspace_file(paths["output"], spec.get("output"), "cleaned.csv")
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
            w.writeheader()
            w.writerows(kept)
        rej_path = paths["output"] / "rejected.csv"
        with open(rej_path, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=[*columns, "_reason"], extrasaction="ignore")
            w.writeheader()
            w.writerows(rejected)
        notes = (f"# Notes\n\nDeterministic data processing (no AI) using input/spec.json.\n\n- Rows read: {total_in}\n- Rows kept: {len(kept)}\n"
                 f"- Empty rows dropped: {dropped_empty}\n- Rejected: {len(rejected)} (duplicates: {dupes}) - see rejected.csv\n- Output: {out.name}\n")
        (paths["output"] / "NOTES.md").write_text(notes, encoding="utf-8")
        log(f"Wrote {len(kept)} rows to {out.name}; {len(rejected)} rejected")
        return {"summary": f"Processed {total_in} rows: {len(kept)} kept, {len(rejected)} rejected"}


WORKERS: list[Worker] = [
    AgentWorker("software developer", "software"),
    AgentWorker("writing and research specialist", "writing"),
    DataWorker(),
    AgentWorker("AI evaluation specialist", "evaluation"),
    AgentWorker("content creation specialist", "content"),
    AgentWorker("workflow automation specialist", "automation"),
    AgentWorker("research specialist", "research"),
]
_UNKNOWN = AgentWorker("unassigned", "unknown")


def select(work_type: str) -> Worker:
    for w in WORKERS:
        if work_type in w.work_types:
            return w
    return _UNKNOWN
