"""Global-first public-feed classification regression tests."""
import unittest

from microtask_monitor import scan_feeds


class GlobalDiscoveryTests(unittest.TestCase):
    def test_worldwide_remote_work_is_visible_without_kenya_keyword(self):
        item = scan_feeds.classify({
            "title": "Worldwide freelance Python developer",
            "summary": "Remote contract open to all countries. Build automation workflows."
        })
        self.assertEqual(item["global_eligibility"], "worldwide_claim_requires_verification")
        self.assertFalse(item["global_scope_verified"])
        self.assertGreaterEqual(item["relevance_score"], 30)

    def test_country_restricted_listing_is_flagged_not_hidden(self):
        item = scan_feeds.classify({
            "title": "Remote AI evaluator - US only",
            "summary": "Work from home, United States only."
        })
        self.assertEqual(item["global_eligibility"], "restricted_scope_detected")
        self.assertIn("us only", item["restriction_phrases_found"])

    def test_remote_without_country_evidence_stays_unverified(self):
        item = scan_feeds.classify({
            "title": "Remote content writer",
            "summary": "Flexible work from home."
        })
        self.assertEqual(item["global_eligibility"], "remote_scope_unverified")
        self.assertFalse(item["global_scope_verified"])

    def test_kenya_mentions_do_not_inflate_global_relevance(self):
        base = scan_feeds.classify({"title": "Remote Python developer", "summary": "Work from home"})
        kenya = scan_feeds.classify({"title": "Remote Python developer", "summary": "Work from home in Kenya"})
        self.assertEqual(base["relevance_score"], kenya["relevance_score"])


    def test_explicit_provider_location_overrides_worldwide_marketing_copy(self):
        item = scan_feeds.classify({
            "title": "AI data specialist",
            "summary": "Remote role. The company is hiring globally.",
            "location": "France, Germany, Ireland, United Kingdom",
            "remote_source": True
        })
        self.assertEqual(item["global_eligibility"], "restricted_scope_detected")
        self.assertIn("location restrictions listed", item["restriction_phrases_found"][-1])

    def test_explicit_anywhere_location_stays_unverified_worldwide_claim(self):
        item = scan_feeds.classify({"title":"Remote Python role", "location":"Anywhere", "remote_source":True})
        self.assertEqual(item["global_eligibility"], "worldwide_claim_requires_verification")


if __name__ == "__main__":
    unittest.main()