import json
import unittest

from microtask_monitor.scan_feeds import render_html
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "microtask_monitor" / "platforms.json"

EXPECTED = {"clickworker", "microworkers", "rapidworkers", "sproutgigs", "handshake_ai", "braintrust"}
NEW_FOUR = {"opentrain_ai", "gainworkers", "reworkio"}
NEW_FIVE = {"user_interviews", "paidviewpoint", "whop_workforce"}
NEW_EIGHT = {"telus_digital_ai", "crowdgen", "hivemicro", "timebucks", "hitworkers", "neevo", "swagbucks", "blend"}
ALL_TWENTY_FOUR = EXPECTED | NEW_FOUR | NEW_FIVE | NEW_EIGHT | {"micro1_talent", "sovrano_ai", "taskmarket", "terac", "make_fun", "dealwork", "superteam_earn", "hackerone", "bugcrowd", "immunefi", "opire", "algora", "polar", "onlydust"}


class PlatformRegistryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(REGISTRY.read_text(encoding="utf-8"))
        cls.platforms = cls.data["platforms"]

    def test_original_six_platforms_are_preserved(self):
        self.assertTrue(EXPECTED.issubset({p["id"] for p in self.platforms}))

    def test_registry_contains_all_thirty_four_platforms(self):
        self.assertEqual({p["id"] for p in self.platforms}, ALL_TWENTY_FOUR)
        self.assertEqual(len(self.platforms), 34)

    def test_terac_is_registered_manual_only_under_current_terms(self):
        terac = next(p for p in self.platforms if p["id"] == "terac")
        self.assertEqual(terac["dashboard_url"], "https://terac.com/me/home")
        self.assertEqual(terac["kenya_eligibility"], "opportunity_specific_country_and_payout_check_required_kenya_unverified")
        by_id = {p["id"]: p for p in self.platforms}
        self.assertIn("Kenya is confirmed eligible for payouts via Stripe", by_id["opentrain_ai"]["notes"])
        self.assertIn("kenya_confirmed_supported_wise_and_stripe_bank_payout", by_id["braintrust"]["kenya_eligibility"])
        self.assertIn("KES", by_id["crowdgen"]["notes"])
        self.assertIn("excluding crypto", by_id["whop_workforce"]["notes"])
        self.assertIn("draft", by_id["taskmarket"]["notes"].lower())
        self.assertIn("wallet", by_id["taskmarket"]["notes"].lower())
        self.assertEqual(terac["automation_status"], "manual_only_terms_prohibit_automated_access_and_ai_project_work_without_written_permission")
        self.assertNotIn("automated_task_completion", terac["allowed_actions"])
        self.assertIn("automated_task_completion", terac["blocked_actions"])

        integrations = json.loads((ROOT / "microtask_monitor" / "integrations.json").read_text(encoding="utf-8"))
        self.assertEqual(integrations["platforms"]["terac"]["automation_permitted"], "none")
        self.assertEqual(integrations["platforms"]["terac"]["health"], "manual_review_required")

    def test_platform_ids_are_unique(self):
        ids = [p["id"] for p in self.platforms]
        self.assertEqual(len(ids), len(set(ids)))

    def test_urls_are_https_or_explicitly_unknown(self):
        for platform in self.platforms:
            url = platform["official_url"]
            self.assertTrue(url is None or url.startswith("https://"), platform["id"])

    def test_unknown_identity_cannot_be_enabled(self):
        for platform in self.platforms:
            if platform["identity_status"] not in ("official_homepage_known", "user_confirmed_domain"):
                self.assertNotIn("automated_task_completion", platform["allowed_actions"])
                self.assertNotIn("automated_browsing", platform["allowed_actions"])

    def test_every_platform_requires_human_verification(self):
        for platform in self.platforms:
            self.assertTrue(platform.get("automation_status"))
            self.assertTrue(platform.get("blocked_actions"))

    def test_discovery_sources_are_manual_and_have_https_urls(self):
        sources_path = ROOT / "microtask_monitor" / "discovery_sources.json"
        sources = json.loads(sources_path.read_text(encoding="utf-8"))
        for source in sources["sources"]:
            self.assertTrue(source["url"].startswith("https://"))
            self.assertFalse(source["automated_fetch_enabled"])

    def test_retired_platforms_are_absent_from_active_sources_and_registry(self):
        retired = {"oneforma", "atlas_capture", "alignerr", "afterquery", "usertesting", "prolific", "mindrift"}
        self.assertFalse(retired & {p["id"] for p in self.platforms})
        sources = json.loads((ROOT / "microtask_monitor" / "discovery_sources.json").read_text(encoding="utf-8"))
        self.assertFalse(retired & {s["platform_id"] for s in sources["sources"]})
        self.assertFalse(any("afterquery.com" in str(x) for x in sources.get("current_reviewed_roles", [])))


    def test_html_report_lists_platforms_and_escapes_listing_content(self):
        sample = {
            "checked_at_utc": "20261108T100000Z",
            "feed_count": 4,
            "platforms": [{"id": "atlas_capture", "name": "Atlas Capture"}],
            "discovery_sources": {
                "sources": [{
                    "platform_id": "atlas_capture",
                    "name": "Atlas Capture <script>alert(1)</script>",
                    "url": "https://www.atlascapture.io/opportunities",
                    "use": "Review manually"
                }],
                "current_reviewed_roles": []
            },
            "items": [{
                "title": "AI evaluator <script>alert(2)</script>",
                "url": "https://example.com/job",
                "priority": "high_review",
                "relevance_score": 50,
                "kenya_eligibility": "remote_scope_unclear_kenya_not_confirmed",
                "source": "Test feed",
                "summary": "Review <b>carefully</b>"
            }],
            "unique_listing_count": 1,
            "high_review_count": 1,
            "medium_review_count": 0,
            "important_note": "Verify all listings."
        }
        output = render_html(sample)
        self.assertIn("Atlas Capture", output)
        self.assertIn("https://www.atlascapture.io/opportunities", output)
        self.assertIn("&lt;script&gt;", output)
        self.assertNotIn("<script>alert(1)</script>", output)
        self.assertIn("remote_scope_unclear_kenya_not_confirmed", output)


    def test_local_dashboard_has_all_core_workspaces_and_backup(self):
        dashboard = ROOT / "dashboard" / "index.html"
        self.assertTrue(dashboard.exists())
        page = dashboard.read_text(encoding="utf-8")
        for section in ("overview", "platforms", "opportunities", "applications", "earnings"):
            self.assertIn('id="' + section + '"', page)
        for platform_id in ALL_TWENTY_FOUR:
            self.assertIn('id:"' + platform_id + '"', page)
        self.assertIn("importReport", page)
        self.assertIn("exportBackup", page)
        self.assertIn("localStorage", page)

    def test_local_dashboard_does_not_request_secrets_or_external_scripts(self):
        page = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8").lower()
        self.assertNotIn("<script src=", page)
        self.assertNotIn('type="password"', page)
        self.assertNotIn("session_token", page)
        self.assertIn("never enter passwords", page)

    def test_each_target_platform_has_a_discovery_entry(self):
        sources_path = ROOT / "microtask_monitor" / "discovery_sources.json"
        sources = json.loads(sources_path.read_text(encoding="utf-8"))
        platform_ids = {p["id"] for p in self.platforms}
        discovered_ids = {s["platform_id"] for s in sources["sources"]}
        self.assertTrue(platform_ids.issubset(discovered_ids), platform_ids - discovered_ids)

    def test_no_account_portal_is_marked_for_automated_fetch(self):
        sources_path = ROOT / "microtask_monitor" / "discovery_sources.json"
        sources = json.loads(sources_path.read_text(encoding="utf-8"))
        for source in sources["sources"]:
            self.assertFalse(source.get("automated_fetch_enabled", False), source["id"])


if __name__ == "__main__":
    unittest.main()
