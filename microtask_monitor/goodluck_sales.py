"""Goodluck Tech Store: dedicated B2B booking-automation sales lane."""
from __future__ import annotations
import email
import hashlib
import imaplib
import json
import logging
import re
import smtplib
import ssl
import time
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, make_msgid, parseaddr
from pathlib import Path
from zoneinfo import ZoneInfo

try:
    from microtask_monitor import db, secret_store
except ImportError:
    import db, secret_store

LOG = logging.getLogger("microtask_autopilot.goodluck_sales")
DATA = db.DATA_DIR / "goodluck_sales"
CONFIG = DATA / "config.json"
IMPORT_FILE = DATA / "prospects.jsonl"
OSM_IMPORT_FILE = DATA / "osm_prospects.jsonl"
TZ = ZoneInfo("Africa/Nairobi")
OPT_OUT = re.compile(r"\b(no thanks|no thank you|unsubscribe|stop emailing|stop contacting|remove me|do not contact|don't contact|opt.?out)\b", re.I)
BOUNCE = re.compile(r"\b(undeliverable|delivery status notification|delivery failed|mail delivery subsystem|address not found|user unknown)\b", re.I)
EMAIL_RE = re.compile(r"^[A-Z0-9.!#$%&'*+/=?^_{|}~-]+@[A-Z0-9](?:[A-Z0-9-]{0,61}[A-Z0-9])?(?:\.[A-Z0-9](?:[A-Z0-9-]{0,61}[A-Z0-9])?)+$", re.I)

def config():
    DATA.mkdir(parents=True, exist_ok=True)
    cfg = {
        "enabled": True, "dry_run": True, "sender_name": "Goodluck Tech Store", "sender_email": "goodluck@astrotobby.site",
        "smtp_host": "smtp.zoho.com", "smtp_port": 587, "smtp_credential_platform_id": "owner_zoho",
        "smtp_credential_name": "app_password", "archive_bcc": "chanzeratobias@gmail.com",
        "imap_host": "imap.gmail.com", "imap_port": 993, "imap_folder": "INBOX",
        "imap_address": "chanzeratobias@gmail.com", "imap_credential_platform_id": "owner_gmail",
        "imap_credential_name": "app_password", "daily_cap": 2, "min_gap_seconds": 90,
        "followup_days": 4, "followups_enabled": False, "demo_url": "https://goodluck-spa-booking-demo.vercel.app/",
        "postal_address": "P.O. Box 12-80100, Mombasa, Kenya", "max_import_lines": 1000,
        "public_lead_discovery_enabled": True, "public_lead_discovery_interval_hours": 24,
        "public_lead_discovery_max_results": 60, "public_lead_discovery_max_site_checks": 8,
        "public_lead_discovery_retry_hours": 6,
        "public_lead_discovery_countries": ["United Kingdom", "United States"]
    }
    if CONFIG.exists():
        user = json.loads(CONFIG.read_text(encoding="utf-8"))
        if not isinstance(user, dict):
            raise ValueError("Goodluck sales config must be a JSON object")
        cfg.update(user)
    if cfg["sender_email"].lower() != "goodluck@astrotobby.site":
        raise ValueError("Approved Goodluck sender changed; refusing to send.")
    if cfg["demo_url"] != "https://goodluck-spa-booking-demo.vercel.app/":
        raise ValueError("Approved independent demo URL changed; refusing to send.")
    return cfg

