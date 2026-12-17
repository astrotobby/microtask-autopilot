import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from microtask_monitor.bedrock_runner import BedrockRunner
from microtask_monitor.workers import WorkerError


class BedrockToolSandboxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "input").mkdir()
        (self.root / "output").mkdir()
        self.runner = BedrockRunner()

    def test_write_file_is_confined_to_output(self):
        result = self.runner._tool("write_file", {"path": "output/result.txt", "content": "ok"}, self.root, lambda: None)
        self.assertIn("Wrote output", result)
        self.assertEqual((self.root / "output" / "result.txt").read_text(), "ok")

    def test_write_file_rejects_workspace_root_and_input(self):
        for path in ("README.md", "input/changed.txt", "../outside.txt"):
            with self.subTest(path=path), self.assertRaises(WorkerError):
                self.runner._tool("write_file", {"path": path, "content": "no"}, self.root, lambda: None)

    def test_read_file_rejects_path_escape(self):
        with self.assertRaises(WorkerError):
            self.runner._tool("read_file", {"path": "../outside.txt"}, self.root, lambda: None)

    def test_shell_tool_allows_python_and_blocks_shell_or_network_tools(self):
        with self.assertRaises(WorkerError):
            self.runner._tool("run_command", {"command": "powershell -Command whoami"}, self.root, lambda: None)
        with self.assertRaises(WorkerError):
            self.runner._tool("run_command", {"command": "npm install something"}, self.root, lambda: None)

    def test_opus_tool_loop_writes_deliverable(self):
        tool_response = {
            "content": [{"type": "tool_use", "id": "tool-1", "name": "write_file",
                         "input": {"path": "output/result.txt", "content": "Bedrock loop passed"}}],
            "usage": {"input_tokens": 10, "output_tokens": 5},
        }
        final_response = {"content": [{"type": "text", "text": "Completed."}],
                          "usage": {"input_tokens": 12, "output_tokens": 4}}
        with mock.patch.dict(os.environ, {"AUTOPILOT_ALLOW_PAID_RUNNER": "1"}):
            with mock.patch.object(self.runner, "_post", side_effect=[tool_response, final_response]) as post:
                result = self.runner.run("Write output/result.txt.", self.root, 30, lambda: None, lambda _: None)
        self.assertEqual(result.returncode, 0)
        self.assertEqual((self.root / "output" / "result.txt").read_text(), "Bedrock loop passed")
        self.assertEqual(post.call_count, 2)


if __name__ == "__main__":
    unittest.main()
