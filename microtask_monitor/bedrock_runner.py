"""Workspace-scoped Bedrock tool runner used when the OpenCode CLI service is unavailable."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .workers import RunResult, Stopped, WorkerError


TOOLS = [
    {"type": "function", "function": {"name": "list_files", "description": "List files in the workspace or a subfolder.", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "read_file", "description": "Read a UTF-8 text file in the workspace.", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "write_file", "description": "Write a UTF-8 file under output/ only. Create parent directories as needed.", "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "run_command", "description": "Run a local test/build command inside the workspace. Only python, py, node, or npm test commands are permitted.", "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"], "additionalProperties": False}}},
]


class BedrockRunner:
    name = "Amazon Bedrock Claude Opus 4.6 (DeepSeek fallback)"

    def __init__(self, model: str | None = None):
        self.model = (model or os.environ.get("AUTOPILOT_BEDROCK_MODEL", "claude-opus-4-6")).strip()

    def _safe_path(self, root: Path, raw: str) -> Path:
        p = (root / raw).resolve()
        base = root.resolve()
        if p != base and base not in p.parents:
            raise WorkerError("Path escapes the assignment workspace.")
        return p

    def _tool(self, name: str, args: dict[str, Any], root: Path, should_stop: Callable[[], str | None]) -> str:
        if name == "list_files":
            p = self._safe_path(root, str(args.get("path", ".")))
            if not p.is_dir():
                raise WorkerError("Requested path is not a directory.")
            items = []
            for f in sorted(p.rglob("*")):
                if any(x in {".git", ".venv", "node_modules", "__pycache__", ".opencode"} for x in f.parts):
                    continue
                if f.is_file():
                    items.append(str(f.relative_to(root)))
                if len(items) >= 250:
                    break
            return json.dumps(items)
        if name == "read_file":
            p = self._safe_path(root, str(args.get("path", "")))
            if not p.is_file():
                raise WorkerError("File does not exist.")
            if p.stat().st_size > 100_000:
                raise WorkerError("File exceeds the 100 KB read limit.")
            return p.read_text(encoding="utf-8", errors="replace")
        if name == "write_file":
            raw = str(args.get("path", ""))
            p = self._safe_path(root, raw)
            out = (root / "output").resolve()
            if p == out or out not in p.parents:
                raise WorkerError("Writes are restricted to the output/ directory.")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(str(args.get("content", "")), encoding="utf-8")
            return f"Wrote {p.relative_to(root)} ({p.stat().st_size} bytes)."
        if name == "run_command":
            why = should_stop()
            if why:
                raise Stopped(why)
            command = str(args.get("command", "")).strip()
            parts = shlex.split(command, posix=True)
            if not parts:
                raise WorkerError("Empty command.")
            exe = Path(parts[0]).name.lower()
            if exe not in {"python", "python.exe", "py", "py.exe", "node", "node.exe", "npm", "npm.cmd"}:
                raise WorkerError("Only python, py, node, or npm test commands are allowed.")
            if exe in {"npm", "npm.cmd"} and (len(parts) < 2 or parts[1].lower() != "test"):
                raise WorkerError("npm is permitted only for npm test.")
            command_env = dict(os.environ)
            command_env["PYTHONDONTWRITEBYTECODE"] = "1"
            proc = subprocess.run(parts, cwd=str(root), capture_output=True, text=True, errors="replace",
                                  timeout=90, shell=False, env=command_env)
            return json.dumps({"exit_code": proc.returncode, "stdout": proc.stdout[-12000:], "stderr": proc.stderr[-12000:]})
        raise WorkerError(f"Unknown tool: {name}")

    def _post(self, model: str, messages: list[dict[str, Any]], timeout: int) -> dict[str, Any]:
        token = os.environ.get("AWS_BEARER_TOKEN_BEDROCK", "").strip()
        if not token:
            raise WorkerError("AWS_BEARER_TOKEN_BEDROCK is missing from the Autopilot server environment.")
        if model == "claude-opus-4-6":
            body = {"anthropic_version": "bedrock-2023-05-31", "max_tokens": 4096, "temperature": 0,
                    "messages": messages,
                    "tools": [{"name": t["function"]["name"], "description": t["function"]["description"],
                               "input_schema": t["function"]["parameters"]} for t in TOOLS]}
            url = "https://bedrock-runtime.us-east-1.amazonaws.com/model/us.anthropic.claude-opus-4-6-v1/invoke"
        else:
            body = {"model": model, "max_tokens": 4096, "temperature": 0, "messages": messages,
                    "tools": TOOLS, "tool_choice": "auto"}
            url = "https://bedrock-mantle.us-east-1.api.aws/v1/chat/completions"
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                                     method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:1200]
            raise WorkerError(f"Bedrock HTTP {exc.code}: {detail}") from exc
        except Exception as exc:
            raise WorkerError(f"Bedrock request failed: {exc}") from exc

    def run(self, prompt: str, cwd: Path, timeout: int, should_stop: Callable[[], str | None],
            log: Callable[[str], None]) -> RunResult:
        if os.environ.get("AUTOPILOT_ALLOW_PAID_RUNNER") != "1":
            raise WorkerError("Paid Bedrock runner is disabled. Set AUTOPILOT_ALLOW_PAID_RUNNER=1 after explicit approval.")
        root = Path(cwd).resolve()
        (root / "output").mkdir(parents=True, exist_ok=True)
        token_cap = int(os.environ.get("AUTOPILOT_BEDROCK_TOKEN_LIMIT", "24000"))
        request_timeout = min(int(os.environ.get("AUTOPILOT_BEDROCK_REQUEST_TIMEOUT", "120")), 180)
        model = self.model
        messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
        total_tokens = 0
        started = time.monotonic()
        for turn in range(25):
            why = should_stop()
            if why:
                raise Stopped(why)
            if time.monotonic() - started > timeout:
                raise WorkerError(f"Bedrock agent exceeded the {timeout}s assignment time limit.")
            try:
                response = self._post(model, messages, request_timeout)
            except WorkerError:
                if turn == 0 and model == "claude-opus-4-6":
                    model = "deepseek.v3.2"
                    log("Opus request failed before any task actions; switching to the tested DeepSeek V3.2 fallback.")
                    continue
                raise
            usage = response.get("usage", {})
            total_tokens += int(usage.get("input_tokens", usage.get("prompt_tokens", 0)) or 0)
            total_tokens += int(usage.get("output_tokens", usage.get("completion_tokens", 0)) or 0)
            if total_tokens > token_cap:
                raise WorkerError(f"Bedrock token safety limit reached ({token_cap} tokens).")
            if model == "claude-opus-4-6":
                blocks = response.get("content", [])
                tool_blocks = [b for b in blocks if b.get("type") == "tool_use"]
                if not tool_blocks:
                    text = "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text")
                    return RunResult(0, text or "Bedrock completed without additional text.")
                messages.append({"role": "assistant", "content": blocks})
                results = []
                for call in tool_blocks:
                    try:
                        result = self._tool(call["name"], call.get("input", {}), root, should_stop)
                    except Exception as exc:
                        result = f"TOOL_ERROR: {exc}"
                    results.append({"type": "tool_result", "tool_use_id": call["id"], "content": result})
                messages.append({"role": "user", "content": results})
            else:
                choice = (response.get("choices") or [{}])[0]
                message = choice.get("message") or {}
                calls = message.get("tool_calls") or []
                if not calls:
                    return RunResult(0, str(message.get("content") or "Bedrock completed without additional text."))
                messages.append({"role": "assistant", "content": message.get("content"), "tool_calls": calls})
                for call in calls:
                    fn = call.get("function", {})
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                        result = self._tool(fn.get("name", ""), args, root, should_stop)
                    except Exception as exc:
                        result = f"TOOL_ERROR: {exc}"
                    messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": result})
            log(f"Bedrock agent turn {turn + 1}: {len(tool_blocks) if model == 'claude-opus-4-6' else len(calls)} tool call(s); {total_tokens} tokens used.")
        raise WorkerError("Bedrock agent reached the 25-turn tool-use limit without completing.")
