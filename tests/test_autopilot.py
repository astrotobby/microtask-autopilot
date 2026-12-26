"""Unattended autopilot: one headless command drives discovery -> analysis -> intake -> execution ->
QA packaging -> submission queue -> report, with no dashboard and no per-task human step.

Offline by construction: fake discovery adapters, temporary databases, an empty in-memory secret
store, and the deterministic local data worker (no AI tool, no network, no real account).
"""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

os.environ.setdefault("AUTOPILOT_NO_SLEEP", "1")
os.environ.setdefault("AUTOPILOT_NO_NOTIFY", "1")
os.environ.setdefault("AUTOPILOT_SQLITE_SYNCHRONOUS", "OFF")

from microtask_monitor import autopilot, control, db, discovery, permissions, secret_store

SAMPLE_CSV = (b"name,email,country,notes\n"
              b"  alice  ,Alice@Example.com,ke,invoice for March\n"
              b"BOB,bob@example.com,UG,refund request\n"
              b" , , ,\n"
              b"alice,alice@example.com,KE,duplicate row\n"
              b"carol,,KE,missing email\n"
              b"dave,dave@example.com,KE,general question\n")
SPEC = {"input": "customers.csv", "output": "customers_clean.csv", "columns": ["name", "email", "country", "category"], "required": ["email"],
        "dedupe_on": ["email"], "case": {"email": "lower", "name": "title", "country": "upper"},
        "categorize": {"column": "category", "from": "notes", "rules": {"billing": ["invoice", "refund"]}, "default": "other"},
        "allowed_values": {"country": ["KE", "UG"]}}
DATA_INSTR = ("Clean the attached customers.csv: trim whitespace, normalise names and countries, remove duplicate "
              "emails, reject rows without an email, and add a category column. Deliver customers_clean.csv.")
INPUTS = {"customers.csv": SAMPLE_CSV, "spec.json": json.dumps(SPEC).encode()}
PROBE = {"disk_mb": 50000, "memory_mb": 8000}


class FakeApiAdapter(discovery.Adapter):
    platform_id, mode, action = "opentrain_ai", "public_api", "public_discovery"

    def __init__(self, items=None):
        super().__init__()
        self.items, self.calls = items or [], 0

    def discover_public_opportunities(self, conn, now):
        self.calls += 1
        return {"items": self.items, "complete": True}


def listing(n):
    return {"platform_id": "opentrain_ai", "external_id": f"job-{n}", "title": f"Python data task {n}",
            "url": f"https://app.opentrain.ai/jobs/{n}", "summary": "Clean a dataset with Python",
            "countries": ["KE"], "kenya_eligibility": "kenya_explicitly_eligible", "payment_display": "USD 12/hr"}


def fake_profile(permitted):
    """A permissions.profile stand-in: only the named platforms read as permitted for auto-submission."""
    def _profile(pid, caps=None):
        return {"platform_id": pid, "name": pid, "level": 5 if pid in permitted else 1,
                "actions": {"auto_submission": {"result": "permitted" if pid in permitted else "unverified",
                                                 "evidence_url": "https://example.test/terms", "clause": "simulated clause",
                                                 "verified_on": "2026-12-20", "why": ""}}}
    return _profile


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dbp = Path(self.tmp.name) / "a.sqlite3"
        self.execs = Path(self.tmp.name) / "executions"
        ctx = db.session(self.dbp)
        self.conn = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)

    def seed_direct_task(self):
        from microtask_monitor import orchestrator
        row = {"title": "Clean customer CSV", "instructions": DATA_INSTR, "reward": 10, "currency": "USD"}
        aid = discovery.ManualImportAdapter(permissions.DIRECT_LANE).import_records(self.conn, [row])["assignment_ids"][0]
        orchestrator.stage_inputs(self.conn, aid, INPUTS, self.execs)
        return aid  # deliberately NOT classified/accepted: the autopilot cycle must do intake itself


