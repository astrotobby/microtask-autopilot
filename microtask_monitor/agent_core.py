"""Small, provider-agnostic native tool-call loop used by the existing agent runtimes.

This module deliberately contains no browser, network, credential or platform adapter.
Callers provide a tool executor that enforces the relevant policy before side effects.
"""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable


class AgentCoreError(RuntimeError):
    pass


class AgentToolBlocked(AgentCoreError):
    """A policy or safety gate blocked a requested tool. The loop stops immediately."""


@dataclass(frozen=True)
class ToolExecution:
    result: Any
    terminal_status: str | None = None
    reason: str = ""


@dataclass
class AgentRun:
    status: str
    assistant_text: str = ""
    reason: str = ""
    tool_calls: int = 0
    model: str | None = None
    messages: list[dict[str, Any]] = field(default_factory=list)


class AgentCore:
    """Run a bounded OpenAI-compatible function-call conversation.

    Exactly one tool call is executed per model turn. Tool-call IDs are memoized so a
    repeated ID returns its previous result instead of replaying a side effect.
    """

    def __init__(
        self,
        router: Any,
        tools: list[dict[str, Any]],
        execute_tool: Callable[[str, dict[str, Any]], Any],
        *,
        max_steps: int = 25,
        max_tool_calls: int = 40,
        max_tokens: int = 1200,
        temperature: float = 0.1,
        on_tool: Callable[[str, dict[str, Any], Any], None] | None = None,
    ):
        if not isinstance(tools, list) or not tools:
            raise ValueError("At least one tool definition is required.")
        names = []
        for item in tools:
            fn = item.get("function") if isinstance(item, dict) else None
            name = fn.get("name") if isinstance(fn, dict) else None
            if not isinstance(name, str) or not name.strip():
                raise ValueError("Every tool must have an OpenAI-compatible function name.")
            names.append(name)
        if len(names) != len(set(names)):
            raise ValueError("Tool names must be unique.")
        self.router = router
        self.tools = tools
        self.tool_names = set(names)
        self.execute_tool = execute_tool
        self.max_steps = max(1, min(int(max_steps), 100))
        self.max_tool_calls = max(1, min(int(max_tool_calls), 200))
        self.max_tokens = max(128, min(int(max_tokens), 4096))
        self.temperature = max(0.0, min(float(temperature), 1.0))
        self.on_tool = on_tool

    @staticmethod
    def _tool_payload(value: Any) -> str:
        try:
            return json.dumps(value, ensure_ascii=False, default=str)[:20000]
        except (TypeError, ValueError):
            return json.dumps({"ok": False, "error": "Tool returned an unserializable result."})

    def run(
        self,
        messages: list[dict[str, Any]],
        *,
        should_stop: Callable[[], str | None] | None = None,
        timeout_seconds: float = 900,
    ) -> AgentRun:
        if not isinstance(messages, list) or not messages:
            raise ValueError("A non-empty conversation is required.")
        history = [dict(item) for item in messages]
        stop_check = should_stop or (lambda: None)
        deadline = time.monotonic() + max(1.0, min(float(timeout_seconds), 14400.0))
        completed: dict[str, dict[str, Any]] = {}
        calls = 0
        last_model = None

        for _turn in range(self.max_steps):
            stopped = stop_check()
            if stopped:
                return AgentRun("stopped", reason=str(stopped)[:500], tool_calls=calls,
                                model=last_model, messages=history)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return AgentRun("needs_human", reason="Agent time budget was exhausted.",
                                tool_calls=calls, model=last_model, messages=history)

            response = asyncio.run(self.router.chat_completion(
                history,
                tools=self.tools,
                tool_choice="auto",
                temperature=self.temperature,
                max_tokens=self.max_tokens,
                overall_timeout=max(1.0, min(remaining, 120.0)),
            ))
            choices = response.get("choices") if isinstance(response, dict) else None
            message = (choices or [{}])[0].get("message") or {}
            if not isinstance(message, dict):
                return AgentRun("needs_human", reason="Model returned a malformed assistant message.",
                                tool_calls=calls, model=response.get("model"), messages=history)
            last_model = response.get("model") or last_model
            history.append(message)
            requested = message.get("tool_calls") or []
            assistant_text = message.get("content")
            if not requested:
                return AgentRun(
                    "needs_human",
                    assistant_text=str(assistant_text or "")[:6000],
                    reason="The model stopped without calling the explicit finish tool.",
                    tool_calls=calls, model=last_model, messages=history,
                )

            # Multiple concurrent browser actions can use stale refs or double-click a control.
            # Return tool errors to the model without executing any of them.
            if len(requested) != 1:
                for call in requested:
                    call_id = str(call.get("id") or "")
                    if call_id:
                        history.append({"role": "tool", "tool_call_id": call_id,
                                        "content": self._tool_payload({
                                            "ok": False,
                                            "error": "Execute exactly one tool per turn, then inspect the refreshed state.",
                                        })})
                continue

            call = requested[0]
            call_id = str(call.get("id") or "")
            function = call.get("function") or {}
            name = str(function.get("name") or "")
            if not call_id:
                return AgentRun("needs_human", reason="Model tool call did not include a call ID.",
                                tool_calls=calls, model=last_model, messages=history)
            if call_id in completed:
                outcome = completed[call_id]
            elif name not in self.tool_names:
                outcome = {"ok": False, "error": "Unknown tool (fail closed)."}
                completed[call_id] = outcome
            else:
                raw_args = function.get("arguments", "{}")
                try:
                    args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                    if not isinstance(args, dict):
                        raise ValueError("Tool arguments must be a JSON object.")
                except (TypeError, ValueError, json.JSONDecodeError) as exc:
                    outcome = {"ok": False, "error": str(exc)[:300]}
                    completed[call_id] = outcome
                else:
                    if calls >= self.max_tool_calls:
                        return AgentRun("needs_human", reason="Agent tool-call budget was exhausted.",
                                        tool_calls=calls, model=last_model, messages=history)
                    try:
                        value = self.execute_tool(name, args)
                        if isinstance(value, ToolExecution):
                            outcome = {"ok": True, "result": value.result}
                            terminal = value.terminal_status
                            terminal_reason = value.reason
                        else:
                            outcome = {"ok": True, "result": value}
                            terminal = None
                            terminal_reason = ""
                    except AgentToolBlocked as exc:
                        outcome = {"ok": False, "blocked": True, "error": str(exc)[:600]}
                        terminal = "blocked"
                        terminal_reason = str(exc)[:600]
                    except Exception as exc:  # tool errors are reported to the model, not hidden
                        outcome = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:500]}"}
                        terminal = None
                        terminal_reason = ""
                    completed[call_id] = outcome
                    calls += 1
                    if self.on_tool:
                        self.on_tool(name, args, outcome)
                    if terminal:
                        history.append({"role": "tool", "tool_call_id": call_id,
                                        "content": self._tool_payload(outcome)})
                        return AgentRun(terminal, assistant_text=str(assistant_text or "")[:6000],
                                        reason=terminal_reason, tool_calls=calls,
                                        model=last_model, messages=history)

            history.append({"role": "tool", "tool_call_id": call_id,
                            "content": self._tool_payload(outcome)})

        return AgentRun("needs_human", reason="Agent reached its maximum number of model turns.",
                        tool_calls=calls, model=last_model, messages=history)
