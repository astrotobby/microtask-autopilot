"""The single controlled scheduler for this PC.

One loop owns every periodic job, so jobs never overlap or compete for the same record:

    report_sync       every 15 min   download the cloud scan's report (existing sync)
    discovery         every 5 min    all registered adapters; API-capable adapters run in parallel with per-source cooldowns
    daily_analysis    08:00 Nairobi (05:00 UTC), once per Nairobi day; a missed run is recovered after a restart
    maintenance       every 10 min   reminders and today's action list
    stale_check       every 6 h      stale listings and passed deadlines
    connection_health every 6 h      sessions due for re-confirmation (never signs in or reads a session)
    policy_review     daily          permission evidence re-synced; stale or changed records lose their automation
    orchestrator      every 2 min    intake, crash recovery, dispatch of permitted work
    submissions       every 5 min    fully authorized submissions only; unknown outcomes are never re-sent
    payment_monitor   hourly         read-only: pending payments that need you
    cleanup           daily          temporary execution files past your retention period

Each job takes a database lease first (only one process can hold it), runs under the global stop and pause rules,
backs off after failures, auto-probes after repeated transient provider failures, and leaves persistent or configuration failures stopped until corrected.
GitHub's own schedule for the cloud scan is best-effort; nothing here promises exact times while the PC is off.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

try:
    from microtask_monitor import agent_earn, connections as cx, control, daily, db, discovery, execution as ex, notify, orchestrator, permissions, submission
except ImportError:  # pragma: no cover
    import agent_earn, connections as cx, control, daily, db, discovery, execution as ex, notify, orchestrator, permissions, submission

LOG = logging.getLogger("microtask_autopilot.scheduler")
TICK_SECONDS = 30
LEASE_SECONDS = 900
MAX_FAILURES = 5                 # consecutive failures before a job is stopped automatically
BACKOFF_CAP_SECONDS = 3600
CIRCUIT_PROBE_SECONDS = 6 * 60 * 60
TRANSIENT_CIRCUIT_PREFIX = "Transient failure circuit open; automatic probe scheduled"
HEARTBEAT_FILE = db.DATA_DIR / "scheduler-heartbeat.json"
HEARTBEAT_STALE_SECONDS = 90
CHECKPOINT_NAME = "scheduler-checkpoint.json"


def write_scheduler_heartbeat(path: Path | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Publish liveness outside SQLite so database contention cannot make the watchdog restart a healthy worker."""
    target = Path(path or HEARTBEAT_FILE)
    stamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec="seconds")
    payload = {"at": stamp, "owner": owner()}
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    os.replace(temporary, target)
    return payload


