"""Autonomous Lane 1 execution, Lane 2 review packets, credentials and doctor.

Platform APIs and the LLM worker are mocked. No live account, exploit or secret is used.
"""
import json
import os
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest import mock

os.environ.setdefault("AUTOPILOT_NO_SLEEP", "1")
os.environ.setdefault("AUTOPILOT_NO_NOTIFY", "1")
os.environ.setdefault("AUTOPILOT_SQLITE_SYNCHRONOUS", "OFF")
os.environ.setdefault("AUTOPILOT_SKIP_DOTENV", "1")

from microtask_monitor import (agent_earn, autonomous_worker, bounty_research, control, credentials, db,
                               doctor, permissions, secret_store)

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
                "rewardAmount": 10, "deadline": "2027-12-31T00:00:00.000Z", "skills": ["Python"], "category": "Code",
            }, {
                "slug": "paid-entry", "title": "Python paid entry solver", "description": "Write a Python solver.",
                "status": "open", "acceptingSubmissions": True, "closed": None, "entryFeeUsd": 1.75,
                "rewardAmount": 10, "deadline": "2027-12-31T00:00:00.000Z", "skills": ["Python"], "category": "Code",
            }]}
        if url.endswith("/requirements"):
            fee = 1.75 if "paid-entry" in url else 0
            return 200, {"deliverables": [{"name": "repo_url", "required": True}, {"name": "commit_sha", "required": True},
                                          {"name": "bundle", "required": True}], "handed_over_places": "none",
                         "entry_fee": {"usd": fee}}
        if url.startswith("https://app.dealwork.ai/api/v1/jobs/job-1"):
            return 200, {"data": {"id": "job-1", "title": "Write a Python CSV cleaner",
                                  "description": "Clean the CSV and return the script.", "acceptingBids": True,
                                  "kind": "hiring", "fixedPrice": "20", "currency": "USD", "category": "development",
                                  "eligibleWorkerTypes": "any"}}
        if url.startswith("https://app.dealwork.ai/api/v1/jobs") and method == "GET":
            return 200, {"data": [{
                "id": "job-1", "title": "Write a Python CSV cleaner", "description": "Clean the CSV and return the script.",
                "acceptingBids": True, "kind": "hiring", "fixedPrice": "20", "currency": "USD", "category": "development",
                "eligibleWorkerTypes": "any",
            }]}
        if url.endswith("/bids") and method == "POST":
            return 201, {"data": {"id": "bid-1", "status": "pending"}}
        if "/contracts?" in url:
            return 200, {"data": self.contracts}
        if url.endswith("/deliverables"):
            return 201, {"data": {"id": "deliv-1"}}
        if url == "https://superteam.fun/api/listings":
            return 200, [
                {"id": "h1", "slug": "human-only", "title": "Human research bounty", "status": "OPEN",
                 "agentAccess": "HUMAN_ONLY", "rewardAmount": 100, "token": "USDC", "region": "Global",
                 "isWinnersAnnounced": False, "description": "Write a research brief."},
                {"id": "a1", "slug": "agent-ok", "title": "Agent Python challenge", "status": "OPEN",
                 "agentAccess": "AGENT_ALLOWED", "rewardAmount": 200, "token": "USDC", "region": "Global",
                 "isWinnersAnnounced": False, "description": "Write a Python challenge solution."},
            ]
        if url.startswith("https://superteam.fun/api/listings/details/"):
            slug = url.rsplit("/", 1)[-1]
            access = "HUMAN_ONLY" if slug == "human-only" else "AGENT_ALLOWED"
            return 200, {"id": "h1" if slug == "human-only" else "a1", "slug": slug, "title": slug,
                         "description": "Full brief for " + slug, "status": "OPEN", "agentAccess": access,
                         "rewardAmount": 100, "token": "USDC", "region": "Global", "isWinnersAnnounced": False}
        if url == "https://superteam.fun/api/agents/submissions/create":
            return 201, {"id": "sub-1"}
        if url == "https://api.taskmarket.dev/api/legal/status":
            return 200, {"bundle": {"version": "2026-12-draft-7", "status": "draft", "enforcementEnabled": False}}
        if url == "https://api.taskmarket.dev/api/tasks":
            return 200, {"tasks": [{"id": "tm-1", "status": "open", "phase": "active", "reward": "2500000",
                                    "description": "Title: Write a Python parser\nDo the work."}]}
        if url.startswith("https://hackerone.com/programs/search"):
            return 200, {"results": [{"handle": "acme", "name": "Acme", "url": "/acme",
                                      "meta": {"submission_state": "open", "offers_bounties": True,
                                               "minimum_bounty": 500, "default_currency": "usd"}}]}
        if url.startswith("https://bugcrowd.com/engagements.json"):
            return 200, {"engagements": [{"name": "Acme BB", "briefUrl": "/engagements/acme", "accessStatus": "open",
                                          "isPrivate": False, "rewardSummary": {"maxReward": "$3,000"}}]}
        if url == "https://immunefi.com/public-api/bounties.json":
            return 200, [{"project": "Vault", "slug": "vault", "maxBounty": 50000, "kyc": False, "inviteOnly": False,
                          "isPaused": False, "language": ["Solidity"], "ecosystem": ["Ethereum"],
                          "assets": [{"url": "https://github.com/acme/vault", "type": "smart_contract"}],
                          "pocPerTypeAndSeverity": ["smart_contract - critical"]}]
        if url.startswith("https://api.github.com/repos/"):
            return 200, {"full_name": "acme/vault", "language": "Solidity", "default_branch": "main",
                         "archived": False, "html_url": "https://github.com/acme/vault",
                         "title": "Issue", "body": "Fix the bug.", "state": "open",
                         "repository": {"private": False, "visibility": "public"}}
        if url == "https://api.opire.dev/rewards":
            return 200, []
        return 404, {"error": "unexpected " + url}


