import unittest

from microtask_monitor.credential_vault_gui import load_platforms


class CredentialVaultPlatformListTests(unittest.TestCase):
    def test_vault_loads_every_registered_platform(self):
        platforms = load_platforms()
        self.assertEqual(len(platforms), 22)
        ids = {p["id"] for p in platforms}
        self.assertEqual(len(ids), 22)
        self.assertIn("clickworker", ids)
        self.assertIn("whop_workforce", ids)
        self.assertIn("taskmarket", ids)

    def test_each_platform_has_login_url_field_and_access_guidance(self):
        for platform in load_platforms():
            self.assertIn("login_url", platform)
            self.assertIn("kenya_label", platform)
            self.assertIn("access_label", platform)
            self.assertIn("access_note", platform)
            url = platform["login_url"]
            self.assertTrue(not url or url.startswith("https://"), platform["id"])

    def test_retired_platforms_are_not_offered_for_credential_entry(self):
        ids = {p["id"] for p in load_platforms()}
        self.assertFalse({"oneforma", "atlas_capture", "alignerr", "afterquery", "usertesting", "prolific", "mindrift"} & ids)

    def test_handshake_uses_its_known_official_login_fallback(self):
        platform = next(p for p in load_platforms() if p["id"] == "handshake_ai")
        self.assertTrue(platform["login_url"].startswith("https://"))


if __name__ == "__main__":
    unittest.main()
