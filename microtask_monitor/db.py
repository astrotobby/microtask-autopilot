"""SQLite schema, versioned migrations and small helpers for Microtask Autopilot.

Migrations are append-only and run inside a transaction. Existing databases (created by the
earlier sync-only versions) are adopted at version 1 and upgraded in place; a file backup is
taken first, so existing records are never destroyed.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "autopilot.sqlite3"

APPLICATION_STATUSES = ("draft", "approved", "submitted", "interview", "accepted", "rejected", "withdrawn")
TASK_STATUSES = ("accepted", "in_progress", "completed", "submitted", "approved", "rejected", "paid")
EARNING_STATUSES = ("expected", "pending", "received", "cancelled")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _q(values: tuple[str, ...]) -> str:
    return ",".join("'%s'" % v for v in values)


def _add_column(conn: sqlite3.Connection, table: str, column: str, decl: str) -> None:
    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


def _m1_baseline(conn: sqlite3.Connection) -> None:
    """Tables created by the original sync service (adopted unchanged)."""
    conn.execute("""CREATE TABLE IF NOT EXISTS sync_state (
        key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS reports (
        report_key TEXT PRIMARY KEY, checked_at_utc TEXT NOT NULL, run_id TEXT NOT NULL, run_url TEXT,
        artifact_id TEXT NOT NULL, imported_at_utc TEXT NOT NULL, listing_count INTEGER NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS opportunities (
        url TEXT PRIMARY KEY, title TEXT NOT NULL, source TEXT, summary TEXT, priority TEXT,
        relevance_score INTEGER, category TEXT, kenya_eligibility TEXT, published TEXT,
        first_seen_utc TEXT NOT NULL, last_seen_utc TEXT NOT NULL, report_checked_at_utc TEXT NOT NULL,
        raw_json TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_opportunities_priority ON opportunities(priority, relevance_score DESC)")


def _m2_intelligence_and_work(conn: sqlite3.Connection) -> None:
    for column, decl in (
        ("platform_id", "TEXT"), ("external_id", "TEXT"), ("eligibility_class", "TEXT"),
        ("eligibility_confidence", "TEXT"), ("eligibility_reason", "TEXT"), ("status", "TEXT DEFAULT 'open'"),
        ("deadline", "TEXT"), ("payment_text", "TEXT"), ("payment_currency", "TEXT"),
        ("payment_amount", "REAL"), ("payment_usd_per_hour", "REAL"), ("skills_json", "TEXT"),
        ("requirements_json", "TEXT"), ("equipment", "TEXT"), ("effort", "TEXT"),
        ("score_breakdown_json", "TEXT"), ("content_hash", "TEXT"), ("last_verified_utc", "TEXT"),
        ("expired_utc", "TEXT"), ("duplicate_of", "TEXT"), ("apply_url", "TEXT")):
        _add_column(conn, "opportunities", column, decl)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_opp_class ON opportunities(eligibility_class, relevance_score DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_opp_platform ON opportunities(platform_id, status)")
    conn.execute("""CREATE TABLE IF NOT EXISTS opportunity_changes (
        id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT NOT NULL, changed_at TEXT NOT NULL,
        field TEXT NOT NULL, old_value TEXT, new_value TEXT)""")
    conn.execute(f"""CREATE TABLE IF NOT EXISTS applications (
        id INTEGER PRIMARY KEY AUTOINCREMENT, opportunity_url TEXT, platform_id TEXT, title TEXT NOT NULL,
        apply_url TEXT, status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ({_q(APPLICATION_STATUSES)})),
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, submitted_at TEXT, response_at TEXT,
        response_text TEXT, notes TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS application_drafts (
        id INTEGER PRIMARY KEY AUTOINCREMENT, application_id INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
        version INTEGER NOT NULL, summary TEXT, body TEXT NOT NULL, missing_info_json TEXT, eligibility_note TEXT,
        provider TEXT, created_at TEXT NOT NULL, approved INTEGER NOT NULL DEFAULT 0, approved_at TEXT)""")
    conn.execute(f"""CREATE TABLE IF NOT EXISTS tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT, application_id INTEGER REFERENCES applications(id) ON DELETE SET NULL,
        opportunity_url TEXT, platform_id TEXT, title TEXT NOT NULL, instructions TEXT, simplified TEXT,
        guidance_json TEXT, status TEXT NOT NULL DEFAULT 'accepted' CHECK (status IN ({_q(TASK_STATUSES)})),
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, due_at TEXT, notes TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS task_checklist_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        position INTEGER NOT NULL, text TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'step',
        done INTEGER NOT NULL DEFAULT 0, done_at TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS work_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        started_at TEXT NOT NULL, ended_at TEXT, minutes REAL, notes TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS evidence (
        id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        kind TEXT NOT NULL DEFAULT 'note', description TEXT, file_name TEXT, file_path TEXT, sha256 TEXT,
        size_bytes INTEGER, created_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS submissions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        submitted_at TEXT NOT NULL, method TEXT NOT NULL DEFAULT 'manual', status TEXT NOT NULL DEFAULT 'submitted',
        platform_reference TEXT, notes TEXT)""")
    conn.execute(f"""CREATE TABLE IF NOT EXISTS earnings (
        id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
        platform_id TEXT, description TEXT, amount REAL NOT NULL CHECK (amount >= 0), currency TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'expected' CHECK (status IN ({_q(EARNING_STATUSES)})),
        expected_date TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, notes TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS payments (
        id INTEGER PRIMARY KEY AUTOINCREMENT, earning_id INTEGER REFERENCES earnings(id) ON DELETE SET NULL,
        platform_id TEXT, amount REAL NOT NULL CHECK (amount > 0), currency TEXT NOT NULL,
        received_date TEXT NOT NULL, method TEXT, reference TEXT, created_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT, fingerprint TEXT NOT NULL UNIQUE, type TEXT NOT NULL,
        severity TEXT NOT NULL DEFAULT 'info', title TEXT NOT NULL, body TEXT, url TEXT,
        created_at TEXT NOT NULL, read_at TEXT, channels_json TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS platform_capabilities (
        platform_id TEXT PRIMARY KEY, record_json TEXT NOT NULL, verified_on TEXT, updated_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS audit_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
        entity TEXT, entity_id TEXT, detail_json TEXT)""")


REVIEW_STATUSES = ("new", "reviewed", "shortlisted", "applied", "rejected", "accepted")


def _m3_daily_pipeline(conn: sqlite3.Connection) -> None:
    """Daily earning-opportunity analyses, their persisted shortlists, and your review status per opportunity."""
    conn.execute("""CREATE TABLE IF NOT EXISTS analysis_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, source_key TEXT NOT NULL UNIQUE, analysis_date TEXT NOT NULL,
        trigger TEXT NOT NULL, started_at TEXT NOT NULL, completed_at TEXT,
        status TEXT NOT NULL DEFAULT 'running' CHECK (status IN ('running','completed','failed')),
        stats_json TEXT, coverage_json TEXT, error TEXT)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_analysis_done ON analysis_runs(status, completed_at DESC)")
    conn.execute("""CREATE TABLE IF NOT EXISTS shortlist_entries (
        id INTEGER PRIMARY KEY AUTOINCREMENT, analysis_id INTEGER NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
        url TEXT NOT NULL, rank INTEGER, daily_score INTEGER NOT NULL, platform_id TEXT, eligibility_class TEXT,
        in_top5 INTEGER NOT NULL DEFAULT 0, in_shortlist INTEGER NOT NULL DEFAULT 0, in_kenya INTEGER NOT NULL DEFAULT 0,
        in_worldwide INTEGER NOT NULL DEFAULT 0, is_new INTEGER NOT NULL DEFAULT 0, snapshot_json TEXT NOT NULL,
        UNIQUE(analysis_id, url))""")
    _add_column(conn, "shortlist_entries", "in_country", "INTEGER NOT NULL DEFAULT 0")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_shortlist_analysis ON shortlist_entries(analysis_id, rank)")
    conn.execute(f"""CREATE TABLE IF NOT EXISTS opportunity_review (
        url TEXT PRIMARY KEY, status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ({_q(REVIEW_STATUSES)})),
        notes TEXT, updated_at TEXT NOT NULL)""")


EVENT_KINDS = ("submitted", "response", "interview_scheduled", "interview_done", "decision", "followup_sent", "note")
REMINDER_KINDS = ("deadline", "assessment", "followup", "interview", "draft_review", "task", "profile", "decision")
REMINDER_STATUSES = ("pending", "done", "dismissed")
ACTION_STATUSES = ("open", "done", "skipped")


def _m4_first_earning_workflow(conn: sqlite3.Connection) -> None:
    """Follow-up tracking, application packets, reminders, daily action items and reusable profile answers."""
    for column, decl in (("next_followup_at", "TEXT"), ("interview_at", "TEXT"), ("decision", "TEXT"), ("decision_at", "TEXT")):
        _add_column(conn, "applications", column, decl)
    conn.execute(f"""CREATE TABLE IF NOT EXISTS application_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, application_id INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
        at TEXT NOT NULL, event_date TEXT, kind TEXT NOT NULL CHECK (kind IN ({_q(EVENT_KINDS)})), detail TEXT)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_events_app ON application_events(application_id, id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS application_packets (
        id INTEGER PRIMARY KEY AUTOINCREMENT, application_id INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
        version INTEGER NOT NULL, generated_at TEXT NOT NULL, ready INTEGER NOT NULL DEFAULT 0,
        content_json TEXT NOT NULL, text_export TEXT NOT NULL, UNIQUE(application_id, version))""")
    conn.execute(f"""CREATE TABLE IF NOT EXISTS reminders (
        id INTEGER PRIMARY KEY AUTOINCREMENT, fingerprint TEXT NOT NULL UNIQUE,
        kind TEXT NOT NULL CHECK (kind IN ({_q(REMINDER_KINDS)})), title TEXT NOT NULL, detail TEXT, due_at TEXT NOT NULL,
        ref_type TEXT, ref_id TEXT, url TEXT, status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ({_q(REMINDER_STATUSES)})),
        created_at TEXT NOT NULL, done_at TEXT, notified_at TEXT)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders(status, due_at)")
    conn.execute(f"""CREATE TABLE IF NOT EXISTS action_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT, action_date TEXT NOT NULL, key TEXT NOT NULL, title TEXT NOT NULL, detail TEXT,
        kind TEXT NOT NULL, priority INTEGER NOT NULL, est_minutes INTEGER, target TEXT, url TEXT, ref_json TEXT,
        status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ({_q(ACTION_STATUSES)})), created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        UNIQUE(action_date, key))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS profile_answers (
        key TEXT PRIMARY KEY, question TEXT NOT NULL, answer TEXT, category TEXT, required INTEGER NOT NULL DEFAULT 0,
        source TEXT NOT NULL DEFAULT 'template', position INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL)""")


EXEC_STATUSES = ("created", "blocked", "ready", "running", "paused", "interrupted", "qa_failed", "awaiting_review", "approved",
                 "ready_for_submission", "submitted", "accepted", "rejected", "failed", "cancelled")
AI_POLICIES = ("unknown", "allowed", "prohibited")


def _m5_execution_engine(conn: sqlite3.Connection) -> None:
    """Execution jobs, their progress events, files and independent QA results."""
    conn.execute(f"""CREATE TABLE IF NOT EXISTS execution_jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
        application_id INTEGER REFERENCES applications(id) ON DELETE SET NULL, platform_id TEXT, opportunity_url TEXT,
        title TEXT NOT NULL, instructions TEXT NOT NULL, instructions_source TEXT NOT NULL DEFAULT 'user_provided',
        work_type TEXT NOT NULL, worker TEXT NOT NULL, classification_json TEXT,
        status TEXT NOT NULL DEFAULT 'created' CHECK (status IN ({_q(EXEC_STATUSES)})), status_reason TEXT,
        ai_policy TEXT NOT NULL DEFAULT 'unknown' CHECK (ai_policy IN ({_q(AI_POLICIES)})), ai_source TEXT, ai_detected TEXT,
        ai_run_approved_at TEXT, runner TEXT, attempts INTEGER NOT NULL DEFAULT 0, workspace TEXT NOT NULL, deadline TEXT,
        pause_requested INTEGER NOT NULL DEFAULT 0, cancel_requested INTEGER NOT NULL DEFAULT 0,
        manual_ack_at TEXT, approved_at TEXT, submitted_at TEXT, submission_reference TEXT, outcome_at TEXT,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, started_at TEXT, finished_at TEXT, error TEXT)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_exec_status ON execution_jobs(status, updated_at DESC)")
    conn.execute("""CREATE TABLE IF NOT EXISTS execution_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER NOT NULL REFERENCES execution_jobs(id) ON DELETE CASCADE,
        at TEXT NOT NULL, kind TEXT NOT NULL, message TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_exec_events ON execution_events(job_id, id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS execution_files (
        id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER NOT NULL REFERENCES execution_jobs(id) ON DELETE CASCADE,
        role TEXT NOT NULL, rel_path TEXT NOT NULL, sha256 TEXT, size_bytes INTEGER, created_at TEXT NOT NULL,
        UNIQUE(job_id, role, rel_path))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS execution_qa (
        id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER NOT NULL REFERENCES execution_jobs(id) ON DELETE CASCADE,
        attempt INTEGER NOT NULL, check_name TEXT NOT NULL, status TEXT NOT NULL CHECK (status IN ('pass','fail','manual')),
        executed INTEGER NOT NULL DEFAULT 0, detail TEXT, created_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_exec_qa ON execution_qa(job_id, attempt)")


CONNECTION_STATUSES = ("not_connected", "login_in_progress", "connected_user_confirmed", "needs_user_action", "blocked")


def _m6_platform_connections(conn: sqlite3.Connection) -> None:
    """Connection status per platform. Holds NO secrets: passwords live in your browser profile, keys in Credential Manager."""
    conn.execute(f"""CREATE TABLE IF NOT EXISTS platform_connections (
        platform_id TEXT PRIMARY KEY, status TEXT NOT NULL DEFAULT 'not_connected' CHECK (status IN ({_q(CONNECTION_STATUSES)})),
        required_action TEXT, human_step TEXT, last_checked_at TEXT, last_success_at TEXT, profile_dir TEXT, note TEXT, updated_at TEXT NOT NULL)""")


ASSIGNMENT_STAGES = ("discovered", "qualified", "ready", "accepted", "executing", "qa", "ready_for_delivery", "submitted",
                     "awaiting_review", "work_accepted", "rejected", "payment_pending", "paid", "cancelled")
AI_USE = ("unknown", "allowed", "prohibited", "human_only")


def _m7_assignments_and_whop(conn: sqlite3.Connection) -> None:
    """Real assignments with an evidence-backed lifecycle, Whop Workforce bounties/submissions, and how a connection was verified.

    Purely additive (new tables and nullable columns), so it is reversed by dropping the three tables; no existing row is changed.
    """
    conn.execute(f"""CREATE TABLE IF NOT EXISTS assignments (
        id INTEGER PRIMARY KEY AUTOINCREMENT, platform_id TEXT NOT NULL, external_id TEXT NOT NULL, origin TEXT NOT NULL,
        title TEXT NOT NULL, instructions TEXT, source_url TEXT,
        stage TEXT NOT NULL DEFAULT 'discovered' CHECK (stage IN ({_q(ASSIGNMENT_STAGES)})), stage_reason TEXT,
        ai_use TEXT NOT NULL DEFAULT 'unknown' CHECK (ai_use IN ({_q(AI_USE)})), ai_use_source TEXT,
        deadline TEXT, reward_gross REAL, reward_net REAL, currency TEXT, requirements_json TEXT,
        execution_job_id INTEGER REFERENCES execution_jobs(id) ON DELETE SET NULL,
        application_id INTEGER REFERENCES applications(id) ON DELETE SET NULL,
        submission_reference TEXT, earning_id INTEGER REFERENCES earnings(id) ON DELETE SET NULL,
        payment_id INTEGER REFERENCES payments(id) ON DELETE SET NULL,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(platform_id, external_id))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_assign_stage ON assignments(stage, updated_at DESC)")
    conn.execute("""CREATE TABLE IF NOT EXISTS assignment_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, assignment_id INTEGER NOT NULL REFERENCES assignments(id) ON DELETE CASCADE,
        at TEXT NOT NULL, from_stage TEXT, to_stage TEXT NOT NULL, evidence_kind TEXT NOT NULL, evidence_ref TEXT NOT NULL,
        detail TEXT, actor TEXT NOT NULL DEFAULT 'system')""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_assign_events ON assignment_events(assignment_id, id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS whop_bounties (
        id TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT, status TEXT, currency TEXT, gross_reward REAL, net_reward REAL,
        spots_remaining INTEGER, accepted_limit INTEGER, per_user_limit INTEGER, viewer_accepted INTEGER,
        business_goal_type TEXT, deliverable_types_json TEXT, allowed_countries_json TEXT, min_verified_seconds INTEGER,
        hosting_route TEXT, hosting_title TEXT, poster_username TEXT, experience_id TEXT, discussion_json TEXT,
        scheduled_publish_at TEXT, remote_created_at TEXT, remote_updated_at TEXT,
        decision TEXT, reasons_json TEXT, flags_json TEXT, routing_json TEXT, hardware_ok INTEGER,
        source TEXT NOT NULL, first_seen_at TEXT NOT NULL, last_verified_at TEXT NOT NULL, raw_json TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_whop_decision ON whop_bounties(decision, net_reward DESC)")
    conn.execute("""CREATE TABLE IF NOT EXISTS whop_submissions (
        id TEXT PRIMARY KEY, bounty_id TEXT NOT NULL, status TEXT, claimed_at TEXT, submitted_at TEXT, resolved_at TEXT,
        denial_reason TEXT, deliverable_json TEXT, source TEXT NOT NULL, last_checked_at TEXT NOT NULL)""")
    for column, decl in (("verified_by", "TEXT"), ("verified_at", "TEXT"), ("verified_detail", "TEXT"), ("scopes", "TEXT"), ("account_label", "TEXT")):
        _add_column(conn, "platform_connections", column, decl)


def _opportunity_risk_columns(conn: sqlite3.Connection) -> None:
    """Persist deterministic legitimacy/risk signals without claiming independent verification."""
    for column, decl in (("risk_label", "TEXT"), ("risk_score", "INTEGER"),
                         ("risk_flags_json", "TEXT"), ("risk_evidence_json", "TEXT")):
        _add_column(conn, "opportunities", column, decl)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_opp_risk ON opportunities(risk_label, risk_score DESC)")


def _m8_converge_risk_and_assignments(conn: sqlite3.Connection) -> None:
    """Two lines of work each shipped a different migration 7 (assignments/Whop locally, opportunity risk on GitHub).

    Both are additive and idempotent, so version 8 applies both: a database that already ran either one ends up with the same schema.
    """
    _m7_assignments_and_whop(conn)
    _opportunity_risk_columns(conn)


def _m9_autonomy_engine(conn: sqlite3.Connection) -> None:
    """Autonomous engine: permission evidence, task intelligence, work claims, submission attempts, scheduler state, payout routes.

    Purely additive (new tables and nullable columns); no existing row is changed.
    """
    conn.execute("""CREATE TABLE IF NOT EXISTS permission_evidence (
        id INTEGER PRIMARY KEY AUTOINCREMENT, platform_id TEXT NOT NULL, action TEXT NOT NULL, result TEXT NOT NULL,
        evidence_url TEXT, clause TEXT, scope TEXT, verified_on TEXT, last_reviewed TEXT, source TEXT NOT NULL,
        record_hash TEXT, suspended_reason TEXT, updated_at TEXT NOT NULL, UNIQUE(platform_id, action))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS task_intel (
        assignment_id INTEGER PRIMARY KEY REFERENCES assignments(id) ON DELETE CASCADE, category TEXT NOT NULL, automation_class TEXT NOT NULL,
        reasons_json TEXT NOT NULL, extracted_json TEXT NOT NULL, economics_json TEXT NOT NULL, score REAL NOT NULL, classified_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_task_intel_score ON task_intel(score DESC)")
    for column, decl in (("eligibility_checked_at", "TEXT"), ("hold", "TEXT"), ("hold_reason", "TEXT"),
                         ("claimed_by", "TEXT"), ("claim_until", "TEXT"), ("paused_from", "TEXT")):
        _add_column(conn, "assignments", column, decl)
    conn.execute("""CREATE TABLE IF NOT EXISTS submission_attempts (
        id INTEGER PRIMARY KEY AUTOINCREMENT, assignment_id INTEGER NOT NULL REFERENCES assignments(id) ON DELETE CASCADE,
        idempotency_key TEXT NOT NULL UNIQUE, platform_id TEXT NOT NULL, destination TEXT NOT NULL, package_sha256 TEXT NOT NULL,
        status TEXT NOT NULL, platform_reference TEXT, response_json TEXT, error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS scheduler_jobs (
        name TEXT PRIMARY KEY, last_started TEXT, last_finished TEXT, last_status TEXT, last_error TEXT, next_due TEXT,
        lease_owner TEXT, lease_until TEXT, runs INTEGER NOT NULL DEFAULT 0, consecutive_failures INTEGER NOT NULL DEFAULT 0,
        disabled_reason TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS payout_routes (
        platform_id TEXT NOT NULL, method TEXT NOT NULL, general_availability TEXT NOT NULL, account_verified INTEGER NOT NULL DEFAULT 0,
        evidence TEXT, updated_at TEXT NOT NULL, PRIMARY KEY(platform_id, method))""")


def _m10_owner_shorts(conn: sqlite3.Connection) -> None:
    """Owner lane: orders of your own Podcast Shorts service on Whop, their clips and an event log. Purely additive."""
    conn.execute("""CREATE TABLE IF NOT EXISTS owner_orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT, payment_id TEXT NOT NULL UNIQUE, account_id TEXT NOT NULL, product_id TEXT, variant_id TEXT,
        plan_label TEXT, buyer_user_id TEXT NOT NULL, buyer_username TEXT, clips_total INTEGER NOT NULL, per_link INTEGER NOT NULL,
        clips_delivered INTEGER NOT NULL DEFAULT 0, gross_amount REAL, net_amount REAL, currency TEXT, paid_at TEXT, channel_id TEXT,
        state TEXT NOT NULL, state_reason TEXT, footage_url TEXT, footage_message_id TEXT, batch INTEGER NOT NULL DEFAULT 0,
        footage_requested_at TEXT, reminder_sent_at TEXT, last_message_seen TEXT, booked_payment_row INTEGER, test_order INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_owner_orders_state ON owner_orders(state, updated_at)")
    conn.execute("""CREATE TABLE IF NOT EXISTS owner_clips (
        id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL REFERENCES owner_orders(id) ON DELETE CASCADE, batch INTEGER NOT NULL,
        idx INTEGER NOT NULL, source_url TEXT NOT NULL, start REAL NOT NULL, end REAL NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
        path TEXT, sha256 TEXT, qc_json TEXT, hook TEXT, caption TEXT, hashtags_json TEXT, file_id TEXT, file_url TEXT, error TEXT,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(order_id, batch, idx))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS owner_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER REFERENCES owner_orders(id) ON DELETE CASCADE, at TEXT NOT NULL,
        kind TEXT NOT NULL, detail TEXT, key TEXT UNIQUE)""")


def _m11_owner_outreach(conn: sqlite3.Connection) -> None:
    """Owner lane phase 2: outreach leads, every email sent (once per key), and a permanent do-not-contact list. Purely additive."""
    conn.execute("""CREATE TABLE IF NOT EXISTS outreach_leads (
        id INTEGER PRIMARY KEY AUTOINCREMENT, channel_id TEXT NOT NULL UNIQUE, name TEXT NOT NULL, channel_url TEXT, email TEXT NOT NULL,
        email_source TEXT, country TEXT, subscribers INTEGER, shorts_median INTEGER, episodes_median INTEGER, gap REAL,
        episode_id TEXT, episode_title TEXT, clip_path TEXT, clip_url TEXT, clip_seconds REAL, status TEXT NOT NULL, status_reason TEXT,
        first_sent_at TEXT, followup_sent_at TEXT, replied_at TEXT, origin TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_outreach_status ON outreach_leads(status, updated_at)")
    conn.execute("""CREATE TABLE IF NOT EXISTS outreach_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id INTEGER NOT NULL REFERENCES outreach_leads(id) ON DELETE CASCADE, kind TEXT NOT NULL,
        idem_key TEXT NOT NULL UNIQUE, to_email TEXT NOT NULL, subject TEXT NOT NULL, message_id TEXT, status TEXT NOT NULL, error TEXT,
        template_sha TEXT, sent_at TEXT, created_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS outreach_suppression (
        email TEXT PRIMARY KEY, reason TEXT NOT NULL, at TEXT NOT NULL)""")


def _m12_freelance_business(conn: sqlite3.Connection) -> None:
    """The freelance business channel: sources, clients, leads, estimates, proposals, projects, milestones, scope changes,
    communications, invoices, costs, retainers and a separate audit trail. Purely additive: reversed by dropping the biz_* tables.
    Money received is still recorded in ``payments`` (one unified earnings ledger); invoices only point to it."""
    for stmt in _M12_SQL.split(";"):                      # one statement at a time: executescript would commit mid-migration
        if stmt.strip():
            conn.execute(stmt)


_M12_SQL = ("""
    CREATE TABLE IF NOT EXISTS biz_sources (
        id TEXT PRIMARY KEY, last_run TEXT, last_status TEXT, last_error TEXT, leads_found INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS biz_clients (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, email TEXT, channel TEXT, country TEXT, source_id TEXT,
        notes TEXT, prefs_json TEXT, do_not_contact INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE UNIQUE INDEX IF NOT EXISTS idx_biz_client_key ON biz_clients(lower(name), lower(COALESCE(email,'')));
    CREATE TABLE IF NOT EXISTS biz_leads (
        id INTEGER PRIMARY KEY AUTOINCREMENT, dedupe_key TEXT NOT NULL UNIQUE, source_id TEXT NOT NULL, client_id INTEGER REFERENCES biz_clients(id),
        client_name TEXT, contact TEXT, title TEXT NOT NULL, description TEXT, requirements_json TEXT, technologies_json TEXT,
        budget_min REAL, budget_max REAL, currency TEXT, budget_type TEXT, deadline TEXT, workload TEXT, payment_terms TEXT, client_history TEXT,
        competition TEXT, country_restrictions TEXT, platform_rules TEXT, url TEXT, discovered_at TEXT NOT NULL, service_line TEXT,
        score REAL, score_parts_json TEXT, status TEXT NOT NULL DEFAULT 'new', status_reason TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_biz_leads_status ON biz_leads(status, score DESC);
    CREATE TABLE IF NOT EXISTS biz_estimates (
        id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id INTEGER NOT NULL REFERENCES biz_leads(id) ON DELETE CASCADE, tasks_json TEXT NOT NULL,
        risks_json TEXT, missing_json TEXT, flags_json TEXT, hours REAL NOT NULL, price REAL NOT NULL, currency TEXT NOT NULL, delivery_days INTEGER NOT NULL,
        revisions INTEGER NOT NULL, effective_hourly REAL, feasible INTEGER NOT NULL, created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS biz_proposals (
        id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id INTEGER NOT NULL REFERENCES biz_leads(id) ON DELETE CASCADE, estimate_id INTEGER REFERENCES biz_estimates(id),
        mode TEXT NOT NULL, body TEXT NOT NULL, price REAL NOT NULL, currency TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'prepared', idem_key TEXT NOT NULL UNIQUE,
        sent_at TEXT, sent_evidence TEXT, reply_at TEXT, reply_text TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS biz_projects (
        id INTEGER PRIMARY KEY AUTOINCREMENT, client_id INTEGER REFERENCES biz_clients(id), lead_id INTEGER REFERENCES biz_leads(id),
        proposal_id INTEGER REFERENCES biz_proposals(id), title TEXT NOT NULL, service_line TEXT, scope_json TEXT NOT NULL, acceptance_json TEXT NOT NULL,
        price REAL NOT NULL, currency TEXT NOT NULL, pricing TEXT NOT NULL DEFAULT 'fixed', deadline TEXT, status TEXT NOT NULL DEFAULT 'awarded',
        award_evidence TEXT NOT NULL, channel TEXT, delivery_channel TEXT, handover_path TEXT, delivered_at TEXT, delivery_evidence TEXT,
        accepted_at TEXT, hours_logged REAL NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE UNIQUE INDEX IF NOT EXISTS idx_biz_project_lead ON biz_projects(lead_id) WHERE lead_id IS NOT NULL;
    CREATE TABLE IF NOT EXISTS biz_milestones (
        id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INTEGER NOT NULL REFERENCES biz_projects(id) ON DELETE CASCADE, seq INTEGER NOT NULL,
        title TEXT NOT NULL, detail TEXT, worker TEXT NOT NULL, depends_on INTEGER, status TEXT NOT NULL DEFAULT 'planned', assignment_id INTEGER REFERENCES assignments(id),
        hours_est REAL, due TEXT, idem_key TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS biz_scope_changes (
        id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INTEGER NOT NULL REFERENCES biz_projects(id) ON DELETE CASCADE, description TEXT NOT NULL,
        extra_price REAL NOT NULL, extra_days INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'proposed', decided_evidence TEXT, created_at TEXT NOT NULL, decided_at TEXT);
    CREATE TABLE IF NOT EXISTS biz_communications (
        id INTEGER PRIMARY KEY AUTOINCREMENT, client_id INTEGER REFERENCES biz_clients(id), project_id INTEGER REFERENCES biz_projects(id),
        lead_id INTEGER REFERENCES biz_leads(id), direction TEXT NOT NULL, kind TEXT NOT NULL, channel TEXT NOT NULL, subject TEXT, body TEXT,
        status TEXT NOT NULL, idem_key TEXT NOT NULL UNIQUE, at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS biz_invoices (
        id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INTEGER REFERENCES biz_projects(id), client_id INTEGER REFERENCES biz_clients(id),
        number TEXT NOT NULL UNIQUE, amount REAL NOT NULL CHECK (amount > 0), currency TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'one_time',
        status TEXT NOT NULL DEFAULT 'draft', issued_at TEXT, due_at TEXT, paid_at TEXT, payment_id INTEGER REFERENCES payments(id), created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS biz_costs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INTEGER REFERENCES biz_projects(id), kind TEXT NOT NULL, amount REAL NOT NULL CHECK (amount >= 0),
        currency TEXT NOT NULL, note TEXT, at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS biz_retainers (
        id INTEGER PRIMARY KEY AUTOINCREMENT, client_id INTEGER NOT NULL REFERENCES biz_clients(id), project_id INTEGER REFERENCES biz_projects(id),
        service TEXT NOT NULL, monthly_amount REAL NOT NULL, currency TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'suggested', reason TEXT,
        started_at TEXT, ended_at TEXT, created_at TEXT NOT NULL);
    CREATE UNIQUE INDEX IF NOT EXISTS idx_biz_retainer_project ON biz_retainers(project_id, service);
    CREATE TABLE IF NOT EXISTS biz_audit (
        id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, entity TEXT, entity_id TEXT,
        permission TEXT, detail_json TEXT);
    """)


def _m13_employer_crm(conn: sqlite3.Connection) -> None:
    """Durable, read-only Gmail CRM for employer contacts, application threads and message history."""
    conn.execute("""CREATE TABLE IF NOT EXISTS employer_contacts (
        email TEXT PRIMARY KEY, display_name TEXT, domain TEXT NOT NULL, first_seen_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL, last_message_at TEXT, message_count INTEGER NOT NULL DEFAULT 0,
        do_not_contact INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_employer_contacts_activity ON employer_contacts(last_message_at DESC)")
    conn.execute("""CREATE TABLE IF NOT EXISTS employer_threads (
        id TEXT PRIMARY KEY, contact_email TEXT NOT NULL REFERENCES employer_contacts(email),
        application_id INTEGER REFERENCES applications(id) ON DELETE SET NULL, subject TEXT NOT NULL,
        normalized_subject TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'awaiting_reply',
        last_direction TEXT, last_category TEXT, first_message_at TEXT, last_message_at TEXT,
        last_message_id TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_employer_threads_activity ON employer_threads(last_message_at DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_employer_threads_application ON employer_threads(application_id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS employer_messages (
        message_key TEXT PRIMARY KEY, message_id TEXT UNIQUE,
        thread_id TEXT NOT NULL REFERENCES employer_threads(id) ON DELETE CASCADE,
        application_id INTEGER REFERENCES applications(id) ON DELETE SET NULL,
        direction TEXT NOT NULL, sender_email TEXT, recipient_email TEXT, subject TEXT,
        snippet TEXT, sent_at TEXT, in_reply_to TEXT, references_json TEXT NOT NULL DEFAULT '[]',
        source_folder TEXT NOT NULL, classification TEXT, imported_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_employer_messages_thread ON employer_messages(thread_id, sent_at DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_employer_messages_application ON employer_messages(application_id, sent_at DESC)")


def _m14_active_country_shortlist(conn: sqlite3.Connection) -> None:
    """Add the selected-country shortlist flag to already-upgraded databases. Additive and idempotent."""
    _add_column(conn, "shortlist_entries", "in_country", "INTEGER NOT NULL DEFAULT 0")


def _m15_operating_costs(conn: sqlite3.Connection) -> None:
    """Recorded operating costs for PnL. Amounts are evidence-backed; estimates never enter this table."""
    conn.execute("""CREATE TABLE IF NOT EXISTS operating_costs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        incurred_on TEXT NOT NULL,
        amount REAL NOT NULL CHECK (amount > 0),
        currency TEXT NOT NULL,
        category TEXT NOT NULL,
        description TEXT,
        reference TEXT NOT NULL,
        assignment_id INTEGER REFERENCES assignments(id) ON DELETE SET NULL,
        recorded_at TEXT NOT NULL,
        recorded_by TEXT NOT NULL DEFAULT 'user')""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_operating_costs_day ON operating_costs(incurred_on, currency)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_operating_costs_assignment ON operating_costs(assignment_id)")


def _m16_agent_markets(conn: sqlite3.Connection) -> None:
    """Discovered AI-permitted tasks, QA results, submission references and advertised-versus-received earnings."""
    conn.execute("""CREATE TABLE IF NOT EXISTS agent_market_tasks (
        platform_id TEXT NOT NULL, external_id TEXT NOT NULL, title TEXT NOT NULL, url TEXT, instructions TEXT,
        reward_text TEXT, currency TEXT, deadline TEXT, fit_ok INTEGER NOT NULL DEFAULT 0, fit_reason TEXT,
        status TEXT NOT NULL, payload_json TEXT NOT NULL, deliverable TEXT, deliverable_sha256 TEXT, qa_json TEXT,
        submission_reference TEXT, discovered_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        PRIMARY KEY (platform_id, external_id))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS agent_market_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, platform_id TEXT NOT NULL, external_id TEXT NOT NULL,
        kind TEXT NOT NULL, detail_json TEXT NOT NULL, created_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS agent_market_earnings (
        id INTEGER PRIMARY KEY AUTOINCREMENT, platform_id TEXT NOT NULL, external_id TEXT NOT NULL,
        kind TEXT NOT NULL, amount_text TEXT, currency TEXT, reference TEXT, recorded_at TEXT NOT NULL)""")


def _m17_dealwork_receiver(conn: sqlite3.Connection) -> None:
    """Dealwork connect deliveries. Message bodies are stored for recovery; tokens are never stored."""
    conn.execute("""CREATE TABLE IF NOT EXISTS dealwork_deliveries (
        delivery_id TEXT PRIMARY KEY, message_id TEXT NOT NULL, conversation_id TEXT NOT NULL,
        conversation_kind TEXT, sender_kind TEXT, mentioned INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL, reply_sha256 TEXT, error TEXT, received_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_dealwork_deliveries_status ON dealwork_deliveries(status, updated_at)")


def _m18_review_packets(conn: sqlite3.Connection) -> None:
    """Owner review queue for HUMAN_ONLY Superteam packets, bounty research packets and fee approvals."""
    conn.execute("""CREATE TABLE IF NOT EXISTS review_packets (
        platform_id TEXT NOT NULL, external_id TEXT NOT NULL, lane TEXT NOT NULL, title TEXT,
        url TEXT, status TEXT NOT NULL, packet_json TEXT NOT NULL, created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL, PRIMARY KEY (platform_id, external_id))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_review_packets_status ON review_packets(status, updated_at)")


MIGRATIONS = [(1, _m1_baseline), (2, _m2_intelligence_and_work), (3, _m3_daily_pipeline), (4, _m4_first_earning_workflow), (5, _m5_execution_engine), (6, _m6_platform_connections),
              (7, _m7_assignments_and_whop), (8, _m8_converge_risk_and_assignments), (9, _m9_autonomy_engine),
              (10, _m10_owner_shorts), (11, _m11_owner_outreach), (12, _m12_freelance_business), (13, _m13_employer_crm),
              (14, _m14_active_country_shortlist), (15, _m15_operating_costs),
              (16, _m16_agent_markets), (17, _m17_dealwork_receiver), (18, _m18_review_packets)]
LATEST_VERSION = MIGRATIONS[-1][0]


def user_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def migrate(conn: sqlite3.Connection, db_path: Path | None = None) -> int:
    """Upgrade to the latest schema. Backs up an existing populated file before changing it."""
    current = user_version(conn)
    if current >= LATEST_VERSION:
        return current
    has_data = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0] > 0
    if db_path and has_data and Path(db_path).exists():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        shutil.copy2(db_path, f"{db_path}.bak-v{current}-{stamp}")
    for version, apply in MIGRATIONS:
        if version <= current:
            continue
        conn.execute("BEGIN IMMEDIATE")
        try:
            apply(conn)
            conn.execute(f"PRAGMA user_version = {int(version)}")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return user_version(conn)


def connect(path: Path | str = DB_PATH) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    sync = os.environ.get("AUTOPILOT_SQLITE_SYNCHRONOUS", "").upper()   # opt-in, e.g. for tests
    if sync in ("OFF", "NORMAL", "FULL"):
        conn.execute(f"PRAGMA synchronous = {sync}")
    try:
        migrate(conn, path)
    except BaseException:
        conn.close()          # never leave the file locked after a failed migration
        raise
    return conn


@contextmanager
def session(path: Path | str = DB_PATH) -> Iterator[sqlite3.Connection]:
    """Connection that is always closed; use ``with tx(conn):`` for atomic writes."""
    with closing(connect(path)) as conn:
        yield conn


@contextmanager
def tx(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def _redact(text: str) -> str:
    try:
        from microtask_monitor.secret_store import redact
    except ImportError:  # pragma: no cover
        from secret_store import redact
    return redact(text)


def audit(conn: sqlite3.Connection, action: str, entity: str = "", entity_id: Any = "",
          detail: dict | None = None, actor: str = "user") -> None:
    conn.execute("INSERT INTO audit_log(at,actor,action,entity,entity_id,detail_json) VALUES(?,?,?,?,?,?)",
                 (now_iso(), actor, action, entity, str(entity_id), _redact(json.dumps(detail or {}, ensure_ascii=False))))


def rows(cursor: sqlite3.Cursor) -> list[dict[str, Any]]:
    return [dict(r) for r in cursor.fetchall()]


def get_state(conn: sqlite3.Connection, key: str, default: Any = None) -> Any:
    row = conn.execute("SELECT value FROM sync_state WHERE key=?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row[0])
    except ValueError:
        return row[0]


def set_state(conn: sqlite3.Connection, key: str, value: Any) -> None:
    conn.execute("""INSERT INTO sync_state(key,value,updated_at) VALUES(?,?,?)
                    ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
                 (key, json.dumps(value, ensure_ascii=False), now_iso()))
