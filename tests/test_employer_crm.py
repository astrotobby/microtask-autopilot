import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path

from microtask_monitor import db, employer_crm


OWN = "owner@example.com"
BASE = datetime(2026, 12, 13, 6, 0, tzinfo=timezone.utc)


def raw_message(message_id, sender, recipient, subject, body, *, in_reply_to=None, references=None, when=BASE):
    msg = EmailMessage()
    msg["Message-ID"] = message_id
    msg["From"] = sender
    msg["To"] = recipient
    msg["Subject"] = subject
    msg["Date"] = format_datetime(when)
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
    if references:
        msg["References"] = references
    msg.set_content(body)
    return msg.as_bytes()


class EmployerCrmSyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name) / "crm-test.sqlite3")
        now = db.now_iso()
        self.app_id = self.conn.execute(
            """INSERT INTO applications(opportunity_url,platform_id,title,apply_url,status,created_at,updated_at,submitted_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            ("https://jobs.example/ai-annotator", "direct_client", "AI Data Annotator",
             "https://jobs.example/ai-annotator", "submitted", now, now, now),
        ).lastrowid

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_imports_job_thread_and_matches_application(self):
        sent = raw_message("<sent-1@example.com>", OWN, "Recruiting <people@company.com>",
                           "Application for AI Data Annotator", "Hello, I am applying for the role.")
        reply = raw_message("<reply-1@example.com>", "Recruiter <people@company.com>", OWN,
                            "Re: Application for AI Data Annotator", "We would like to interview you.",
                            in_reply_to="<sent-1@example.com>", references="<sent-1@example.com>",
                            when=BASE.replace(hour=7))
        unrelated = raw_message("<random-1@example.com>", "Friend <friend@example.net>", OWN,
                                "Weekend plans", "Are you free this weekend?")
        result = employer_crm.sync_messages(self.conn, [sent], [reply, unrelated], OWN, BASE)
        self.assertEqual(result["imported"], 2)
        self.assertEqual(result["ignored"], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM employer_contacts").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM employer_threads").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM employer_messages").fetchone()[0], 2)
        app = self.conn.execute("SELECT status,response_at,response_text FROM applications WHERE id=?", (self.app_id,)).fetchone()
        self.assertEqual(app["status"], "interview")
        self.assertIn("interview", app["response_text"].lower())
        thread = self.conn.execute("SELECT application_id,status FROM employer_threads").fetchone()
        self.assertEqual(thread["application_id"], self.app_id)
        self.assertEqual(thread["status"], "replied")

    def test_second_sync_is_idempotent(self):
        sent = raw_message("<sent-2@example.com>", OWN, "people@company.com",
                           "Application for AI Data Annotator", "My application.")
        first = employer_crm.sync_messages(self.conn, [sent], [], OWN, BASE)
        second = employer_crm.sync_messages(self.conn, [sent], [], OWN, BASE)
        self.assertEqual(first["imported"], 1)
        self.assertEqual(second["imported"], 0)
        self.assertEqual(second["duplicates"], 1)
        self.assertEqual(self.conn.execute("SELECT message_count FROM employer_contacts").fetchone()[0], 1)

    def test_sensitive_reply_is_redacted_and_needs_review(self):
        sent = raw_message("<sent-3@example.com>", OWN, "people@company.com",
                           "Application for AI Data Annotator", "My application.")
        reply = raw_message("<reply-3@example.com>", "Recruiter <people@company.com>", OWN,
                            "Re: Application for AI Data Annotator",
                            "Please send your passport number 123456789 and identity document.",
                            in_reply_to="<sent-3@example.com>", references="<sent-3@example.com>",
                            when=BASE.replace(hour=8))
        employer_crm.sync_messages(self.conn, [sent], [reply], OWN, BASE)
        row = self.conn.execute("SELECT snippet,classification FROM employer_messages WHERE message_id=?",
                                ("<reply-3@example.com>",)).fetchone()
        self.assertEqual(row["classification"], "security_or_identity")
        self.assertNotIn("123456789", row["snippet"])
        self.assertIn("Sensitive", row["snippet"])
        self.assertEqual(self.conn.execute("SELECT status FROM employer_threads").fetchone()[0], "needs_action")
        self.assertEqual(self.conn.execute("SELECT status FROM applications WHERE id=?", (self.app_id,)).fetchone()[0], "submitted")

    def test_commitment_is_not_accepted_automatically(self):
        sent = raw_message("<sent-4@example.com>", OWN, "people@company.com",
                           "Application for AI Data Annotator", "My application.")
        reply = raw_message("<reply-4@example.com>", "Recruiter <people@company.com>", OWN,
                            "Re: Application for AI Data Annotator",
                            "We would like to discuss salary and contract terms.",
                            in_reply_to="<sent-4@example.com>", references="<sent-4@example.com>",
                            when=BASE.replace(hour=8))
        employer_crm.sync_messages(self.conn, [sent], [reply], OWN, BASE)
        self.assertEqual(self.conn.execute("SELECT status FROM applications WHERE id=?", (self.app_id,)).fetchone()[0], "submitted")
        self.assertEqual(self.conn.execute("SELECT status FROM employer_threads").fetchone()[0], "needs_action")


    def test_blank_subject_messages_do_not_merge_into_one_contact_thread(self):
        first = raw_message("<blank-1@example.com>", "Recruiter <people@company.com>", OWN,
                            "", "I am following up about the job application you submitted.")
        second = raw_message("<blank-2@example.com>", "Recruiter <people@company.com>", OWN,
                             "", "Another job application update from our team.")
        result = employer_crm.sync_messages(self.conn, [], [first, second], OWN, BASE)
        self.assertEqual(result["threads_created"], 2)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM employer_threads").fetchone()[0], 2)

    def test_opt_out_is_recorded_as_do_not_contact(self):
        sent = raw_message("<sent-optout@example.com>", OWN, "people@company.com",
                           "Application for AI Data Annotator", "My application.")
        reply = raw_message("<reply-optout@example.com>", "Recruiter <people@company.com>", OWN,
                            "Re: Application for AI Data Annotator", "Please unsubscribe and do not contact us again.",
                            in_reply_to="<sent-optout@example.com>", references="<sent-optout@example.com>",
                            when=BASE.replace(hour=8))
        employer_crm.sync_messages(self.conn, [sent], [reply], OWN, BASE)
        self.assertEqual(self.conn.execute("SELECT do_not_contact FROM employer_contacts").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT status FROM employer_threads").fetchone()[0], "do_not_contact")

    def test_engine_crm_view_and_scheduler_job_are_wired(self):
        from microtask_monitor import engine_api, scheduler
        response = engine_api.route(None, self.conn, "GET", ["crm"], {}, {})
        self.assertEqual(response["summary"]["contacts"], 0)
        names = {j.name for j in scheduler.Scheduler(jobs=[]).default_jobs()}
        self.assertIn("employer_crm_sync", names)

    def test_html_body_drops_script_and_style_content(self):
        message = EmailMessage()
        message["Message-ID"] = "<html-1@example.com>"
        message["From"] = "Recruiter <people@company.com>"
        message["To"] = OWN
        message["Subject"] = "AI Data Annotator application"
        message["Date"] = format_datetime(BASE)
        message.set_content("<html><style>secret-style</style><script>secret-script</script><body>Job application update</body></html>",
                            subtype="html")
        facts = employer_crm._parse(message.as_bytes(), "inbox", OWN, BASE)
        self.assertNotIn("secret-style", facts["body"])
        self.assertNotIn("secret-script", facts["body"])
        self.assertIn("Job application update", facts["body"])

    def test_business_quote_prospecting_is_not_imported(self):
        messages = [
            raw_message("<b2b-1@example.com>", OWN, "sales@cleaner.example",
                        "Organising multi-region cleaning enquiries and site assessments",
                        "We can organize customer service enquiries."),
            raw_message("<b2b-2@example.com>", OWN, "ops@maintenance.example",
                        "A clearer job-intake view for UpKeep's maintenance team",
                        "I can help the maintenance team with their service workflow."),
            raw_message("<b2b-3@example.com>", OWN, "owner@photo.example",
                        "Keeping Ace's photo quote requests moving in one place",
                        "I prepared a short sample for quote requests."),
            raw_message("<b2b-4@example.com>", OWN, "info@cleaning.example",
                        "A more organized way to handle cleaning quote requests",
                        "Here is how to handle quote requests."),
        ]
        result = employer_crm.sync_messages(self.conn, messages, [], OWN, BASE)
        self.assertEqual(result["imported"], 0)
        self.assertEqual(result["ignored"], 4)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM employer_contacts").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM employer_threads").fetchone()[0], 0)


class EmployerCrmMailboxIdentityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name) / "crm-identity-test.sqlite3")
        now = db.now_iso()
        self.app_id = self.conn.execute(
            """INSERT INTO applications(opportunity_url,platform_id,title,apply_url,status,created_at,updated_at,submitted_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            ("https://jobs.example/ai-annotator", "direct_client", "AI Data Annotator",
             "https://jobs.example/ai-annotator", "submitted", now, now, now),
        ).lastrowid

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_sync_mailbox_uses_imap_identity_not_smtp_sender(self):
        sent = raw_message("<identity-sent@example.com>", OWN, "Recruiting <people@company.com>",
                           "Application for AI Data Annotator", "I am applying for the role.")
        reply = raw_message("<identity-reply@example.com>", "Recruiter <people@company.com>", OWN,
                            "Re: Application for AI Data Annotator", "We would like to schedule an interview.",
                            in_reply_to="<identity-sent@example.com>",
                            references="<identity-sent@example.com>", when=BASE.replace(hour=7))

        class MailerWithSplitAddresses:
            address = "goodluck@astrotobby.site"
            imap_address = OWN
            def _imap(self):
                return FakeImap([], uidvalidity=10, uidnext=1)

        cursor = {"uidvalidity": "10", "last_uid": "1"}
        with patch.object(employer_crm, "_fetch_folder",
                          side_effect=[([sent], cursor), ([reply], cursor)]):
            result = employer_crm.sync_mailbox(self.conn, MailerWithSplitAddresses(), BASE)

        self.assertEqual(result["inbound_replies"], 1)
        self.assertEqual(result["imported"], 2)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM employer_contacts").fetchone()[0], 1)
        contact = self.conn.execute("SELECT email FROM employer_contacts").fetchone()[0]
        self.assertEqual(contact, "people@company.com")
        directions = {r[0] for r in self.conn.execute("SELECT direction FROM employer_messages")}
        self.assertEqual(directions, {"outbound", "inbound"})

    def test_bulk_newsletter_with_job_keywords_is_ignored(self):
        msg = EmailMessage()
        msg["Message-ID"] = "<newsletter-1@example.com>"
        msg["From"] = "Newsletter <digest@example.net>"
        msg["To"] = OWN
        msg["Subject"] = "Career and job ideas for your next position"
        msg["Date"] = format_datetime(BASE)
        msg["List-ID"] = "Career Digest <career.example.net>"
        msg["List-Unsubscribe"] = "<mailto:unsubscribe@example.net>"
        msg["Precedence"] = "bulk"
        msg.set_content("This weekly newsletter discusses job hunting, careers, interviews and positions.")
        result = employer_crm.sync_messages(self.conn, [], [msg.as_bytes()], OWN, BASE)
        self.assertEqual(result["imported"], 0)
        self.assertEqual(result["ignored"], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM employer_contacts").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM employer_threads").fetchone()[0], 0)


