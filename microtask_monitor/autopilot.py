"""Unattended end-to-end autopilot: one headless process, no dashboard clicks, no per-task approvals.

    python -m microtask_monitor.autopilot run-once [--db PATH] [--report PATH]
    python -m microtask_monitor.autopilot daemon   [--db PATH]     (loops forever; Docker/systemd/cron)
    python -m microtask_monitor.autopilot doctor   [--db PATH]     (what is set up, what is not, exact fix)
    python -m microtask_monitor.autopilot status   [--db PATH]
    python -m microtask_monitor.autopilot enable-autonomy [--db PATH]

One cycle (``run_once``) drives every stage the platform rules permit, in order, and never waits
for a person:

    prepare -> standing authorization -> cloud report sync -> discovery (public API / authorized
    API adapters) -> daily analysis + application packets -> intake (eligibility + classification)
    -> execution of permitted work (local specialists, independent QA, auto-package on clean QA)
    -> controlled submission queue -> direct-client business lane -> reminders/actions -> report.

A stage that cannot proceed (offline, no token configured, a platform that prohibits automated
completion) is recorded with its exact reason and the cycle moves on: the pipeline terminates
every item at a permitted end state instead of stalling on a human click. The end-of-cycle report
lists precisely what still needs a person and why (``waiting``), so "no human in the loop" never
becomes silent skipping.

Safety invariants are unchanged and still enforced by their owning modules: platform capability
records and dated evidence (``permissions``), never-automated categories and hard restrictions
(``control``/``task_intel``), the emergency stop (``control``), QA before packaging (``qa_gate``),
idempotent one-attempt submission (``submission``). This module only *drives* those gates in
sequence; it grants nothing by itself. Standing authorization for automatic submission is enabled
only for platforms whose current permission profile already says ``permitted`` — the same check
``control.update_settings`` performs.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from microtask_monitor import assignments as asg, control, daily, db, discovery, orchestrator, permissions, policy, secret_store, submission
    from microtask_monitor import scheduler as scheduler_module
except ImportError:  # pragma: no cover
    import assignments as asg, control, daily, db, discovery, orchestrator, permissions, policy, secret_store, submission
    import scheduler as scheduler_module

LOG = logging.getLogger("microtask_autopilot.autopilot")


# ------------------------------------------------------------------------------------------- helpers
def _resolve_store(store: Any = None) -> Any:
    """The configured secret store, degrading to an empty in-memory one so a headless host without a
    vault still runs every stage that needs no secret (and skips the ones that do, with a reason)."""
    if store is not None:
        return store
    try:
        return secret_store.default_store()
    except Exception:                                      # noqa: BLE001 - doctor() will name the fix
        return secret_store.MemoryStore()


def _brief(value: Any, depth: int = 0) -> Any:
    """A JSON-safe, size-bounded view of a stage result for the cycle report."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if depth > 4:
        return "..."
    if isinstance(value, dict):
        return {str(k): _brief(v, depth + 1) for k, v in list(value.items())[:40]}
    if isinstance(value, (list, tuple)):
        return {"count": len(value), "items": [_brief(v, depth + 1) for v in value[:10]]}
    return str(value)[:300]


def _default_exec_dir(db_path: Path, exec_dir: Path | None = None) -> Path:
    """Execution workspaces live beside the database (`<db dir>/executions`).

    For the default database that is exactly the historical `data/executions`; for a custom --db it
    keeps staged inputs and job workspaces in the same tree instead of silently splitting them
    (staged inputs in one dir + jobs reading another = every deterministic task blocked).
    """
    return Path(exec_dir) if exec_dir is not None else db_path.parent / "executions"


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    os.replace(tmp, path)


# ------------------------------------------------------------------------------------------- setup
def prepare(conn) -> dict[str, Any]:
    """Bring a database to serving state on this connection (mirrors the dashboard server's
    preparation, but for an arbitrary --db path so headless runs never touch a surprise file)."""
    with db.tx(conn):
        policy.sync_to_db(conn)
    from microtask_monitor import connections, intelligence
    pruned = connections.prune_unregistered(conn)
    suspended = permissions.sync(conn)["suspended"]
    with db.tx(conn):
        backfilled = intelligence.backfill(conn)
    return {"pruned_connections": pruned.get("connection_rows_removed", 0),
            "suspended_platforms": suspended, "opportunities_backfilled": backfilled}


