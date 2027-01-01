"""Seven-market router, bounty fail-closed gates, scope checks and the $10/day target.

Platform APIs are mocked. No live account, exploit, or submission is used.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AUTOPILOT_NO_SLEEP", "1")
os.environ.setdefault("AUTOPILOT_NO_NOTIFY", "1")
os.environ.setdefault("AUTOPILOT_SQLITE_SYNCHRONOUS", "OFF")

from microtask_monitor import (agent_earn, agent_http, bounty_research, bugcrowd, control, daily_target, db,
                               hackerone, immunefi, permissions, taskmarket)

ROOT = Path(__file__).resolve().parents[1]


class SevenMarketTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name) / "t.sqlite3")
        permissions.sync(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_registry_and_evidence_keep_bounty_submission_fail_closed(self):
        for pid in ("hackerone", "bugcrowd", "immunefi"):
            profile = permissions.profile(pid)
            self.assertEqual(profile["actions"]["public_discovery"]["result"], "permitted", pid)
            self.assertNotEqual(profile["actions"]["task_execution"]["result"], "permitted", pid)
            self.assertNotEqual(profile["actions"]["auto_submission"]["result"], "permitted", pid)
            self.assertLess(profile["level"], 4, pid)
        self.assertEqual(hackerone.submit_report()["submitted"], False)
        self.assertEqual(bugcrowd.submit_report()["submitted"], False)
        self.assertEqual(immunefi.submit_report()["submitted"], False)
        self.assertEqual(bounty_research.submit_packet()["submitted"], False)

    def test_taskmarket_stays_gated_on_draft_legal_bundle(self):
        legal = taskmarket.legal_status(lambda *a, **k: (200, {"bundle": {"version": "2026-12-draft-7", "status": "draft", "enforcementEnabled": False}}))
        self.assertFalse(legal["execution_allowed"])
        task = taskmarket.normalize({"id": "t1", "status": "open", "phase": "active", "reward": "5000000",
                                     "description": "Title: Paid task"})
        ok, reason = taskmarket.fit(task, legal)
        self.assertFalse(ok)
        self.assertIn("draft", reason.lower())

    def test_scope_check_and_anti_slop_gate(self):
        program = immunefi.normalize({"project": "Vault", "slug": "vault", "maxBounty": 1000, "inviteOnly": False,
                                      "assets": [{"url": "https://github.com/acme/vault"}]})
        self.assertTrue(bounty_research.is_target_in_scope(program, "https://github.com/acme/vault")["in_scope"])
        self.assertFalse(bounty_research.is_target_in_scope(program, "https://evil.example")["in_scope"])
        packet = bounty_research.prepare_packet(program, "https://github.com/acme/vault")
        self.assertEqual(packet["quality_gate"]["status"], "FAIL")
        self.assertFalse(packet["quality_gate"]["submission_allowed"])
        packet.update({
            "reproduction_steps": "Run the local Foundry fork test and observe the invariant break.",
            "impact_proof": "Funds can be withdrawn twice from the vault share accounting.",
            "poc_checklist": {"runnable_poc": True, "no_live_mainnet": True, "no_public_testnet": True, "in_scope_only": True},
            "human_review_signoff": True,
        })
        self.assertEqual(bounty_research.anti_slop_gate(packet)["status"], "PASS")
        packet["notes"] = "tested on mainnet"
        self.assertEqual(bounty_research.anti_slop_gate(packet)["status"], "FAIL")

    def test_bugcrowd_submission_guardrails(self):
        guard = bugcrowd.submission_guard([{"state": "new", "created_at": "2026-12-31T00:00:00Z"}])
        self.assertTrue(guard["blocked"])
        self.assertFalse(guard["automatic_submission"])

    def test_http_rejects_ip_literals_and_unknown_hosts(self):
        with self.assertRaises(agent_http.AgentHttpError):
            agent_http.request_json("GET", "https://127.0.0.1/secret")
        with self.assertRaises(agent_http.AgentHttpError):
            agent_http.request_json("GET", "https://example.com/api")

    def test_daily_target_uses_recorded_payments_only(self):
        self.assertEqual(control.settings(self.conn)["daily_earnings_target_usd"], 10.0)
        empty = daily_target.progress(self.conn, "2026-12-31")
        self.assertEqual(empty["received_usd_today"], 0)
        self.assertEqual(empty["remaining_usd"], 10.0)
        self.conn.execute("""INSERT INTO payments(amount, currency, received_date, method, reference, created_at)
                             VALUES(4, 'USD', '2026-12-31', 'paypal', 'pay-1', '2026-12-31T00:00:00+00:00')""")
        self.conn.execute("""INSERT INTO agent_market_earnings(platform_id, external_id, kind, amount_text, currency, reference, recorded_at)
                             VALUES('dealwork', 'job-1', 'advertised_not_received', '100', 'USD', 'adv-1', '2026-12-31T00:00:00+00:00')""")
        mid = daily_target.progress(self.conn, "2026-12-31")
        self.assertEqual(mid["received_usd_today"], 4)
        self.assertEqual(mid["remaining_usd"], 6)
        self.assertFalse(mid["hit_target"])
        self.conn.execute("""INSERT INTO payments(amount, currency, received_date, method, reference, created_at)
                             VALUES(7, 'USD', '2026-12-31', 'paypal', 'pay-2', '2026-12-31T00:00:00+00:00')""")
        done = daily_target.progress(self.conn, "2026-12-31")
        self.assertTrue(done["hit_target"])
        self.assertEqual(done["surplus_usd"], 1)
        self.assertGreaterEqual(done["days_hit_streak"], 1)
        self.assertIn("daily_earnings_target_usd", json.loads((ROOT / "microtask_monitor" / "profile.json").read_text()))

    def test_discover_records_seven_markets_and_does_not_queue_bounty_execution(self):
        def http(method, url, headers=None, body=None, timeout=30):
            if url.startswith("https://make.fun/api/competitions"):
                return 200, {"items": []}
            if url.startswith("https://app.dealwork.ai/api/v1/jobs"):
                return 200, {"data": []}
            if url == "https://superteam.fun/api/listings":
                return 200, []
            if url.endswith("/legal/status"):
                return 200, {"bundle": {"version": "2026-12-draft-7", "status": "draft", "enforcementEnabled": False}}
            if url.endswith("/api/tasks"):
                return 200, {"tasks": []}
            if "programs/search" in url:
                return 200, {"results": [{"handle": "acme", "name": "Acme", "meta": {"submission_state": "open", "offers_bounties": True, "minimum_bounty": 200}}]}
            if "engagements.json" in url:
                return 200, {"engagements": [{"name": "Acme", "briefUrl": "/engagements/acme", "accessStatus": "open", "rewardSummary": {"maxReward": "$500"}}]}
            if url.endswith("bounties.json"):
                return 200, [{"project": "Vault", "slug": "vault", "maxBounty": 9000, "assets": [{"url": "https://github.com/acme/vault"}]}]
            if url == "https://api.opire.dev/rewards":
                return 200, []
            return 404, {}
        result = agent_earn.discover(self.conn, http)
        self.assertEqual(set(result["found"]), set(agent_earn.PLATFORMS))
        self.assertEqual(result["errors"], {})
        row = self.conn.execute("SELECT status, fit_ok FROM agent_market_tasks WHERE platform_id='hackerone'").fetchone()
        self.assertEqual(row["status"], "review_packet")
        blocked = agent_earn.run_one(self.conn, "hackerone", "acme", worker=lambda task: "x" * 50)
        self.assertFalse(blocked["ok"])
        self.assertIn("research packets", blocked["reason"])

    def test_env_example_lists_optional_bounty_credentials_without_values(self):
        text = (ROOT / ".env.example").read_text(encoding="utf-8")
        for name in ("HACKERONE_API_USERNAME=", "HACKERONE_API_TOKEN=", "HACKERONE_API=", "BUGCROWD_API_TOKEN="):
            self.assertIn(name, text)
            self.assertNotRegex(text, name + r"\S")


if __name__ == "__main__":
    unittest.main()
