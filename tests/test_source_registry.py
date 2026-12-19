import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from microtask_monitor import source_registry as sr


class SourceRegistryTests(unittest.TestCase):
    def test_https_public_urls_are_required(self):
        self.assertEqual(sr.validate_public_https_url("https://example.com/feed"), "example.com")
        for url in (
            "http://example.com/feed",
            "file:///etc/passwd",
            "https://localhost/feed",
            "https://127.0.0.1/feed",
            "https://192.168.1.10/feed",
            "https://user:pass@example.com/feed",
            "https://example.com:8443/feed",
        ):
            with self.subTest(url=url), self.assertRaises(sr.SourceRegistryError):
                sr.validate_public_https_url(url)

    def test_dns_resolution_rejects_private_destinations(self):
        private = [(None, None, None, None, ("10.0.0.8", 443))]
        with patch.object(sr.socket, "getaddrinfo", return_value=private):
            with self.assertRaises(sr.SourceRegistryError):
                sr.validate_public_https_url("https://example.com/feed", resolve_dns=True)

    def test_per_source_cooldown_is_enforced_and_persisted(self):
        feed = {"id": "source-test", "rate_limit_seconds": 60}
        with tempfile.TemporaryDirectory() as tmp, patch.object(sr, "STATE_PATH", Path(tmp) / "state.json"):
            with sr._LOCK:
                sr._LAST_FETCH_BY_SOURCE.pop("source-test", None)
            sr._check_cooldown(feed, now=1000.0)
            with self.assertRaises(sr.SourceRateLimited):
                sr._check_cooldown(feed, now=1010.0)
            with sr._LOCK:
                sr._LAST_FETCH_BY_SOURCE.pop("source-test", None)
            with self.assertRaises(sr.SourceRateLimited):
                sr._check_cooldown(feed, now=1020.0)
            sr._check_cooldown(feed, now=1061.0)

    def test_json_feed_normalizes_nested_entries_and_ignores_http_links(self):
        feed = {
            "id": "json-test", "name": "Public jobs API", "category": "remote_work",
            "items_path": "data.jobs",
            "field_map": {"title": "role.title", "url": "links.apply", "summary": "role.summary",
                          "published": "created_at", "id": "id"},
        }
        raw = json.dumps({"data": {"jobs": [
            {"id": "j-1", "role": {"title": "Python automation", "summary": "Build tools."},
             "links": {"apply": "https://jobs.example/j-1"}, "created_at": "2026-12-18"},
            {"id": "j-2", "role": {"title": "Bad link"}, "links": {"apply": "http://bad.example/j-2"}},
        ]}}).encode()
        items = sr.parse_json_entries(raw, feed)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["external_id"], "j-1")
        self.assertEqual(items[0]["title"], "Python automation")

    def test_json_feed_rejects_non_list_item_paths(self):
        with self.assertRaises(sr.SourceRegistryError):
            sr.parse_json_entries(b'{"data":{}}', {"items_path": "data.jobs"})


if __name__ == "__main__":
    unittest.main()
