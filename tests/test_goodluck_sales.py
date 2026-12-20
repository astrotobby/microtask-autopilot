import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from microtask_monitor import goodluck_sales


class GoodluckDryRunTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.conn = sqlite3.connect(Path(self.temp.name) / "sales.sqlite3")
        self.conn.row_factory = sqlite3.Row
        goodluck_sales.setup(self.conn)
        self.prospect = {
            "id": 1,
            "business_name": "Example Services Ltd",
            "public_email": "hello@example.test",
            "evidence": "The contact form has no booking confirmation.",
            "opportunity": "A simple booking confirmation workflow could reduce manual follow-up.",
            "offer": "A small automated confirmation and reminder flow.",
            "price_usd": 35,
        }

    def tearDown(self):
        self.conn.close()

    def test_default_dry_run_prevents_smtp_and_does_not_mark_message_sent(self):
        cfg = {
            "dry_run": True,
            "demo_url": "https://goodluck-spa-booking-demo.vercel.app/",
            "sender_name": "Goodluck Tech Store",
            "sender_email": "goodluck@astrotobby.site",
            "postal_address": "Mombasa, Kenya",
        }
        with mock.patch.object(goodluck_sales, "_smtp_send") as send:
            result = goodluck_sales._send_one(self.conn, cfg, object(), self.prospect, "initial")
        send.assert_not_called()
        self.assertEqual(result["status"], "dry_run")
        self.assertEqual(result["recipient"], "hello@example.test")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM goodluck_sales_messages").fetchone()[0], 0)

    def test_missing_dry_run_setting_defaults_to_preview_only(self):
        cfg = {
            "demo_url": "https://goodluck-spa-booking-demo.vercel.app/",
            "sender_name": "Goodluck Tech Store",
            "sender_email": "goodluck@astrotobby.site",
            "postal_address": "Mombasa, Kenya",
        }
        with mock.patch.object(goodluck_sales, "_smtp_send") as send:
            result = goodluck_sales._send_one(self.conn, cfg, object(), self.prospect, "initial")
        send.assert_not_called()
        self.assertEqual(result["status"], "dry_run")


class GoodluckAutonomyGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.conn = sqlite3.connect(Path(self.temp.name) / "sales.sqlite3")
        self.conn.row_factory = sqlite3.Row
        goodluck_sales.setup(self.conn)

    def tearDown(self):
        self.conn.close()

    def prospect(self):
        return {
            "business_name": "Example Services Ltd",
            "country": "United Kingdom",
            "subscriber_type": "corporate",
            "category": "spa",
            "website": "https://example.test/",
            "source_url": "https://www.openstreetmap.org/node/123",
            "public_email": "info@example.test",
            "evidence": "Public website footer identifies Example Services Ltd. No booking link was visible on the homepage.",
            "opportunity": "The public homepage does not expose an online appointment link.",
            "offer": "A branded booking request, confirmation and reminder workflow.",
            "price_usd": 35,
        }

    def add_due_sent_prospect(self, now):
        first = (now - timedelta(days=8)).isoformat()
        self.conn.execute(
            """INSERT INTO goodluck_sales_prospects(
                 dedupe_key,business_name,country,subscriber_type,category,website,source_url,
                 public_email,evidence,opportunity,offer,price_usd,status,first_contacted_at,
                 last_contacted_at,created_at,updated_at
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("sent-prospect-1", "Example Services Ltd", "United Kingdom", "corporate", "spa",
             "https://example.test/", "https://www.openstreetmap.org/node/123", "info@example.test",
             "Public homepage evidence", "No booking route", "Booking workflow", 35, "sent",
             first, first, first, first),
        )
        self.conn.commit()

    def test_followups_are_disabled_unless_explicitly_enabled(self):
        now = datetime.now(timezone.utc)
        self.add_due_sent_prospect(now)

        self.assertEqual(goodluck_sales.due_followups(self.conn, {"followup_days": 4}, now), [])

        enabled = goodluck_sales.due_followups(
            self.conn, {"followups_enabled": True, "followup_days": 4}, now
        )
        self.assertEqual(len(enabled), 1)
        self.assertEqual(enabled[0]["public_email"], "info@example.test")

    def test_shared_campaign_suppression_blocks_prospect_import(self):
        source = Path(self.temp.name) / "prospects.jsonl"
        prospect = self.prospect()
        source.write_text(json.dumps(prospect) + "\n", encoding="utf-8")
        self.conn.execute("CREATE TABLE outreach_suppression(email TEXT)")
        self.conn.execute("INSERT INTO outreach_suppression(email) VALUES(?)", (prospect["public_email"],))
        self.conn.commit()

        with mock.patch.object(goodluck_sales, "IMPORT_FILE", source):
            result = goodluck_sales.import_prospects(self.conn)

        self.assertEqual(result["duplicate"], 1)
        self.assertEqual(result["added"], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM goodluck_sales_prospects").fetchone()[0], 0)

    def test_broken_shared_suppression_ledger_fails_closed(self):
        source = Path(self.temp.name) / "prospects.jsonl"
        source.write_text(json.dumps(self.prospect()) + "\n", encoding="utf-8")
        self.conn.execute("CREATE TABLE outreach_suppression(id INTEGER)")
        self.conn.commit()

        with mock.patch.object(goodluck_sales, "IMPORT_FILE", source):
            with self.assertRaises(sqlite3.OperationalError):
                goodluck_sales.import_prospects(self.conn)

        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM goodluck_sales_prospects").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
