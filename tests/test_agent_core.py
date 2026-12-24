from __future__ import annotations

import copy
import json
import unittest

from microtask_monitor.agent_core import AgentCore, AgentToolBlocked, ToolExecution
from microtask_monitor import chrome_executor


def tool_call(call_id: str, name: str, arguments: dict) -> dict:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


class FakeRouter:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def chat_completion(self, messages, **kwargs):
        self.calls.append(copy.deepcopy(messages))
        if not self.responses:
            raise AssertionError("Unexpected extra model call.")
        return self.responses.pop(0)


class AgentCoreTests(unittest.TestCase):
    TOOLS = [
        {"type": "function", "function": {
            "name": "inspect", "description": "Inspect", "parameters": {
                "type": "object", "properties": {}, "additionalProperties": False}}},
        {"type": "function", "function": {
            "name": "finish", "description": "Finish", "parameters": {
                "type": "object", "properties": {}, "additionalProperties": False}}},
    ]

    def response(self, *calls, content=None):
        return {"model": "fake-model", "choices": [{"message": {
            "role": "assistant", "content": content, "tool_calls": list(calls)}}]}

    def test_native_tool_loop_retains_assistant_and_tool_history(self):
        router = FakeRouter([
            self.response(tool_call("call-1", "inspect", {})),
            self.response(tool_call("call-2", "finish", {})),
        ])
        executed = []
        def execute(name, args):
            executed.append(name)
            if name == "finish":
                return ToolExecution({"qa": "PASS"}, terminal_status="ready_to_submit")
            return {"snapshot": "visible page"}
        agent = AgentCore(router, self.TOOLS, execute)
        result = agent.run([{"role": "user", "content": "work"}])

        self.assertEqual(result.status, "ready_to_submit")
        self.assertEqual(result.tool_calls, 2)
        self.assertEqual(executed, ["inspect", "finish"])
        self.assertEqual(len(router.calls), 2)
        self.assertEqual(router.calls[1][-2]["role"], "assistant")
        self.assertEqual(router.calls[1][-1]["role"], "tool")
        self.assertEqual(router.calls[1][-1]["tool_call_id"], "call-1")

    def test_repeated_tool_call_id_is_not_replayed(self):
        router = FakeRouter([
            self.response(tool_call("same-id", "inspect", {})),
            self.response(tool_call("same-id", "inspect", {})),
            self.response(tool_call("finish-id", "finish", {})),
        ])
        executed = []
        def execute(name, args):
            executed.append(name)
            return ToolExecution({"ok": True}, terminal_status="ready_to_submit") if name == "finish" else {"count": 1}
        result = AgentCore(router, self.TOOLS, execute).run([{"role": "user", "content": "work"}])
        self.assertEqual(result.status, "ready_to_submit")
        self.assertEqual(executed, ["inspect", "finish"])
        self.assertEqual(result.tool_calls, 2)

    def test_multiple_calls_in_one_turn_are_rejected_without_side_effects(self):
        router = FakeRouter([
            self.response(tool_call("a", "inspect", {}), tool_call("b", "inspect", {})),
            self.response(tool_call("finish", "finish", {})),
        ])
        executed = []
        def execute(name, args):
            executed.append(name)
            return ToolExecution("finished", terminal_status="ready_to_submit")
        result = AgentCore(router, self.TOOLS, execute).run([{"role": "user", "content": "work"}])
        self.assertEqual(result.status, "ready_to_submit")
        self.assertEqual(executed, ["finish"])
        self.assertEqual(router.calls[1][-2]["tool_call_id"], "a")
        self.assertEqual(router.calls[1][-1]["tool_call_id"], "b")

    def test_policy_block_is_terminal(self):
        router = FakeRouter([self.response(tool_call("blocked", "inspect", {}))])
        def execute(name, args):
            raise AgentToolBlocked("manual task acceptance is blocked")
        result = AgentCore(router, self.TOOLS, execute).run([{"role": "user", "content": "work"}])
        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.tool_calls, 1)
        self.assertEqual(len(router.calls), 1)

    def test_global_stop_is_checked_before_model_call(self):
        router = FakeRouter([])
        result = AgentCore(router, self.TOOLS, lambda *_: None).run(
            [{"role": "user", "content": "work"}],
            should_stop=lambda: "global stop engaged",
        )
        self.assertEqual(result.status, "stopped")
        self.assertEqual(router.calls, [])

    def test_plain_model_text_without_finish_tool_needs_human_review(self):
        router = FakeRouter([self.response(content="I think it is done.")])
        result = AgentCore(router, self.TOOLS, lambda *_: None).run([{"role": "user", "content": "work"}])
        self.assertEqual(result.status, "needs_human")
        self.assertIn("finish tool", result.reason)

    def test_browser_executor_blocks_task_acceptance_and_submission_clicks(self):
        for label in ("Accept this task", "Claim job", "Submit", "Like this post", "Withdraw funds"):
            with self.subTest(label=label):
                with self.assertRaises(AgentToolBlocked):
                    chrome_executor._call_browser_action(
                        {"action": "click", "target": "button-1", "element": label},
                        '[ref="button-1"]',
                    )


if __name__ == "__main__":
    unittest.main()
