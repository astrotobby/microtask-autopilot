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

    def test_interview_and_platform_notices_are_not_paid_tasks(self):
        for subject in (
            "micro1 interview invite",
            "Finish your application for Full-Stack Software Engineer",
            "Scheduled downtime Sat: upgrading to our new marketplace",
            "Happy Birthday!",
            "You can now apply to multiple opportunities",
        ):
            with self.subTest(subject=subject):
                self.assertIsNone(email_discovery.parse(message(subject)))

    def test_paid_job_alert_is_preserved_for_task_intelligence(self):
        parsed = email_discovery.parse(message(
            "New job: AI Video Editor - Video Quality Evaluation",
            "Reward: USD 45. 3 spots left. Deadline: Nov 30, 2026. "
            "Available worldwide. Review the work and submit feedback. "
            "https://www.clickworker.com/task/123",
        ))
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["reward"], 45.0)
        self.assertEqual(parsed["availability"], "3 spots left")
        self.assertEqual(parsed["kenya"], "worldwide")

    def test_new_task_alert_is_still_importable(self):
        parsed = email_discovery.parse(message(
            "New task available: label product images",
            "Complete this paid task: https://www.clickworker.com/task/123"
        ))
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["platform_id"], "clickworker")


if __name__ == "__main__":
    unittest.main()
