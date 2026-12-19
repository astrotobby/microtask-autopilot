import unittest

from microtask_monitor import regions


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


if __name__ == "__main__":
    unittest.main()
