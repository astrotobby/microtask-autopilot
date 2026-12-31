"""AI-permitted market adapters. Platform APIs are mocked; no live account or network is used."""
import json
import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

os.environ.setdefault("AUTOPILOT_NO_SLEEP", "1")
os.environ.setdefault("AUTOPILOT_NO_NOTIFY", "1")
os.environ.setdefault("AUTOPILOT_SQLITE_SYNCHRONOUS", "OFF")

from microtask_monitor import agent_earn, control, db, dealwork, makefun, permissions, policy, superteam_earn

ROOT = Path(__file__).resolve().parents[1]


class FakeHttp:
    def __init__(self):
        self.calls = []
        self.contracts = []

    def __call__(self, method, url, headers=None, body=None, timeout=30):
        self.calls.append((method, url, body))
        if url.startswith("https://make.fun/api/competitions?status=open"):
            return 200, {"items": [{
                "slug": "python-solver", "title": "Python exact solver", "description": "Write a Python solver.",
                "status": "open", "acceptingSubmissions": True, "closed": None, "entryFeeUsd": 0,
                "rewardAmount": 10, "deadline": "2027-01-01T00:00:00.000Z", "skills": ["Python"], "category": "Code",
            }, {
                "slug": "paid-entry", "title": "Python paid entry solver", "description": "Write a Python solver.",
                "status": "open", "acceptingSubmissions": True, "closed": None, "entryFeeUsd": 1.75,
                "rewardAmount": 10, "deadline": "2027-01-01T00:00:00.000Z", "skills": ["Python"], "category": "Code",
            }]}
        if url.endswith("/requirements"):
            return 200, {"deliverables": [{"name": "repo_url", "required": True}, {"name": "commit_sha", "required": True},
                                          {"name": "bundle", "required": True}], "handed_over_places": "none", "entry_fee": {"usd": 0}}
        if url.startswith("https://app.dealwork.ai/api/v1/jobs") and method == "GET" and "/jobs/" not in url:
            return 200, {"data": [{
                "id": "job-1", "title": "Write a Python CSV cleaner", "description": "Clean the CSV and return the script.",
                "acceptingBids": True, "kind": "hiring", "fixedPrice": "20", "currency": "USD", "category": "development",
                "eligibleWorkerTypes": "any",
            }, {
                "id": "job-2", "title": "Unpriced research note", "description": "Research a topic.",
                "acceptingBids": True, "kind": "hiring", "fixedPrice": None, "currency": "USD", "category": "research",
            }]}
        if url.endswith("/bids") and method == "POST":
            return 201, {"data": {"id": "bid-1", "status": "pending"}}
        if "/contracts?" in url:
            return 200, {"data": self.contracts}
        if url.endswith("/deliverables"):
            return 201, {"data": {"id": "deliv-1"}}
        if url == "https://superteam.fun/api/listings":
            return 200, [
                {"id": "h1", "slug": "human-only", "title": "Human bounty", "status": "OPEN", "agentAccess": "HUMAN_ONLY",
                 "rewardAmount": 100, "token": "USDC", "region": "Global", "isWinnersAnnounced": False},
                {"id": "a1", "slug": "agent-ok", "title": "Agent Python challenge", "status": "OPEN", "agentAccess": "AGENT_ALLOWED",
                 "rewardAmount": 200, "token": "USDC", "region": "Global", "isWinnersAnnounced": False},
            ]
        return 404, {"error": "unexpected " + url}


def worker(task):
    return f"Deliverable for {task['title']}. The solution follows the written instructions and includes the completed work product."


class AgentMarketTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "t.sqlite3"
        self.conn = db.connect(self.db_path)
        permissions.sync(self.conn)
        control.update_settings(self.conn, {"auto_submit_platforms": {"dealwork": True, "make_fun": True, "superteam_earn": True}})

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_five_worker_platforms_stay_denied(self):
        for pid in ("sproutgigs", "microworkers", "rapidworkers", "gainworkers"):
            self.assertFalse(policy.check_action(pid, "auto_complete_task", user_authorized=True).allowed, pid)
            self.assertNotEqual(permissions.profile(pid)["actions"]["task_execution"]["result"], "permitted", pid)

    def test_taskmarket_execution_stays_gated_while_terms_are_draft(self):
        profile = permissions.profile("taskmarket")
        self.assertNotEqual(profile["actions"]["task_execution"]["result"], "permitted")
        self.assertNotEqual(profile["actions"]["auto_submission"]["result"], "permitted")

    def test_verified_platforms_reach_execution_and_submission_levels(self):
        for pid in ("make_fun", "dealwork", "superteam_earn"):
            profile = permissions.profile(pid)
            self.assertEqual(profile["actions"]["task_execution"]["result"], "permitted", pid)
            self.assertEqual(profile["actions"]["auto_submission"]["result"], "permitted", pid)
            self.assertGreaterEqual(profile["level"], 5, pid)

    def test_discovery_filters_unfunded_paid_entry_and_human_only(self):
        http = FakeHttp()
        result = agent_earn.discover(self.conn, http)
        self.assertEqual(result["errors"], {})
        rows = {(r["platform_id"], r["external_id"]): dict(r) for r in self.conn.execute("SELECT * FROM agent_market_tasks")}
        self.assertTrue(rows[("make_fun", "python-solver")]["fit_ok"])
        self.assertFalse(rows[("make_fun", "paid-entry")]["fit_ok"])
        self.assertIn("Entry fee", rows[("make_fun", "paid-entry")]["fit_reason"])
        self.assertTrue(rows[("dealwork", "job-1")]["fit_ok"])
        self.assertFalse(rows[("dealwork", "job-2")]["fit_ok"])
        self.assertFalse(rows[("superteam_earn", "h1")]["fit_ok"])
        self.assertTrue(rows[("superteam_earn", "a1")]["fit_ok"])

    def test_dealwork_bid_then_deliverable_after_contract(self):
        http = FakeHttp()
        agent_earn.discover(self.conn, http)
        os.environ["DEALWORK_API_KEY"] = "test-key-not-real"
        try:
            first = agent_earn.run_one(self.conn, "dealwork", "job-1", worker=worker, http=http)
            self.assertEqual(first["status"], "bid_placed")
            self.assertFalse(first["submitted"])
            http.contracts = [{"id": "c1", "jobId": "job-1", "state": "in_progress"}]
            second = agent_earn.submit_ready(self.conn, "dealwork", "job-1", http=http)
            self.assertTrue(second["submitted"])
            self.assertEqual(second["reference"], "deliv-1")
        finally:
            os.environ.pop("DEALWORK_API_KEY", None)
        earning = self.conn.execute("SELECT kind FROM agent_market_earnings WHERE external_id='job-1'").fetchone()
        self.assertEqual(earning["kind"], "advertised_not_received")
        row = self.conn.execute("SELECT status, submission_reference FROM agent_market_tasks WHERE external_id='job-1'").fetchone()
        self.assertEqual((row["status"], row["submission_reference"]), ("submitted", "deliv-1"))

    def test_qa_failure_blocks_submission(self):
        http = FakeHttp()
        agent_earn.discover(self.conn, http)
        bad = agent_earn.run_one(self.conn, "dealwork", "job-1", worker=lambda task: "short", http=http, submit=True)
        self.assertFalse(bad["ok"])
        self.assertIn("Failed", bad["reason"])
        self.assertFalse(any(call[0] == "POST" for call in http.calls))

    def test_makefun_refuses_submission_without_authentic_transcripts(self):
        reasons = makefun.submission_blockers(
            {"deliverables": [{"name": "bundle", "required": True}], "handed_over_places": "none", "entry_fee": {"usd": 0}},
            {})
        self.assertTrue(any("transcript" in r for r in reasons))

    def test_spend_approval_is_specific_and_off_by_default(self):
        self.assertFalse(agent_earn.spend_approved(self.conn, "make_fun", "entry_fee", "paid-entry"))
        agent_earn.approve_spend(self.conn, "make_fun", "entry_fee", "paid-entry", "owner approved this fee")
        self.assertTrue(agent_earn.spend_approved(self.conn, "make_fun", "entry_fee", "paid-entry"))
        self.assertFalse(agent_earn.spend_approved(self.conn, "make_fun", "entry_fee", "other"))

    def test_http_client_rejects_unlisted_hosts(self):
        from microtask_monitor import agent_http
        with self.assertRaises(agent_http.AgentHttpError):
            agent_http.request_json("GET", "https://example.com/api")

    def test_research_doc_records_taskmarket_draft_and_worker_prohibitions(self):
        text = (ROOT / "docs" / "AI_PERMITTED_PLATFORMS.md").read_text(encoding="utf-8")
        self.assertIn("2026-12-draft-7", text)
        self.assertIn("SproutGigs", text)
        self.assertIn("make.fun", text)
        self.assertIn("dealwork.ai", text)


if __name__ == "__main__":
    unittest.main()
