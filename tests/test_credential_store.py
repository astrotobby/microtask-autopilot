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
                fake = type("FakeKeyring", (), {
                    "secret": None,
                    "set_password": lambda self, service, ref, value: setattr(self, "secret", value),
                    "get_password": lambda self, service, ref: self.secret,
                    "delete_password": lambda self, service, ref: setattr(self, "secret", None),
                })()
                with patch.object(store, "_keyring", return_value=fake), \
                     patch.object(store.getpass, "getpass", side_effect=["top-secret", "top-secret"]):
                    import argparse
                    store.set_account(argparse.Namespace(platform="sample", username="user@example.com", login_url="https://example.com/login", notes=""))
                saved = json.loads(store.INVENTORY.read_text())
                serialized = json.dumps(saved)
                self.assertNotIn("top-secret", serialized)
                self.assertEqual(saved["accounts"][0]["credential_backend"], "windows_credential_manager")
                self.assertIn("credential_ref", saved["accounts"][0])
            finally:
                store.DATA_DIR, store.INVENTORY = original_dir, original_file

    def test_gui_account_helpers_store_password_outside_inventory(self):
        from microtask_monitor import secret_store
        backend = secret_store.MemoryStore()
        adapter = store._WindowsCredentialAdapter(backend)
        old_dir, old_file = store.DATA_DIR, store.INVENTORY
        try:
            with tempfile.TemporaryDirectory() as tmp:
                store.DATA_DIR = Path(tmp)
                store.INVENTORY = Path(tmp) / "accounts.json"
                with patch.object(store, "_keyring", return_value=adapter):
                    record = store.set_account_values(
                        "sample", "user@example.com", "vault-test-password",
                        login_url="https://example.com/login"
                    )
                    self.assertEqual(record["platform_id"], "sample")
                    self.assertEqual(
                        store._keyring().get_password(store.SERVICE, store._ref("sample", "user@example.com")),
                        "vault-test-password"
                    )
                    serialized = store.INVENTORY.read_text(encoding="utf-8")
                    self.assertNotIn("vault-test-password", serialized)
                    self.assertTrue(store.delete_account_values("sample", "user@example.com"))
                    self.assertIsNone(
                        adapter.get_password(store.SERVICE, store._ref("sample", "user@example.com"))
                    )
        finally:
            store.DATA_DIR, store.INVENTORY = old_dir, old_file


    def test_rejects_unsafe_platform_id(self):
        with self.assertRaises(ValueError):
            store._safe_id("../passwords")


if __name__ == "__main__":
    unittest.main()