class FakeImap:
    def __init__(self, uids, uidvalidity=10, uidnext=None):
        self.uids = list(uids)
        self.uidvalidity = uidvalidity
        self.uidnext = uidnext if uidnext is not None else (max(self.uids, default=0) + 1)
        self.messages = {uid: f"message-{uid}".encode() for uid in self.uids}
        self.selected = None
        self.readonly = False
        self.search_args = []
        self.fetch_groups = []
        self.logged_out = False

    def select(self, folder, readonly=False):
        self.selected = folder
        self.readonly = readonly
        return "OK", [b"READ-ONLY"]

    def response(self, code):
        value = self.uidvalidity if code == "UIDVALIDITY" else self.uidnext
        return code, [str(value).encode()]

    def uid(self, command, *args):
        command = command.lower()
        if command == "search":
            self.search_args.append(args)
            if len(args) >= 3 and args[1] == "UID":
                start, end = (int(x) for x in args[2].split(":", 1))
                found = [uid for uid in self.uids if start <= uid <= end]
            else:
                found = list(self.uids)
            return "OK", [b" ".join(str(uid).encode() for uid in found)]
        if command == "fetch":
            group = args[0]
            ids = [int(x) for x in group.split(",")]
            self.fetch_groups.append(ids)
            return "OK", [(f"UID {uid}".encode(), self.messages[uid]) for uid in ids]
        raise AssertionError(f"Unexpected IMAP UID command: {command}")

    def logout(self):
        self.logged_out = True
        return "BYE", [b"logout"]