class StandingAuthorizationTests(Base):
    def test_enables_only_permitted_platforms_and_is_idempotent(self):
        with mock.patch.object(permissions, "profile", fake_profile({"whop_workforce"})):
            first = autopilot.enable_standing_authorization(self.conn)
            self.assertEqual(first["enabled"], ["whop_workforce"])
            self.assertTrue(first["changed"])
            self.assertEqual(control.settings(self.conn)["auto_submit_platforms"], {"whop_workforce": True})
            second = autopilot.enable_standing_authorization(self.conn)
            self.assertEqual(second["enabled"], [])
            self.assertEqual(second["already"], ["whop_workforce"])
            self.assertFalse(second["changed"])

    def test_nothing_permitted_means_nothing_enabled(self):
        with mock.patch.object(permissions, "profile", fake_profile(set())):
            out = autopilot.enable_standing_authorization(self.conn)
            self.assertEqual(out["enabled"], [])
            self.assertFalse(out["changed"])
            self.assertEqual(control.settings(self.conn)["auto_submit_platforms"], {})

    def test_validator_refusal_changes_nothing(self):
        # profile says permitted but the settings validator (same patched profile) is made to refuse:
        # enablement must report the refusal and store nothing, never half-enable.
        with mock.patch.object(permissions, "profile", fake_profile({"whop_workforce"})), \
                mock.patch.object(control, "update_settings", side_effect=control.ControlError("refused in test")):
            out = autopilot.enable_standing_authorization(self.conn)
            self.assertEqual(out["enabled"], [])
            self.assertFalse(out["changed"])
            self.assertEqual(control.settings(self.conn)["auto_submit_platforms"], {})


class DoctorTests(Base):
    def test_doctor_reports_every_prerequisite_without_raising(self):
        checks = autopilot.doctor(self.conn, store=secret_store.MemoryStore(), db_path=self.dbp, probe=PROBE)
        by_name = {c["check"]: c for c in checks}
        for expected in ("database", "emergency_stop", "standing_authorization", "whop_connection",
                         "llm_providers", "smtp_email", "scheduler_jobs", "resources"):
            self.assertIn(expected, by_name, expected)
            self.assertIn(by_name[expected]["status"], ("ok", "warn", "blocked"))
            self.assertTrue(by_name[expected]["detail"])
        # Empty in-memory store: Whop lane is inert but named with its fix — not a crash, not a prompt.
        self.assertEqual(by_name["whop_connection"]["status"], "warn")
        self.assertIn("fix", by_name["whop_connection"])
        self.assertEqual(by_name["resources"]["status"], "ok")

    def test_doctor_names_the_engaged_emergency_stop(self):
        control.engage_stop(self.conn, reason="test stop")
        checks = {c["check"]: c for c in autopilot.doctor(self.conn, store=secret_store.MemoryStore(),
                                                           db_path=self.dbp, probe=PROBE)}
        self.assertEqual(checks["emergency_stop"]["status"], "blocked")
        self.assertIn("test stop", checks["emergency_stop"]["detail"])


