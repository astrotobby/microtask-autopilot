import os
import unittest
from unittest.mock import patch

from microtask_monitor import intelligence as ig, regions, task_intel


class RegionProfileTests(unittest.TestCase):
    def test_default_region_is_kenya_and_uses_profile_country(self):
        region = regions.active_region(profile={"country": "Kenya"}, environ={}, config={"default_country_code": "US", "profiles": {}})
        self.assertEqual(region["country_code"], "KE")
        self.assertEqual(region["currency"], "KES")

    def test_environment_override_takes_precedence(self):
        region = regions.active_region(
            profile={"country": "Kenya"},
            environ={"AUTOPILOT_COUNTRY_CODE": "GB"},
            config={"default_country_code": "KE", "profiles": {"GB": {"currency": "GBP", "timezone": "Europe/London"}}},
        )
        self.assertEqual(region["country_code"], "GB")
        self.assertEqual(region["currency"], "GBP")

    def test_country_aliases_and_uk_iso_alias_normalize(self):
        self.assertEqual(regions.normalize_country_code("United States"), "US")
        self.assertEqual(regions.normalize_country_code("UK"), "GB")
        self.assertEqual(regions.normalize_country_code("Kenya"), "KE")
        self.assertEqual(regions.normalize_country_code("ZZ"), "ZZ")
        self.assertIsNone(regions.normalize_country_code("somewhere"))

    def test_explicit_allowed_country_list_is_required(self):
        cls, confidence, _ = regions.classify_listing({"allowed_countries": ["GB", "IE"]}, "GB")
        self.assertEqual((cls, confidence), ("COUNTRY_CONFIRMED", "high"))
        cls, _, _ = regions.classify_listing({"allowed_countries": ["GB", "IE"]}, "KE")
        self.assertEqual(cls, "COUNTRY_UNSUPPORTED")

    def test_kenya_specific_claim_does_not_transfer_to_another_country(self):
        cls, _, _ = regions.classify_listing({"kenya_eligibility": "kenya_explicitly_eligible"}, "GB")
        self.assertEqual(cls, "COUNTRY_UNVERIFIED")

    def test_worldwide_claim_and_explicit_country_claim(self):
        self.assertEqual(regions.classify_listing({"country_eligibility": "worldwide_eligible"}, "GB")[0], "WORLDWIDE_CONFIRMED")
        self.assertEqual(regions.classify_listing(
            {"country_eligibility": "country_confirmed", "eligibility_country_code": "GB"}, "GB"
        )[0], "COUNTRY_CONFIRMED")

    def test_platform_restriction_overrides_listing(self):
        cls, confidence, _ = regions.classify_listing(
            {"allowed_countries": ["GB", "KE"]}, "KE", {"country_eligibility": {"ke": "unsupported"}}
        )
        self.assertEqual((cls, confidence), ("COUNTRY_UNSUPPORTED", "high"))

    def test_country_only_language_is_detected_without_false_positive(self):
        restriction = regions.detect_country_restriction("Applicants in the United States only. Remote work.", "KE")
        self.assertEqual(restriction["country_code"], "US")
        self.assertIsNone(regions.detect_country_restriction("We use the word 'us' in this sentence.", "KE"))

    def test_payout_compatibility_never_assumes_a_route(self):
        result = regions.payout_compatibility(
            {"payment_verification": {"status": "documented", "supported_methods": ["PayPal", "Bank transfer"]}},
            owner_methods=[], code="KE",
        )
        self.assertEqual(result["status"], "owner_methods_unconfigured")
        matched = regions.payout_compatibility(
            {"payment_verification": {"status": "documented", "supported_methods": ["PayPal", "Bank transfer"]}},
            owner_methods=["paypal"], code="KE",
        )
        self.assertEqual(matched["status"], "compatible")
        self.assertEqual(matched["matched_methods"], ["paypal"])

    def test_unverified_platform_payout_stays_unknown(self):
        result = regions.payout_compatibility({"payment_verification": {"status": "unverified"}}, ["paypal"], "KE")
        self.assertEqual(result["status"], "unknown")

    def test_intelligence_uses_the_selected_region_not_a_kenya_only_claim(self):
        profile = {"country": "United Kingdom"}
        cls, _, _ = ig.classify(
            {"title": "Remote data task", "kenya_eligibility": "kenya_explicitly_eligible"},
            caps={}, profile=profile,
        )
        self.assertEqual(cls, "COUNTRY_UNVERIFIED")
        cls, _, _ = ig.classify(
            {"title": "Remote data task", "allowed_countries": ["GB", "IE"]},
            caps={}, profile=profile,
        )
        self.assertEqual(cls, "COUNTRY_CONFIRMED")
        cls, _, _ = ig.classify(
            {"title": "Remote data task", "allowed_countries": ["US"]},
            caps={}, profile=profile,
        )
        self.assertEqual(cls, "COUNTRY_UNSUPPORTED")

    def test_kenya_classification_is_backward_compatible(self):
        cls, _, _ = ig.classify({"kenya_eligibility": "kenya_explicitly_eligible"}, caps={}, profile={"country": "Kenya"})
        self.assertEqual(cls, ig.KENYA_CONFIRMED)

    def test_small_positive_microtask_rewards_are_not_filtered(self):
        history = {"accepted": 0, "rejected": 0, "paid": 0, "similar": 0}
        for reward in (0.01, 0.05, 0.50):
            with self.subTest(reward=reward):
                extracted = {
                    "compensation": reward, "currency": "USD", "estimated_minutes": 5,
                    "payment_status": "documented", "payout_compatibility": {"status": "unknown"},
                    "required_skills": [], "risks": [], "upfront_cost_flags": [],
                    "hard_restrictions": [], "ai_policy": {"declared": "allowed", "detected": "allowed"},
                    "country_restrictions": {"active_country_code": "KE", "active_country_name": "Kenya"},
                }
                eco = task_intel.economics({}, extracted, "DETERMINISTIC_LOCAL_PROCESSING", "data_processing", history)
                self.assertGreater(eco["expected_compensation"], 0)
                self.assertGreater(eco["risk_adjusted_value"], 0)
                category, _ = task_intel.category8(
                    {"platform_id": "opentrain_ai"}, "DETERMINISTIC_LOCAL_PROCESSING", extracted, eco,
                    {"min_reward_usd": 0, "min_hourly_rate_usd": 0}, caps={},
                )
                self.assertNotEqual(category, 8)

    def test_task_intel_marks_other_country_only_tasks_ineligible(self):
        assignment = {
            "platform_id": "opentrain_ai", "title": "Python data processing",
            "instructions": "Process the provided public CSV dataset with Python and return a cleaned CSV file.",
            "requirements": {"allowed_countries": ["US"]}, "stage": "discovered",
            "ai_use": "allowed",
        }
        with patch.dict(os.environ, {"AUTOPILOT_COUNTRY_CODE": "KE"}):
            info = task_intel.extract(assignment)
            cls, reasons = task_intel.classify_automation(assignment, "data_processing", info)
        self.assertEqual(cls, "NOT_FEASIBLE")
        self.assertIn("Kenya", " ".join(reasons))

    def test_trust_score_is_separate_and_bounded(self):
        result = ig.enrich({
            "platform_id": "opentrain_ai", "external_id": "trust-test", "source": "OpenTrain AI",
            "title": "Python backend task", "summary": "Python automation work.",
            "url": "https://www.opentrain.ai/jobs/trust-test", "kenya_eligibility": "kenya_explicitly_eligible",
            "payment_display": "USD 10", "payment_amount": 10, "payment_currency": "USD",
        }, caps={}, profile={"country": "Kenya"})
        self.assertIn("scores", result["breakdown"])
        self.assertIn("trust", result["breakdown"]["scores"])
        self.assertTrue(0 <= result["breakdown"]["scores"]["trust"] <= 100)
        self.assertTrue(0 <= result["breakdown"]["scores"]["eligibility"] <= 100)



if __name__ == "__main__":
    unittest.main()