class EmployerCrmUidCursorTests(unittest.TestCase):
    def test_initial_backfill_keeps_newest_bounded_window(self):
        fake = FakeImap(range(1, 101), uidnext=101)
        messages, cursor = employer_crm._fetch_folder(fake, "INBOX", "01-Sep-2026", 50)
        self.assertTrue(fake.readonly)
        self.assertEqual(len(messages), 50)
        self.assertEqual(messages[0], b"message-51")
        self.assertEqual(messages[-1], b"message-100")
        self.assertEqual(cursor, {"uidvalidity": "10", "last_uid": "100"})
        self.assertEqual(sum(len(group) for group in fake.fetch_groups), 50)

    def test_incremental_fetch_only_new_uids_and_catches_up_in_batches(self):
        fake = FakeImap(range(1, 161), uidnext=161)
        cursor = {"uidvalidity": "10", "last_uid": "100"}
        messages, next_cursor = employer_crm._fetch_folder(fake, "INBOX", "01-Sep-2026", 50, cursor)
        self.assertEqual(len(messages), 50)
        self.assertEqual(messages[0], b"message-101")
        self.assertEqual(messages[-1], b"message-150")
        self.assertEqual(fake.search_args, [(None, "UID", "101:160")])
        self.assertEqual(next_cursor["last_uid"], "150")

        fake_next = FakeImap(range(1, 161), uidnext=161)
        remaining, final_cursor = employer_crm._fetch_folder(fake_next, "INBOX", "01-Sep-2026", 50, next_cursor)
        self.assertEqual(remaining, [f"message-{i}".encode() for i in range(151, 161)])
        self.assertEqual(final_cursor["last_uid"], "160")

    def test_empty_incremental_poll_advances_only_to_uidnext_minus_one(self):
        fake = FakeImap(range(1, 101), uidnext=101)
        cursor = {"uidvalidity": "10", "last_uid": "100"}
        messages, next_cursor = employer_crm._fetch_folder(fake, "INBOX", "01-Sep-2026", 50, cursor)
        self.assertEqual(messages, [])
        self.assertEqual(next_cursor["last_uid"], "100")
        self.assertEqual(fake.search_args, [])
        self.assertEqual(fake.fetch_groups, [])

    def test_uidvalidity_change_resets_cursor_and_runs_bounded_backfill(self):
        fake = FakeImap(range(1, 21), uidvalidity=11, uidnext=21)
        old_cursor = {"uidvalidity": "10", "last_uid": "999"}
        messages, next_cursor = employer_crm._fetch_folder(fake, "INBOX", "01-Sep-2026", 50, old_cursor)
        self.assertEqual(len(messages), 20)
        self.assertEqual(fake.search_args, [(None, "SINCE", "01-Sep-2026")])
        self.assertEqual(next_cursor, {"uidvalidity": "11", "last_uid": "20"})

    def test_folder_selection_and_search_fail_closed(self):
        class BrokenImap(FakeImap):
            def select(self, folder, readonly=False):
                return "NO", []

        with self.assertRaises(RuntimeError):
            employer_crm._fetch_folder(BrokenImap([]), "INBOX", "01-Sep-2026", 50)

    def test_mailbox_sync_persists_and_uses_both_folder_cursors(self):
        tmp = tempfile.TemporaryDirectory()
        conn = db.connect(Path(tmp.name) / "cursor-sync.sqlite3")
        first = FakeImap([1], uidnext=2)
        second = FakeImap([1, 2], uidnext=3)

        class FakeMailer:
            address = OWN
            def __init__(self):
                self.connections = [first, second]
            def _imap(self):
                return self.connections.pop(0)

        try:
            mailer = FakeMailer()
            initial = employer_crm.sync_mailbox(conn, mailer, BASE)
            self.assertFalse(initial["incremental"])
            self.assertEqual((initial["sent_fetched"], initial["inbox_fetched"]), (1, 1))
            self.assertTrue(first.logged_out)
            saved = db.get_state(conn, "employer_crm_uid_cursor", {})
            self.assertEqual(saved["sent"]["last_uid"], "1")
            self.assertEqual(saved["inbox"]["last_uid"], "1")

            incremental = employer_crm.sync_mailbox(conn, mailer, BASE.replace(hour=8))
            self.assertTrue(incremental["incremental"])
            self.assertEqual((incremental["sent_fetched"], incremental["inbox_fetched"]), (1, 1))
            self.assertEqual(second.search_args, [(None, "UID", "2:2"), (None, "UID", "2:2")])
            self.assertTrue(second.logged_out)
            updated = db.get_state(conn, "employer_crm_uid_cursor", {})
            self.assertEqual(updated["sent"]["last_uid"], "2")
            self.assertEqual(updated["inbox"]["last_uid"], "2")
        finally:
            conn.close()
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
