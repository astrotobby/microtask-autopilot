import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from microtask_monitor import credential_store as store


class CredentialStoreTests(unittest.TestCase):
    def test_account_inventory_contains_reference_not_secret(self):
        with tempfile.TemporaryDirectory() as tmp:
            original_dir, original_file = store.DATA_DIR, store.INVENTORY
            try:
                store.DATA_DIR = Path(tmp)
                store.INVENTORY = Path(tmp) / "accounts.json"
                fake = type("FakeKeyring", (), {"set_password": lambda *a: None})()
                with patch.object(store, "_keyring", return_value=fake), \
                     patch.object(store.getpass, "getpass", side_effect=["top-secret", "top-secret"]):
                    import argparse
                    store.set_account(argparse.Namespace(platform="sample", username="user@example.com", login_url="https://example.com/login", notes=""))
                saved = json.loads(store.INVENTORY.read_text())
                serialized = json.dumps(saved)
                self.assertNotIn("top-secret", serialized)
                self.assertEqual(saved["accounts"][0]["credential_backend"], "os_keyring")
                self.assertIn("credential_ref", saved["accounts"][0])
            finally:
                store.DATA_DIR, store.INVENTORY = original_dir, original_file

    def test_rejects_unsafe_platform_id(self):
        with self.assertRaises(ValueError):
            store._safe_id("../passwords")


if __name__ == "__main__":
    unittest.main()