class RunOnceTests(Base):
    def run_cycle(self, **over):
        # No exec_dir passed: it must derive from the --db location (seed staged inputs there),
        # which is exactly the default a headless operator gets. self.execs == dbp.parent/"executions".
        kw = {"adapters": [FakeApiAdapter([listing(1)])], "store": secret_store.MemoryStore(),
              "include_business": False, "probe": PROBE,
              "report_path": Path(self.tmp.name) / "report.json", "now": datetime.now(timezone.utc)}
        kw.update(over)
        return autopilot.run_once(self.dbp, **kw)

    def test_full_cycle_runs_unattended_from_discovery_to_packaged_delivery(self):
        aid = self.seed_direct_task()
        report = self.run_cycle()
        stages = {s["stage"]: s["status"] for s in report["stages"]}
        self.assertEqual(report["stage_errors"], [], report["stages"])
        for name in ("prepare", "standing_authorization", "discovery", "analysis", "intake",
                     "execute", "submissions", "maintenance"):
            self.assertEqual(stages[name], "ok", f"{name}: {report['stages']}")
        self.assertEqual(stages["report_sync"], "skipped")   # non-default --db: named, not silent
        self.assertEqual(stages["business"], "skipped")      # disabled for this run: named

        # The seeded direct-client task was classified, executed by the local worker, QA-approved
        # under standing authorization and packaged — with zero clicks between seeding and here.
        stage = self.conn.execute("SELECT stage FROM assignments WHERE id=?", (aid,)).fetchone()[0]
        self.assertEqual(stage, "ready_for_delivery")
        jobs = self.conn.execute("SELECT COUNT(*) FROM execution_jobs").fetchone()[0]
        self.assertEqual(jobs, 1)
        # Discovery ingested exactly the fake listing, once.
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM opportunities").fetchone()[0], 1)
        # Report file + audit + last-cycle state all landed.
        saved = json.loads((Path(self.tmp.name) / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["ran_at"], report["ran_at"])
        self.assertIn("waiting", saved)
        self.assertIsNotNone(db.get_state(self.conn, "autopilot_last_cycle", None))
        audit = self.conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='autopilot.cycle'").fetchone()[0]
        self.assertGreaterEqual(audit, 1)

    def test_second_cycle_is_idempotent(self):
        aid = self.seed_direct_task()
        self.run_cycle()
        report2 = self.run_cycle(now=datetime.now(timezone.utc))
        self.assertEqual(report2["stage_errors"], [])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM opportunities").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM execution_jobs").fetchone()[0], 1)
        stage = self.conn.execute("SELECT stage FROM assignments WHERE id=?", (aid,)).fetchone()[0]
        self.assertEqual(stage, "ready_for_delivery")

    def test_a_failing_stage_is_recorded_and_never_kills_the_cycle(self):
        from microtask_monitor import biz_engine
        with mock.patch.object(biz_engine, "tick", side_effect=RuntimeError("simulated business outage")):
            report = self.run_cycle(adapters=[FakeApiAdapter([])], include_business=True)
        stages = {s["stage"]: s["status"] for s in report["stages"]}
        self.assertEqual(stages["business"], "error")
        self.assertEqual(stages["maintenance"], "ok")        # later stages still ran
        self.assertEqual(report["stage_errors"], ["business"])


class CliTests(Base):
    def test_doctor_command_prints_json_and_exits_zero(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = autopilot.main(["doctor", "--db", str(self.dbp)])
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertIn("database", {c["check"] for c in payload})

    def test_enable_autonomy_command(self):
        buf = io.StringIO()
        with mock.patch.object(permissions, "profile", fake_profile({"whop_workforce"})), redirect_stdout(buf):
            code = autopilot.main(["enable-autonomy", "--db", str(self.dbp)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(buf.getvalue())["enabled"], ["whop_workforce"])


class DaemonTests(Base):
    def test_daemon_prepares_enables_and_enters_the_scheduler_loop(self):
        captured = {}

        class FakeScheduler:
            def __init__(self, db_path, sync_fn=None, store=None, runner=None, exec_dir=None):
                captured.update(db_path=Path(db_path), sync_fn=sync_fn, store=store)

            def loop(self, tick=None):
                captured["tick"] = tick
                raise KeyboardInterrupt

        with mock.patch.object(autopilot.scheduler_module, "Scheduler", FakeScheduler):
            code = autopilot.daemon(self.dbp, store=secret_store.MemoryStore(), tick_seconds=7)
        self.assertEqual(code, 0)
        self.assertEqual(captured["tick"], 7)
        self.assertTrue(callable(captured["sync_fn"]))
        # Preparation really happened on the target database before the loop.
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM opportunities").fetchone()[0], 0)


class HeadlessStoreTests(unittest.TestCase):
    def test_default_store_is_the_encrypted_file_store_off_windows(self):
        if os.name == "nt":
            self.skipTest("Windows hosts keep Credential Manager")
        with mock.patch.dict(os.environ, {"AUTOPILOT_SECRET__WHOP_WORKFORCE__ACCESS": "env-token-xyz"}, clear=False):
            store = secret_store.default_store()
            self.assertIsInstance(store, secret_store.EncryptedFileStore)
            self.assertEqual(store.get("whop_workforce", "access"), "env-token-xyz")


if __name__ == "__main__":
    unittest.main()
