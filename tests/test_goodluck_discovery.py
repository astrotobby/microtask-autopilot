import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from microtask_monitor import goodluck_discovery, goodluck_sales


class GoodluckDiscoveryTests(unittest.TestCase):
    def sample_element(self):
        return {
            "type": "node",
            "id": 123,
            "tags": {
                "name": "Studio One",
                "operator": "Studio One Limited",
                "shop": "beauty",
                "website": "https://studio-one.example/",
                "contact:email": "bookings@studio-one.example",
            },
        }

    def sample_prospect(self):
        return {
            "business_name": "Studio One",
            "country": "United Kingdom",
            "subscriber_type": "corporate",
            "category": "beauty salon",
            "website": "https://studio-one.example/",
            "source_url": "https://www.openstreetmap.org/node/123",
            "public_email": "bookings@studio-one.example",
            "evidence": (
                "Public OSM listing identifies Studio One as a beauty salon and lists a generic business inbox. "
                "The HTTPS homepage was reviewed; no online booking route was visible. "
                "The site's public legal text identifies Studio One Limited. "
                "OSM source data is © OpenStreetMap contributors (ODbL)."
            ),
            "opportunity": "The public homepage does not expose an online appointment route.",
            "offer": "A branded booking request flow with confirmations and reminders.",
            "price_usd": 35.0,
        }

    def test_overpass_query_is_bounded_and_only_queries_public_business_tags(self):
        query = goodluck_discovery._overpass_query(goodluck_discovery.MARKETS[0], 60)
        self.assertIn("[out:json][timeout:25]", query)
        self.assertIn("51.3,-0.5,51.7,0.3", query)
        self.assertIn('["contact:email"]', query)
        self.assertIn('["website"]', query)
        self.assertIn("out center tags 60", query)

    def test_only_generic_business_mailboxes_are_accepted(self):
        self.assertEqual(
            goodluck_discovery._generic_email("Bookings@studio-one.example"),
            "bookings@studio-one.example",
        )
        self.assertIsNone(goodluck_discovery._generic_email("tobby@studio-one.example"))
        self.assertIsNone(goodluck_discovery._generic_email("not-an-email"))

    def test_record_requires_corporate_identity_and_keeps_osm_attribution(self):
        with mock.patch.object(
            goodluck_discovery,
            "_review_homepage",
            return_value={"page_text": "Studio One Limited", "reviewed_at": "2026-12-20",
                          "evidence": "No booking link was visible on the HTTPS homepage."},
        ):
            record = goodluck_discovery._record(self.sample_element(), goodluck_discovery.MARKETS[0])
        self.assertIsNotNone(record)
        self.assertEqual(record["public_email"], "bookings@studio-one.example")
        self.assertIn("Studio One Limited", record["evidence"])
        self.assertIn("OpenStreetMap contributors", record["evidence"])
        self.assertTrue(goodluck_sales._valid(record)[0])

    def test_record_rejects_personal_mailboxes(self):
        element = self.sample_element()
        element["tags"]["contact:email"] = "jane@studio-one.example"
        with mock.patch.object(goodluck_discovery, "_review_homepage") as review:
            self.assertIsNone(goodluck_discovery._record(element, goodluck_discovery.MARKETS[0]))
        review.assert_not_called()

    def test_robots_disallow_prevents_homepage_fetch(self):
        with mock.patch.object(
            goodluck_discovery, "_fetch",
            return_value=("https://studio-one.example/robots.txt", b"User-agent: *\nDisallow: /\n"),
        ) as fetch:
            self.assertIsNone(goodluck_discovery._review_homepage("https://studio-one.example/"))
        self.assertEqual(fetch.call_count, 1)

    def test_discovery_rotates_only_allowed_countries_and_enforces_daily_cooldown(self):
        with tempfile.TemporaryDirectory() as folder:
            state_path = Path(folder) / "state.json"
            output_path = Path(folder) / "prospects.jsonl"
            now = datetime(2026, 12, 20, 8, 0, tzinfo=timezone.utc)
            with (
                mock.patch.object(goodluck_discovery, "STATE_FILE", state_path),
                mock.patch.object(goodluck_discovery, "OUTPUT_FILE", output_path),
                mock.patch.object(goodluck_discovery, "_overpass", return_value=[self.sample_element()]) as query,
                mock.patch.object(goodluck_discovery, "_record", return_value=self.sample_prospect()),
            ):
                cfg = {
                    "public_lead_discovery_enabled": True,
                    "public_lead_discovery_interval_hours": 24,
                    "public_lead_discovery_max_results": 60,
                    "public_lead_discovery_max_site_checks": 8,
                    "public_lead_discovery_countries": ["United States", "United Kingdom"],
                }
                first = goodluck_discovery.discover_if_due(cfg, now)
                self.assertEqual(first["status"], "ok")
                self.assertEqual(first["market"], "London")
                self.assertEqual(first["qualified"], 1)
                second = goodluck_discovery.discover_if_due(cfg, now + timedelta(hours=1))
                self.assertEqual(second["status"], "cooldown")
                self.assertEqual(query.call_count, 1)
                saved = json.loads(output_path.read_text(encoding="utf-8").splitlines()[0])
                self.assertEqual(saved["public_email"], "bookings@studio-one.example")
                self.assertEqual(saved["country"], "United Kingdom")
                self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["market_index"], 1)

    def test_discovery_disabled_does_not_touch_network_or_state(self):
        with tempfile.TemporaryDirectory() as folder:
            state_path = Path(folder) / "state.json"
            output_path = Path(folder) / "prospects.jsonl"
            with (
                mock.patch.object(goodluck_discovery, "STATE_FILE", state_path),
                mock.patch.object(goodluck_discovery, "OUTPUT_FILE", output_path),
                mock.patch.object(goodluck_discovery, "_overpass") as query,
            ):
                result = goodluck_discovery.discover_if_due({"public_lead_discovery_enabled": False})
            self.assertEqual(result["status"], "disabled")
            query.assert_not_called()
            self.assertFalse(state_path.exists())

    def test_failed_query_retries_after_six_hours_and_rotates_market(self):
        with tempfile.TemporaryDirectory() as folder:
            state_path = Path(folder) / "state.json"
            output_path = Path(folder) / "prospects.jsonl"
            now = datetime(2026, 12, 20, 8, 0, tzinfo=timezone.utc)
            state_path.write_text(json.dumps({
                "status": "error", "last_attempt_at": now.isoformat(), "market_index": 1,
            }), encoding="utf-8")
            with (
                mock.patch.object(goodluck_discovery, "STATE_FILE", state_path),
                mock.patch.object(goodluck_discovery, "OUTPUT_FILE", output_path),
                mock.patch.object(goodluck_discovery, "_overpass", return_value=[]) as query,
            ):
                cfg = {
                    "public_lead_discovery_enabled": True,
                    "public_lead_discovery_interval_hours": 24,
                    "public_lead_discovery_retry_hours": 6,
                    "public_lead_discovery_countries": ["United Kingdom", "United States"],
                }
                early = goodluck_discovery.discover_if_due(cfg, now + timedelta(hours=5))
                self.assertEqual(early["status"], "cooldown")
                query.assert_not_called()
                retry = goodluck_discovery.discover_if_due(cfg, now + timedelta(hours=7))
            self.assertEqual(retry["status"], "ok")
            self.assertEqual(retry["market"], "New York")
            self.assertEqual(query.call_count, 1)


