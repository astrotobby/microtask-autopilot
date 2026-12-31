"""Operating-cost ledger, cost-aware ranking, rate limits, checkpoints and daemon shutdown."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

os.environ.setdefault("AUTOPILOT_SQLITE_SYNCHRONOUS", "OFF")
os.environ.setdefault("AUTOPILOT_NO_NOTIFY", "1")
os.environ.setdefault("AUTOPILOT_NO_SLEEP", "1")

from microtask_monitor import cloud_service, control, db, ledger, orchestrator, rate_limit, scheduler, task_intel


ROOT = Path(__file__).resolve().parents[1]


class CostLedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "pnl.sqlite3"
        self.conn = db.connect(self.path)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_cost_requires_confirmation_reference_and_real_amount(self):
        with self.assertRaises(ledger.LedgerError):
            ledger.record_cost(self.conn, 1.5, "USD", "llm", "INV-1", confirmed_by_user=False)
        with self.assertRaises(ledger.LedgerError):
            ledger.record_cost(self.conn, 1.5, "USD", "llm", "", confirmed_by_user=True)
        with self.assertRaises(ledger.LedgerError):
            ledger.record_cost(self.conn, -2, "USD", "llm", "INV-1", confirmed_by_user=True)
        with self.assertRaises(ledger.LedgerError):
            ledger.record_cost(self.conn, 1.5, "US", "llm", "INV-1", confirmed_by_user=True)
        with self.assertRaises(ledger.LedgerError):
            ledger.record_cost(self.conn, 1.5, "USD", "made_up", "INV-1", confirmed_by_user=True)
        with self.assertRaises(ledger.LedgerError):
            ledger.record_cost(self.conn, 1.5, "USD", "llm", "api_key=abcd", confirmed_by_user=True)
        future = (date.today() + timedelta(days=1)).isoformat()
        with self.assertRaises(ledger.LedgerError):
            ledger.record_cost(self.conn, 1.5, "USD", "hosting", "INV-1", incurred_on=future, confirmed_by_user=True)

    def test_pnl_uses_recorded_payments_and_costs_only(self):
        recorded = ledger.record_cost(self.conn, 2.5, "USD", "hosting", "render-invoice-2026-12", confirmed_by_user=True)
        self.assertEqual(recorded["amount"], 2.5)
        with db.tx(self.conn):
            self.conn.execute(
                "INSERT INTO payments(amount,currency,received_date,method,reference,platform_id,created_at) VALUES(?,?,?,?,?,?,?)",
                (10.0, "USD", date.today().isoformat(), "paypal", "PAY-1", "direct_client", db.now_iso()))
        view = ledger.view(self.conn)
        self.assertEqual(view["totals"]["money_received"]["by_currency"], {"USD": 10.0})
        self.assertEqual(view["pnl"]["costs_by_currency"], {"USD": 2.5})
        self.assertEqual(view["pnl"]["net_by_currency"], {"USD": 7.5})
        self.assertEqual(view["operating_costs"][0]["reference"], "render-invoice-2026-12")
        self.assertNotIn("advertised", json.dumps(view["pnl"]))

    def test_planning_estimate_is_not_written_to_the_cost_table(self):
        control.update_settings(self.conn, {"planning_cost_per_ai_run_usd": 0.4})
        cost, basis = ledger.planning_execution_cost(self.conn, {"id": None}, "AI_ASSISTED_WITH_PERMISSION")
        self.assertEqual(cost, 0.4)
        self.assertIn("planning estimate", basis)
        self.assertEqual(ledger.cost_totals(self.conn)["count"], 0)
        eco = task_intel.economics(
            {}, {"compensation": 10, "currency": "USD", "estimated_minutes": 30, "payment_status": "documented"},
            "AI_ASSISTED_WITH_PERMISSION", "writing", {"accepted": 0, "rejected": 0, "paid": 0, "similar": 0},
            cost=0.4, cost_basis=basis)
        self.assertEqual(eco["execution_cost"], 0.4)
        self.assertLess(eco["net_value"], eco["risk_adjusted_value"])

    def test_daily_cost_cap_blocks_new_work(self):
        ledger.record_cost(self.conn, 5.0, "USD", "llm", "meter-1", confirmed_by_user=True)
        control.update_settings(self.conn, {"max_daily_operating_cost_usd": 5.0})
        assignment = {"id": 1, "platform_id": "direct_client", "title": "t", "instructions": "i", "ai_use": "allowed",
                      "stage": "accepted",
                      "intel": {"automation_class": "DETERMINISTIC_LOCAL_PROCESSING", "category": "data_processing",
                                "economics": {"advertised": 10.0, "currency": "USD", "estimated_minutes": 5,
                                              "execution_cost": 0.1, "net_value": 8.0}}}
        reasons = orchestrator.authorize(self.conn, assignment, probe={"disk_mb": 10**6, "memory_mb": 10**6})["reasons"]
        self.assertTrue(any("daily cost cap" in r for r in reasons))

    def test_zero_daily_cost_cap_allows_free_work_and_blocks_paid_cost(self):
        self.assertEqual(control.settings(self.conn)["max_daily_operating_cost_usd"], 0.0)
        probe = {"disk_mb": 10**6, "memory_mb": 10**6}
        free = {"id": 1, "platform_id": "direct_client", "title": "t", "instructions": "i", "ai_use": "allowed",
                "stage": "accepted",
                "intel": {"automation_class": "DETERMINISTIC_LOCAL_PROCESSING", "category": "data_processing",
                          "economics": {"advertised": 10.0, "currency": "USD", "estimated_minutes": 5,
                                        "execution_cost": 0.0, "net_value": 8.0}}}
        free_reasons = orchestrator.authorize(self.conn, free, probe=probe)["reasons"]
        self.assertFalse(any("cost cap" in r or "$0/day" in r for r in free_reasons))
        paid = {**free, "intel": {**free["intel"], "economics": {**free["intel"]["economics"], "execution_cost": 0.01}}}
        paid_reasons = orchestrator.authorize(self.conn, paid, probe=probe)["reasons"]
        self.assertTrue(any("$0/day" in r for r in paid_reasons))
        ledger.record_cost(self.conn, 1.0, "USD", "llm", "already-spent", confirmed_by_user=True)
        still_free = orchestrator.authorize(self.conn, free, probe=probe)["reasons"]
        self.assertFalse(any("cost cap" in r or "$0/day" in r for r in still_free))
        from microtask_monitor import permissions
        self.assertTrue(permissions.decide(self.conn, "opentrain_ai", "public_discovery")["allowed"])


class RateLimitTests(unittest.TestCase):
    def test_token_bucket_blocks_after_burst(self):
        limiter = rate_limit.RateLimiter(rate_per_minute=60, burst=2)
        self.assertTrue(limiter.allow("a", now=100.0))
        self.assertTrue(limiter.allow("a", now=100.0))
        self.assertFalse(limiter.allow("a", now=100.0))
        self.assertTrue(limiter.allow("a", now=101.1))
        self.assertTrue(limiter.allow("b", now=100.0))

    def test_disable_switch_is_honoured(self):
        with mock.patch.dict(os.environ, {"AUTOPILOT_NO_RATE_LIMIT": "1"}):
            self.assertTrue(rate_limit.allow_local_write("loopback"))
            self.assertTrue(rate_limit.allow_cloud_admin("127.0.0.1"))


class CheckpointAndShutdownTests(unittest.TestCase):
    def test_scheduler_writes_and_recovers_from_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "sched.sqlite3"
            ran = []
            job = scheduler.Job("probe", 1, lambda s, c, n: ran.append("ok") or "ok")
            engine = scheduler.Scheduler(db_path, jobs=[job])
            results = engine.run_pending()
            self.assertTrue(results[0]["ok"])
            checkpoint = engine.read_checkpoint()
            self.assertEqual(checkpoint["ran"], ["probe"])
            recovered = engine.recover_after_restart()
            self.assertEqual(recovered["last_checkpoint"]["ran"], ["probe"])

    def test_cloud_sigterm_sets_stop_and_is_installable(self):
        cloud_service._stop.clear()
        cloud_service.request_shutdown(15)
        self.assertTrue(cloud_service._stop.is_set())
        cloud_service._stop.clear()
        cloud_service.install_signal_handlers()

    def test_linux_watchdog_and_env_example_exist(self):
        script = (ROOT / "watchdog-autopilot.sh").read_text(encoding="utf-8")
        self.assertIn("/api/healthz", script)
        self.assertIn("local_server.py", script)
        self.assertIn("--once", script)
        self.assertIn("unrecognized process", script)
        env = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertIn("AUTOPILOT_ADMIN_TOKEN=", env)
        self.assertNotRegex(env, r"AUTOPILOT_ADMIN_TOKEN=.+")
        self.assertIn("Never commit real values", env)
        self.assertIn("AUTOPILOT_RUNTIME=local", env)
        local_env = (ROOT / ".env.local.example").read_text(encoding="utf-8")
        self.assertIn("AUTOPILOT_ALLOW_PAID_RUNNER=0", local_env)
        self.assertIn("AUTOPILOT_ENABLE_CLOUD_AI=false", local_env)
        self.assertNotRegex(local_env, r"(?i)(api[_-]?key|token|password)=.+")

    def test_local_server_registers_graceful_shutdown(self):
        src = (ROOT / "microtask_monitor" / "local_server.py").read_text(encoding="utf-8")
        self.assertIn("SIGTERM", src)
        self.assertIn("worker.join(timeout=20)", src)
        self.assertIn("rate_limit.allow_local_write", src)
        self.assertIn("Too many write requests", src)


class MigrationCostTableTests(unittest.TestCase):
    def test_fresh_database_has_operating_costs(self):
        with tempfile.TemporaryDirectory() as tmp, db.session(Path(tmp) / "a.sqlite3") as conn:
            self.assertEqual(db.user_version(conn), db.LATEST_VERSION)
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn("operating_costs", tables)


if __name__ == "__main__":
    unittest.main()
