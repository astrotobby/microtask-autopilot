import unittest
from email.message import EmailMessage
from unittest import mock

from microtask_monitor import email_discovery


def message(subject, body="Open the task: https://www.clickworker.com/task/123"):
    msg = EmailMessage()
    msg["From"] = "tasks@clickworker.com"
    msg["To"] = "owner@example.com"
    msg["Subject"] = subject
    msg.set_content(body)
    return msg.as_bytes()


class EmailDiscoverySafetyTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(email_discovery, "platform_domains", return_value={"clickworker.com": "clickworker"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_security_and_login_code_messages_are_discarded(self):
        self.assertIsNone(email_discovery.parse(message("Your login verification code")))

    def test_application_status_subject_is_not_a_paid_task(self):
        self.assertIsNone(email_discovery.parse(message("Application received: AI annotator")))

    def test_task_about_processing_applications_is_not_overfiltered(self):
        parsed = email_discovery.parse(message("Task: classify loan applications"))
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["platform_id"], "clickworker")


if __name__ == "__main__":
    unittest.main()
