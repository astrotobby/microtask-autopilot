import copy
import json
import os
import tempfile
import unittest
from unittest import mock
from pathlib import Path

os.environ.setdefault("AUTOPILOT_SQLITE_SYNCHRONOUS", "OFF")

from microtask_monitor import db, policy

CAPS = policy.load_capabilities()
PLATFORMS = json.loads((Path(policy.__file__).parent / "platforms.json").read_text(encoding="utf-8"))["platforms"]
ALL_IDS = [p["id"] for p in PLATFORMS]


class CapabilityRecordTests(unittest.TestCase):
    def test_every_registered_platform_has_a_complete_record(self):
        self.assertEqual(set(CAPS), set(ALL_IDS))
        required = ("levels", "public_discovery", "documented_api", "login_required", "manual_task_access",
                    "permitted_automation", "prohibited_automation", "application_submission",
                    "evidence_submission", "country_eligibility", "payment_verification",
                    "last_policy_verified", "policy_urls")
        for pid, rec in CAPS.items():
            for key in required:
                self.assertIn(key, rec, f"{pid} missing {key}")
            self.assertTrue(rec["levels"])
            self.assertTrue(set(rec["levels"]) <= set(policy.LEVELS), pid)

    def test_only_verified_official_apis_permit_submission_of_completed_work(self):
        api_delivery = {"whop_workforce", "make_fun", "dealwork", "superteam_earn"}
        for pid, rec in CAPS.items():
            self.assertEqual(rec["application_submission"], "human_only", pid)
            if pid in api_delivery:
                self.assertEqual(rec["evidence_submission"], "automation_permitted", pid)
                self.assertIn("automated_submission", rec["execution"])
            else:
                self.assertEqual(rec["evidence_submission"], "human_only", pid)
            self.assertIn("automated_application_submission", rec["prohibited_automation"], pid)
        self.assertEqual(CAPS["whop_workforce"]["permitted_automation"], ["api_read"])

    def test_unverified_policies_are_not_claimed_as_verified(self):
        # Worker-facing terms could not be read for these: they must stay unverified.
        for pid in ("clickworker", "rapidworkers"):
            self.assertIsNone(CAPS[pid]["last_policy_verified"], pid)
            self.assertIn("UNVERIFIED", CAPS[pid]["levels"], pid)
        self.assertEqual(CAPS["opentrain_ai"]["last_policy_verified"], "2026-12-31")
        self.assertEqual(CAPS["reworkio"]["last_policy_verified"], "2026-11-08")
        self.assertTrue(CAPS["opentrain_ai"]["policy_urls"])
        self.assertTrue(CAPS["reworkio"]["policy_urls"])
        for pid in ("gainworkers", "microworkers", "sproutgigs"):
            self.assertEqual(CAPS[pid]["last_policy_verified"], "2026-12-20", pid)
        self.assertEqual(CAPS["handshake_ai"]["last_policy_verified"], "2026-11-09")
        self.assertEqual(CAPS["braintrust"]["last_policy_verified"], "2026-12-31")

    def test_rapidworkers_domain_is_io_not_net(self):
        urls = " ".join(CAPS["rapidworkers"]["policy_urls"])
        self.assertIn("rapidworkers.io", urls)
        self.assertNotIn("rapidworkers.net", urls)

    def test_retired_platforms_are_absent_and_fail_closed(self):
        retired = {"oneforma", "atlas_capture", "alignerr", "afterquery", "usertesting", "prolific", "mindrift"}
        self.assertFalse(retired & set(CAPS))
        for pid in retired:
            for action in ("public_discovery", "api_read", "track_status"):
                self.assertFalse(policy.check_action(pid, action).allowed)


