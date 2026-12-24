import unittest

from pathlib import Path
import tempfile

from microtask_monitor import db
from microtask_monitor.credential_vault_gui import load_connection_statuses, load_platforms


class CredentialVaultPlatformListTests(unittest.TestCase):
    def test_vault_loads_every_registered_platform(self):
        platforms = load_platforms()
        self.assertEqual(len(platforms), 23)
        ids = {p["id"] for p in platforms}
        self.assertEqual(len(ids), 23)
        self.assertIn("clickworker", ids)
        self.assertIn("whop_workforce", ids)
        self.assertIn("taskmarket", ids)
        self.assertIn("timebucks", ids)
        self.assertIn("hitworkers", ids)

    def test_each_platform_has_login_url_field_and_access_guidance(self):
        for platform in load_platforms():
            self.assertIn("login_url", platform)
            self.assertIn("kenya_label", platform)
            self.assertIn("access_label", platform)
            self.assertIn("access_note", platform)
            url = platform["login_url"]
            self.assertTrue(not url or url.startswith("https://"), platform["id"])

    def test_connection_status_is_available_for_every_registered_platform(self):
        with tempfile.TemporaryDirectory() as tmp:
            statuses = load_connection_statuses(Path(tmp) / "vault-test.sqlite3")
        self.assertEqual(len(statuses), 23)
        for pid in ("taskmarket", "timebucks", "hitworkers"):
            self.assertEqual(statuses[pid]["status"], "not_connected")
            self.assertTrue(statuses[pid]["login_url"].startswith("https://"))

    def test_retired_platforms_are_not_offered_for_credential_entry(self):
        ids = {p["id"] for p in load_platforms()}
        self.assertFalse({"oneforma", "atlas_capture", "alignerr", "afterquery", "usertesting", "prolific", "mindrift"} & ids)

    def test_handshake_uses_its_known_official_login_fallback(self):
        platform = next(p for p in load_platforms() if p["id"] == "handshake_ai")
        self.assertTrue(platform["login_url"].startswith("https://"))


if __name__ == "__main__":
    unittest.main()
