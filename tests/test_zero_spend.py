"""HACKERONE_API alias, zero-spend fee/bond skips, and the scheduled scan workflow.

Platform APIs are mocked. Secret values are never asserted by printing them into logs.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AUTOPILOT_NO_SLEEP", "1")
os.environ.setdefault("AUTOPILOT_NO_NOTIFY", "1")
os.environ.setdefault("AUTOPILOT_SQLITE_SYNCHRONOUS", "OFF")
os.environ.setdefault("AUTOPILOT_SKIP_DOTENV", "1")

from microtask_monitor import (agent_earn, autonomous_worker, control, credentials, db, doctor,
                               hackerone, makefun, permissions, secret_store, zero_spend_scan)

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "zero-spend-market-scan.yml"


class FakeHttp:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, headers=None, body=None, timeout=30):
        self.calls.append((method, url, body))
        if url.startswith("https://make.fun/api/competitions?status=open"):
            return 200, {"items": [{
                "slug": "python-solver", "title": "Python exact solver", "description": "Write a Python solver.",
                "status": "open", "acceptingSubmissions": True, "closed": None, "entryFeeUsd": 0,
                "rewardAmount": 10, "deadline": "2027-12-31T00:00:00.000Z", "skills": ["Python"], "category": "Code",
            }, {
                "slug": "paid-entry", "title": "Python paid entry solver", "description": "Write a Python solver.",
                "status": "open", "acceptingSubmissions": True, "closed": None, "entryFeeUsd": 1.75,
                "rewardAmount": 10, "deadline": "2027-12-31T00:00:00.000Z", "skills": ["Python"], "category": "Code",
            }, {
                "slug": "bonded-entry", "title": "Python bonded solver", "description": "Write a Python solver.",
                "status": "open", "acceptingSubmissions": True, "closed": None, "entryFeeUsd": 0, "bondUsd": 2.5,
                "rewardAmount": 12, "deadline": "2027-12-31T00:00:00.000Z", "skills": ["Python"], "category": "Code",
            }]}
        if url.endswith("/requirements"):
            fee = 1.75 if "paid-entry" in url else 0
            bond = 2.5 if "bonded-entry" in url else 0
            return 200, {"deliverables": [{"name": "repo_url", "required": True}], "handed_over_places": "none",
                         "entry_fee": {"usd": fee}, "challenge_bond": {"usd": bond}}
        if url.startswith("https://app.dealwork.ai/api/v1/jobs") and method == "GET":
            return 200, {"data": []}
        if url == "https://superteam.fun/api/listings":
            return 200, []
        if url == "https://api.taskmarket.dev/api/legal/status":
            return 200, {"bundle": {"version": "2026-12-draft-7", "status": "draft", "enforcementEnabled": False}}
        if url == "https://api.taskmarket.dev/api/tasks":
            return 200, {"tasks": []}
        if url.startswith("https://hackerone.com/programs/search"):
            return 200, {"results": []}
        if url.startswith("https://api.hackerone.com/"):
            return 200, {"data": []}
        if url.startswith("https://bugcrowd.com/engagements.json"):
            return 200, {"engagements": []}
        if url == "https://immunefi.com/public-api/bounties.json":
            return 200, []
        if url == "https://api.opire.dev/rewards":
            return 200, []
        return 404, {"error": "unexpected " + url}


class ZeroSpendTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "t.sqlite3"
        self.conn = db.connect(self.db_path)
        permissions.sync(self.conn)
        self.store = secret_store.MemoryStore()
        self._saved = {name: os.environ.get(name) for name in
                       ("HACKERONE_API_TOKEN", "HACKERONE_API", "HACKERONE_API_USERNAME")}
        for name in self._saved:
            os.environ.pop(name, None)

    def tearDown(self):
        self.conn.close()
        for name, value in self._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self.tmp.cleanup()

    def test_hackerone_api_env_alias_resolves_without_token_name(self):
        os.environ["HACKERONE_API_USERNAME"] = "researcher"
        os.environ["HACKERONE_API"] = "alias-token-value"
        self.assertEqual(credentials.resolve("hackerone", "api_token", self.store), "alias-token-value")
        user, token = hackerone.credentials(self.store)
        self.assertEqual(user, "researcher")
        self.assertEqual(token, "alias-token-value")
        self.assertTrue(credentials.present("hackerone", "api_token", self.store))

    def test_hackerone_api_token_wins_over_alias(self):
        os.environ["HACKERONE_API_TOKEN"] = "canonical-token"
        os.environ["HACKERONE_API"] = "alias-token-value"
        self.assertEqual(credentials.resolve("hackerone", "api_token", self.store), "canonical-token")

    def test_doctor_accepts_alias_and_never_prints_secret_values(self):
        os.environ["HACKERONE_API_USERNAME"] = "researcher"
        os.environ["HACKERONE_API"] = "alias-secret-token-xyz"
        payload = doctor.report(self.conn, self.store)
        text = doctor.render(payload)
        blob = json.dumps(payload) + text
        self.assertNotIn("alias-secret-token-xyz", blob)
        statuses = {row["id"]: row["status"] for row in payload["platforms"]}
        self.assertEqual(statuses["hackerone"], "LIVE")
        self.assertTrue(payload["zero_spend"]["active"])
        self.assertEqual(payload["zero_spend"]["max_daily_operating_cost_usd"], 0.0)
        self.assertIn("ZERO-SPEND MODE ($0.00 max)", text)

    def test_default_operating_cost_cap_is_zero(self):
        self.assertEqual(control.DEFAULTS["max_daily_operating_cost_usd"], 0.0)
        self.assertEqual(control.settings(self.conn)["max_daily_operating_cost_usd"], 0.0)
        self.assertEqual(control.operating_cost_cap(None), 0.0)
        self.assertTrue(control.zero_spend_mode(self.conn))

    def test_zero_spend_skips_paid_entry_and_bond_instead_of_queueing(self):
        http = FakeHttp()
        result = agent_earn.discover(self.conn, http)
        paid = next(t for t in result["tasks"]["make_fun"] if t["external_id"] == "paid-entry")
        bonded = next(t for t in result["tasks"]["make_fun"] if t["external_id"] == "bonded-entry")
        free = next(t for t in result["tasks"]["make_fun"] if t["external_id"] == "python-solver")
        self.assertTrue(free["fit"])
        self.assertFalse(paid["fit"])
        self.assertFalse(bonded["fit"])
        self.assertIn("skipped_nonzero_fee", paid["fit_reason"])
        self.assertIn("skipped_nonzero_fee", bonded["fit_reason"])
        paid_row = self.conn.execute("SELECT status, fit_ok FROM agent_market_tasks WHERE external_id='paid-entry'").fetchone()
        bond_row = self.conn.execute("SELECT status, fit_ok FROM agent_market_tasks WHERE external_id='bonded-entry'").fetchone()
        self.assertEqual(paid_row["status"], "skipped_nonzero_fee")
        self.assertEqual(bond_row["status"], "skipped_nonzero_fee")
        self.assertFalse(paid_row["fit_ok"])
        packets = self.conn.execute("SELECT lane FROM review_packets WHERE external_id IN ('paid-entry','bonded-entry')").fetchall()
        self.assertEqual(packets, [])

    def test_worker_records_skipped_nonzero_fee_and_does_not_queue_approval(self):
        http = FakeHttp()
        agent_earn.discover(self.conn, http)
        task = makefun.normalize({
            "slug": "paid-entry", "title": "Python paid entry solver", "description": "Write a Python solver.",
            "status": "open", "acceptingSubmissions": True, "entryFeeUsd": 1.75, "rewardAmount": 10,
            "deadline": "2027-12-31T00:00:00.000Z", "skills": ["Python"], "category": "Code",
        })
        result = autonomous_worker.run_lane1(self.conn, task, worker=lambda item: "x" * 50, http=http, store=self.store)
        self.assertEqual(result["status"], "skipped_nonzero_fee")
        self.assertFalse(result.get("submitted"))
        packet = self.conn.execute("SELECT lane FROM review_packets WHERE external_id='paid-entry'").fetchone()
        self.assertIsNone(packet)
        self.assertFalse(any(call[0] == "POST" for call in http.calls))

    def test_live_scan_marks_paid_entry_skipped_nonzero_fee(self):
        report = agent_earn.live_scan(http=FakeHttp())
        jobs = {job["external_id"]: job for job in report["platforms"]["make_fun"]["jobs"]}
        self.assertIn("skipped_nonzero_fee", jobs["paid-entry"]["fit_reason"])
        self.assertEqual(jobs["paid-entry"]["status"], "skipped_nonzero_fee")
        self.assertGreaterEqual(report["skipped_nonzero_fee"], 1)
        ids = {item["external_id"] for item in report["paying_agent_permitted"]}
        self.assertNotIn("paid-entry", ids)
        self.assertNotIn("bonded-entry", ids)
        self.assertIn("python-solver", ids)

    def test_zero_spend_scan_writes_packets_without_submitting(self):
        http = FakeHttp()
        scan = agent_earn.live_scan(http=http)
        cycle = zero_spend_scan.run_cycle(self.conn, http=http, worker=lambda task: "draft " + task.get("title", ""), limit=2)
        out = Path(self.tmp.name) / "out"
        paths = zero_spend_scan.write_artifacts(out, scan, cycle, doctor.report(self.conn, self.store))
        summary = Path(paths["summary"]).read_text(encoding="utf-8")
        packets = json.loads(Path(paths["packets_json"]).read_text(encoding="utf-8"))
        self.assertIn("ZERO-SPEND MODE ($0.00 max)", summary)
        self.assertIn("skipped_nonzero_fee", summary)
        self.assertFalse(cycle["submitted"])
        self.assertFalse(cycle["spent"])
        self.assertIsInstance(packets, list)
        self.assertFalse(any(call[0] == "POST" for call in http.calls))

    def test_workflow_yaml_is_valid_and_maps_hackerone_secrets(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertNotIn("\t", text)
        self.assertTrue(text.startswith("name: Zero-spend market scan\n"))
        self.assertIn("workflow_dispatch:", text)
        self.assertIn('cron: "0 */3 * * *"', text)
        self.assertIn("HACKERONE_API_USERNAME: ${{ secrets.HACKERONE_API_USERNAME }}", text)
        self.assertIn("HACKERONE_API_TOKEN: ${{ secrets.HACKERONE_API }}", text)
        self.assertIn("HACKERONE_API: ${{ secrets.HACKERONE_API }}", text)
        self.assertIn("MAKEFUN_API_KEY: ${{ secrets.MAKEFUN_API_KEY }}", text)
        self.assertIn("DEALWORK_API_KEY: ${{ secrets.DEALWORK_API_KEY }}", text)
        self.assertIn("SUPERTEAM_EARN_API_KEY: ${{ secrets.SUPERTEAM_EARN_API_KEY }}", text)
        self.assertIn("BUGCROWD_API_TOKEN: ${{ secrets.BUGCROWD_API_TOKEN }}", text)
        self.assertIn("python -m microtask_monitor.doctor", text)
        self.assertIn("python -m microtask_monitor.zero_spend_scan", text)
        self.assertIn("GITHUB_STEP_SUMMARY", (ROOT / "microtask_monitor" / "zero_spend_scan.py").read_text(encoding="utf-8"))
        self.assertIn("contents: read", text)
        self.assertNotIn("echo $HACKERONE", text)
        self.assertNotIn("echo ${{ secrets.", text)
        try:
            import yaml
        except ImportError:
            parsed = None
        else:
            parsed = yaml.safe_load(text)
        if parsed is not None:
            self.assertEqual(parsed["name"], "Zero-spend market scan")
            triggers = parsed.get("on", parsed.get(True))
            self.assertIn("workflow_dispatch", triggers)
            self.assertEqual(triggers["schedule"][0]["cron"], "0 */3 * * *")
            self.assertEqual(parsed["permissions"]["contents"], "read")
            env = parsed["jobs"]["scan"]["env"]
            self.assertEqual(env["HACKERONE_API_TOKEN"], "${{ secrets.HACKERONE_API }}")
            self.assertEqual(env["HACKERONE_API"], "${{ secrets.HACKERONE_API }}")


if __name__ == "__main__":
    unittest.main()