class IndividualReviewTests(unittest.TestCase):
    """Each platform has its own evidence-based review: nothing is blanket-classified as prohibited."""
    def test_every_platform_has_a_review_with_findings_and_a_date(self):
        for pid, rec in CAPS.items():
            r = rec.get("review") or {}
            for key in ("reviewed_on", "public_listing_interface", "automation_clause", "terms_read", "not_read_or_unavailable", "findings"):
                self.assertIn(key, r, f"{pid} review missing {key}")
            self.assertTrue(r["findings"], pid)

    def test_automation_is_prohibited_only_where_the_evidence_says_so(self):
        explicit = {pid for pid, rec in CAPS.items() if "AUTOMATION_PROHIBITED" in rec["levels"]}
        self.assertEqual(explicit, {"microworkers", "handshake_ai", "gainworkers", "reworkio", "sproutgigs", "terac", "algora"})
        for pid in explicit:
            clause = CAPS[pid]["review"]["automation_clause"]
            self.assertTrue(clause.startswith(("explicit_prohibition", "restricted_per_robots", "policy_monitor_only", "undocumented_private")), f"{pid}: {clause}")
        for pid in ("braintrust", "clickworker", "rapidworkers"):
            self.assertNotIn("AUTOMATION_PROHIBITED", CAPS[pid]["levels"], pid)         # no evidence of a prohibition: not claimed
            self.assertFalse(policy.check_action(pid, "public_discovery").allowed, pid)   # ...but no permitted interface either

    def test_unread_terms_are_listed_not_hidden(self):
        for pid in ("clickworker", "sproutgigs", "rapidworkers"):
            self.assertTrue(CAPS[pid]["review"]["not_read_or_unavailable"], pid)

    def test_five_target_platforms_deny_agent_account_and_task_actions(self):
        targets = ("taskmarket", "sproutgigs", "microworkers", "rapidworkers", "gainworkers")
        for pid in targets:
            for action in ("authenticated_inspect", "initiate_task", "browser_task_execution",
                           "submit_via_workflow", "auto_accept_task", "auto_complete_task",
                           "auto_submit_evidence"):
                self.assertFalse(policy.check_action(pid, action, user_authorized=True).allowed, f"{pid}:{action}")

    def test_rapidworkers_social_engagement_tasks_are_flagged_as_not_to_do(self):
        self.assertIn("social_engagement_manipulation_tasks", CAPS["rapidworkers"]["prohibited_automation"])


class EnforcementTests(unittest.TestCase):
    def test_always_blocked_actions_are_denied_on_every_platform(self):
        for pid in ALL_IDS:
            for action in sorted(policy.ALWAYS_BLOCKED):
                self.assertFalse(policy.check_action(pid, action).allowed, f"{pid}:{action}")

    def test_user_authorization_cannot_unblock_hard_blocks(self):
        for action in ("bypass_captcha", "use_vpn_or_proxy", "scrape_logged_in", "fabricate_evidence"):
            self.assertFalse(policy.check_action("opentrain_ai", action, user_authorized=True).allowed)

    def test_automated_submission_is_blocked_everywhere_even_if_user_authorizes(self):
        for pid in ALL_IDS:
            self.assertFalse(policy.check_action(pid, "auto_submit_application", user_authorized=True).allowed, pid)

    def test_standing_authorization_does_not_override_platform_scope(self):
        permitted = {"x": {"platform_id": "x", "levels": [],
                           "access_class": "browser_automation_permitted",
                           "permitted_automation": ["auto_accept_task", "auto_complete_task", "auto_submit_evidence"]}}
        self.assertTrue(policy.check_action("x", "auto_accept_task", caps=permitted).allowed)
        self.assertTrue(policy.check_action("x", "auto_complete_task", caps=permitted).allowed)
        self.assertTrue(policy.check_action("x", "auto_submit_evidence", caps=permitted).allowed)
        self.assertFalse(policy.check_action("x", "auto_accept_contract", caps=permitted).allowed)
        self.assertFalse(policy.check_action("x", "auto_payment", caps=permitted).allowed)
        self.assertFalse(policy.check_action("x", "bypass_kyc", caps=permitted).allowed)

    def test_automated_submission_needs_platform_permission_and_user_authorization(self):
        permissive = {"x": {"platform_id": "x", "levels": ["HUMAN_APPROVAL_REQUIRED"],
                            "permitted_automation": ["application_submission"],
                            "application_submission": "automation_permitted", "prohibited_automation": []}}
        with mock.patch.object(policy, "MASTER_AUTONOMOUS_AUTHORIZATION", False):
            self.assertFalse(policy.check_action("x", "auto_submit_application", caps=permissive).allowed)
            self.assertTrue(policy.check_action("x", "auto_submit_application", caps=permissive, user_authorized=True).allowed)
        prohibited = copy.deepcopy(permissive)
        prohibited["x"]["levels"].append("AUTOMATION_PROHIBITED")
        self.assertFalse(policy.check_action("x", "auto_submit_application", caps=prohibited, user_authorized=True).allowed)

    def test_only_documented_public_apis_may_use_public_discovery_and_api_read(self):
        allowed_discovery = [p for p in ALL_IDS if policy.check_action(p, "public_discovery").allowed]
        allowed_api = [p for p in ALL_IDS if policy.check_action(p, "api_read").allowed]
        self.assertEqual(sorted(allowed_discovery), ["bugcrowd", "dealwork", "hackerone", "immunefi", "make_fun", "opentrain_ai", "opire", "superteam_earn"])
        # OpenTrain: public jobs API. Whop: documented API with the owner's own OAuth authorization (read scope only).
        # make.fun, dealwork and Superteam Earn: official public listing APIs checked 2026-12-30.
        # HackerOne and Bugcrowd: official Hacker APIs, read-only. Immunefi public catalog is discovery, not account api_read.
        self.assertEqual(sorted(allowed_api), ["bugcrowd", "dealwork", "hackerone", "make_fun", "opentrain_ai", "superteam_earn", "whop_workforce"])

    def test_restricted_platforms_cannot_be_discovered_or_read_by_api(self):
        for pid in ("microworkers", "sproutgigs", "gainworkers", "reworkio"):
            self.assertFalse(policy.check_action(pid, "public_discovery").allowed, pid)
            self.assertFalse(policy.check_action(pid, "api_read").allowed, pid)

    def test_gainworkers_employer_api_cannot_be_used_for_worker_discovery(self):
        self.assertTrue(CAPS["gainworkers"]["documented_api"]["available"])        # it exists...
        self.assertFalse(policy.check_action("gainworkers", "api_read").allowed)   # ...but is not permitted
        self.assertIn("employer_api_misuse", CAPS["gainworkers"]["prohibited_automation"])

    def test_no_retired_platform_policy_monitor_remains(self):
        self.assertEqual([p for p in ALL_IDS if policy.check_action(p, "policy_monitor").allowed], [])

    def test_local_assistance_is_always_allowed_and_platform_free(self):
        for action in ("assist_application", "assist_task", "record_manual_submission", "track_status"):
            self.assertTrue(policy.check_action("opentrain_ai", action).allowed)

    def test_unknown_platform_unknown_action_and_missing_data_fail_closed(self):
        self.assertFalse(policy.check_action("nope", "public_discovery").allowed)
        self.assertFalse(policy.check_action("opentrain_ai", "teleport").allowed)
        self.assertFalse(policy.check_action("opentrain_ai", "api_read", caps={}).allowed)
        self.assertEqual(policy.load_capabilities(Path("does-not-exist.json")), {})

    def test_require_raises_permission_denied(self):
        with self.assertRaises(policy.PermissionDenied):
            policy.require("microworkers", "public_discovery")
        policy.require("opentrain_ai", "api_read")           # permitted: no exception


