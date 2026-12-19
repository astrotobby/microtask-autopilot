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
                          "published": "created_at", "id": "id", "location": "location", "company": "company",
                          "category": "category", "employment_type": "kind", "salary_min": "min", "salary_max": "max",
                          "currency": "currency", "salary_period": "period"},
        }
        raw = json.dumps({"data": {"jobs": [
            {"id": "j-1", "role": {"title": "Python automation", "summary": "Build tools."},
             "links": {"apply": "https://jobs.example/j-1"}, "created_at": "2026-12-18",
             "location": "Worldwide", "company": "Example Ltd", "category": ["AI"], "kind": ["Contract"],
             "min": 25, "max": 40, "currency": "USD", "period": "hourly"},
            {"id": "j-2", "role": {"title": "Bad link"}, "links": {"apply": "http://bad.example/j-2"}},
        ]}}).encode()
        items = sr.parse_json_entries(raw, feed)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["external_id"], "j-1")
        self.assertEqual(items[0]["title"], "Python automation")
        self.assertEqual(items[0]["location"], "Worldwide")
        self.assertEqual(items[0]["company"], "Example Ltd")
        self.assertEqual(items[0]["payment_display"], "USD 25-40 hourly")

    def test_json_feed_rejects_non_list_item_paths(self):
        with self.assertRaises(sr.SourceRegistryError):
            sr.parse_json_entries(b'{"data":{}}', {"items_path": "data.jobs"})


    def test_root_array_api_and_source_metadata_are_supported(self):
        feed = {"id":"root-array", "name":"Remote OK", "category":"supplementary_remote_jobs",
                "remote_source":True, "items_path":"",
                "field_map":{"title":"position", "url":"url", "summary":"description", "published":"date",
                             "id":"id", "location":"location", "company":"company", "salary":"salary"}}
        raw = json.dumps([{"legal":"metadata row"},
                          {"id":123, "position":"Python automation contractor", "url":"https://remoteok.com/job/123",
                           "description":"Build automation", "date":"2026-12-19", "location":"Worldwide",
                           "company":"Acme", "salary":"$40/hour"}]).encode()
        items = sr.parse_json_entries(raw, feed)
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0]["remote_source"])
        self.assertEqual(items[0]["location"], "Worldwide")
        self.assertEqual(items[0]["payment_display"], "$40/hour")

    def test_host_cooldown_applies_across_distinct_feed_ids(self):
        first = {"id":"jobicy-python", "url":"https://jobicy.com/api/jobs?tag=python", "host_rate_limit_seconds":1.1}
        second = {"id":"jobicy-data", "url":"https://jobicy.com/api/jobs?tag=data", "host_rate_limit_seconds":1.1}
        with tempfile.TemporaryDirectory() as tmp, patch.object(sr, "STATE_PATH", Path(tmp) / "state.json"):
            with sr._LOCK:
                sr._LAST_FETCH_BY_SOURCE.clear()
                sr._LAST_FETCH_BY_HOST.clear()
            sr._check_cooldown(first, now=1000.0)
            with self.assertRaises(sr.SourceRateLimited):
                sr._check_cooldown(second, now=1000.5)
            sr._check_cooldown(second, now=1001.2)


if __name__ == "__main__":
    unittest.main()