import unittest

from microtask_monitor import outreach, email_discovery, biz_engine, secret_store


class FakeIMAP:
    def __init__(self):
        self.logged_in = False
        self.selected = None
        self.logout_called = False

    def login(self, address, password):
        self.logged_in = True
        self.login_address = address
        self.login_password = password

    def select(self, mailbox, readonly=False):
        self.selected = (mailbox, readonly)
        return "OK", [b""]

    def search(self, *args):
        return "OK", [b""]

    def fetch(self, *args):
        return "OK", []

    def logout(self):
        self.logout_called = True
        return "BYE", []


class MailTransportConfigTests(unittest.TestCase):
    def test_zoho_credentials_are_read_from_separate_protected_slot(self):
        store = secret_store.MemoryStore()
        store.set("owner_zoho", "app_password", "fake-zoho-secret")
        cfg = {
            "smtp_host": "smtppro.zoho.com",
            "smtp_port": 587,
            "smtp_security": "tls",
            "imap_host": "imappro.zoho.com",
            "imap_port": 993,
            "imap_inbox": "INBOX",
            "imap_all_mailbox": "INBOX",
            "imap_sent_mailbox": "Sent",
            "credential_platform_id": "owner_zoho",
            "credential_name": "app_password",
        }
        mailer = outreach.Mailer("goodluck@astrotobby.site", store, config=cfg)
        self.assertEqual(mailer._pw(), "fake-zoho-secret")
        self.assertEqual(
            (mailer.smtp_host, mailer.smtp_port, mailer.smtp_security),
            ("smtppro.zoho.com", 587, "tls"),
        )
        self.assertEqual(
            (mailer.imap_host, mailer.imap_port, mailer.imap_all_mailbox, mailer.imap_sent_mailbox),
            ("imappro.zoho.com", 993, "INBOX", "Sent"),
        )

    def test_zoho_does_not_fall_back_to_gmail_credential(self):
        store = secret_store.MemoryStore()
        store.set("owner_gmail", "app_password", "gmail-secret")
        mailer = outreach.Mailer(
            "goodluck@astrotobby.site",
            store,
            config={"credential_platform_id": "owner_zoho", "credential_name": "app_password"},
        )
        with self.assertRaisesRegex(outreach.OutreachError, "Zoho app password"):
            mailer._pw()

    def test_gmail_defaults_remain_unchanged(self):
        store = secret_store.MemoryStore()
        store.set("owner_gmail", "app_password", "gmail-secret")
        mailer = outreach.Mailer("sender@gmail.com", store)
        self.assertEqual(mailer._pw(), "gmail-secret")
        self.assertEqual(mailer._imap_pw(), "gmail-secret")
        self.assertEqual((mailer.smtp_host, mailer.smtp_port, mailer.smtp_security), ("smtp.gmail.com", 587, "tls"))
        self.assertEqual((mailer.imap_host, mailer.imap_port), ("imap.gmail.com", 993))

    def test_zoho_outbound_and_gmail_inbound_use_separate_credentials(self):
        store = secret_store.MemoryStore()
        store.set("owner_zoho", "app_password", "zoho-secret")
        store.set("owner_gmail", "app_password", "gmail-secret")
        cfg = {
            "smtp_host": "smtp.zoho.com",
            "smtp_port": 587,
            "smtp_security": "tls",
            "smtp_address": "goodluck@astrotobby.site",
            "smtp_credential_platform_id": "owner_zoho",
            "smtp_credential_name": "app_password",
            "imap_host": "imap.gmail.com",
            "imap_port": 993,
            "imap_address": "chanzeratobias@gmail.com",
            "imap_credential_platform_id": "owner_gmail",
            "imap_credential_name": "app_password",
            "imap_all_mailbox": '"[Gmail]/All Mail"',
            "imap_sent_mailbox": '"[Gmail]/Sent Mail"',
        }
        mailer = outreach.Mailer("goodluck@astrotobby.site", store, config=cfg)
        self.assertEqual(mailer.smtp_address, "goodluck@astrotobby.site")
        self.assertEqual(mailer.imap_address, "chanzeratobias@gmail.com")
        self.assertEqual(mailer._pw(), "zoho-secret")
        self.assertEqual(mailer._imap_pw(), "gmail-secret")

    def test_platform_mail_import_uses_configured_imap_mailbox(self):
        fake = FakeIMAP()
        reader = email_discovery.ImapInbox(
            "goodluck@astrotobby.site",
            "fake-password",
            connect=lambda: fake,
            host="imappro.zoho.com",
            port=993,
            mailbox="INBOX",
        )
        self.assertEqual(reader.fetch(), [])
        self.assertEqual(fake.selected, ("INBOX", True))
        self.assertTrue(fake.logout_called)

    def test_website_enquiry_import_uses_configured_imap_mailbox(self):
        fake = FakeIMAP()
        reader = biz_engine.enquiry_reader(
            "goodluck@astrotobby.site",
            "fake-password",
            connect=lambda: fake,
            host="imappro.zoho.com",
            port=993,
            mailbox="INBOX",
        )
        self.assertEqual(reader(), [])
        self.assertEqual(fake.selected, ("INBOX", True))
        self.assertTrue(fake.logout_called)


if __name__ == "__main__":
    unittest.main()
