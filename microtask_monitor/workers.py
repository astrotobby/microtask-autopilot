"""Specialist workers and AI tool runners for the execution engine.

Two kinds of worker:
* deterministic local workers (no AI): ``DataWorker`` applies a spec you supply to CSV data;
* agent workers (software, writing, evaluation, content, automation): hand the real instructions to a local AI coding
  tool (Claude Code, Codex CLI, or the OpenCode CLI, using your own existing sign-in) running inside the job's isolated
  workspace.

Agent workers are only ever started when AI help is recorded as permitted for the task AND you approved that run.
Nothing here contacts a work platform; the AI tool's own network access is the tool's, not this program's.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import subprocess
import time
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


class HybridRunner:
    """Try the free local OpenCode worker first, then explicitly opted-in fallbacks.

    A fallback is attempted only after a runner error/non-zero exit. Every attempt uses the same
    isolated workspace and remaining time budget; platform contact is still forbidden by RULES.
    """
    name = "hybrid"

    def __init__(self, runners: list[CliRunner]):
        if not runners:
            raise ValueError("HybridRunner needs at least one runner")
        self.runners = runners
        self.kind = runners[0].kind

    def run(self, prompt: str, cwd: Path, timeout: int, should_stop, log) -> RunResult:
        started = time.monotonic()
        failures = []
        for index, runner in enumerate(self.runners):
            remaining = max(1, timeout - int(time.monotonic() - started))
            if index:
                log(f"Primary AI runner failed; trying configured fallback {runner.kind} ({remaining}s remain)")
            try:
                result = runner.run(prompt, cwd, remaining, should_stop, log)
                if result.returncode == 0:
                    if index:
                        log(f"Fallback {runner.kind} completed the task")
                    return result
                failures.append(f"{runner.kind} exited with code {result.returncode}: {result.output[-300:]}")
            except Stopped:
                raise
            except Exception as exc:
                failures.append(f"{runner.kind}: {type(exc).__name__}: {str(exc)[:300]}")
            if time.monotonic() - started >= timeout:
                break
        raise WorkerError("All configured AI runners failed: " + " | ".join(failures))


def available_runner(preferred: str | None = None) -> CliRunner | HybridRunner | None:
    runtime = os.environ.get("AUTOPILOT_RUNTIME", "").lower()
    strategy = os.environ.get("AUTOPILOT_AI_STRATEGY", "hybrid").strip().lower()

    if runtime == "cloud":
        # Cloud execution is optional and requires a dedicated API credential. The cloud
        # container does not inherit the PC's local OpenCode sign-in or local model.
        if os.environ.get("AUTOPILOT_ENABLE_CLOUD_AI", "").lower() not in {"1", "true", "yes", "on"}:
            return None
        if not os.environ.get("CODEX_API_KEY"):
            return None
        exe = shutil.which("codex")
        return CliRunner("codex", exe) if exe else None

    if strategy == "hybrid":
        # Free-first: OpenCode's configured free model on the owner's PC. Paid/cloud fallback
        # is opt-in, so a $0 configuration never silently starts billable model calls.
        runners: list[CliRunner] = []
        opencode = opencode_executable()
        if opencode:
            runners.append(CliRunner("opencode", opencode, os.environ.get("AUTOPILOT_OPENCODE_MODEL") or OPENCODE_MODEL_DEFAULT))
        paid_opt_in = os.environ.get("AUTOPILOT_ALLOW_PAID_RUNNER") == "1"
        if paid_opt_in and os.environ.get("CODEX_API_KEY"):
            codex = shutil.which("codex")
            if codex:
                runners.append(CliRunner("codex", codex))
        return HybridRunner(runners) if runners else None

    order = [preferred] if preferred in RUNNER_KINDS else []
    wanted = os.environ.get("AUTOPILOT_AI_RUNNER", "").strip().lower()
    if wanted in RUNNER_KINDS and wanted not in order:
        order.append(wanted)
    order += [k for k in ("claude", "codex", "opencode") if k not in order]
    for kind in order:
        exe = opencode_executable() if kind == "opencode" else shutil.which(kind)
        if exe:
            return CliRunner(kind, exe)
    return None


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
            raise WorkerError("No local AI tool was found. Install and sign in to Claude Code (claude), Codex (codex) or OpenCode (opencode), then resume.")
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
    if not f.exists():
        return None
    try:
        spec = json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        return {"_error": "spec.json is not valid JSON"}
    return spec if isinstance(spec, dict) else {"_error": "spec.json must be an object"}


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
        src = paths["input"] / str(spec.get("input", ""))
        if not spec.get("input") or not src.is_file():
            return f"spec.json names input '{spec.get('input')}' which is not among the uploaded files."
        return None

    def run(self, job, paths, runner, log, should_stop) -> dict[str, Any]:
        spec = load_spec(paths)
        if not spec or "_error" in spec:
            return AgentWorker("data worker (AI)", "data").run(job, paths, runner, log, should_stop)
        src = paths["input"] / spec["input"]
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
        out = paths["output"] / spec.get("output", "cleaned.csv")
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
