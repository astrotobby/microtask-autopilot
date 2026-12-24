import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from microtask_monitor import scheduler


class SchedulerHeartbeatFileTests(unittest.TestCase):
    def test_heartbeat_is_published_without_database_access(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "heartbeat.json"
            now = datetime.now(timezone.utc)
            payload = scheduler.write_scheduler_heartbeat(path=path, now=now)
            status = scheduler.heartbeat_status(path=path, now=now + timedelta(seconds=20))
            self.assertEqual(payload["at"], now.isoformat(timespec="seconds"))
            self.assertEqual(payload["owner"], scheduler.owner())
            self.assertTrue(status["alive"])
            self.assertLessEqual(status["age_seconds"], 21)

    def test_stale_or_corrupt_heartbeat_is_not_alive(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "heartbeat.json"
            now = datetime.now(timezone.utc)
            scheduler.write_scheduler_heartbeat(path=path, now=now - timedelta(minutes=5))
            self.assertFalse(scheduler.heartbeat_status(path=path, now=now)["alive"])
            path.write_text("not-json", encoding="utf-8")
            self.assertFalse(scheduler.heartbeat_status(path=path, now=now)["alive"])


if __name__ == "__main__":
    unittest.main()
