"""Unified agent status and safe scheduler trigger for the earning lifecycle.

This module is the single read surface for discovery -> qualification -> execution -> QA ->
submission -> platform outcome -> confirmed payment. It reports capability gaps separately
from runtime health and never infers income from advertised rewards.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

try:
    from microtask_monitor import assignments as asg, autonomy, control, connections as cx, db, discovery, execution as ex, ledger, lifecycle, orchestrator, permissions, policy, scheduler, submission, regions, whop
except ImportError:  # pragma: no cover
    import assignments as asg, autonomy, control, connections as cx, db, discovery, execution as ex, ledger, lifecycle, orchestrator, permissions, policy, scheduler, submission, regions, whop


def _counts(conn, table: str, field: str = "status") -> dict[str, int]:
    allowed = {
        "assignments": {"field": "stage"},
        "execution_jobs": {"field": "status"},
        "submission_attempts": {"field": "status"},
        "earnings": {"field": "status"},
    }
    if table not in allowed or field != allowed[table]["field"]:
        raise ValueError("Unsupported agent count query")
    return {str(r[0]): int(r[1]) for r in conn.execute(f"SELECT {field}, COUNT(*) FROM {table} GROUP BY {field}")}


def _next_actions(conn, store, runtime: dict[str, Any]) -> list[dict[str, str]]:
    actions: list[dict[str, str]] = []
    if not runtime["scheduler"]["alive"]:
        actions.append({"priority": "critical", "action": "Start or reconnect the local scheduler", "reason": "No recent scheduler heartbeat is recorded."})
    if runtime["control"]["kill_switch"]["engaged"]:
        actions.append({"priority": "critical", "action": "Review the emergency stop", "reason": runtime["control"]["kill_switch"].get("reason") or "Global stop is engaged."})
    if runtime["control"]["settings"]["paused"]:
        actions.append({"priority": "high", "action": "Review the automation pause", "reason": "The earning agent is paused in Automation Settings."})
    try:
        oauth = whop.oauth_status(conn, store)
        if not oauth["authorized"]:
            actions.append({"priority": "high", "action": "Connect Whop using your own OAuth app", "reason": oauth.get("missing_prerequisite") or "Whop is not authorized."})
        elif not oauth.get("has_submission_scope"):
            actions.append({"priority": "high", "action": "Reauthorize Whop submission scope", "reason": oauth.get("missing_prerequisite") or "The grant is read-only."})
        if oauth.get("has_submission_scope") and not oauth.get("file_upload_configured"):
            actions.append({"priority": "normal", "action": "Configure Whop private-file upload", "reason": oauth.get("file_upload_note") or "Use an existing file ID or HTTPS output URL meanwhile."})
    except Exception as exc:
        actions.append({"priority": "high", "action": "Repair Whop credential storage", "reason": f"{type(exc).__name__}: {str(exc)[:180]}"})
    if runtime["assignments"].get("qualified", 0) or runtime["assignments"].get("ready", 0):
        actions.append({"priority": "normal", "action": "Review tasks awaiting platform acceptance", "reason": "The agent does not automatically accept work unless a platform connector has explicit permission."})
    if runtime["execution"].get("qa_failed", 0):
        actions.append({"priority": "high", "action": "Repair failed QA outputs", "reason": f"{runtime['execution']['qa_failed']} execution job(s) failed independent QA."})
    if runtime["submissions"].get("unknown", 0) or runtime["submissions"].get("pending", 0):
        actions.append({"priority": "high", "action": "Reconcile uncertain submissions", "reason": "An unknown submission is never resent blindly."})
    if runtime["assignments"].get("work_accepted", 0) or runtime["assignments"].get("payment_pending", 0):
        actions.append({"priority": "normal", "action": "Reconcile approved work and payments", "reason": "Only a verified received-payment record counts as income."})
    if not actions:
        actions.append({"priority": "normal", "action": "Agent is healthy", "reason": "No immediate blockers were detected."})
    return actions


def view(conn, store=None) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    control_view = control.view(conn)
    scheduler_view = scheduler.status(conn)
    caps = policy.load_capabilities()
    readiness = autonomy.assess(caps)
    stages = _counts(conn, "assignments", "stage")
    execution_states = _counts(conn, "execution_jobs", "status")
    submission_states = _counts(conn, "submission_attempts", "status")
    earning_states = _counts(conn, "earnings", "status")
    connection_states: dict[str, int] = {}
    for row in cx.list_states(conn):
        key = str(row.get("status") or "unknown")
        connection_states[key] = connection_states.get(key, 0) + 1
    matrix = permissions.matrix(conn)
    jobs = scheduler_view.get("jobs") or []
    failed_jobs = [j for j in jobs if j.get("consecutive_failures") or j.get("disabled_reason")]
    runtime = {
        "generated_at": now.isoformat(),
        "scheduler": {"alive": scheduler_view.get("alive", False), "heartbeat": scheduler_view.get("heartbeat"),
                      "jobs_total": len(jobs), "jobs_disabled": sum(bool(j.get("disabled_reason")) for j in jobs),
                      "jobs_failing": len(failed_jobs), "failing_jobs": [
                          {"name": j.get("name"), "failures": j.get("consecutive_failures", 0),
                           "disabled_reason": j.get("disabled_reason"), "last_error": j.get("last_error")}
                          for j in failed_jobs]},
        "control": control_view,
        "connections": connection_states,
        "assignments": stages,
        "execution": execution_states,
        "submissions": submission_states,
        "earnings": earning_states,
        "discovery": discovery.health(conn),
        "platform_permission_levels": {str(i): sum(1 for row in matrix if row["level"] == i) for i in range(6)},
    }
    funnel = asg.funnel(conn)
    ledger_view = ledger.totals(conn)
    runtime["actual_income"] = ledger_view["money_received"]
    runtime["payment_pending"] = ledger_view["payment_pending"]
    runtime["expected_compensation"] = ledger_view["expected_compensation"]
    runtime["opportunity_count"] = conn.execute("SELECT COUNT(*) FROM opportunities WHERE duplicate_of IS NULL AND status='open'").fetchone()[0]
    runtime["whop_bounties"] = conn.execute("SELECT COUNT(*) FROM whop_bounties WHERE status='open'").fetchone()[0]
    runtime["qualified_queue"] = len(orchestrator.ranked_queue(conn, 100))
    agent_settings = control.settings(conn)
    adapters = discovery.default_adapters(store)
    mode_counts: dict[str, int] = {}
    for adapter in adapters:
        mode_counts[adapter.mode] = mode_counts.get(adapter.mode, 0) + 1
    runtime["surveillance"] = {
        "registered_platforms": len(adapters),
        "parallel_workers": min(8, len(adapters)),
        "adapter_modes": mode_counts,
        "scan_interval_seconds": 300,
        "note": "Only official API and verified policy-monitor adapters contact platforms; manual-import adapters remain visible without logging in or scraping.",
    }
    runtime["execution_capacity"] = {
        "max_concurrency": int(agent_settings["max_concurrency"]),
        "active": orchestrator.active_dispatch_count(conn),
        "waiting": runtime["qualified_queue"],
        "dispatch_strategy": "score-ranked round-robin across platforms",
    }
    runtime["running_jobs"] = ex.summary(conn).get("by_status", {}).get("running", 0)
    runtime["submission_ready"] = conn.execute("SELECT COUNT(*) FROM assignments WHERE stage='ready_for_delivery' AND hold IS NULL").fetchone()[0]
    runtime["confirmed_platform_acceptances"] = conn.execute("SELECT COUNT(*) FROM assignments WHERE stage IN ('work_accepted','payment_pending','paid')").fetchone()[0]
    runtime["paid_assignments"] = stages.get("paid", 0)
    runtime["notifications_unread"] = conn.execute("SELECT COUNT(*) FROM notifications WHERE read_at IS NULL").fetchone()[0]
    runtime["region"] = regions.active_region()
    runtime["funnel"] = funnel
    runtime["platform_readiness"] = readiness
    runtime["platforms"] = [{
        "platform_id": row["platform_id"],
        "name": row["name"],
        "level": row["level"],
        "level_label": row["level_label"],
        "disabled_reason": row["disabled_reason"],
        "suspended_reason": row["suspended_reason"],
        "actions": row["actions"],
    } for row in matrix]
    runtime["next_actions"] = _next_actions(conn, store, runtime)
    runtime["operating_mode"] = "autonomous_execution_where_explicitly_permitted"
    runtime["status"] = (
        "stopped" if control_view["kill_switch"]["engaged"] else
        "paused" if control_view["settings"]["paused"] else
        "degraded" if not scheduler_view.get("alive") or failed_jobs else
        "running"
    )
    runtime["honesty"] = {
        "income_rule": "Only worker-recorded payments with a reference count as money received.",
        "submission_rule": "A platform submission is not accepted work; acceptance is confirmed by platform evidence.",
        "automation_rule": "A connected account or API scope does not imply permission for every task or stage.",
        "unverified_end_to_end_platforms": len(readiness["blocked_platforms"]),
    }
    return runtime


def run_once(db_path, sync_fn=None, store=None, runner=None, exec_dir=None) -> dict[str, Any]:
    """Run the existing leased scheduler once. Per-job leases prevent overlap with the live scheduler."""
    engine = scheduler.Scheduler(db_path, sync_fn=sync_fn, store=store, runner=runner, exec_dir=exec_dir)
    outcome = engine.run_pending()
    with db.session(db_path) as conn:
        state = view(conn, store)
    return {"run_at": datetime.now(timezone.utc).isoformat(), "jobs": outcome, "agent": state}
