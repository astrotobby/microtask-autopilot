import tempfile
import unittest
from pathlib import Path

from microtask_monitor import agent_runtime, db


class AgentRuntimeTests(unittest.TestCase):
    def test_unified_status_reports_real_lifecycle_and_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "agent.sqlite3"
            with db.session(path) as conn:
                result = agent_runtime.view(conn)
                self.assertIn(result["status"], ("degraded", "running", "paused", "stopped"))
                self.assertIn("scheduler", result)
                self.assertIn("assignments", result)
                self.assertIn("execution", result)
                self.assertIn("submissions", result)
                self.assertIn("actual_income", result)
                self.assertIn("platform_readiness", result)
                self.assertFalse(result["platform_readiness"]["enabled"])
                self.assertEqual(result["platform_readiness"]["eligible_platforms"], [])
                self.assertTrue(result["honesty"]["income_rule"].startswith("Only worker-recorded payments"))
                self.assertEqual(result["actual_income"]["count"], 0)

    def test_agent_view_does_not_treat_estimates_as_received_income(self):
        with tempfile.TemporaryDirectory() as tmp:
            with db.session(Path(tmp) / "agent.sqlite3") as conn:
                result = agent_runtime.view(conn)
                self.assertEqual(result["actual_income"]["count"], 0)
                self.assertIn("expected_compensation", result)
                self.assertIn("payment_pending", result)
                self.assertNotEqual(result["expected_compensation"], result["actual_income"])


if __name__ == "__main__":
    unittest.main()
