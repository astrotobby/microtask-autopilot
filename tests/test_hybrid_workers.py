import os
import unittest
from pathlib import Path
from unittest import mock

from microtask_monitor import workers


class FakeRunner:
    def __init__(self, kind, result=None, error=None):
        self.kind = kind
        self.result = result
        self.error = error
        self.calls = 0

    def run(self, prompt, cwd, timeout, should_stop, log):
        self.calls += 1
        if self.error:
            raise self.error
        return self.result


class HybridRunnerTests(unittest.TestCase):
    def test_hybrid_tries_free_primary_then_fallback_after_failure(self):
        primary = FakeRunner("opencode", result=workers.RunResult(1, "provider unavailable"))
        fallback = FakeRunner("codex", result=workers.RunResult(0, "completed"))
        runner = workers.HybridRunner([primary, fallback])
        logs = []
        result = runner.run("task", Path("."), 60, lambda: None, logs.append)
        self.assertEqual(result.returncode, 0)
        self.assertEqual((primary.calls, fallback.calls), (1, 1))
        self.assertTrue(any("fallback codex" in line.lower() for line in logs))

    def test_hybrid_does_not_fallback_after_user_stop(self):
        primary = FakeRunner("opencode", error=workers.Stopped("paused by owner"))
        fallback = FakeRunner("codex", result=workers.RunResult(0, "should not run"))
        with self.assertRaises(workers.Stopped):
            workers.HybridRunner([primary, fallback]).run("task", Path("."), 60, lambda: "paused", lambda _: None)
        self.assertEqual(fallback.calls, 0)

    def test_free_hybrid_selects_opencode_and_does_not_enable_paid_fallback(self):
        with mock.patch.dict(os.environ, {"AUTOPILOT_RUNTIME": "local", "AUTOPILOT_AI_STRATEGY": "hybrid"}, clear=True):
            with mock.patch.object(workers, "opencode_executable", return_value="/bin/opencode"), \
                 mock.patch.object(workers.shutil, "which", side_effect=lambda name: "/bin/" + name):
                runner = workers.available_runner()
        self.assertIsInstance(runner, workers.HybridRunner)
        self.assertEqual([r.kind for r in runner.runners], ["opencode"])
        self.assertEqual(runner.runners[0].model, workers.OPENCODE_MODEL_DEFAULT)

    def test_paid_fallback_requires_explicit_opt_in_and_key(self):
        env = {"AUTOPILOT_RUNTIME": "local", "AUTOPILOT_AI_STRATEGY": "hybrid",
               "AUTOPILOT_ALLOW_PAID_RUNNER": "1", "CODEX_API_KEY": "test-key"}
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch.object(workers, "opencode_executable", return_value="/bin/opencode"), \
                 mock.patch.object(workers.shutil, "which", side_effect=lambda name: "/bin/" + name):
                runner = workers.available_runner()
        self.assertEqual([r.kind for r in runner.runners], ["opencode", "codex"])

    def test_cloud_ai_remains_disabled_without_explicit_opt_in(self):
        env = {"AUTOPILOT_RUNTIME": "cloud", "AUTOPILOT_AI_STRATEGY": "hybrid", "CODEX_API_KEY": "test-key"}
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch.object(workers.shutil, "which", return_value="/bin/codex"):
                self.assertIsNone(workers.available_runner())


if __name__ == "__main__":
    unittest.main()
