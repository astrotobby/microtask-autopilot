"""The freelance business orchestrator: one scheduled cycle that does everything your rules pre-authorize, and nothing else.

Each cycle (every 30 minutes from the main scheduler, at most once per lease):
  1. discover    permitted sources at their own intervals (feeds, official APIs, listings the engine found), when online
  2. inbound     enquiry and marketplace-alert .eml files dropped in data/business_inbox, and (only if you switched on the
                 read-only Gmail monitor) emails whose subject starts with "Project enquiry"
  3. propose     prepare tailored proposals for the best new qualified leads (autonomy.prepare_proposals), capped per day
  4. deliver     refresh awarded projects; start and run them through the orchestrator under autonomy.execute_awarded_projects
  5. recurring   suggest retainers after accepted deliveries, draft the month's retainer invoices, flag overdue invoices
Everything that needs a person (submitting a mode-B proposal, accepting terms, signing, payment details, scope changes) waits.
Every step is idempotent: a restart repeats nothing that already happened.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

try:
    from microtask_monitor import biz_config as bc, biz_finance as bf, biz_leads as bl, biz_projects as bpj, biz_proposals as bp, db
except ImportError:  # pragma: no cover
    import biz_config as bc, biz_finance as bf, biz_leads as bl, biz_projects as bpj, biz_proposals as bp, db

INBOX = db.DATA_DIR / "business_inbox"
MAX_PROPOSALS_PER_DAY = 5


def inbound(conn, inbox: Path | None = None, imap: Any = None) -> dict[str, Any]:
    folder = Path(inbox or INBOX)
    seen = set(db.get_state(conn, "biz_inbox_seen", []) or [])
    import hashlib
    raws, keys = [], []
    if folder.is_dir():
        for p in sorted(folder.glob("*.eml")):
            raw = p.read_bytes()
            h = hashlib.sha256(raw).hexdigest()
            if h not in seen:
                raws.append(raw)
                keys.append(h)
    imap_error = None
    if imap is not None:
        try:
            fetched = imap()
        except Exception as exc:                                    # noqa: BLE001 - network or login problem: recorded, retried next cycle
            fetched, imap_error = [], f"{type(exc).__name__}: {str(exc)[:200]}"
        for raw in fetched:
            h = hashlib.sha256(raw).hexdigest()
            if h not in seen:
                raws.append(raw)
                keys.append(h)
    out = bl.import_email(conn, raws) if raws else {}
    with db.tx(conn):
        db.set_state(conn, "biz_inbox_seen", sorted(seen | set(keys))[-20000:])
    return {"messages": len(raws), "by_source": out, "imap_error": imap_error}


def enquiry_reader(address: str, password: str, days: int = 14, connect: Any = None,
                   host: str = "imap.gmail.com", port: int = 993, mailbox: str = "INBOX") -> Callable[[], list[bytes]]:
    """Read-only: messages in your inbox whose subject contains 'Project enquiry' (the website form's fallback). BODY.PEEK, readonly select."""
    def fetch() -> list[bytes]:
        import imaplib
        import ssl
        from datetime import datetime, timedelta, timezone
        m = (connect or (lambda: imaplib.IMAP4_SSL(host, int(port), ssl_context=ssl.create_default_context(), timeout=60)))()
        out: list[bytes] = []
        try:
            m.login(address, password)
            m.select(mailbox, readonly=True)
            since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%d-%b-%Y")
            typ, data = m.search(None, "SUBJECT", '"Project enquiry"', "SINCE", since)
            for num in (data[0].split() if typ == "OK" and data and data[0] else [])[-50:]:
                typ, parts = m.fetch(num, "(BODY.PEEK[])")
                if typ == "OK" and parts and isinstance(parts[0], tuple):
                    out.append(parts[0][1])
        finally:
            try:
                m.logout()
            except Exception:                                     # noqa: BLE001
                pass
        return out
    return fetch


def auto_propose(conn, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Prepare service proposals only for direct-client briefs, never employment/job-board listings."""
    if not cfg["autonomy"].get("prepare_proposals"):
        return []
    today = date.today().isoformat()
    done = conn.execute("SELECT COUNT(*) FROM biz_proposals WHERE substr(created_at,1,10)=?", (today,)).fetchone()[0]
    out = []
    direct_sources = {"hn_seeking_freelancer", "website_enquiry", "email_enquiry", "manual"}
    remaining = max(0, MAX_PROPOSALS_PER_DAY - done)
    if not remaining:
        return out
    # Read a wider ranked set, then retain only genuine client briefs with a usable contact.
    for lead in bl.ranked(conn, "qualified", limit=max(remaining * 20, 100)):
        if lead.get("source_id") not in direct_sources or not lead.get("contact"):
            continue
        r = bp.propose(conn, lead["id"], cfg)
        if r.get("created"):
            out.append({"lead": lead["id"], "created": r["created"], "mode": r.get("mode"), "reason": r.get("reason")})
        if len(out) >= remaining:
            break
    return out


def send_ready_proposals(conn, cfg: dict[str, Any], mailer: Any = None) -> list[dict[str, Any]]:
    """Send only client-initiated proposals or proposals whose source explicitly permits automation.

    Marketplace/application proposals in mode B are never sent here. A communication is
    recorded before SMTP transmission; an uncertain send is not retried automatically.
    """
    autonomy = cfg.get("autonomy") or {}
    inbound_enabled = bool(autonomy.get("send_inbound_proposals"))
    permitted_enabled = bool(autonomy.get("send_proposals_where_permitted"))
    if not (inbound_enabled or permitted_enabled):
        return []
    if mailer is None or not callable(getattr(mailer, "send", None)):
        return [{"sent": False, "reason": "Email transport is not configured; prepared proposals remain queued."}]
    pw_check = getattr(mailer, "_pw", None)
    if callable(pw_check):
        try:
            pw_check()
        except Exception as exc:  # noqa: BLE001 - fail before creating a send attempt
            return [{"sent": False, "reason": f"SMTP preflight failed: {type(exc).__name__}: {str(exc)[:160]}"}]

    # Existing HN client-response drafts were historically labelled mode B. Promote
    # only client-authored public requests with a supplied contact, never job-board
    # applications or general cold outreach.
    if permitted_enabled:
        rows_to_promote = conn.execute(
            """SELECT p.id proposal_id,l.id lead_id FROM biz_proposals p JOIN biz_leads l ON l.id=p.lead_id
               WHERE p.status='prepared' AND p.mode='B' AND l.source_id='hn_seeking_freelancer' ORDER BY p.id"""
        ).fetchall()
        for row in rows_to_promote:
            lead = bl.get(conn, row["lead_id"])
            mode, why = bp.mode_for(lead, cfg)
            if mode != "C":
                continue
            with db.tx(conn):
                conn.execute("UPDATE biz_proposals SET mode='C',updated_at=? WHERE id=? AND status='prepared' AND mode='B'",
                             (db.now_iso(), row["proposal_id"]))
                bc.audit(conn, "proposal.promote_public_client_reply", "proposal", row["proposal_id"],
                         {"lead": row["lead_id"]}, permission=why)

    from email.message import EmailMessage
    from email.utils import make_msgid, parseaddr
    import re

    today = datetime.now(timezone.utc).date().isoformat()
    week_cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    client_weekly_cap = max(1, min(10, int(autonomy.get("max_messages_per_client_per_week", 2))))
    sent_today = conn.execute(
        """SELECT COUNT(*) FROM biz_communications
           WHERE direction='out' AND kind='proposal' AND status IN ('sent','sending','send_unknown')
             AND substr(at,1,10)=?""", (today,)
    ).fetchone()[0]
    remaining = max(0, MAX_PROPOSALS_PER_DAY - int(sent_today))
    if not remaining:
        return []

    rows = conn.execute(
        """SELECT p.id AS proposal_id,p.mode,p.body,p.price,p.currency,p.status,
                  l.id AS lead_id,l.source_id,l.title,l.contact,l.client_id,
                  c.email AS client_email,c.do_not_contact
           FROM biz_proposals p
           JOIN biz_leads l ON l.id=p.lead_id
           LEFT JOIN biz_clients c ON c.id=l.client_id
           WHERE p.status='prepared' AND p.mode IN ('A','C')
           ORDER BY p.created_at,p.id LIMIT 100"""
    ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        if len([x for x in out if x.get("sent")]) >= remaining:
            break
        r = dict(row)
        if r["mode"] == "C":
            if r["source_id"] in {"website_enquiry", "email_enquiry"}:
                if not inbound_enabled:
                    continue
            elif r["source_id"] == "hn_seeking_freelancer":
                if not permitted_enabled:
                    continue
                try:
                    if bc.source(r["source_id"]).get("policy", {}).get("direct_email_reply") != "allowed":
                        continue
                except bc.BizError:
                    continue
            else:
                continue
        elif r["mode"] == "A":
            if not permitted_enabled:
                continue
            try:
                src = bc.source(r["source_id"])
            except bc.BizError:
                continue
            if src.get("policy", {}).get("automated_proposals") != "allowed":
                continue
        else:
            continue

        address = parseaddr(r.get("contact") or r.get("client_email") or "")[1].strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", address):
            out.append({"proposal": r["proposal_id"], "sent": False, "reason": "No valid public client email is recorded."})
            continue
        if r.get("do_not_contact"):
            continue

        # Enforce the configured rolling weekly contact cap across all outgoing message kinds.
        sent_for_client = conn.execute(
            """SELECT COUNT(*) FROM biz_communications
               WHERE direction='out' AND status IN ('sent','sending','send_unknown') AND at>=?
                 AND ((? IS NOT NULL AND client_id=?) OR (? IS NULL AND lead_id=?))""",
            (week_cutoff, r["client_id"], r["client_id"], r["client_id"], r["lead_id"]),
        ).fetchone()[0]
        if int(sent_for_client) >= client_weekly_cap:
            out.append({"proposal": r["proposal_id"], "sent": False,
                        "reason": f"Weekly client contact cap reached ({client_weekly_cap})."})
            continue

        # Honour global suppression lists shared with the other outreach lanes.
        # Missing optional tables are tolerated; query errors on an existing table fail closed.
        suppressed = False
        tables = {x["name"] for x in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('goodluck_sales_suppression','outreach_suppression')"
        ).fetchall()}
        for table, column in (("goodluck_sales_suppression", "address"), ("outreach_suppression", "email")):
            if table in tables and conn.execute(
                f"SELECT 1 FROM {table} WHERE lower({column})=? LIMIT 1", (address,)
            ).fetchone():
                suppressed = True
                break
        if suppressed:
            out.append({"proposal": r["proposal_id"], "sent": False, "reason": "Address is on a shared do-not-contact list."})
            continue

        idem = f"biz-proposal:{r['proposal_id']}"
        prior = conn.execute("SELECT status FROM biz_communications WHERE idem_key=?", (idem,)).fetchone()
        if prior:
            # 'sending' and 'send_unknown' are deliberately not retried: SMTP may have accepted the message.
            continue

        msgid = make_msgid(domain="astrotobby.site")
        subject = f"Proposal: {r['title']}"[:180]
        msg = EmailMessage()
        msg["From"] = getattr(mailer, "address", None) or getattr(mailer, "smtp_address", "")
        msg["To"] = address
        msg["Reply-To"] = getattr(mailer, "address", None) or getattr(mailer, "smtp_address", "")
        msg["Subject"] = subject
        msg["Message-ID"] = msgid
        msg["X-Microtask-Autopilot"] = "business-proposal"
        msg.set_content(r["body"])

        with db.tx(conn):
            conn.execute(
                """INSERT INTO biz_communications(client_id,lead_id,direction,kind,channel,subject,body,status,idem_key,at)
                   VALUES(?,?, 'out','proposal','email',?,?,'sending',?,?)""",
                (r["client_id"], r["lead_id"], subject, r["body"], idem, db.now_iso())
            )
        try:
            mailer.send(msg)
        except Exception as exc:  # noqa: BLE001 - transmission outcome can be ambiguous; never blindly retry
            reason = f"{type(exc).__name__}: {str(exc)[:200]}"
            with db.tx(conn):
                conn.execute("UPDATE biz_communications SET status='send_unknown',body=? WHERE idem_key=?",
                             (r["body"] + "\n\n[TRANSMISSION OUTCOME UNKNOWN: " + reason + "]", idem))
                bc.audit(conn, "proposal.send_unknown", "proposal", r["proposal_id"], {"error": reason}, actor="engine")
            out.append({"proposal": r["proposal_id"], "sent": False, "status": "send_unknown", "reason": reason})
            continue

        evidence = f"Email sent to {address}; Message-ID {msgid}"
        bp.mark_sent(conn, r["proposal_id"], evidence, by_user=False)
        with db.tx(conn):
            conn.execute("UPDATE biz_communications SET status='sent' WHERE idem_key=?", (idem,))
        out.append({"proposal": r["proposal_id"], "sent": True, "recipient": address, "message_id": msgid})
    return out


def deliver_cycle(conn, cfg: dict[str, Any], runner: Any = None, db_path: Any = None,
                 exec_dir: Any = None, mailer: Any = None) -> list[dict[str, Any]]:
    """Execute awarded direct-client work, then hand off only clean, ready packages through the chosen channel."""
    out = []
    projects = conn.execute(
        "SELECT id,status FROM biz_projects WHERE status IN ('awarded','in_progress','qa','ready_to_deliver') ORDER BY updated_at,id"
    ).fetchall()

    def handoff_if_ready(project_id: int) -> dict[str, Any] | None:
        prj = bpj._row(conn, project_id)
        autonomy = cfg.get("autonomy") or {}
        if prj["status"] != "ready_to_deliver" or prj["delivery_channel"] != "email" or not autonomy.get("deliver_by_email"):
            return None
        if mailer is None:
            return {"delivered": False, "reason": "Email delivery is enabled but the owner mailbox is not configured in this scheduler cycle."}
        return bpj.deliver(conn, project_id, mailer)

    for p in projects:
        try:
            if p["status"] == "awarded" and cfg["autonomy"].get("execute_awarded_projects"):
                bpj.start(conn, p["id"], exec_dir=exec_dir)
            current = bpj._row(conn, p["id"])
            aid = bpj._assignment(conn, p["id"])
            has_job = bool(aid and conn.execute("SELECT execution_job_id FROM assignments WHERE id=?", (aid,)).fetchone()["execution_job_id"])
            if cfg["autonomy"].get("execute_awarded_projects") and current["status"] in ("awarded", "in_progress") and not has_job:
                result = bpj.execute(conn, p["id"], runner, db_path, exec_dir)
                handoff = handoff_if_ready(p["id"]) if result.get("status") == "ready_to_deliver" else None
                out.append({"project": p["id"], "started": result.get("started"), "status": result.get("status"),
                            "reasons": result.get("reasons"), "handoff": handoff})
            elif current["status"] == "ready_to_deliver":
                handoff = handoff_if_ready(p["id"])
                out.append({"project": p["id"], "status": current["status"],
                            "handoff": handoff or {"delivered": False, "reason": "Ready for manual delivery or waiting for email delivery to be enabled."}})
            else:
                out.append({"project": p["id"], **bpj.refresh(conn, p["id"])})
        except bc.BizError as exc:
            out.append({"project": p["id"], "error": str(exc)})
        except Exception as exc:  # noqa: BLE001 - an email/transport failure is reported without retrying a possibly-sent handover
            out.append({"project": p["id"], "error": f"{type(exc).__name__}: {str(exc)[:220]}",
                        "note": "Check the communication log and the owner's Sent folder before retrying; delivery uses an idempotency key."})
    return out


def recurring(conn) -> dict[str, Any]:
    with db.tx(conn):
        overdue = conn.execute("UPDATE biz_invoices SET status='overdue' WHERE status='sent' AND due_at < date('now')").rowcount
    balance_invoices = []
    for row in conn.execute("SELECT id FROM biz_projects WHERE status='accepted' ORDER BY id").fetchall():
        try:
            invoice = bpj.ensure_balance_invoice(conn, row["id"])
            if invoice:
                balance_invoices.append(invoice["number"])
        except bc.BizError:
            # Keep the acceptance; retry invoice preparation on the next scheduled cycle.
            continue
    return {"balance_invoices": balance_invoices, "retainers_suggested": bf.suggest_retainers(conn),
            "retainer_invoices": [i["number"] for i in bf.bill_retainers(conn)], "invoices_overdue": overdue}


def tick(conn, http: Callable[[str], bytes] = bl.http_get, online: bool = True, runner: Any = None, db_path: Any = None, exec_dir: Any = None,
         imap: Any = None, mailer: Any = None) -> dict[str, Any]:
    cfg = bc.load()
    out: dict[str, Any] = {}
    out["discover"] = bl.discover(conn, http) if online else "offline: discovery skipped"
    out["inbound"] = inbound(conn, imap=imap)
    out["proposals"] = auto_propose(conn, cfg)
    out["proposal_sends"] = send_ready_proposals(conn, cfg, mailer=mailer)
    out["projects"] = deliver_cycle(conn, cfg, runner, db_path, exec_dir, mailer)
    out["recurring"] = recurring(conn)
    with db.tx(conn):
        db.set_state(conn, "biz_last_tick", {"at": db.now_iso(), "summary": {k: (len(v) if isinstance(v, (list, dict)) else v) for k, v in out.items()}})
    return out


def health(conn) -> dict[str, Any]:
    srcs = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM biz_sources")}
    return {"last_tick": db.get_state(conn, "biz_last_tick", {}) or {},
            "sources": [{**{k: s.get(k) for k in ("id", "name", "kind", "fetch", "kenya", "fees")}, "policy": s["policy"], **(srcs.get(s["id"]) or {"last_status": "never_run"})}
                        for s in bc.sources()],
            "security_events": db.rows(conn.execute("SELECT at,action,entity,entity_id,detail_json FROM biz_audit WHERE action LIKE '%refused%' OR action LIKE '%blocked%' ORDER BY id DESC LIMIT 20"))}