def setup(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS goodluck_sales_prospects(
      id INTEGER PRIMARY KEY AUTOINCREMENT, dedupe_key TEXT NOT NULL UNIQUE,
      business_name TEXT NOT NULL, country TEXT NOT NULL, subscriber_type TEXT NOT NULL,
      category TEXT NOT NULL, website TEXT NOT NULL, source_url TEXT NOT NULL,
      public_email TEXT NOT NULL, evidence TEXT NOT NULL, opportunity TEXT NOT NULL,
      offer TEXT NOT NULL, price_usd REAL NOT NULL CHECK(price_usd BETWEEN 20 AND 100),
      status TEXT NOT NULL DEFAULT 'qualified', first_contacted_at TEXT, last_contacted_at TEXT,
      reply_at TEXT, reply_kind TEXT, followups_sent INTEGER NOT NULL DEFAULT 0,
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_gl_prospect_status ON goodluck_sales_prospects(status,created_at);
    CREATE TABLE IF NOT EXISTS goodluck_sales_messages(
      id INTEGER PRIMARY KEY AUTOINCREMENT, prospect_id INTEGER NOT NULL,
      kind TEXT NOT NULL, idem_key TEXT NOT NULL UNIQUE, message_id TEXT NOT NULL,
      subject TEXT NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL,
      sent_at TEXT, error TEXT, created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS goodluck_sales_suppression(
      address TEXT PRIMARY KEY, reason TEXT NOT NULL, source TEXT NOT NULL, created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS goodluck_sales_events(
      id INTEGER PRIMARY KEY AUTOINCREMENT, prospect_id INTEGER, event TEXT NOT NULL,
      detail TEXT, created_at TEXT NOT NULL);
    """)

def _now():
    return datetime.now(timezone.utc)

def _iso(dt=None):
    return (dt or _now()).isoformat()

def _email(value):
    return parseaddr(str(value or "").strip())[1].lower()

def _event(conn, pid, event, detail=""):
    conn.execute("INSERT INTO goodluck_sales_events(prospect_id,event,detail,created_at) VALUES(?,?,?,?)",
                 (pid, event, str(detail)[:1500], _iso()))

def _dedupe(p):
    addr = _email(p.get("public_email"))
    domain = addr.rsplit("@", 1)[-1] if "@" in addr else ""
    basis = "|".join((domain, addr, str(p.get("website","")).lower().rstrip("/")))
    return hashlib.sha256(basis.encode()).hexdigest()

def _valid(p):
    keys = ("business_name","country","subscriber_type","category","website","source_url",
            "public_email","evidence","opportunity","offer","price_usd")
    missing = [k for k in keys if p.get(k) in (None,"",[])]
    if missing:
        return False, "missing " + ",".join(missing)
    if str(p["subscriber_type"]).lower() != "corporate":
        return False, "corporate subscriber not established"
    addr = _email(p["public_email"])
    if not EMAIL_RE.match(addr):
        return False, "invalid public business email"
    legal_text = " " + re.sub(r"[^a-z0-9]+", " ", (str(p.get("business_name","")) + " " + str(p.get("evidence",""))).lower()).strip() + " "
    legal_forms = (" ltd ", " limited ", " llc ", " inc ", " incorporated ", " corp ", " corporation ",
                   " llp ", " plc ", " pty ltd ", " pte ltd ", " gmbh ", " b.v. ", " sarl ", " s.a.r.l. ",
                   " s.a. ", " s.l. ", " ab ", " as ", " oy ", " spa ", " sdn bhd ",
                   " privately held ", " private limited ", " private company ", " partnership ")
    if not any(term in legal_text for term in legal_forms):
        return False, "public evidence does not establish a registered corporate entity"
    mailbox = addr.split("@",1)[0].lower()
    if mailbox not in {"info","hello","contact","admin","office","enquiries","enquiry","bookings","booking",
                       "reception","appointments","salon","frontdesk","support","team","sales","services","mail","general"}:
        return False, "only generic public business inboxes are permitted for this campaign"
    if not str(p["website"]).startswith("https://") or not str(p["source_url"]).startswith("https://"):
        return False, "HTTPS business website/source required"
    if re.search(r"\b(no unsolicited|no marketing|no sales|no commercial email|do not solicit)\b", str(p["evidence"]), re.I):
        return False, "source says no solicitation"
    try:
        price = float(p["price_usd"])
    except (TypeError,ValueError):
        return False, "invalid price"
    if not 20 <= price <= 100:
        return False, "price outside USD 20-100"
    return True, "qualified"

def import_prospects(conn):
    stats = {"read": 0, "added": 0, "duplicate": 0, "rejected": 0}
    max_lines = max(1, min(2000, int(config().get("max_import_lines", 1000))))
    source_files = (IMPORT_FILE, OSM_IMPORT_FILE)
    source_tables = {r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('outreach_suppression','outreach_leads')"
    ).fetchall()}
    for source_file in source_files:
        if not source_file.exists():
            continue
        for line in source_file.read_text(encoding="utf-8").splitlines()[-max_lines:]:
            if not line.strip():
                continue
            stats["read"] += 1
            try:
                p = json.loads(line)
            except ValueError:
                stats["rejected"] += 1
                continue
            ok, reason = _valid(p)
            if not ok:
                stats["rejected"] += 1
                _event(conn, None, "prospect_rejected", f"{p.get('business_name', '?')}: {reason}")
                continue
            addr = _email(p["public_email"])
            if conn.execute("SELECT 1 FROM goodluck_sales_suppression WHERE lower(address)=?", (addr,)).fetchone():
                stats["duplicate"] += 1
                continue
            # Cross-check historical campaigns; existing tables must be readable or import fails closed.
            shared_duplicate = False
            for table, column in (("outreach_suppression", "email"), ("outreach_leads", "email")):
                if table in source_tables and conn.execute(
                    f"SELECT 1 FROM {table} WHERE lower({column})=? LIMIT 1", (addr,)
                ).fetchone():
                    shared_duplicate = True
                    break
            if shared_duplicate:
                stats["duplicate"] += 1
                continue
            key = _dedupe(p)
            if conn.execute("SELECT 1 FROM goodluck_sales_prospects WHERE dedupe_key=?", (key,)).fetchone():
                stats["duplicate"] += 1
                continue
            now = _iso()
            conn.execute("""INSERT INTO goodluck_sales_prospects(dedupe_key,business_name,country,subscriber_type,category,
              website,source_url,public_email,evidence,opportunity,offer,price_usd,status,created_at,updated_at)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (key, str(p["business_name"])[:160], str(p["country"])[:60], str(p["subscriber_type"]),
               str(p["category"])[:80], str(p["website"]), str(p["source_url"]), addr,
               str(p["evidence"])[:1400], str(p["opportunity"])[:1000], str(p["offer"])[:1000],
               float(p["price_usd"]), "qualified", now, now))
            pid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            _event(conn, pid, "qualified", str(p["source_url"]))
            stats["added"] += 1
    conn.commit()
    return stats


class SendError(RuntimeError):
    def __init__(self, phase, cause):
        super().__init__(f"{phase}: {type(cause).__name__}: {cause}")
        self.phase = phase

def _make_body(p, cfg, followup=False):
    if followup:
        subject = f"Re: a small booking-workflow idea for {p['business_name']}"
        body = (
            "Hello,\n\n"
            "Just following up once on my note below. I thought the enquiry-to-booking handoff could be a small, "
            "practical way to reduce manual follow-up while keeping your current booking tools in place.\n\n"
            "Would a short outline mapped to your existing process be useful? No problem if it is not a priority.\n\n"
        )
    else:
        subject = f"A small booking-workflow idea for {p['business_name']}"
        body = (
            "Hello,\n\n"
            f"I came across {p['business_name']}'s website and noticed this: {p['evidence']}\n\n"
            f"{p['opportunity']}\n\n"
            "Goodluck Tech Store builds lightweight booking and customer-follow-up automations for service businesses. "
            f"{p['offer']}\n\n"
            f"A separate working example is here: {cfg['demo_url']}\n\n"
            f"For this focused starter workflow, the indicative setup price is USD {float(p['price_usd']):.0f}. "
            "We would agree the exact scope and existing software connections before any work begins.\n\n"
            "Would it be useful if I sent a short plan based on your current booking process?\n\n"
        )
    body += (
        "Regards,\n"
        "Tobias\n"
        f"{cfg['sender_name']}\n"
        f"{cfg['sender_email']}\n"
        f"{cfg['postal_address']}\n\n"
        "This is a business-to-business introduction to your published business contact address. "
        "If this is not relevant, reply 'no thanks' and I will not contact you again."
    )
    return subject, body

def _smtp_send(cfg, store, recipient, subject, body, message_id):
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((cfg["sender_name"], cfg["sender_email"]))
    msg["To"] = recipient
    msg["Reply-To"] = cfg["sender_email"]
    msg["Message-ID"] = message_id
    msg["X-Goodluck-Campaign"] = "GOODLUCK_B2B_BOOKING"
    msg.set_content(body)
    password = store.get(cfg["smtp_credential_platform_id"], cfg["smtp_credential_name"])
    if not password:
        raise SendError("preflight", RuntimeError("Zoho SMTP credential missing"))
    phase = "connecting"
    try:
        with smtplib.SMTP(cfg["smtp_host"], int(cfg["smtp_port"]), timeout=25) as smtp:
            smtp.ehlo()
            smtp.starttls(context=ssl.create_default_context())
            smtp.ehlo()
            phase = "authenticating"
            smtp.login(cfg["sender_email"], password)
            phase = "transmitting"
            targets = [recipient]
            archive = _email(cfg.get("archive_bcc", ""))
            if archive and archive not in targets:
                targets.append(archive)
            refused = smtp.send_message(msg, from_addr=cfg["sender_email"], to_addrs=targets)
            if recipient in refused:
                raise smtplib.SMTPRecipientsRefused({recipient: refused[recipient]})
            if archive and archive in refused:
                LOG.warning("Gmail archive BCC was refused; prospect delivery was accepted for %s", recipient)
    except SendError:
        raise
    except Exception as exc:
        raise SendError(phase, exc) from exc

def _send_one(conn, cfg, store, p, kind):
    subject, body = _make_body(p, cfg, followup=(kind == "followup"))
    if cfg.get("dry_run", True):
        return {"business": p["business_name"], "status": "dry_run",
                "recipient": p["public_email"], "subject": subject}
    idem = hashlib.sha256(f"{p['id']}|{kind}".encode()).hexdigest()
    existing = conn.execute("SELECT * FROM goodluck_sales_messages WHERE idem_key=?", (idem,)).fetchone()
    if existing and existing["status"] in ("sent", "send_unknown", "transmitting"):
        return {"business": p["business_name"], "status": existing["status"], "message_id": existing["message_id"]}
    msgid = make_msgid(domain="astrotobby.site")
    now = _iso()
    if existing:
        conn.execute("UPDATE goodluck_sales_messages SET message_id=?,subject=?,body=?,status='transmitting',error=NULL,created_at=? WHERE id=?",
                     (msgid, subject, body, now, existing["id"]))
        mid = existing["id"]
    else:
        conn.execute("""INSERT INTO goodluck_sales_messages(prospect_id,kind,idem_key,message_id,subject,body,status,created_at)
                        VALUES(?,?,?,?,?,?,?,?)""",
                     (p["id"], kind, idem, msgid, subject, body, "transmitting", now))
        mid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.commit()
    try:
        _smtp_send(cfg, store, p["public_email"], subject, body, msgid)
    except SendError as exc:
        status = "preflight_failed" if exc.phase in ("preflight", "connecting", "authenticating") else "send_unknown"
        conn.execute("UPDATE goodluck_sales_messages SET status=?,error=? WHERE id=?",
                     (status, str(exc)[:500], mid))
        if status == "send_unknown":
            conn.execute("UPDATE goodluck_sales_prospects SET status='send_unknown',updated_at=? WHERE id=?", (_iso(), p["id"]))
        _event(conn, p["id"], status, str(exc)[:450])
        conn.commit()
        return {"business": p["business_name"], "status": status, "error": str(exc)[:180]}
    now = _iso()
    conn.execute("UPDATE goodluck_sales_messages SET status='sent',sent_at=?,error=NULL WHERE id=?", (now, mid))
    if kind == "initial":
        conn.execute("UPDATE goodluck_sales_prospects SET status='sent',first_contacted_at=?,last_contacted_at=?,updated_at=? WHERE id=?",
                     (now, now, now, p["id"]))
    else:
        conn.execute("UPDATE goodluck_sales_prospects SET status='followup_sent',last_contacted_at=?,followups_sent=followups_sent+1,updated_at=? WHERE id=?",
                     (now, now, p["id"]))
    _event(conn, p["id"], kind + "_sent", "Message-ID: " + msgid)
    conn.commit()
    return {"business": p["business_name"], "status": "sent", "message_id": msgid, "subject": subject}

def _body_text(msg):
    parts = []
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and not part.get_filename():
                try:
                    parts.append(part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace"))
                except Exception:
                    pass
    else:
        try:
            parts.append(msg.get_payload(decode=True).decode(msg.get_content_charset() or "utf-8", "replace"))
        except Exception:
            pass
    return "\n".join(parts)

def _sync_replies(conn, cfg, store):
    stats = {"replies":0, "opt_outs":0, "bounces":0, "errors":0}
    pending = conn.execute("SELECT id,public_email,business_name,status FROM goodluck_sales_prospects WHERE status IN ('sent','followup_sent')").fetchall()
    if not pending:
        return stats
    try:
        password = store.get(cfg["imap_credential_platform_id"], cfg["imap_credential_name"])
        if not password:
            raise RuntimeError("Gmail IMAP credential missing")
        im = imaplib.IMAP4_SSL(cfg["imap_host"], int(cfg["imap_port"]), ssl_context=ssl.create_default_context(), timeout=25)
        try:
            im.login(cfg["imap_address"], password)
            typ, _ = im.select(cfg["imap_folder"], readonly=True)
            if typ != "OK":
                raise RuntimeError("Could not select Gmail inbox read-only")
            since = (_now() - timedelta(days=60)).strftime("%d-%b-%Y")
            by_email = {_email(x["public_email"]): dict(x) for x in pending}
            # Search only for the currently active prospect senders and delivery agents.
            # This avoids fetching hundreds of unrelated archive messages every 30-minute cycle.
            nums_set = set()
            for sender in list(by_email) + ["mailer-daemon", "postmaster"]:
                typ, data = im.search(None, "SINCE", since, "FROM", f'"{sender}"')
                if typ == "OK" and data and data[0]:
                    nums_set.update(data[0].split())
            nums = sorted(nums_set, key=lambda value: int(value))
            for num in nums:
                typ, chunks = im.fetch(num, "(BODY.PEEK[])")
                if typ != "OK" or not chunks or not isinstance(chunks[0], tuple):
                    continue
                msg = email.message_from_bytes(chunks[0][1])
                sender = _email(msg.get("From", ""))
                subject = str(msg.get("Subject", ""))
                text = (subject + "\n" + _body_text(msg))[:12000]
                row = by_email.get(sender)
                if row:
                    if OPT_OUT.search(text):
                        conn.execute("UPDATE goodluck_sales_prospects SET status='opted_out',reply_at=?,reply_kind='opt_out',updated_at=? WHERE id=?",
                                     (_iso(), _iso(), row["id"]))
                        conn.execute("INSERT OR IGNORE INTO goodluck_sales_suppression(address,reason,source,created_at) VALUES(?,?,?,?)",
                                     (sender, "opt_out", "inbound_reply", _iso()))
                        _event(conn, row["id"], "opt_out", "Prospect requested no further contact.")
                        stats["opt_outs"] += 1
                    else:
                        conn.execute("UPDATE goodluck_sales_prospects SET status='replied',reply_at=?,reply_kind='reply',updated_at=? WHERE id=?",
                                     (_iso(), _iso(), row["id"]))
                        _event(conn, row["id"], "reply_received", "Subject: " + subject[:180])
                        stats["replies"] += 1
                elif ("mailer-daemon" in sender or "postmaster" in sender) and BOUNCE.search(text):
                    for addr in set(re.findall(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", text, re.I)):
                        addr = addr.lower()
                        hit = next((x for x in pending if _email(x["public_email"]) == addr), None)
                        if hit:
                            conn.execute("UPDATE goodluck_sales_prospects SET status='bounced',updated_at=? WHERE id=?", (_iso(), hit["id"]))
                            conn.execute("INSERT OR IGNORE INTO goodluck_sales_suppression(address,reason,source,created_at) VALUES(?,?,?,?)",
                                         (addr, "bounce", "delivery_status_notification", _iso()))
                            _event(conn, hit["id"], "bounce", "Matched delivery failure.")
                            stats["bounces"] += 1
            conn.commit()
        finally:
            try:
                im.logout()
            except Exception:
                pass
    except Exception as exc:
        stats["errors"] += 1
        _event(conn, None, "reply_sync_error", f"{type(exc).__name__}: {str(exc)[:250]}")
        conn.commit()
    return stats

def due_followups(conn, cfg: dict, now=None):
    """Return due first-contact follow-ups only when a separate explicit switch is enabled."""
    if not cfg.get("followups_enabled", False):
        return []
    now = now or _now()
    cutoff = now - timedelta(days=int(cfg.get("followup_days", 4)))
    return conn.execute(
        """SELECT * FROM goodluck_sales_prospects
           WHERE status='sent' AND followups_sent=0 AND first_contacted_at<=?
           ORDER BY first_contacted_at LIMIT 10""",
        (cutoff.isoformat(),),
    ).fetchall()


def run_cycle(conn, store=None, now=None):
    cfg = config()
    setup(conn)
    if not cfg.get("enabled"):
        return {"status":"disabled"}
    store = store or secret_store.default_store()
    now = now or _now()
    public_discovery = {"status": "disabled", "qualified": 0}
    if cfg.get("public_lead_discovery_enabled", False):
        try:
            from microtask_monitor import goodluck_discovery
            public_discovery = goodluck_discovery.discover_if_due(cfg, now=now)
        except Exception as exc:  # noqa: BLE001 - prospect discovery must not take down the sales/reply cycle
            LOG.exception("Public business discovery failed")
            public_discovery = {"status": "error", "qualified": 0,
                                "reason": f"{type(exc).__name__}: {str(exc)[:180]}"}
            _event(conn, None, "public_discovery_error", public_discovery["reason"])
    imported = import_prospects(conn)
    replies = _sync_replies(conn, cfg, store)
    local = now.astimezone(TZ)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc).isoformat()
    end = (local.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).astimezone(timezone.utc).isoformat()
    sent_today = conn.execute("SELECT COUNT(*) FROM goodluck_sales_messages WHERE kind='initial' AND status='sent' AND sent_at>=? AND sent_at<?",
                              (start, end)).fetchone()[0]
    remaining = max(0, int(cfg["daily_cap"]) - sent_today)
    initials = []
    rows = conn.execute("SELECT * FROM goodluck_sales_prospects WHERE status='qualified' ORDER BY created_at,id LIMIT ?", (remaining,)).fetchall()
    for index, row in enumerate(rows):
        addr = _email(row["public_email"])
        if conn.execute("SELECT 1 FROM goodluck_sales_suppression WHERE lower(address)=?", (addr,)).fetchone():
            conn.execute("UPDATE goodluck_sales_prospects SET status='suppressed',updated_at=? WHERE id=?", (_iso(), row["id"]))
            continue
        result = _send_one(conn, cfg, store, dict(row), "initial")
        initials.append(result)
        if not cfg.get("dry_run", True) and result.get("status") == "sent" and index + 1 < len(rows):
            time.sleep(max(0, int(cfg["min_gap_seconds"])))
    followups = []
    due = due_followups(conn, cfg, now)
    for row in due:
        if conn.execute("SELECT 1 FROM goodluck_sales_suppression WHERE lower(address)=?", (_email(row["public_email"]),)).fetchone():
            continue
        followups.append(_send_one(conn, cfg, store, dict(row), "followup"))
    counts = {r["status"]:r["n"] for r in conn.execute("SELECT status,COUNT(*) n FROM goodluck_sales_prospects GROUP BY status")}
    return {"status":"ok","public_discovery":public_discovery,"import":imported,"reply_sync":replies,"initials":initials,"followups":followups,
            "sent_today":int(sent_today)+sum(1 for x in initials if x.get("status")=="sent"),
            "daily_cap":int(cfg["daily_cap"]),"prospect_status_counts":counts,
            "note":"Replies are logged; scope, contract acceptance and project start are kept for approval."}

def health(conn):
    setup(conn)
    counts = {r["status"]:r["n"] for r in conn.execute("SELECT status,COUNT(*) n FROM goodluck_sales_prospects GROUP BY status")}
    events = conn.execute("SELECT event,detail,created_at FROM goodluck_sales_events ORDER BY id DESC LIMIT 10").fetchall()
    return {"counts":counts,"latest_events":[dict(x) for x in events]}
