import json
import unittest
from pathlib import Path

from microtask_monitor.scan_feeds import render_html

ROOT = Path(__file__).resolve().parents[1]


class PublicFeedRegistryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.feeds = json.loads((ROOT / "microtask_monitor" / "feeds.json").read_text(encoding="utf-8"))["feeds"]
        cls.by_id = {feed["id"]: feed for feed in cls.feeds}

    def test_expanded_public_sources_are_registered(self):
        expected = {
            "weworkremotely_customer_support", "weworkremotely_backend",
            "remoteok_python", "jobicy_data_annotation", "jobicy_python", "jobicy_marketing"
        }
        self.assertTrue(expected.issubset(self.by_id))
        self.assertNotIn("weworkremotely_sales_marketing", self.by_id)

    def test_new_sources_use_public_https_endpoints_and_attribution(self):
        for feed_id in ("weworkremotely_customer_support", "weworkremotely_backend",
                        "remoteok_python", "jobicy_data_annotation", "jobicy_python", "jobicy_marketing"):
            feed = self.by_id[feed_id]
            self.assertTrue(feed["url"].startswith("https://"))
            self.assertTrue(feed.get("attribution"))
            self.assertTrue(feed.get("remote_source"))
            self.assertTrue(feed.get("respect_robots", True))

    def test_jobicy_feeds_enforce_provider_shared_request_spacing(self):
        for feed_id in ("jobicy_data_annotation", "jobicy_python", "jobicy_marketing"):
            feed = self.by_id[feed_id]
            self.assertGreaterEqual(feed["host_rate_limit_seconds"], 1.0)
            self.assertEqual(feed["rate_limit_seconds"], 3600)
            self.assertEqual(feed["field_map"]["location"], "jobGeo")

    def test_remoteok_api_is_tag_filtered_and_maps_root_array(self):
        feed = self.by_id["remoteok_python"]
        self.assertIn("tag=python", feed["url"])
        self.assertEqual(feed["items_path"], "")
        self.assertEqual(feed["field_map"]["title"], "position")


if __name__ == "__main__":
    unittest.main()