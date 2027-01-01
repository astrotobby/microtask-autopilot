"""OSS bounty platforms, zero-spend gates, and fail-closed submission.

Network calls are mocked. Algora is never contacted.
"""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AUTOPILOT_NO_SLEEP", "1")
os.environ.setdefault("AUTOPILOT_NO_NOTIFY", "1")
os.environ.setdefault("AUTOPILOT_SQLITE_SYNCHRONOUS", "OFF")
os.environ.setdefault("AUTOPILOT_SKIP_DOTENV", "1")

from microtask_monitor import (agent_earn, agent_http, algora, control, db, doctor, github_pr,
                               onlydust, opire, permissions, polar)

ROOT = Path(__file__).resolve().parents[1]


class FakeHttp:
    def __init__(self, rewards=None):
        self.calls = []
        self.rewards = rewards if rewards is not None else [{
            "id": "rew-1", "title": "Fix the parser crash",
            "url": "https://github.com/acme/parser/issues/12",
            "pendingPrice": {"value": 4200, "unit": "USD_CENT"},
            "programmingLanguages": ["Python"],
            "project": {"isPublic": True, "name": "parser"},
            "claimerUsers": [{"username": "should-not-be-stored"}],
        }, {
            "id": "rew-spam", "title": "Example: auto solve hcaptcha",
            "url": "https://github.com/spam/demo/issues/1",
            "pendingPrice": {"value": 2000, "unit": "USD_CENT"},
            "project": {"isPublic": True},
        }, {
            "id": "rew-fee", "title": "Paid entry bounty",
            "url": "https://github.com/acme/parser/issues/13",
            "pendingPrice": {"value": 5000, "unit": "USD_CENT"},
            "entry_fee_usd": 3, "project": {"isPublic": True},
        }]

    def __call__(self, method, url, headers=None, body=None, timeout=30):
        self.calls.append(url)
        if "algora.io" in url:
            raise AssertionError("Algora must not be contacted")
        if url == "https://api.opire.dev/rewards":
            return 200, self.rewards
        if url.startswith("https://api.github.com/repos/acme/parser/issues/"):
            return 200, {"title": "Fix the parser crash", "body": "Handle empty input.",
                         "state": "open", "repository": {"private": False, "visibility": "public"}}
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
            return 200, {"results": []}
        if "engagements.json" in url:
            return 200, {"engagements": []}
        if url.endswith("bounties.json"):
            return 200, []
        return 404, {"error": url}


class OssBountyPlatformTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name) / "t.sqlite3")
        permissions.sync(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_registry_and_permissions_keep_oss_submission_fail_closed(self):
        for pid in ("opire", "algora", "polar", "onlydust"):
            profile = permissions.profile(pid)
            self.assertNotEqual(profile["actions"]["task_execution"]["result"], "permitted", pid)
            self.assertNotEqual(profile["actions"]["auto_submission"]["result"], "permitted", pid)
            self.assertLess(profile["level"], 4, pid)
        self.assertEqual(permissions.profile("algora")["actions"]["task_execution"]["result"], "prohibited")
        self.assertEqual(opire.submit_claim()["submitted"], False)
        self.assertEqual(algora.submit_pull_request()["submitted"], False)
        self.assertEqual(polar.submit_pull_request()["submitted"], False)
        self.assertEqual(onlydust.submit_pull_request()["submitted"], False)
        self.assertEqual(permissions.profile("make_fun")["level"] >= 4, True)
        self.assertEqual(permissions.profile("dealwork")["level"] >= 4, True)
        self.assertEqual(permissions.profile("superteam_earn")["level"] >= 4, True)

    def test_opire_normalizes_usd_cents_and_drops_claimer_pii(self):
        task = opire.normalize(FakeHttp().rewards[0])
        self.assertEqual(task["reward"], 42.0)
        self.assertEqual(task["github"]["owner"], "acme")
        self.assertNotIn("claimerUsers", task)
        self.assertNotIn("should-not-be-stored", str(task))
        ok, reason = opire.fit(task)
        self.assertTrue(ok, reason)

    def test_zero_spend_skips_fee_and_spam_listings(self):
        fee = opire.normalize(FakeHttp().rewards[2])
        ok, reason = opire.fit(fee)
        self.assertFalse(ok)
        self.assertIn("ZERO-SPEND", reason)
        spam = opire.normalize(FakeHttp().rewards[1])
        ok, reason = opire.fit(spam)
        self.assertFalse(ok)

    def test_discovery_records_opire_and_never_contacts_algora(self):
        http = FakeHttp()
        result = agent_earn.discover(self.conn, http)
        self.assertEqual(result["errors"], {})
        self.assertFalse(any("algora.io" in url for url in http.calls))
        row = self.conn.execute("SELECT status, fit_ok, payload_json FROM agent_market_tasks WHERE platform_id='opire' AND external_id='rew-1'").fetchone()
        self.assertEqual(row["status"], "review_packet")
        self.assertTrue(row["fit_ok"])
        self.assertNotIn("should-not-be-stored", row["payload_json"])
        blocked = agent_earn.run_one(self.conn, "opire", "rew-1", worker=lambda task: "x" * 50)
        self.assertFalse(blocked["ok"])
        self.assertFalse(blocked.get("submitted"))

    def test_closed_platforms_return_no_open_work(self):
        self.assertEqual(algora.list_open(), [])
        self.assertEqual(polar.list_open(), [])
        self.assertEqual(onlydust.list_open(), [])
        self.assertFalse(algora.status()["contacted_algora"])

    def test_http_allows_opire_and_rejects_unknown_hosts(self):
        agent_http._reject_ssrf("https://api.opire.dev/rewards")
        with self.assertRaises(agent_http.AgentHttpError):
            agent_http._reject_ssrf("https://algora.io/bounties")

    def test_github_pr_fails_closed_without_verification_or_auth(self):
        denied = github_pr.submit_verified_pr(verified={"status": "FAIL"})
        self.assertFalse(denied["submitted"])
        os.environ.pop("GITHUB_TOKEN", None)
        os.environ.pop("GH_TOKEN", None)
        blocked = github_pr.submit_verified_pr(verified={"status": "PASS"})
        self.assertFalse(blocked["submitted"])

    def test_doctor_lists_autonomous_recon_and_oss_platforms(self):
        payload = doctor.report(self.conn)
        ids = [row["id"] for row in payload["platforms"]]
        for pid in ("make_fun", "dealwork", "superteam_earn", "taskmarket", "hackerone", "bugcrowd", "immunefi",
                    "opire", "algora", "polar", "onlydust"):
            self.assertIn(pid, ids)
        self.assertEqual(payload["lanes"]["autonomous"], ["make_fun", "dealwork", "superteam_earn"])
        self.assertEqual(control.zero_spend_status(self.conn)["badge"], "ZERO-SPEND MODE ($0.00 max)")
        text = doctor.render(payload)
        self.assertNotIn("ghp_", text)


if __name__ == "__main__":
    unittest.main()