class AdapterEnforcementTests(unittest.TestCase):
    def test_opentrain_scan_is_blocked_when_the_capability_is_removed(self):
        from microtask_monitor import opentrain as ot
        original = policy.load_capabilities
        try:
            stripped = copy.deepcopy(CAPS)
            stripped["opentrain_ai"]["levels"] = ["MANUAL_ONLY"]
            policy.load_capabilities = lambda path=policy.CAPABILITIES_PATH: stripped
            def must_not_fetch(url):
                raise AssertionError("network used without permission")
            with tempfile.TemporaryDirectory() as tmp, self.assertRaises(policy.PermissionDenied):
                ot.scan(must_not_fetch, cache_path=Path(tmp) / "c.json", use_fresh_cache=False)
        finally:
            policy.load_capabilities = original

    def test_retired_platforms_cannot_be_run_by_an_adapter(self):
        from microtask_monitor import discovery
        for pid in ("oneforma", "atlas_capture", "alignerr", "afterquery", "usertesting", "prolific", "mindrift"):
            with self.assertRaises(policy.PermissionDenied):
                discovery.adapter_for(pid)

    def test_manual_review_adapters_cannot_reach_the_network(self):
        source = (Path(policy.__file__).parent / "manual_review.py").read_text(encoding="utf-8")
        self.assertNotIn("urllib", source)


class PersistenceTests(unittest.TestCase):
    def test_capabilities_are_mirrored_into_the_database(self):
        with tempfile.TemporaryDirectory() as tmp, db.session(Path(tmp) / "a.sqlite3") as conn:
            self.assertEqual(policy.sync_to_db(conn), 34)
            self.assertEqual(policy.sync_to_db(conn), 34)         # idempotent
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM platform_capabilities").fetchone()[0], 34)
            self.assertIsNone(conn.execute("SELECT 1 FROM platform_capabilities WHERE platform_id='mindrift'").fetchone())
            self.assertIsNotNone(conn.execute("SELECT 1 FROM platform_capabilities WHERE platform_id='opentrain_ai'").fetchone())


if __name__ == "__main__":
    unittest.main()
