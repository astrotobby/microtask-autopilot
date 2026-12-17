import tempfile
import unittest
from pathlib import Path
from unittest import mock

from microtask_monitor import goodluck_sales


class GoodluckDryRunTests(unittest.TestCase):
    def setUp(self):
        import sqlite3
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


if __name__ == "__main__":
    unittest.main()