def heartbeat_status(path: Path | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Read the independent scheduler heartbeat without opening the application database."""
    target = Path(path or HEARTBEAT_FILE)
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
        stamp = datetime.fromisoformat(str(payload["at"]))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        age = (now or datetime.now(timezone.utc)).astimezone(timezone.utc) - stamp.astimezone(timezone.utc)
        seconds = age.total_seconds()
        alive = -60 <= seconds <= HEARTBEAT_STALE_SECONDS
        return {"alive": alive, "heartbeat": payload, "age_seconds": round(seconds, 1)}
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        return {"alive": False, "heartbeat": None, "age_seconds": None}
ALWAYS = frozenset({"report_sync", "maintenance", "connection_health", "policy_review", "payment_monitor", "stale_check"})   # read-only upkeep keeps running while paused


@dataclass
class Job:
    name: str
    interval: int
    fn: Callable[["Scheduler", Any, datetime], Any]
    due: Callable[[Any, datetime], bool] | None = None      # custom due rule (the daily analysis)


def owner() -> str:
    return f"scheduler:pid:{os.getpid()}"


OFFLINE_SIGNS = ("getaddrinfo", "not reachable", "could not reach", "name or service not known", "network is unreachable",
                 "no route to host", "temporary failure in name resolution", "connection timed out", "timed out", "connection reset")
OFFLINE_RETRY_SECONDS = 300
TRANSIENT_RETRY_SIGNS = (
    "http 408", "http 425", "http 429", "http 500", "http 502", "http 503", "http 504",
    "too many requests", "rate limit", "rate-limit", "temporarily unavailable",
    "service unavailable", "bad gateway", "gateway timeout", "upstream timed out",
    "read timed out", "request timed out", "connection reset", "remote end closed connection",
)


def retryable_error(exc: BaseException | str) -> bool:
    """Only transient transport/provider failures enter the auto-probe circuit.

    Authentication, permission, policy, malformed-request and configuration errors stay
    stopped for explicit correction; only known retryable signals are eligible.
    """
    message = str(exc).lower()
    return any(signal in message for signal in TRANSIENT_RETRY_SIGNS)


def online(probe=None) -> bool:
    """Can this PC reach the internet right now? The check itself lives in reliability.py (network helpers)."""
    try:
        from microtask_monitor import reliability
    except ImportError:  # pragma: no cover
        import reliability
    return reliability.online(probe)


def offline_error(exc: BaseException | str, probe=None) -> bool:
    """A failure caused by this PC being offline, not by the job: it must pause the job, never stop it."""
    text = str(exc).lower()
    return any(s in text for s in OFFLINE_SIGNS) and not online(probe)


def backoff(failures: int, interval: int) -> int:
    """Seconds until the next try after ``failures`` consecutive failures (60 s, doubling, capped)."""
    return interval if failures <= 0 else int(min(max(interval, BACKOFF_CAP_SECONDS), 60 * (2 ** (failures - 1))))


class Scheduler:
    def __init__(self, db_path: Path | str | None = None, jobs: list[Job] | None = None, sync_fn: Callable[[], Any] | None = None,
                 store: Any = None, runner: Any = None, exec_dir: Path | None = None, probe: Callable | None = None):
        self.probe = probe                                          # tests replace the connectivity check
        self.db_path, self.sync_fn, self.store, self.runner, self.exec_dir = Path(db_path or db.DB_PATH), sync_fn, store, runner, exec_dir
        self.jobs = jobs if jobs is not None else self.default_jobs()
        self.heartbeat_at: str | None = None
        self.heartbeat_interval_seconds = 10
        self.checkpoint_path = Path(self.db_path).parent / CHECKPOINT_NAME

    # ---------------------------------------------------------------- job bodies
    def default_jobs(self) -> list[Job]:
        return [Job("report_sync", 900, lambda s, c, n: s.sync_fn() if s.sync_fn else "no sync function in this process"),
                Job("maintenance", 600, _maintenance),
                Job("discovery", 300, _discovery),
                Job("agent_markets", 900, _agent_markets),
                Job("daily_analysis", 600, _daily, due=lambda c, n: daily.due_today(c, n)),
                Job("stale_check", 21600, lambda s, c, n: discovery.stale_check(c, n)),
                Job("connection_health", 21600, _connection_health),
                Job("policy_review", 86400, lambda s, c, n: permissions.sync(c)),
                Job("orchestrator", 120, lambda s, c, n: orchestrator.tick(c, s.runner, s.db_path, s.exec_dir, background=True)),
                Job("submissions", 300, lambda s, c, n: {"recovered": submission.recover(c, n), "reconciled": submission.reconcile_queue(c, store=s.store), **submission.process_queue(c, store=s.store)}),
                Job("payment_monitor", 3600, _payment_monitor),
                Job("cleanup", 86400, lambda s, c, n: cleanup(c, n, s.exec_dir)),
                Job("owner_shorts", 300, _owner_shorts),
                Job("owner_outreach", 1800, _owner_outreach),
                Job("email_discovery", 1800, _email_discovery),
                Job("employer_crm_sync", 1800, _employer_crm_sync),
                Job("goodluck_sales", 1800, _goodluck_sales),
                Job("freelance_business", 1800, _freelance_business)]

    # ---------------------------------------------------------------- leases and state
    def _state(self, conn, name: str) -> dict[str, Any]:
        r = conn.execute("SELECT * FROM scheduler_jobs WHERE name=?", (name,)).fetchone()
        if not r:
            with db.tx(conn):
                conn.execute("INSERT OR IGNORE INTO scheduler_jobs(name) VALUES(?)", (name,))
            r = conn.execute("SELECT * FROM scheduler_jobs WHERE name=?", (name,)).fetchone()
        return dict(r)

    def acquire(self, conn, name: str, now: datetime) -> bool:
        """Take the job's lease atomically. False when another live process holds it: the same job never runs twice at once."""
        self._state(conn, name)
        conn.execute("BEGIN IMMEDIATE")
        try:
            n = conn.execute("UPDATE scheduler_jobs SET lease_owner=?, lease_until=?, last_started=? WHERE name=? AND (lease_owner IS NULL OR lease_until < ? OR lease_owner=?)",
                             (owner(), (now + timedelta(seconds=LEASE_SECONDS)).isoformat(), now.isoformat(), name, now.isoformat(), owner())).rowcount
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        return n == 1

    def is_due(self, conn, job: Job, now: datetime) -> tuple[bool, str]:
        st = self._state(conn, job.name)
        if (st["disabled_reason"] and not st["disabled_reason"].startswith(TRANSIENT_CIRCUIT_PREFIX)
                and any(s in st["disabled_reason"].lower() for s in OFFLINE_SIGNS) and online(self.probe)):
            with db.tx(conn):                                       # stopped only because the PC was offline: resume by itself
                conn.execute("UPDATE scheduler_jobs SET disabled_reason=NULL, consecutive_failures=0, next_due=NULL WHERE name=?", (job.name,))
                db.audit(conn, "scheduler.job_resumed_online", "scheduler_job", job.name, actor="system")
            st = self._state(conn, job.name)
        if st["disabled_reason"]:
            if st["disabled_reason"].startswith(TRANSIENT_CIRCUIT_PREFIX):
                due_at = st.get("next_due")
                if due_at and due_at <= now.isoformat():
                    with db.tx(conn):
                        conn.execute(
                            "UPDATE scheduler_jobs SET disabled_reason=NULL, consecutive_failures=0, next_due=NULL WHERE name=?",
                            (job.name,),
                        )
                        db.audit(conn, "scheduler.job_auto_probe", "scheduler_job", job.name,
                                 {"previous_reason": st["disabled_reason"][:240]}, actor="system")
                    st = self._state(conn, job.name)
                else:
                    return False, st["disabled_reason"]
            else:
                return False, st["disabled_reason"]
        if job.name not in ALWAYS:
            ok, why = control.may_run(conn)
            if not ok:
                return False, why
        if st["next_due"] and st["next_due"] > now.isoformat():
            return False, "not due"
        if job.due is not None and not job.due(conn, now):
            return False, "not due"
        return True, ""

    def run_job(self, conn, job: Job, now: datetime) -> dict[str, Any]:
        """Run one job if it is due and the lease is free. Failures are recorded and backed off; they never propagate."""
        due, why = self.is_due(conn, job, now)
        if not due:
            return {"job": job.name, "ran": False, "reason": why}
        if not self.acquire(conn, job.name, now):
            return {"job": job.name, "ran": False, "reason": "another process holds this job's lease"}
        st = self._state(conn, job.name)
        try:
            result = job.fn(self, conn, now)
            with db.tx(conn):
                conn.execute("""UPDATE scheduler_jobs SET last_finished=?, last_status='ok', last_error=NULL, next_due=?, lease_owner=NULL, lease_until=NULL,
                                runs=runs+1, consecutive_failures=0 WHERE name=?""", (db.now_iso(), (now + timedelta(seconds=job.interval)).isoformat(), job.name))
            return {"job": job.name, "ran": True, "ok": True, "result": result}
        except Exception as exc:                                    # noqa: BLE001 - a failing job must not stop the scheduler
            if offline_error(exc, self.probe):                      # no internet: wait and retry; it is not the job's fault
                with db.tx(conn):
                    conn.execute("""UPDATE scheduler_jobs SET last_finished=?, last_status='offline', last_error=?, next_due=?, lease_owner=NULL,
                                    lease_until=NULL, runs=runs+1 WHERE name=?""",
                                 (db.now_iso(), str(exc)[:500], (now + timedelta(seconds=OFFLINE_RETRY_SECONDS)).isoformat(), job.name))
                LOG.info("Scheduled job %s waiting for the internet: %s", job.name, str(exc)[:160])
                return {"job": job.name, "ran": True, "ok": False, "offline": True, "error": str(exc)[:300]}
            fails = st["consecutive_failures"] + 1
            circuit_open = fails >= MAX_FAILURES and retryable_error(exc)
            disabled = None
            if circuit_open:
                disabled = f"{TRANSIENT_CIRCUIT_PREFIX} in {CIRCUIT_PROBE_SECONDS // 3600} hours: {str(exc)[:140]}"
                next_due = now + timedelta(seconds=CIRCUIT_PROBE_SECONDS)
            else:
                disabled = f"Stopped automatically after {fails} failures in a row: {str(exc)[:160]}" if fails >= MAX_FAILURES else None
                next_due = now + timedelta(seconds=backoff(fails, job.interval))
            with db.tx(conn):
                conn.execute("""UPDATE scheduler_jobs SET last_finished=?, last_status='error', last_error=?, next_due=?, lease_owner=NULL, lease_until=NULL,
                                runs=runs+1, consecutive_failures=?, disabled_reason=? WHERE name=?""",
                             (db.now_iso(), str(exc)[:500], next_due.isoformat(), fails, disabled, job.name))
                if circuit_open:
                    db.audit(conn, "scheduler.circuit_opened", "scheduler_job", job.name,
                             {"failures": fails, "probe_after_seconds": CIRCUIT_PROBE_SECONDS}, actor="system")
                    notify.create(conn, "task_attention", f"Automation temporarily paused: {job.name}", disabled,
                                  severity="urgent", key=f"scheduler_circuit:{job.name}:{now.date().isoformat()}")
                elif disabled:
                    db.audit(conn, "scheduler.job_stopped", "scheduler_job", job.name, {"failures": fails}, actor="system")
                    notify.create(conn, "task_attention", f"Automation stopped: {job.name}", disabled,
                                  severity="urgent", key=f"scheduler_stopped:{job.name}:{now.date().isoformat()}")
            LOG.exception("Scheduled job %s failed (%s in a row)", job.name, fails)
            return {"job": job.name, "ran": True, "ok": False, "error": str(exc)[:300],
                    "stopped": bool(disabled and not circuit_open), "circuit_open": circuit_open}

    def run_pending(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """Run due scheduler jobs serially; discovery fans out per platform and execution fans out per task."""
        now = now or datetime.now(timezone.utc)
        out = []
        with closing(db.connect(self.db_path)) as conn:
            for job in self.jobs:
                out.append(self.run_job(conn, job, now))
            self.heartbeat_at = now.isoformat()
            with db.tx(conn):
                db.set_state(conn, "scheduler_heartbeat", {"at": self.heartbeat_at, "owner": owner()})
        self.write_checkpoint(out, now)
        return out

    def write_checkpoint(self, results: list[dict[str, Any]], now: datetime | None = None) -> dict[str, Any]:
        """Persist the last completed scheduler pass so a restart can report what already ran."""
        stamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec="seconds")
        payload = {
            "at": stamp,
            "owner": owner(),
            "ran": [r["job"] for r in results if r.get("ran")],
            "failed": [r["job"] for r in results if r.get("ran") and not r.get("ok", True)],
        }
        try:
            from microtask_monitor.reliability import atomic_write_text
        except ImportError:  # pragma: no cover
            from reliability import atomic_write_text
        atomic_write_text(self.checkpoint_path, json.dumps(payload, separators=(",", ":")))
        return payload

    def read_checkpoint(self) -> dict[str, Any] | None:
        try:
            payload = json.loads(self.checkpoint_path.read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else None
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return None

    def _write_heartbeat(self) -> None:
        """Publish scheduler liveness without waiting for a SQLite write lock."""
        stamp = datetime.now(timezone.utc)
        self.heartbeat_at = stamp.isoformat()
        write_scheduler_heartbeat(now=stamp)

    def _heartbeat_loop(self, stop: threading.Event | None = None) -> None:
        """Keep liveness fresh while a scheduled job (for example read-only IMAP) is still in progress."""
        while not (stop and stop.is_set()):
            try:
                self._write_heartbeat()
            except Exception:                                       # noqa: BLE001 - telemetry must not stop earning jobs
                LOG.exception("Scheduler heartbeat update failed")
            delay = max(1.0, float(self.heartbeat_interval_seconds))
            if stop:
                if stop.wait(delay):
                    return
            else:
                time.sleep(delay)

    def recover_after_restart(self) -> dict[str, Any]:
        """Called once at start: leases held by a dead process are released, interrupted jobs and unknown submissions are marked."""
        with closing(db.connect(self.db_path)) as conn:
            with db.tx(conn):
                # A different PID is not proof that its work is dead. Only reclaim
                # leases whose expiry has actually passed; otherwise two schedulers
                # can run the same job concurrently during startup/recovery.
                now = datetime.now(timezone.utc).isoformat()
                released = conn.execute(
                    """UPDATE scheduler_jobs SET lease_owner=NULL, lease_until=NULL
                       WHERE lease_owner IS NOT NULL AND lease_owner<>?
                         AND (lease_until IS NULL OR lease_until < ?)""",
                    (owner(), now),
                ).rowcount
            recovered = {"leases_released": released, **orchestrator.recover(conn), "submissions_marked_unknown": submission.recover(conn)}
            checkpoint = self.read_checkpoint()
            if checkpoint:
                recovered["last_checkpoint"] = {k: checkpoint.get(k) for k in ("at", "ran", "failed")}
            return recovered

    def loop(self, stop: threading.Event | None = None, tick: int = TICK_SECONDS) -> None:
        # Liveness must not depend on every due job finishing. A slow read-only inbox request can
        # hold its own lease without making the whole scheduler appear dead or hiding other work.
        threading.Thread(target=self._heartbeat_loop, args=(stop,), daemon=True,
                         name="autopilot-scheduler-heartbeat").start()
        try:
            LOG.info("Scheduler recovery: %s", self.recover_after_restart())
        except Exception:                                           # noqa: BLE001
            LOG.exception("Scheduler recovery failed")
        while not (stop and stop.is_set()):
            try:
                self.run_pending()
            except Exception:                                       # noqa: BLE001 - e.g. the database is briefly locked
                LOG.exception("Scheduler pass failed")
            if stop:
                if stop.wait(tick):
                    return
            else:
                time.sleep(tick)


# ------------------------------------------------------------------------------------------- job functions
def _maintenance(s: Scheduler, conn, now: datetime) -> str:
    try:
        from microtask_monitor import actions, reminders
    except ImportError:  # pragma: no cover
        import actions, reminders
    with db.tx(conn):
        reminders.generate(conn, now)
    reminders.notify_due(conn, now)
    actions.persist_today(conn, now)
    return "ok"


def _agent_markets(s: Scheduler, conn, now: datetime) -> dict[str, Any]:
    """Official-API cycle for AI-permitted platforms. Spend stays off unless the owner approved that action."""
    if control.is_stopped(conn):
        return {"skipped": "global stop"}
    from microtask_monitor import autonomous_worker, daily_target
    result = autonomous_worker.cycle(conn, store=s.store)
    target = result.get("daily_target") or daily_target.progress(conn)
    discovered = result.get("discovered") or {}
    return {"found": discovered.get("found"), "fit": discovered.get("fit"),
            "paying": len(discovered.get("paying_agent_permitted") or []),
            "lane1": len(result.get("lane1") or []),
            "lane2_human_only": len(result.get("lane2_human_only") or []),
            "lane2_bounty": len(result.get("lane2_bounty") or []),
            "daily_target": {k: target.get(k) for k in ("received_usd_today", "remaining_usd", "hit_target", "daily_earnings_target_usd")},
            "errors": discovered.get("errors")}


def _discovery(s: Scheduler, conn, now: datetime) -> dict[str, Any]:
    result = discovery.run(conn, discovery.default_adapters(s.store), now)
    if result["changed"]:                                           # a meaningful change refreshes the ranking at once
        result["analysis"] = {k: v for k, v in daily.run_analysis(conn, now, "discovery", f"discovery:{now.isoformat()}").items() if k != "stats"}
    result["intake"] = orchestrator.intake(conn)
    return {"changed": result["changed"], "intake": result["intake"], "adapters": {k: v.get("status") for k, v in result["adapters"].items()}}


def _daily(s: Scheduler, conn, now: datetime) -> Any:
    out = daily.run_analysis(conn, now, "schedule", f"schedule:{daily.analysis_date(now)}")
    return {k: v for k, v in out.items() if k != "stats"}


def _connection_health(s: Scheduler, conn, now: datetime) -> dict[str, int]:
    """Read-only: which connections are due for your re-confirmation. Never opens a browser or inspects a session."""
    due = [c for c in cx.list_status(conn) if c["status"] in ("check_due", "needs_user_action")]
    for c in due:
        notify.create(conn, "task_attention", f"Check your {c['name']} connection", c["required_action"] or "", severity="important",
                      key=f"connection:{c['platform_id']}:{c['status']}:{now.date().isoformat()}")
    return {"needing_you": len(due)}


def _payment_monitor(s: Scheduler, conn, now: datetime) -> dict[str, int]:
    """Read-only: accepted work with no payment recorded yet. It never withdraws or transfers anything."""
    waiting = conn.execute("SELECT COUNT(*) FROM assignments WHERE stage IN ('work_accepted','payment_pending')").fetchone()[0]
    if waiting:
        notify.create(conn, "payment_update", f"{waiting} accepted assignment(s) await payment", "Withdraw yourself, then record the payout reference.",
                      severity="info", key=f"payments_waiting:{waiting}:{now.date().isoformat()}")
    return {"awaiting_payment": waiting}


def _owner_shorts(s: Scheduler, conn, now: datetime) -> Any:
    """Owner lane: your Shorts service's orders, end to end. Off until you switch it on; a missing key or config is reported, not retried hard."""
    try:
        from microtask_monitor import clip_worker, seller, shorts_service
    except ImportError:  # pragma: no cover
        import clip_worker, seller, shorts_service
    if not control.settings(conn).get("owner_shorts_enabled"):
        return "switched off"
    try:
        cfg = shorts_service.load_config()
        media = clip_worker.Media(Path(cfg["clipper_dir"]), cfg.get("caption_font", "Arial Black"), cfg.get("whisper_model", "small"))
        return shorts_service.run(conn, seller.Seller(cfg["account_id"], s.store), media, cfg, now, budget_seconds=600)
    except (shorts_service.ServiceError, seller.NotConfigured, clip_worker.ClipError) as exc:
        notify.create(conn, "task_attention", "Shorts autopilot needs setup", str(exc)[:900], severity="important",
                      key=f"owner-setup:{str(exc)[:60]}:{now.date().isoformat()}")
        return f"setup needed: {exc}"


def _owner_outreach(s: Scheduler, conn, now: datetime) -> Any:
    """Owner lane phase 2: buyers found and emailed a free sample, within your caps and approved templates. Off until you switch it on."""
    try:
        from microtask_monitor import clip_worker, outreach, seller, shorts_service, youtube_leads
    except ImportError:  # pragma: no cover
        import clip_worker, outreach, seller, shorts_service, youtube_leads
    if not control.settings(conn).get("owner_outreach_enabled"):
        return "switched off"
    try:
        cfg = outreach.load_config()
        shop = shorts_service.load_config()
        media = clip_worker.Media(Path(shop["clipper_dir"]), shop.get("caption_font", "Arial Black"), shop.get("whisper_model", "small"), cfg.get("sample_height", 480))
        return outreach.run(conn, cfg, outreach.Mailer(cfg["from_address"], s.store, config=cfg), youtube_leads.YouTube(store=s.store), media,
                            seller.Seller(shop["account_id"], s.store), now)
    except (outreach.OutreachError, youtube_leads.YouTubeError, shorts_service.ServiceError, seller.NotConfigured, clip_worker.ClipError) as exc:
        notify.create(conn, "task_attention", "Outreach needs setup", str(exc)[:900], severity="important", key=f"outreach-setup:{str(exc)[:60]}:{now.date().isoformat()}")
        return f"setup needed: {exc}"


def _email_discovery(s: Scheduler, conn, now: datetime) -> Any:
    """Platform notification emails: the local .eml folder, and (only if you switched it on) your Gmail inbox, read-only."""
    try:
        from microtask_monitor import email_discovery as ed, outreach
    except ImportError:  # pragma: no cover
        import email_discovery as ed, outreach
    st, out = control.settings(conn), {}
    if st.get("email_import_enabled"):
        out["eml_folder"] = ed.import_messages(conn, ed.EmlFolder().fetch(), "eml_folder")
    if st.get("email_monitor_enabled"):
        try:
            cfg = outreach.load_config()
            mailer = outreach.Mailer(cfg["from_address"], s.store, config=cfg)
            pw = mailer._imap_pw()
            inbox_address = cfg.get("imap_address", cfg["from_address"])
            inbox = ed.ImapInbox(inbox_address, pw, host=cfg.get("imap_host", "imap.gmail.com"),
                                 port=cfg.get("imap_port", 993), mailbox=cfg.get("imap_inbox", "INBOX"))
            out["gmail_readonly"] = ed.import_messages(conn, inbox.fetch(), "gmail_readonly")
            if st.get("employer_auto_reply_enabled"):
                try:
                    from microtask_monitor import employer_replies
                except ImportError:  # pragma: no cover
                    import employer_replies
                # The private profile is mounted/imported at AUTOPILOT_PROFILE_PATH on the cloud host.
                profile_path = Path(os.environ.get("AUTOPILOT_PROFILE_PATH") or Path(__file__).with_name("profile.json"))
                profile = json.loads(profile_path.read_text(encoding="utf-8"))
                out["employer_replies"] = employer_replies.scan_and_reply(conn, mailer, profile, now)
        except Exception as exc:  # noqa: BLE001 - inbox failure must not stop other scheduled jobs
            out["gmail_readonly"] = f"unavailable: {type(exc).__name__}: {str(exc)[:200]}"
    return out or "switched off"


def _employer_crm_sync(s: Scheduler, conn, now: datetime) -> Any:
    """Read-only employer CRM sync; it never sends, moves, labels or marks mail read."""
    if not control.settings(conn).get("email_monitor_enabled"):
        return "switched off (enable read-only inbox monitoring in Automation Settings)"
    try:
        from microtask_monitor import employer_crm, outreach
    except ImportError:  # pragma: no cover
        import employer_crm, outreach
    cfg = outreach.load_config()
    mailer = outreach.Mailer(cfg["from_address"], s.store, config=cfg)
    return employer_crm.sync_mailbox(conn, mailer, now)


def _goodluck_sales(s: Scheduler, conn, now: datetime) -> Any:
    """Goodluck B2B introductions: capped, deduplicated and sender-configured by the owner."""
    try:
        from microtask_monitor import goodluck_sales
    except ImportError:  # pragma: no cover
        import goodluck_sales
    return goodluck_sales.run_cycle(conn, store=s.store, now=now)


def _freelance_business(s: Scheduler, conn, now: datetime) -> Any:
    """The freelance business channel: permitted discovery, inbound enquiries, proposals, awarded-project delivery, recurring revenue."""
    try:
        from microtask_monitor import biz_config, biz_engine, reliability, outreach
    except ImportError:  # pragma: no cover
        import biz_config, biz_engine, reliability, outreach
    imap = None
    mailer = None
    wants_imap = control.settings(conn).get("email_monitor_enabled")
    wants_delivery = biz_config.load().get("autonomy", {}).get("deliver_by_email", False)
    if wants_imap or wants_delivery:
        try:
            cfg = outreach.load_config()
            mailer = outreach.Mailer(cfg["from_address"], s.store, config=cfg)
            if wants_imap:
                imap = biz_engine.enquiry_reader(cfg.get("imap_address", cfg["from_address"]), mailer._imap_pw(),
                                                 host=cfg.get("imap_host", "imap.gmail.com"), port=cfg.get("imap_port", 993),
                                                 mailbox=cfg.get("imap_inbox", "INBOX"))
        except Exception as exc:  # noqa: BLE001 - failed mail setup must not block public discovery or local execution
            imap = None
            mailer = None
            notify.create(conn, "task_attention", "Freelance email integration needs setup", str(exc)[:500],
                          key=f"biz-mail-setup:{now.date().isoformat()}")
    summary = biz_engine.tick(conn, online=reliability.online(), runner=s.runner, db_path=s.db_path,
                              exec_dir=s.exec_dir, imap=imap, mailer=mailer)
    return {k: (len(v) if isinstance(v, (list, dict)) else v) for k, v in summary.items()}


def cleanup(conn, now: datetime | None = None, exec_dir: Path | None = None) -> dict[str, int]:
    """Remove bulky temporary files of finished jobs after your retention period. The package, QA report and logs are always kept."""
    now = now or datetime.now(timezone.utc)
    days = control.settings(conn)["retention_days"]
    cutoff = (now - timedelta(days=days)).isoformat()
    removed = 0
    for r in conn.execute("SELECT id, workspace FROM execution_jobs WHERE status IN ('submitted','accepted','rejected','cancelled') AND updated_at < ?", (cutoff,)).fetchall():
        ws = Path(r["workspace"] or "")
        base = Path(exec_dir or ex.EXEC_DIR).resolve()
        if not r["workspace"] or base not in ws.resolve().parents:          # never delete outside the executions folder
            continue
        for sub in ("input", "tests"):
            if (ws / sub).is_dir():
                shutil.rmtree(ws / sub, ignore_errors=True)
                removed += 1
    staging = Path(exec_dir or ex.EXEC_DIR) / "staging"
    if staging.is_dir():
        for folder in staging.iterdir():
            aid = folder.name.rsplit("-", 1)[-1]
            row = conn.execute("SELECT stage, updated_at FROM assignments WHERE id=?", (aid if aid.isdigit() else -1,)).fetchone()
            if folder.is_dir() and (row is None or (row["stage"] in ("paid", "rejected", "cancelled") and row["updated_at"] < cutoff)):
                shutil.rmtree(folder, ignore_errors=True)
                removed += 1
    return {"folders_removed": removed, "retention_days": days}


def enable(conn, name: str, confirmed_by_user: bool) -> dict[str, Any]:
    """Re-enable a job that was stopped after repeated failures. Only you can do this."""
    if confirmed_by_user is not True:
        raise control.ControlError("Only you can re-enable a stopped job (confirmed_by_user=true)")
    with db.tx(conn):
        n = conn.execute("UPDATE scheduler_jobs SET disabled_reason=NULL, consecutive_failures=0, next_due=NULL WHERE name=?", (name,)).rowcount
        db.audit(conn, "scheduler.job_enabled", "scheduler_job", name)
    if not n:
        raise control.ControlError(f"Unknown job '{name}'")
    return status(conn)


def status(conn) -> dict[str, Any]:
    # Prefer the standalone heartbeat: it remains fresh while a scheduled job holds
    # or waits on SQLite. Fall back to the historical DB heartbeat for older installs.
    independent = heartbeat_status()
    if independent.get("heartbeat") is not None:
        beat = independent["heartbeat"]
        alive = bool(independent["alive"])
    else:
        beat = db.get_state(conn, "scheduler_heartbeat", {}) or {}
        alive = False
        if beat.get("at"):
            try:
                alive = (datetime.now(timezone.utc) - datetime.fromisoformat(beat["at"])).total_seconds() < TICK_SECONDS * 6
            except ValueError:
                pass
    checkpoint = None
    try:
        path = Path(db.DB_PATH).parent / CHECKPOINT_NAME
        if path.exists():
            checkpoint = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        checkpoint = None
    return {"heartbeat": beat, "alive": alive, "jobs": db.rows(conn.execute("SELECT * FROM scheduler_jobs ORDER BY name")),
            "checkpoint": checkpoint,
            "daily_target": "08:00 Africa/Nairobi (05:00 UTC); a missed run is recovered the next time this PC is on"}