class GoodluckOSMImportTests(unittest.TestCase):
    def test_osm_candidates_enter_existing_validation_and_suppression_pipeline(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "sales.sqlite3"
            source_path = Path(folder) / "osm_prospects.jsonl"
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            goodluck_sales.setup(conn)
            prospect = GoodluckDiscoveryTests().sample_prospect()
            source_path.write_text(json.dumps(prospect) + "\n", encoding="utf-8")
            with (
                mock.patch.object(goodluck_sales, "IMPORT_FILE", Path(folder) / "manual.jsonl"),
                mock.patch.object(goodluck_sales, "OSM_IMPORT_FILE", source_path),
            ):
                result = goodluck_sales.import_prospects(conn)
            self.assertEqual(result["added"], 1)
            self.assertEqual(result["rejected"], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM goodluck_sales_prospects").fetchone()[0], 1)
            conn.close()


class GoodluckCycleIntegrationTests(unittest.TestCase):
    def test_sales_cycle_runs_public_discovery_before_prospect_import(self):
        with tempfile.TemporaryDirectory() as folder:
            conn = sqlite3.connect(Path(folder) / "sales.sqlite3")
            conn.row_factory = sqlite3.Row
            cfg = {
                "enabled": True,
                "dry_run": True,
                "daily_cap": 2,
                "min_gap_seconds": 0,
                "followups_enabled": False,
                "public_lead_discovery_enabled": True,
                "followup_days": 4,
            }
            discovery_result = {"status": "ok", "qualified": 1, "market": "London"}
            with (
                mock.patch.object(goodluck_sales, "config", return_value=cfg),
                mock.patch.object(goodluck_discovery, "discover_if_due", return_value=discovery_result) as discover,
                mock.patch.object(goodluck_sales, "import_prospects", return_value={"read": 1, "added": 1, "duplicate": 0, "rejected": 0}) as importer,
                mock.patch.object(goodluck_sales, "_sync_replies", return_value={"replies": 0, "opt_outs": 0, "bounces": 0, "errors": 0}),
            ):
                result = goodluck_sales.run_cycle(
                    conn,
                    store=object(),
                    now=datetime(2026, 12, 20, 8, 0, tzinfo=timezone.utc),
                )
            self.assertEqual(result["public_discovery"], discovery_result)
            discover.assert_called_once()
            importer.assert_called_once_with(conn)
            self.assertEqual(result["import"]["added"], 1)
            conn.close()


if __name__ == "__main__":
    unittest.main()
