import tempfile
import threading
import time
import unittest
from pathlib import Path

from microtask_monitor import control, db, discovery, orchestrator


class _BarrierAdapter(discovery.Adapter):
    mode = "public_api"
    action = None

    def __init__(self, platform_id, barrier):
        super().__init__(platform_id)
        self.barrier = barrier

    def verify_platform_identity(self):
        return {"verified": True, "reason": ""}

    def discover_public_opportunities(self, conn, now):
        # All adapters must reach this point together; a sequential scanner deadlocks/fails.
        self.barrier.wait(timeout=5)
        return {"items": [], "detail": "parallel-test"}


class MultiPlatformRuntimeTests(unittest.TestCase):
    def test_discovery_runs_independent_platform_adapters_concurrently(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "agent.sqlite3"
            barrier = threading.Barrier(4)
            adapters = [_BarrierAdapter(f"test_platform_{i}", barrier) for i in range(4)]
            with db.session(path) as conn:
                started = time.monotonic()
                result = discovery.run(conn, adapters=adapters, max_workers=4)
                elapsed = time.monotonic() - started
            self.assertFalse(result["changed"])
            self.assertEqual(set(result["adapters"]), {a.platform_id for a in adapters})
            self.assertTrue(all(v["status"] == "ok" for v in result["adapters"].values()))
            self.assertLess(elapsed, 5.0)

    def test_in_memory_database_uses_safe_sequential_fallback(self):
        barrier = threading.Barrier(1)
        adapters = [_BarrierAdapter("test_memory", barrier)]
        with db.session(":memory:") as conn:
            result = discovery.run(conn, adapters=adapters, max_workers=4)
        self.assertEqual(result["adapters"]["test_memory"]["status"], "ok")

    def test_legacy_single_worker_default_migrates_to_four(self):
        with tempfile.TemporaryDirectory() as tmp:
            with db.session(Path(tmp) / "agent.sqlite3") as conn:
                db.set_state(conn, "autonomy_settings", {"max_concurrency": 1})
                settings = control.settings(conn)
                self.assertEqual(settings["max_concurrency"], 4)
                self.assertTrue(db.get_state(conn, "autonomy_parallelism_v2_migrated", False))

    def test_custom_concurrency_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            with db.session(Path(tmp) / "agent.sqlite3") as conn:
                db.set_state(conn, "autonomy_settings", {"max_concurrency": 2})
                settings = control.settings(conn)
                self.assertEqual(settings["max_concurrency"], 2)

    def test_queue_interleaves_platforms_without_losing_score_order(self):
        rows = [
            {"id": "a1", "platform_id": "alpha", "score": 100},
            {"id": "a2", "platform_id": "alpha", "score": 80},
            {"id": "b1", "platform_id": "beta", "score": 95},
            {"id": "b2", "platform_id": "beta", "score": 85},
            {"id": "c1", "platform_id": "gamma", "score": 70},
        ]
        result = orchestrator.interleave_by_platform(rows, limit=5)
        self.assertEqual([r["id"] for r in result], ["a1", "b1", "c1", "a2", "b2"])

    def test_queue_respects_requested_limit(self):
        rows = [{"id": i, "platform_id": "p" + str(i % 2), "score": 100 - i} for i in range(12)]
        self.assertEqual(len(orchestrator.interleave_by_platform(rows, limit=4)), 4)


if __name__ == "__main__":
    unittest.main()
