import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock


from microtask_monitor import workers


class FakeRunner:
    def __init__(self, kind, result=None, error=None, make_file=False):
        self.kind = kind
        self.result = result or workers.RunResult(0, "ok")
        self.error = error
        self.make_file = make_file
        self.calls = 0

    def run(self, prompt, cwd, timeout, should_stop, log):
        self.calls += 1
        if self.error:
            raise self.error
        if self.make_file:
            output = Path(cwd) / "output"
            output.mkdir(parents=True, exist_ok=True)
            (output / "deliverable.txt").write_text("verified output", encoding="utf-8")
        return self.result


class FakeHttpResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, _limit=-1):
        return self.payload




class HybridWorkerTests(unittest.TestCase):
    def test_free_local_model_is_primary_and_paid_fallback_is_not_loaded(self):
        env = {"AUTOPILOT_RUNTIME": "local", "AUTOPILOT_AI_STRATEGY": "hybrid", "AUTOPILOT_LLM_ROUTER_ENABLED": "1"}
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch.object(workers, "opencode_executable", return_value="opencode.exe"), \
                 mock.patch.object(workers.shutil, "which", side_effect=lambda name: None):
                runner = workers.available_runner()
        self.assertIsInstance(runner, workers.HybridRunner)
        self.assertEqual([x.kind for x in runner.runners], ["llm_router", "opencode"])
        self.assertNotIn("paid", [x.kind for x in runner.runners])
        self.assertEqual(runner.runners[1].model, workers.OPENCODE_MODEL_DEFAULT)

    def test_global_paid_model_is_ignored_without_paid_opt_in(self):
        env = {"AUTOPILOT_RUNTIME": "local", "AUTOPILOT_AI_STRATEGY": "hybrid",
               "AUTOPILOT_OPENCODE_MODEL": "bedrock-opus/claude-opus-4-6"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(workers.opencode_model(), workers.OPENCODE_MODEL_DEFAULT)

    def test_paid_model_may_be_used_only_after_explicit_opt_in(self):
        env = {"AUTOPILOT_RUNTIME": "local", "AUTOPILOT_AI_STRATEGY": "hybrid",
               "AUTOPILOT_ALLOW_PAID_RUNNER": "1",
               "AUTOPILOT_OPENCODE_MODEL": "bedrock-opus/claude-opus-4-6"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(workers.opencode_model(), "bedrock-opus/claude-opus-4-6")

    def test_hybrid_retries_after_primary_error_and_requires_deliverable(self):
        with tempfile.TemporaryDirectory() as tmp:
            primary = FakeRunner("opencode", result=workers.RunResult(1, "rate limited"))
            fallback = FakeRunner("codex", make_file=True)
            logs = []
            runner = workers.HybridRunner([primary, fallback])
            result = runner.run("task", Path(tmp), 60, lambda: None, logs.append)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(primary.calls, 1)
            self.assertEqual(fallback.calls, 1)
            self.assertTrue((Path(tmp) / "output" / "deliverable.txt").is_file())
            self.assertTrue(any("fallback" in line.lower() for line in logs))

    def test_hybrid_retries_when_primary_reports_success_without_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            primary = FakeRunner("opencode")
            fallback = FakeRunner("bedrock", make_file=True)
            result = workers.HybridRunner([primary, fallback]).run("task", Path(tmp), 60, lambda: None, lambda _: None)
            self.assertEqual(result.returncode, 0)
            self.assertTrue((Path(tmp) / "output" / "deliverable.txt").exists())

    def test_owner_pause_stops_before_any_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            primary = FakeRunner("opencode", error=workers.Stopped("paused"))
            fallback = FakeRunner("codex", make_file=True)
            with self.assertRaises(workers.Stopped):
                workers.HybridRunner([primary, fallback]).run("task", Path(tmp), 60, lambda: "paused", lambda _: None)
            self.assertEqual(fallback.calls, 0)


    def test_local_qwen_is_added_after_opencode_only_with_loopback_credentials(self):
        env = {
            "AUTOPILOT_RUNTIME": "local",
            "AUTOPILOT_AI_STRATEGY": "hybrid",
            "AUTOPILOT_LLM_ROUTER_ENABLED": "1",
            "AUTOPILOT_LLAMACPP_URL": "http://127.0.0.1:9931/v1",
            "AUTOPILOT_LLAMACPP_API_KEY": "local-test-key",
            "AUTOPILOT_LLAMACPP_MODEL": "qwen3-0.6b",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch.object(workers, "opencode_executable", return_value="opencode.exe"), \
                 mock.patch.object(workers.shutil, "which", return_value=None):
                runner = workers.available_runner()
        self.assertIsInstance(runner, workers.HybridRunner)
        self.assertEqual([x.kind for x in runner.runners], ["llm_router", "opencode", "qwen"])
        self.assertEqual(runner.runners[2].endpoint, "http://127.0.0.1:9931/v1/chat/completions")

    def test_local_qwen_rejects_non_loopback_endpoints(self):
        with self.assertRaises(ValueError):
            workers.LocalQwenRunner("https://example.com/v1", "key", "qwen3-0.6b")

    def test_local_qwen_can_only_write_inside_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = workers.LocalQwenRunner("http://127.0.0.1:9931/v1", "key", "qwen3-0.6b")
            with self.assertRaises(ValueError):
                runner._execute_tool("write_output", {"path": "../escaped.txt", "content": "x"}, Path(tmp))
            result = runner._execute_tool("write_output", {"path": "deliverable.md", "content": "# Ready"}, Path(tmp))
            self.assertEqual(result["written"], "deliverable.md")
            self.assertEqual((Path(tmp) / "output" / "deliverable.md").read_text(encoding="utf-8"), "# Ready")
            self.assertFalse((Path(tmp).parent / "escaped.txt").exists())

    def test_local_qwen_tool_call_writes_a_deliverable_through_local_api(self):
        first = {"choices": [{"message": {
            "role": "assistant", "content": None, "tool_calls": [{
                "id": "call-1", "type": "function",
                "function": {"name": "write_output", "arguments": json.dumps({
                    "path": "answer.md", "content": "# Qwen result\nVerified by mocked API."
                })}
            }]
        }}]}
        second = {"choices": [{"message": {"role": "assistant", "content": "The deliverable is saved."}}]}
        with tempfile.TemporaryDirectory() as tmp:
            runner = workers.LocalQwenRunner("http://127.0.0.1:9931/v1", "key", "qwen3-0.6b")
            with mock.patch.object(workers.urllib.request, "urlopen",
                                   side_effect=[FakeHttpResponse(first), FakeHttpResponse(second)]) as request:
                result = runner.run("Create a short answer.", Path(tmp), 60, lambda: None, lambda _: None)
        self.assertEqual(result.returncode, 0)
        self.assertIn("saved", result.output)
        self.assertIn("answer.md", str(Path(tmp) / "output" / "answer.md"))
        self.assertEqual(request.call_count, 2)

    def test_hybrid_does_not_accept_stale_unchanged_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "output"
            output.mkdir()
            (output / "old.txt").write_text("from an earlier attempt", encoding="utf-8")
            primary = FakeRunner("opencode")
            fallback = FakeRunner("qwen", make_file=True)
            result = workers.HybridRunner([primary, fallback]).run(
                "task", Path(tmp), 60, lambda: None, lambda _: None
            )
            self.assertEqual(result.returncode, 0)
            self.assertEqual(primary.calls, 1)
            self.assertEqual(fallback.calls, 1)
            self.assertFalse((output / "old.txt").exists())
            self.assertTrue((output / "deliverable.txt").is_file())


if __name__ == "__main__":
    unittest.main()