def enable_standing_authorization(conn, caps: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Switch on automatic submission for every platform whose *current* permission profile permits it.

    This is the one-time operator decision ("submit for me where the platform's own documented API
    allows it") expressed in code instead of a dashboard toggle nobody finds. It cannot enable a
    platform whose evidence is missing, stale or prohibiting: profiles are computed by
    ``permissions`` and re-validated by ``control.update_settings`` before anything is stored.
    """
    caps = policy.load_capabilities() if caps is None else caps
    merged = dict(control.settings(conn).get("auto_submit_platforms") or {})
    enabled: list[str] = []
    already: list[str] = []
    skipped: list[dict[str, str]] = []
    for pid in caps:
        try:
            prof = permissions.profile(pid, caps)
        except Exception as exc:                           # noqa: BLE001 - one bad record must not block the rest
            skipped.append({"platform_id": pid, "reason": f"{type(exc).__name__}: {str(exc)[:160]}"})
            continue
        if not prof:
            continue
        result = ((prof.get("actions") or {}).get("auto_submission") or {}).get("result")
        if result != "permitted":
            continue
        if merged.get(pid) is True:
            already.append(pid)
        else:
            merged[pid] = True
            enabled.append(pid)
    if enabled:
        try:
            control.update_settings(conn, {"auto_submit_platforms": merged})
        except control.ControlError as exc:
            return {"enabled": [], "already": already, "changed": False,
                    "skipped": skipped + [{"platform_id": pid, "reason": str(exc)[:300]} for pid in enabled]}
    return {"enabled": enabled, "already": already, "skipped": skipped, "changed": bool(enabled)}


# ------------------------------------------------------------------------------------------- doctor / status
def doctor(conn, store: Any = None, db_path: Path | str | None = None, probe: dict[str, float] | None = None) -> list[dict[str, Any]]:
    """Every prerequisite for unattended running, checked without prompting and without secrets echoed.

    Each entry: {check, status: ok|warn|blocked, detail, fix?}. ``warn`` means the pipeline still
    runs but that lane stays inert until the named one-time setup is done (a token, an env var) —
    never a per-task human step.
    """
    store = _resolve_store(store)
    checks: list[dict[str, Any]] = []

    def add(name: str, status: str, detail: str, fix: str = "") -> None:
        checks.append({"check": name, "status": status, "detail": detail, **({"fix": fix} if fix else {})})

    try:
        n_opp = conn.execute("SELECT COUNT(*) FROM opportunities").fetchone()[0]
        n_asg = conn.execute("SELECT COUNT(*) FROM assignments").fetchone()[0]
        add("database", "ok", f"Reachable: {n_opp} opportunities, {n_asg} assignments on record")
    except Exception as exc:                               # noqa: BLE001
        add("database", "blocked", f"Database not usable: {exc}", "Check --db path / run `run-once` once to create the schema")

    stop = control.kill_state(conn)
    if stop.get("engaged"):
        add("emergency_stop", "blocked", f"STOP engaged ({stop.get('reason') or 'no reason recorded'}); nothing new will start",
            "Release it in Automation Settings (Resume) when you are ready for unattended runs")
    else:
        add("emergency_stop", "ok", "Not engaged")

    s = control.settings(conn)
    auth_bits = [k for k in ("auto_execute", "ai_runs_preauthorized", "auto_approve_clean_qa") if s.get(k)]
    auto_submit = sorted(pid for pid, on in (s.get("auto_submit_platforms") or {}).items() if on)
    if s.get("paused"):
        add("standing_authorization", "blocked", "Automation is paused in settings",
            "Unpause in Automation Settings, or set paused=false via the settings API")
    elif not s.get("auto_execute"):
        add("standing_authorization", "warn", "Automatic execution is switched off; the cycle will discover and prepare but not execute",
            "Run `enable-autonomy` / turn on auto-execute in Automation Settings")
    else:
        add("standing_authorization", "ok",
            f"Unattended execution on ({', '.join(auth_bits)}); automatic submission enabled for: {', '.join(auto_submit) or 'no platform yet'}")

    try:
        from microtask_monitor import whop
        ws = whop.oauth_status(conn, store)
        if ws.get("authorized") and ws.get("can_submit"):
            add("whop_connection", "ok", "Whop authorized including the bounty-submission scope; discovery + submission can run unattended")
        elif ws.get("authorized"):
            add("whop_connection", "warn", f"Whop read-only authorized; submission scope missing ({ws.get('missing_prerequisite') or 'reconnect with submission scope'})",
                "Reconnect Whop once from the dashboard Whop tab granting bounty:submission:create")
        else:
            add("whop_connection", "warn", "Whop not connected: bounty discovery/submission stay inert, all other lanes still run",
                "Connect Whop once in the dashboard, or on a headless host set AUTOPILOT_RUNTIME=cloud plus "
                "AUTOPILOT_SECRET_ENCRYPTION_KEY and the AUTOPILOT_SECRET__WHOP_WORKFORCE__* token env vars")
    except secret_store.SecretStoreUnavailable as exc:
        add("whop_connection", "blocked", f"Secret store unavailable: {exc}",
            "Set AUTOPILOT_SECRET_ENCRYPTION_KEY (Fernet) with AUTOPILOT_RUNTIME=cloud, or run on Windows (Credential Manager)")
    except Exception as exc:                               # noqa: BLE001
        add("whop_connection", "warn", f"Whop status could not be read: {type(exc).__name__}: {str(exc)[:200]}")

    try:
        from microtask_monitor import llm_router
        router = llm_router.LLMRouter(db_path=Path(db_path) if db_path else None, secret_store=store)
        ready = []
        for p in router.providers:
            if not p.enabled:
                continue
            if p.local or (p.api_key_env and os.environ.get(p.api_key_env)):
                ready.append(p.id)
                continue
            try:
                if store is not None and store.get(p.id, getattr(p, "secret_name", "api_key")):
                    ready.append(p.id)
            except Exception:                              # noqa: BLE001
                pass
        if ready:
            add("llm_providers", "ok", f"AI-capable providers configured: {', '.join(sorted(ready))}")
        else:
            add("llm_providers", "warn", "No LLM provider credential configured; AI-content tasks are skipped, deterministic tasks still run",
                "Set a provider key env var (see microtask_monitor/llm_providers.json, e.g. GEMINI_API_KEY / OPENROUTER_API_KEY)")
    except Exception as exc:                               # noqa: BLE001
        add("llm_providers", "warn", f"LLM router could not be loaded: {type(exc).__name__}: {str(exc)[:200]}")

    smtp_ready = all(os.environ.get(k) for k in ("AUTOPILOT_SMTP_HOST", "AUTOPILOT_SMTP_USER", "AUTOPILOT_SMTP_PASSWORD", "AUTOPILOT_SMTP_TO"))
    if smtp_ready:
        add("smtp_email", "ok", "SMTP configured: proposal/invoice/handover emails and notifications can be sent unattended")
    else:
        add("smtp_email", "warn", "SMTP not fully configured: emails are drafted/queued, never sent; everything else still runs",
            "Set AUTOPILOT_SMTP_HOST/_PORT/_USER/_PASSWORD/_FROM/_TO (e.g. Gmail app password)")

    try:
        from microtask_monitor import biz_config
        autonomy = biz_config.load().get("autonomy") or {}
        add("business_lane", "ok", "Direct-client lane: " + ", ".join(f"{k}={str(v).lower()}" for k, v in sorted(autonomy.items())[:6]))
    except Exception as exc:                               # noqa: BLE001
        add("business_lane", "warn", f"Business config unreadable: {type(exc).__name__}: {str(exc)[:200]}")

    try:
        stopped = [f"{r['name']}: {r['disabled_reason']}" for r in db.rows(
            conn.execute("SELECT name, disabled_reason FROM scheduler_jobs WHERE disabled_reason IS NOT NULL"))]
        if stopped:
            add("scheduler_jobs", "warn", f"{len(stopped)} job(s) stopped: " + "; ".join(stopped)[:400],
                "Restart the daemon after fixing the cause; stopped jobs are listed in Automation Settings")
        else:
            add("scheduler_jobs", "ok", "No scheduler job is stopped")
    except Exception:                                      # noqa: BLE001 - table may not exist on a brand-new db viewed pre-prepare
        add("scheduler_jobs", "warn", "Scheduler state not recorded yet (run once first)")

    res = control.resources(conn, base=Path(db_path).parent if db_path else None, probe=probe)
    if res["ok"]:
        add("resources", "ok", f"Disk free {res['free_disk_mb']} MB, memory free {res['free_memory_mb']} MB (within your limits)")
    else:
        add("resources", "blocked", "; ".join(res["problems"]), "Free disk/memory or lower the limits in Automation Settings")
    return checks


def waiting_summary(conn, limit: int = 25) -> dict[str, Any]:
    """What still needs a person after an unattended cycle — named, counted, with the blocking reason.

    An empty pipeline that ends here is *finished*, not stuck: every item below reached the furthest
    point the platform's recorded rules allow without a human act (taking a task on a platform that
    prohibits automated completion, doing physical/social work personally, recording money received).
    """
    by_stage: dict[str, int] = {}
    for r in db.rows(conn.execute("SELECT stage, hold, COUNT(*) AS n FROM assignments GROUP BY stage, hold")):
        key = r["hold"] or r["stage"]
        by_stage[key] = by_stage.get(key, 0) + int(r["n"])

    submission_blocked: dict[str, int] = {}
    try:
        ready = [r["id"] for r in conn.execute(
            "SELECT id FROM assignments WHERE stage='ready_for_delivery' AND hold IS NULL ORDER BY id LIMIT ?", (limit,)).fetchall()]
        for aid in ready:
            try:
                pre = submission.preflight(conn, aid)
            except Exception:                              # noqa: BLE001 - summary must never break the cycle
                continue
            if not pre["ok"]:
                for name in pre.get("blocked_by") or ["see Submission Manager"]:
                    submission_blocked[str(name)] = submission_blocked.get(str(name), 0) + 1
    except Exception:                                      # noqa: BLE001
        pass

    execution_blocked: dict[str, int] = {}
    try:
        for a in orchestrator.ranked_queue(conn, limit):
            auth = orchestrator.authorize(conn, a)
            if not auth["allowed"]:
                for reason in auth["reasons"]:
                    execution_blocked[reason] = execution_blocked.get(reason, 0) + 1
    except Exception:                                      # noqa: BLE001
        pass

    return {"assignments_by_stage": by_stage,
            "submission_blocked_by": submission_blocked,
            "execution_blocked_by": dict(sorted(execution_blocked.items(), key=lambda kv: -kv[1])[:10]),
            "note": ("Items above reached the furthest point the platform rules allow unattended. "
                     "Blocked reasons are the exact gates (platform permission, personal work, payment recording), "
                     "not pending clicks in this program.")}


def status(conn, db_path: Path | str | None = None) -> dict[str, Any]:
    jobs = []
    try:
        jobs = db.rows(conn.execute("SELECT name, last_status, last_finished, next_due, disabled_reason, consecutive_failures "
                                    "FROM scheduler_jobs ORDER BY name"))
    except Exception:                                      # noqa: BLE001
        jobs = []
    return {"database": str(db_path or db.DB_PATH),
            "funnel": asg.funnel(conn),
            "orchestrator": orchestrator.overview(conn),
            "scheduler_jobs": jobs,
            "last_cycle": db.get_state(conn, "autopilot_last_cycle", {}) or {},
            "waiting": waiting_summary(conn),
            "doctor": [{"check": c["check"], "status": c["status"]} for c in doctor(conn, db_path=db_path)]}


# ------------------------------------------------------------------------------------------- the cycle
def run_once(db_path: Path | str = db.DB_PATH, *, adapters: list[Any] | None = None, store: Any = None,
             runner: Any = None, exec_dir: Path | None = None, sync_report: bool = True,
             include_business: bool = True, now: datetime | None = None,
             report_path: Path | None = None, probe: dict[str, float] | None = None) -> dict[str, Any]:
    """One full unattended cycle. Injectable adapters/store/runner keep tests offline and deterministic.

    Returns the cycle report (also written to ``report_path`` when given). A failing stage is
    recorded and the cycle continues; the report's ``waiting`` section is the human-steps ledger.
    """
    db_path = Path(db_path)
    exec_dir = _default_exec_dir(db_path, exec_dir)
    now = now or datetime.now(timezone.utc)
    store = _resolve_store(store)
    stages: list[dict[str, Any]] = []

    def stage(name: str, fn: Any) -> Any:
        try:
            result = fn()
            stages.append({"stage": name, "status": "ok", "result": _brief(result)})
            LOG.info("Autopilot stage %s: ok", name)
            return result
        except Exception as exc:                           # noqa: BLE001 - one stage must never kill the cycle
            stages.append({"stage": name, "status": "error", "error": f"{type(exc).__name__}: {str(exc)[:300]}"})
            LOG.exception("Autopilot stage %s failed", name)
            return None

    def skipped(name: str, reason: str) -> None:
        stages.append({"stage": name, "status": "skipped", "reason": reason})
        LOG.info("Autopilot stage %s skipped: %s", name, reason)

    with closing(db.connect(db_path)) as conn:
        stage("prepare", lambda: prepare(conn))
        stage("standing_authorization", lambda: enable_standing_authorization(conn))

        if not sync_report:
            skipped("report_sync", "disabled for this run")
        elif db_path.resolve() != db.DB_PATH.resolve():
            skipped("report_sync", "cloud report sync writes the default database only; discovery adapters still ran against this --db")
        else:
            def _sync() -> Any:
                from microtask_monitor import sync_reports
                return sync_reports.sync_once(notify_after=False)
            stage("report_sync", _sync)

        ad = adapters if adapters is not None else discovery.default_adapters(store)
        stage("discovery", lambda: discovery.run(conn, ad, now))
        stage("analysis", lambda: daily.run_analysis(conn, now, "autopilot", f"autopilot:{now.isoformat()}"))
        stage("intake", lambda: orchestrator.intake(conn))
        stage("execute", lambda: orchestrator.tick(conn, runner, db_path, exec_dir, background=False, probe=probe))

        def _submissions() -> dict[str, Any]:
            return {"recovered": submission.recover(conn, now),
                    "reconciled": submission.reconcile_queue(conn, store=store),
                    **submission.process_queue(conn, store=store)}
        stage("submissions", _submissions)

        if include_business:
            def _business() -> Any:
                from microtask_monitor import biz_engine, reliability
                return biz_engine.tick(conn, online=reliability.online(), runner=runner, db_path=db_path, exec_dir=exec_dir)
            stage("business", _business)
        else:
            skipped("business", "disabled for this run")

        def _maintenance() -> dict[str, Any]:
            from microtask_monitor import actions, reminders
            with db.tx(conn):
                reminders.generate(conn, now)
            reminders.notify_due(conn, now)
            actions.persist_today(conn, now)
            return {"ok": True}
        stage("maintenance", _maintenance)

        waiting = waiting_summary(conn)
        funnel = asg.funnel(conn)
        errors = [s for s in stages if s["status"] == "error"]
        report: dict[str, Any] = {
            "ran_at": now.isoformat(),
            "database": str(db_path),
            "stages": stages,
            "stage_errors": [s["stage"] for s in errors],
            "waiting": waiting,
            "funnel": {k: funnel[k] for k in ("discovered_opportunities", "applications_submitted", "assignments_qualified",
                                              "assignments_accepted", "work_performed", "deliverables_completed",
                                              "submissions_confirmed", "work_accepted", "payments_confirmed")},
        }
        with db.tx(conn):
            db.set_state(conn, "autopilot_last_cycle",
                         {"at": now.isoformat(), "stages": {s["stage"]: s["status"] for s in stages},
                          "stage_errors": report["stage_errors"], "waiting_by_stage": waiting["assignments_by_stage"]})
            db.audit(conn, "autopilot.cycle", "system", "autopilot",
                     {"stages": {s["stage"]: s["status"] for s in stages}, "errors": report["stage_errors"]}, actor="system")
    if report_path is not None:
        _write_json_atomic(Path(report_path), report)
    return report


def daemon(db_path: Path | str = db.DB_PATH, *, store: Any = None, runner: Any = None,
           exec_dir: Path | None = None, tick_seconds: int | None = None) -> int:
    """Run forever headless: prepare, enable standing authorization, then the one Scheduler loop
    (the same leases/backoff/recovery the dashboard server uses — no second periodic thread)."""
    db_path = Path(db_path)
    exec_dir = _default_exec_dir(db_path, exec_dir)
    store = _resolve_store(store)
    with closing(db.connect(db_path)) as conn:
        LOG.info("Prepare: %s", prepare(conn))
        LOG.info("Standing authorization: %s", enable_standing_authorization(conn))
        LOG.info("Doctor: %s", [(c["check"], c["status"]) for c in doctor(conn, store=store, db_path=db_path)])

    def _sync_fn() -> Any:
        if db_path.resolve() != db.DB_PATH.resolve():
            return "report sync skipped: non-default database (discovery adapters cover this --db)"
        from microtask_monitor import sync_reports
        return sync_reports.sync_once(notify_after=False)

    engine = scheduler_module.Scheduler(db_path, sync_fn=_sync_fn, store=store, runner=runner, exec_dir=exec_dir)
    try:
        engine.loop(tick=tick_seconds or scheduler_module.TICK_SECONDS)
    except KeyboardInterrupt:
        LOG.info("Autopilot daemon stopped")
    return 0


# ------------------------------------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="microtask-autopilot",
                                     description="Unattended end-to-end autopilot (no dashboard, no per-task clicks)")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--db", type=Path, default=db.DB_PATH, help="SQLite database path (default: data/autopilot.sqlite3)")

    p_run = sub.add_parser("run-once", help="run one full unattended cycle and exit")
    common(p_run)
    p_run.add_argument("--report", type=Path, default=None, help="cycle report JSON path (default: <db dir>/autopilot-report.json)")
    p_run.add_argument("--exec-dir", type=Path, default=None, help="execution workspaces dir (default: data/executions)")
    p_run.add_argument("--skip-report-sync", action="store_true", help="do not sync the cloud opportunity report")
    p_run.add_argument("--skip-business", action="store_true", help="skip the direct-client business lane this cycle")

    p_daemon = sub.add_parser("daemon", help="run unattended forever (headless; for Docker/systemd/cron hosts)")
    common(p_daemon)
    p_daemon.add_argument("--exec-dir", type=Path, default=None)
    p_daemon.add_argument("--tick", type=int, default=None, help="scheduler tick seconds")

    for name in ("doctor", "status", "enable-autonomy"):
        common(sub.add_parser(name))
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)
    db_path = args.db

    if args.command == "daemon":
        return daemon(db_path, exec_dir=args.exec_dir, tick_seconds=args.tick)
    if args.command == "run-once":
        report_path = args.report or (db_path.parent / "autopilot-report.json")
        try:
            report = run_once(db_path, exec_dir=args.exec_dir, sync_report=not args.skip_report_sync,
                              include_business=not args.skip_business, report_path=report_path)
        except Exception as exc:                           # noqa: BLE001 - e.g. cannot open/create the database at all
            print(json.dumps({"fatal": f"{type(exc).__name__}: {exc}"}, indent=2), file=sys.stdout)
            return 2
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
        LOG.info("Cycle report written to %s", report_path)
        return 1 if report["stage_errors"] else 0

    with closing(db.connect(db_path)) as conn:
        if args.command == "enable-autonomy":
            print(json.dumps(enable_standing_authorization(conn), indent=2, default=str))
            return 0
        if args.command == "doctor":
            print(json.dumps(doctor(conn, db_path=db_path), ensure_ascii=False, indent=2, default=str))
            return 0
        if args.command == "status":
            print(json.dumps(status(conn, db_path), ensure_ascii=False, indent=2, default=str))
            return 0
    return 2  # pragma: no cover - unreachable (subparsers are required)


# daily is imported lazily by run_once callers' module graph; keep the name available for tests/tools.
try:
    from microtask_monitor import daily
except ImportError:  # pragma: no cover
    import daily  # type: ignore[no-redef]

if __name__ == "__main__":
    raise SystemExit(main())