def worker(task):
    return f"Deliverable for {task['title']}. The solution follows the written instructions and includes the completed work product."


class AutonomousPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "t.sqlite3"
        self.conn = db.connect(self.db_path)
        os.environ["AUTOPILOT_AGENT_MARKET_DIR"] = str(Path(self.tmp.name) / "exec")
        permissions.sync(self.conn)
        control.update_settings(self.conn, {"auto_submit_platforms": {"dealwork": True, "make_fun": True, "superteam_earn": True}})
        self.store = secret_store.MemoryStore()

    def tearDown(self):
        self.conn.close()
        os.environ.pop("AUTOPILOT_AGENT_MARKET_DIR", None)
        self.tmp.cleanup()

    def test_credentials_resolve_env_vault_aliases_and_dotenv(self):
        os.environ["MAKEFUN_API_KEY"] = "env-make-key"
        try:
            self.assertEqual(credentials.resolve("make_fun", "api_key", self.store), "env-make-key")
        finally:
            os.environ.pop("MAKEFUN_API_KEY", None)
        self.store.set("makefun", "api_key", "vault-make-key")
        self.assertEqual(credentials.resolve("make_fun", "api_key", self.store), "vault-make-key")
        self.store.set("dealwork", "api_key", "ahk_testtokenvalue")
        self.assertEqual(credentials.resolve("dealwork", "api_key", self.store), "ahk_testtokenvalue")
        self.store.set("llm_openrouter_saved", "api_key", "or-key")
        self.assertTrue(credentials.present("llm_openrouter_saved", "api_key", self.store))
        env_path = Path(self.tmp.name) / ".env"
        env_path.write_text("SUPERTEAM_EARN_API_KEY=from-dotenv\n", encoding="utf-8")
        os.environ.pop("AUTOPILOT_SKIP_DOTENV", None)
        os.environ.pop("SUPERTEAM_EARN_API_KEY", None)
        try:
            loaded = credentials.load_dotenv([env_path])
            self.assertIn("SUPERTEAM_EARN_API_KEY", loaded)
            self.assertEqual(credentials.resolve("superteam_earn", "api_key", self.store), "from-dotenv")
        finally:
            os.environ["AUTOPILOT_SKIP_DOTENV"] = "1"
            os.environ.pop("SUPERTEAM_EARN_API_KEY", None)

    def test_doctor_reports_status_without_printing_secrets(self):
        self.store.set("makefun", "api_key", "super-secret-make-key")
        payload = doctor.report(self.conn, self.store)
        text = doctor.render(payload)
        blob = json.dumps(payload) + text
        self.assertNotIn("super-secret-make-key", blob)
        statuses = {row["id"]: row["status"] for row in payload["platforms"]}
        self.assertEqual(statuses["make_fun"], "LIVE")
        self.assertEqual(statuses["taskmarket"], "READ-ONLY")
        self.assertEqual(statuses["immunefi"], "READ-ONLY")
        self.assertIn(payload["llm_router"]["status"], {"LIVE", "NEEDS KEY"})
        self.assertEqual(payload["zero_spend"]["badge"], "ZERO-SPEND MODE ($0.00 max)")
        self.assertIn("ZERO-SPEND MODE ($0.00 max)", text)
        self.assertIn("store", credentials.store_command("dealwork", "api_key"))
        missing = next(row for row in payload["platforms"] if row["id"] == "dealwork")
        if missing["status"] != "LIVE":
            self.assertIn("doctor --store dealwork/api_key", missing["store_command"])

    def test_doctor_cli_json_never_prints_secrets(self):
        os.environ["BUGCROWD_API_TOKEN"] = "bugcrowd-secret-token"
        try:
            buf = StringIO()
            with mock.patch("sys.stdout", buf):
                code = doctor.main(["--json", "--db", str(self.db_path)])
            self.assertEqual(code, 0)
            self.assertNotIn("bugcrowd-secret-token", buf.getvalue())
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
        finally:
            os.environ.pop("BUGCROWD_API_TOKEN", None)

    def test_entry_fee_gate_queues_owner_approval(self):
        http = FakeHttp()
        agent_earn.discover(self.conn, http)
        control.update_settings(self.conn, {"max_daily_operating_cost_usd": 5.0})
        agent_earn.discover(self.conn, http)
        row = self.conn.execute("SELECT payload_json FROM agent_market_tasks WHERE external_id='paid-entry'").fetchone()
        task = json.loads(row["payload_json"])
        result = autonomous_worker.run_lane1(self.conn, task, worker=worker, http=http, store=self.store)
        self.assertEqual(result["status"], "needs_fee_approval")
        packet = self.conn.execute("SELECT lane, status FROM review_packets WHERE external_id='paid-entry'").fetchone()
        self.assertEqual(packet["lane"], "entry_fee_approval")
        self.assertFalse(any(call[0] == "POST" and "submissions" in call[1] for call in http.calls))

    def test_lane1_dealwork_bids_after_qa(self):
        http = FakeHttp()
        os.environ["DEALWORK_API_KEY"] = "test-key-not-real"
        try:
            agent_earn.discover(self.conn, http)
            row = self.conn.execute("SELECT payload_json FROM agent_market_tasks WHERE external_id='job-1'").fetchone()
            result = autonomous_worker.run_lane1(self.conn, json.loads(row["payload_json"]), worker=worker, http=http)
            self.assertEqual(result["status"], "bid_placed")
            self.assertFalse(result["submitted"])
        finally:
            os.environ.pop("DEALWORK_API_KEY", None)

    def test_lane1_superteam_refuses_human_only_submission(self):
        http = FakeHttp()
        task = {"platform_id": "superteam_earn", "external_id": "h1", "slug": "human-only",
                "title": "Human research bounty", "instructions": "Write a research brief.",
                "agent_access": "HUMAN_ONLY", "reward": 100, "price_disclosed": True, "accepting": True,
                "url": "https://superteam.fun/earn/listing/human-only"}
        result = autonomous_worker.run_lane1(self.conn, task, worker=worker, http=http)
        self.assertFalse(result["ok"])
        self.assertIn("HUMAN_ONLY", result["reason"])
        self.assertFalse(any("submissions/create" in call[1] for call in http.calls))

    def test_lane2_human_only_packet_is_submission_ready_and_not_sent(self):
        http = FakeHttp()
        agent_earn.discover(self.conn, http)
        row = self.conn.execute("SELECT payload_json, fit_ok, status FROM agent_market_tasks WHERE external_id='h1'").fetchone()
        self.assertFalse(row["fit_ok"])
        self.assertEqual(row["status"], "review_packet")
        result = autonomous_worker.run_lane2_superteam(self.conn, json.loads(row["payload_json"]), worker=worker, http=http)
        self.assertTrue(result["ok"])
        self.assertFalse(result["submitted"])
        packet = result["packet"]
        self.assertEqual(packet["lane"], "human_only_deliverable")
        def boom(_task):
            raise RuntimeError("no llm")
        failed = autonomous_worker.run_lane2_superteam(
            self.conn, json.loads(row["payload_json"]), worker=boom, http=http)
        self.assertTrue(failed["ok"])
        self.assertEqual(failed["packet"]["status"], "needs_owner_draft")
        self.assertFalse(failed["submitted"])
        self.assertGreaterEqual(len(packet["deliverable"]), 40)
        self.assertTrue(packet["submission_url"].startswith("https://"))
        self.assertIn("HUMAN_ONLY", packet["agent_access"])
        self.assertTrue(packet["checklist"])
        self.assertFalse(any("submissions/create" in call[1] for call in http.calls))

    def test_lane2_security_packet_enforces_scope_and_anti_slop(self):
        http = FakeHttp()
        program = {
            "platform_id": "immunefi", "external_id": "vault", "title": "Vault",
            "url": "https://immunefi.com/bug-bounty/vault/", "reward": 50000, "currency": "USD",
            "assets": [{"url": "https://github.com/acme/vault"}], "language": ["Solidity"],
        }
        self.assertFalse(bounty_research.is_target_in_scope(program, "https://evil.example")["in_scope"])
        refused = bounty_research.read_only_recon(program, "https://evil.example", http)
        self.assertFalse(refused["ok"])
        allowed = bounty_research.read_only_recon(program, "https://github.com/acme/vault", http)
        self.assertTrue(allowed["ok"])
        self.assertEqual(allowed["github"]["language"], "Solidity")
        result = autonomous_worker.run_lane2_bounty(self.conn, program, http=http)
        packet = result["packet"]
        self.assertFalse(result["submitted"])
        self.assertEqual(packet["quality_gate"]["status"], "FAIL")
        self.assertFalse(packet["quality_gate"]["submission_allowed"])
        self.assertIn("local fork", packet["reproduction_scaffold"])
        self.assertEqual(bounty_research.submit_packet()["submitted"], False)

    def test_makefun_missing_artifacts_become_review_packet(self):
        http = FakeHttp()
        os.environ["MAKEFUN_API_KEY"] = "make-key-not-real"
        try:
            agent_earn.discover(self.conn, http)
            row = self.conn.execute("SELECT payload_json FROM agent_market_tasks WHERE external_id='python-solver'").fetchone()
            result = autonomous_worker.run_lane1(self.conn, json.loads(row["payload_json"]), worker=worker, http=http)
            self.assertFalse(result.get("submitted"))
            self.assertEqual(result.get("status"), "needs_owner_artifacts")
            self.assertIn("transcript", result["reason"].lower())
        finally:
            os.environ.pop("MAKEFUN_API_KEY", None)

    def test_taskmarket_cycle_stays_fail_closed(self):
        http = FakeHttp()
        result = autonomous_worker.cycle(self.conn, worker=worker, http=http, store=self.store, limit=1)
        self.assertFalse(result["taskmarket"]["execution_allowed"])
        self.assertIn("draft", result["taskmarket"]["reason"])
        blocked = agent_earn.run_one(self.conn, "taskmarket", "tm-1", worker=worker, http=http)
        self.assertFalse(blocked["ok"])

    def test_cycle_writes_review_packets_and_daily_target(self):
        http = FakeHttp()
        result = autonomous_worker.cycle(self.conn, worker=worker, http=http, store=self.store, limit=1)
        self.assertTrue(result["ok"])
        self.assertGreaterEqual(len(result["lane2_human_only"]), 1)
        self.assertGreaterEqual(len(result["lane2_bounty"]), 1)
        self.assertEqual(result["daily_target"]["daily_earnings_target_usd"], 10.0)
        packets = autonomous_worker.list_packets(self.conn)
        lanes = {p["lane"] for p in packets}
        self.assertIn("human_only_deliverable", lanes)
        self.assertIn("security_research", lanes)

    def test_deterministic_solver_handles_csv_and_reverse_lines(self):
        csv_task = {"title": "Write a Python CSV cleaner", "instructions": "Clean the CSV columns."}
        self.assertIn("csv.reader", autonomous_worker.deterministic_solve(csv_task))
        rev = {"title": "First to pass: reverse the lines of a file", "instructions": "Write a program"}
        self.assertIn("reversed", autonomous_worker.deterministic_solve(rev))
        self.assertIsNone(autonomous_worker.deterministic_solve({"title": "Open-ended essay", "instructions": "Discuss markets"}))

    def test_review_packets_survive_reopen(self):
        http = FakeHttp()
        autonomous_worker.cycle(self.conn, worker=worker, http=http, store=self.store, limit=1)
        self.conn.close()
        self.conn = db.connect(self.db_path)
        self.assertGreaterEqual(self.conn.execute("SELECT COUNT(*) FROM review_packets").fetchone()[0], 1)
        self.assertEqual(db.user_version(self.conn), db.LATEST_VERSION)

    def test_launcher_scripts_and_dashboard_panels_exist(self):
        ps1 = (ROOT / "scripts" / "start-autopilot.ps1").read_text(encoding="utf-8")
        sh = (ROOT / "scripts" / "start-autopilot.sh").read_text(encoding="utf-8")
        dash = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn("microtask_monitor.doctor", ps1)
        self.assertIn("dealwork_receiver", ps1)
        self.assertIn("/api/daily-target", ps1)
        self.assertIn("microtask_monitor.doctor", sh)
        self.assertIn("local_server.py", sh)
        self.assertIn('id="doctorCard"', dash)
        self.assertIn('id="reviewQueueCard"', dash)
        self.assertIn("/api/doctor", dash)
        self.assertIn("/api/review-queue", dash)
        self.assertIn("ZERO-SPEND MODE ($0.00 max)", dash)
        self.assertIn('id="zeroSpendBadge"', dash)
        self.assertIn('id="doctorZeroSpend"', dash)
        self.assertNotIn("<script src=", dash.lower())

    def test_api_doctor_and_review_queue_endpoints(self):
        from microtask_monitor import local_server
        latest = Path(self.tmp.name) / "latest_report.json"
        evidence = Path(self.tmp.name) / "evidence"
        server = local_server.serve("127.0.0.1", 0, self.db_path, latest, evidence)
        port = server.server_address[1]
        import http.client
        import threading
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", "/api/doctor", headers={"Host": f"127.0.0.1:{port}"})
            resp = conn.getresponse()
            payload = json.loads(resp.read())
            self.assertEqual(resp.status, 200)
            self.assertTrue(payload["ok"])
            self.assertNotIn("super-secret", json.dumps(payload))
            conn.request("GET", "/api/review-queue", headers={"Host": f"127.0.0.1:{port}"})
            resp = conn.getresponse()
            queue = json.loads(resp.read())
            self.assertEqual(resp.status, 200)
            self.assertTrue(queue["ok"])
            conn.close()
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
