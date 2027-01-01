"""Verify-before-submit sandbox: pass, retry-and-pass, fail-closed, and cleanup."""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AUTOPILOT_NO_SLEEP", "1")
os.environ.setdefault("AUTOPILOT_SQLITE_SYNCHRONOUS", "OFF")

from microtask_monitor import sandbox_verify

PASS_PATCH = """diff --git a/adder.py b/adder.py
index 1111111..2222222 100644
--- a/adder.py
+++ b/adder.py
@@ -1,2 +1,2 @@
 def add(a, b):
-    return a - b
+    return a + b
"""

BAD_PATCH = """diff --git a/adder.py b/adder.py
index 1111111..2222222 100644
--- a/adder.py
+++ b/adder.py
@@ -1,2 +1,2 @@
 def add(a, b):
-    return a - b
+    return a * b
"""


def make_repo(root: Path) -> Path:
    repo = root / "src"
    repo.mkdir()
    (repo / "adder.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (repo / "test_adder.py").write_text(
        "import unittest\nfrom adder import add\n\n"
        "class T(unittest.TestCase):\n"
        "    def test_add(self):\n"
        "        self.assertEqual(add(2, 3), 5)\n",
        encoding="utf-8")
    return repo


class SandboxVerifyTests(unittest.TestCase):
    def test_pass_when_patch_fixes_the_failing_test(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp))
            result = sandbox_verify.verify_before_submit(
                "https://github.com/acme/adder.git", PASS_PATCH, "add should sum",
                source_path=repo, max_retries=0)
            self.assertEqual(result["status"], "PASS", result)
            self.assertIn("return a + b", result["diff"])
            self.assertTrue(result["cleaned"])
            self.assertFalse(result["submitted"])

    def test_retry_and_pass_uses_the_injected_fixer(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp))
            calls = {"n": 0}

            def fixer(_ctx):
                calls["n"] += 1
                return PASS_PATCH

            result = sandbox_verify.verify_before_submit(
                "https://github.com/acme/adder.git", BAD_PATCH, "add should sum",
                source_path=repo, fixer=fixer, max_retries=2)
            self.assertEqual(result["status"], "PASS", result)
            self.assertGreaterEqual(calls["n"], 1)
            self.assertTrue(result["cleaned"])

    def test_fail_closed_when_tests_never_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp))

            def fixer(_ctx):
                return BAD_PATCH

            result = sandbox_verify.verify_before_submit(
                "https://github.com/acme/adder.git", BAD_PATCH, "add should sum",
                source_path=repo, fixer=fixer, max_retries=1)
            self.assertEqual(result["status"], "FAIL")
            self.assertFalse(result["submitted"])
            self.assertTrue(result["cleaned"])

    def test_rejects_non_github_clone_urls(self):
        result = sandbox_verify.verify_before_submit("https://evil.example/repo.git", PASS_PATCH)
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("github.com", result["reason"])
        self.assertTrue(result["cleaned"])

    def test_empty_diff_is_not_clean(self):
        ok, reason = sandbox_verify._clean_diff("")
        self.assertFalse(ok)
        self.assertIn("empty", reason)


if __name__ == "__main__":
    unittest.main()
