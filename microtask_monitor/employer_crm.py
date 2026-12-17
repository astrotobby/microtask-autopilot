"""Read-only employer CRM sync from the owner's Gmail account.

Only job/application conversations are imported. Gmail is selected read-only and all
fetches use BODY.PEEK; this module never sends, moves, deletes, labels or marks mail read.
"""
from __future__ import annotations

import email
import hashlib
import html
import json
import re
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from email import policy as email_policy
from email.utils import getaddresses, parseaddr, parsedate_to_datetime
from typing import Any

try:
    from microtask_monitor import db, notify
    from microtask_monitor.secret_store import redact
except ImportError:  # pragma: no cover
    import db, notify
    from secret_store import redact

LOOKBACK_DAYS = 90
MAX_PER_FOLDER = 50
MAX_SNIPPET = 1400

_JOB = re.compile(r"\b(application|applied|applying|job|position|vacancy|career|interview|recruit(?:er|ment)?|hiring|role|candidate|employment|talent|assessment|offer letter)\b", re.I)
# Keep sales/prospecting mail out of the employer CRM; those belong in the separate business pipeline.
_BUSINESS_OUTREACH = re.compile(r"\b(quote requests?|photo quotes?|cleaning enquiries|site assessments?|maintenance team)\b", re.I)
_AUTOMATED_SENDER = re.compile(r"\b(no[-_. ]?reply|do[-_. ]?not[-_. ]?reply|mailer[-_. ]?daemon|notifications?)\b", re.I)
_SECURITY = re.compile(r"\b(password|passcode|one[- ]time|otp|2fa|verification code|login code|security code|bank details|bank account|passport|national id|identity document)\b", re.I)
_OPT_OUT = re.compile(r"\b(do not contact|don't contact|unsubscribe|remove me|stop emailing|no further contact)\b", re.I)
_ASSESSMENT = re.compile(r"\b(assessment|test link|coding challenge|take[- ]home|technical challenge|one[- ]way interview|screening questions)\b", re.I)
_COMMITMENT = re.compile(r"\b(salary|pay expectation|compensation|hourly rate|contract|offer letter|accept (?:the )?offer|sign (?:the )?(?:contract|agreement)|start date|notice period|work authorization|work permit|visa|relocation|references?|background check|tax form)\b", re.I)
_INTERVIEW = re.compile(r"\b(interview invitation|invite you to (?:an )?interview|would like to interview|schedule (?:an )?interview|interview availability|interview with)\b", re.I)
_REJECTION = re.compile(r"\b(unfortunately|not moving forward|not selected|unsuccessful|decided to proceed with another|filled the position|will not be progressing)\b", re.I)
_ACK = re.compile(r"\b(application received|received your application|thank you for applying|we have your application|we'll review your application|under review|application update)\b", re.I)
_PREFIX = re.compile(r"^(?:(?:re|fw|fwd)\s*:\s*)+", re.I)
_STOP_WORDS = {"application", "applied", "applying", "job", "position", "role", "career", "opportunity", "candidate", "your", "you", "our", "the", "for", "from", "with", "at", "to", "a", "an", "and", "of", "in", "update", "follow", "up", "interview"}


def normalize_subject(value: str) -> str:
    value = _PREFIX.sub("", str(value or "").strip())
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", value.lower())).strip()


def _tokens(value: str) -> set[str]:
    return {x for x in normalize_subject(value).split() if len(x) > 2 and x not in _STOP_WORDS}


def _application_match(conn, subject: str) -> int | None:
    subject_tokens = _tokens(subject)
    if not subject_tokens:
        return None
    best_id, best_score = None, 0.0
    for row in conn.execute("SELECT id, title FROM applications WHERE status NOT IN ('withdrawn') ORDER BY updated_at DESC LIMIT 500"):
        title = str(row["title"] or "")
        title_tokens = _tokens(title)
        if not title_tokens:
            continue
        overlap = len(subject_tokens & title_tokens)
        recall = overlap / len(title_tokens)
        precision = overlap / len(subject_tokens)
        score = (2 * recall * precision / (recall + precision)) if recall + precision else 0.0
        if normalize_subject(title) and normalize_subject(title) in normalize_subject(subject):
            score = max(score, 0.92)
        elif overlap >= 2 and recall >= 0.66:
            score = max(score, 0.72)
        if score > best_score:
            best_id, best_score = int(row["id"]), score
    return best_id if best_score >= 0.70 else None


def _body(msg: email.message.Message) -> str:
    part = msg.get_body(preferencelist=("plain", "html")) if hasattr(msg, "get_body") else None
    if part is None:
        return ""
    try:
        body = part.get_content()
    except (LookupError, UnicodeError, AttributeError):
        return ""
    if part.get_content_type() == "text/html":
        body = re.sub(r"(?is)<(script|style).*?</\1>", " ", body)
        body = html.unescape(re.sub(r"<[^>]+>", " ", body))
    return re.sub(r"[ \t]+", " ", str(body)).strip()[:12000]


def _snippet(subject: str, body: str) -> str:
    if _SECURITY.search(subject + "\n" + body):
        return "[Sensitive security or identity content — open the original message in Gmail.]"
    text = re.sub(r"https?://\S+", "[link]", body)
    text = re.sub(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b", "[email]", text)
    text = re.sub(r"\b\d{6,}\b", "[number]", text)
    text = re.sub(r"\s+", " ", text).strip()
    return (text or subject or "(no message text)")[:MAX_SNIPPET]


def classify(subject: str, body: str) -> str:
    text = subject + "\n" + body
    if _SECURITY.search(text):
        return "security_or_identity"
    if _OPT_OUT.search(text):
        return "do_not_contact"
    if _ASSESSMENT.search(text):
        return "assessment_or_interview"
    if _COMMITMENT.search(text):
        return "contract_or_compensation"
    if _REJECTION.search(text):
        return "rejection"
    if _INTERVIEW.search(text):
        return "interview"
    if _ACK.search(text):
        return "application_acknowledgement"
    return "employer_reply"


def _date(value: str, fallback: datetime) -> str:
    try:
        parsed = parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError):
        return fallback.isoformat()


def _addresses(value: str) -> list[tuple[str, str]]:
    rows = getaddresses([value or ""])
    return [(name.strip(), addr.strip().lower()) for name, addr in rows if addr and "@" in addr]


def _refs(msg: email.message.Message) -> list[str]:
    return re.findall(r"<[^<>\s]+>", str(msg.get("In-Reply-To") or "") + " " + str(msg.get("References") or ""))


def _response_number(m: Any, code: str) -> int | None:
    """Read a numeric untagged IMAP response such as UIDVALIDITY or UIDNEXT."""
    try:
        _, values = m.response(code)
    except (AttributeError, TypeError, ValueError):
        return None
    for value in values or []:
        raw = value.decode("ascii", errors="ignore") if isinstance(value, bytes) else str(value)
        match = re.search(r"\d+", raw)
        if match:
            return int(match.group(0))
    return None


def _fetch_folder(m: Any, folder: str, since: str, limit: int,
                  cursor: dict[str, Any] | None = None) -> tuple[list[bytes], dict[str, Any]]:
    """Fetch a bounded initial 90-day backfill, then only UIDs newer than the saved folder cursor.

    UIDVALIDITY changes invalidate the old cursor and trigger a fresh bounded backfill. Fetches always use
    BODY.PEEK, and the caller persists the returned cursor only after both folders and the CRM import succeed.
    """
    if limit < 1:
        raise ValueError("The IMAP fetch limit must be at least one")
    typ, _ = m.select(folder, readonly=True)
    if typ != "OK":
        raise RuntimeError(f"Could not select Gmail folder {folder!r} read-only")
    uidvalidity = _response_number(m, "UIDVALIDITY")
    uidnext = _response_number(m, "UIDNEXT")
    if uidvalidity is None or uidnext is None:
        raise RuntimeError(f"Gmail did not return UIDVALIDITY/UIDNEXT for {folder!r}; cursor was not advanced")

    same_mailbox = bool(cursor and str(cursor.get("uidvalidity")) == str(uidvalidity) and "last_uid" in cursor)
    last_uid = int(cursor.get("last_uid") or 0) if same_mailbox else 0
    if same_mailbox and last_uid >= uidnext - 1:
        # Avoid an inverted IMAP UID range (e.g. 101:100), which some servers interpret as 100:101.
        values = []
    else:
        criteria = ("UID", f"{last_uid + 1}:{uidnext - 1}") if same_mailbox else ("SINCE", since)
        typ, data = m.uid("search", None, *criteria)
        if typ != "OK":
            raise RuntimeError(f"Gmail UID SEARCH failed for {folder!r}")
        values = data[0].split() if data and data[0] else []
    # During bootstrap, retain the newest 50 messages like the original backfill. During catch-up,
    # take the oldest first so a burst larger than the limit is drained over subsequent runs.
    selected = values[:limit] if same_mailbox else values[-limit:]
    out: list[bytes] = []
    for start in range(0, len(selected), 20):
        group = b",".join(selected[start:start + 20])
        typ, parts = m.uid("fetch", group.decode("ascii"), "(BODY.PEEK[])")
        if typ != "OK":
            raise RuntimeError(f"Gmail UID FETCH failed for {folder!r}")
        for part in parts or []:
            if isinstance(part, tuple) and len(part) > 1 and isinstance(part[1], bytes):
                out.append(part[1])
    newest = max((int(uid) for uid in selected), default=last_uid)
    if not selected:
        newest = max(last_uid, uidnext - 1)
    return out, {"uidvalidity": str(uidvalidity), "last_uid": str(newest)}


def _parse(raw: bytes, folder: str, own: str, now: datetime) -> dict[str, Any] | None:
    if not raw or len(raw) > 2_000_000:
        return None
    msg = email.message_from_bytes(raw, policy=email_policy.default)
    sender_name, sender_email = parseaddr(str(msg.get("From") or ""))
    sender_email = sender_email.strip().lower()
    recipients = _addresses(str(msg.get("To") or "") + ", " + str(msg.get("Cc") or ""))
    direction = "outbound" if sender_email == own else "inbound"
    contact_name, contact_email = (sender_name, sender_email) if direction == "inbound" else next(
        ((name, addr) for name, addr in recipients if addr != own), ("", ""))
    if not contact_email or contact_email == own or contact_email.endswith("@localhost"):
        return None
    subject = re.sub(r"\s+", " ", str(msg.get("Subject") or "")).strip()[:300]
    body = _body(msg)
    mid = str(msg.get("Message-ID") or "").strip()
    key = mid or "sha256:" + hashlib.sha256(raw).hexdigest()
    refs = _refs(msg)
    return {"key": key, "message_id": mid or None, "sender_name": sender_name, "sender_email": sender_email,
            "contact_name": contact_name, "contact_email": contact_email, "direction": direction, "subject": subject,
            "body": body, "snippet": _snippet(subject, body), "date": _date(str(msg.get("Date") or ""), now),
            "refs": refs, "in_reply_to": str(msg.get("In-Reply-To") or "").strip() or None,
            "folder": folder, "automated": bool(_AUTOMATED_SENDER.search(sender_email)),
            "bulk": bool(msg.get("List-Unsubscribe") or msg.get("List-Id") or msg.get("List-Post")
                         or str(msg.get("Precedence") or "").strip().lower() in {"bulk", "list", "junk"}
                         or (str(msg.get("Auto-Submitted") or "").strip().lower() not in {"", "no"}))}


def sync_messages(conn, sent_raw: list[bytes], inbox_raw: list[bytes], own_address: str,
                  now: datetime | None = None) -> dict[str, int]:
    """Import already-fetched messages into the CRM; deterministic and safe to re-run."""
    now = now or datetime.now(timezone.utc)
    own = (own_address or "").strip().lower()
    parsed = []
    for folder, batch in (("sent", sent_raw), ("inbox", inbox_raw)):
        for raw in batch:
            item = _parse(raw, folder, own, now)
            if item:
                parsed.append(item)
    parsed.sort(key=lambda x: x["date"])
    stats = {"scanned": len(sent_raw) + len(inbox_raw), "imported": 0, "duplicates": 0, "ignored": 0,
             "contacts_created": 0, "threads_created": 0, "applications_updated": 0, "inbound_replies": 0}
    app_cache = {int(r["id"]): dict(r) for r in conn.execute("SELECT id,title,status FROM applications")}
    for item in parsed:
        if conn.execute("SELECT 1 FROM employer_messages WHERE message_key=?", (item["key"],)).fetchone():
            stats["duplicates"] += 1
            continue
        app_id = _application_match(conn, item["subject"])
        ref_thread = None
        for ref in item["refs"]:
            row = conn.execute("SELECT thread_id FROM employer_messages WHERE message_id=?", (ref,)).fetchone()
            if row:
                ref_thread = row["thread_id"]
                break
        norm = normalize_subject(item["subject"])
        prior = None
        if not ref_thread and norm:
            prior = conn.execute("SELECT id, application_id FROM employer_threads WHERE contact_email=? AND normalized_subject=? ORDER BY last_message_at DESC LIMIT 1",
                                 (item["contact_email"], norm)).fetchone()
        thread_id = ref_thread or (prior["id"] if prior else "thr-" + hashlib.sha256(
            (item["contact_email"] + "\n" + (norm or item["key"])).encode("utf-8")).hexdigest()[:24])
        existing_thread = conn.execute("SELECT application_id FROM employer_threads WHERE id=?", (thread_id,)).fetchone()
        if existing_thread and existing_thread["application_id"]:
            app_id = existing_thread["application_id"]
        relevant = bool(ref_thread or prior or app_id or _JOB.search(item["subject"] + "\n" + item["body"]))
        if _BUSINESS_OUTREACH.search(item["subject"]) and not (ref_thread or prior or app_id):
            stats["ignored"] += 1
            continue
        # Mailing-list digests and bulk newsletters are not employer conversations.
        # Keep one only when it is already linked to a real application thread.
        if item.get("bulk") and not (ref_thread or prior or app_id):
            stats["ignored"] += 1
            continue
        if not relevant or (item["automated"] and not ref_thread and not prior and not app_id):
            stats["ignored"] += 1
            continue
        contact = conn.execute("SELECT email FROM employer_contacts WHERE email=?", (item["contact_email"],)).fetchone()
        if not contact:
            stats["contacts_created"] += 1
        stamp = item["date"]
        domain = item["contact_email"].rsplit("@", 1)[-1].lower()
        display = (item["contact_name"] or "").strip()[:160] or None
        conn.execute("""INSERT INTO employer_contacts(email,display_name,domain,first_seen_at,last_seen_at,last_message_at,message_count,created_at,updated_at)
                        VALUES(?,?,?,?,?,?,1,?,?)
                        ON CONFLICT(email) DO UPDATE SET
                        display_name=COALESCE(NULLIF(excluded.display_name,''),employer_contacts.display_name),
                        last_seen_at=excluded.last_seen_at,last_message_at=excluded.last_message_at,
                        message_count=employer_contacts.message_count+1,updated_at=excluded.updated_at""",
                     (item["contact_email"], display, domain, stamp, stamp, stamp, now.isoformat(), now.isoformat()))
        classification = classify(item["subject"], item["body"]) if item["direction"] == "inbound" else "application_sent"
        status = "awaiting_reply" if item["direction"] == "outbound" else (
            "do_not_contact" if classification == "do_not_contact" else
            "needs_action" if classification in {"security_or_identity", "assessment_or_interview", "contract_or_compensation", "employer_reply"} else "replied")
        if classification == "do_not_contact" and item["direction"] == "inbound":
            conn.execute("UPDATE employer_contacts SET do_not_contact=1,updated_at=? WHERE email=?", (now.isoformat(), item["contact_email"]))
        thread = conn.execute("SELECT id FROM employer_threads WHERE id=?", (thread_id,)).fetchone()
        if not thread:
            stats["threads_created"] += 1
            conn.execute("""INSERT INTO employer_threads(id,contact_email,application_id,subject,normalized_subject,status,last_direction,last_category,
                            first_message_at,last_message_at,last_message_id,created_at,updated_at)
                            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                         (thread_id, item["contact_email"], app_id, item["subject"] or "(no subject)", norm, status,
                          item["direction"], classification, stamp, stamp, item["message_id"] or item["key"],
                          now.isoformat(), now.isoformat()))
        else:
            conn.execute("""UPDATE employer_threads SET application_id=COALESCE(application_id,?),
                            subject=CASE WHEN ?<>'' THEN ? ELSE subject END,status=?,last_direction=?,last_category=?,
                            first_message_at=CASE WHEN first_message_at IS NULL OR first_message_at>? THEN ? ELSE first_message_at END,
                            last_message_at=CASE WHEN last_message_at IS NULL OR last_message_at<=? THEN ? ELSE last_message_at END,
                            last_message_id=CASE WHEN last_message_at IS NULL OR last_message_at<=? THEN ? ELSE last_message_id END,
                            updated_at=? WHERE id=?""",
                         (app_id, item["subject"], item["subject"], status, item["direction"], classification,
                          stamp, stamp, stamp, stamp, stamp, item["message_id"] or item["key"], now.isoformat(), thread_id))
        conn.execute("""INSERT INTO employer_messages(message_key,message_id,thread_id,application_id,direction,sender_email,recipient_email,
                        subject,snippet,sent_at,in_reply_to,references_json,source_folder,classification,imported_at)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                     (item["key"], item["message_id"], thread_id, app_id, item["direction"], item["sender_email"],
                      item["contact_email"] if item["direction"] == "outbound" else own, item["subject"], item["snippet"],
                      stamp, item["in_reply_to"], json.dumps(item["refs"]), item["folder"], classification, now.isoformat()))
        if item["message_id"]:
            # The message-ID map enables later replies that quote any message in the same thread to rejoin it.
            pass
        stats["imported"] += 1
        if item["direction"] == "inbound":
            stats["inbound_replies"] += 1
            app = app_cache.get(int(app_id)) if app_id else None
            if app:
                old_status = app["status"]
                new_status = old_status
                if classification == "rejection" and old_status in {"submitted", "interview"}:
                    new_status = "rejected"
                elif classification == "interview" and old_status == "submitted":
                    new_status = "interview"
                conn.execute("UPDATE applications SET status=?,response_at=?,response_text=?,updated_at=? WHERE id=?",
                             (new_status, stamp, item["snippet"][:2000], now.isoformat(), app_id))
                if new_status != old_status:
                    app_cache[int(app_id)]["status"] = new_status
                    stats["applications_updated"] += 1
            severity = "urgent" if classification in {"security_or_identity", "assessment_or_interview", "contract_or_compensation", "employer_reply"} else "info"
            title = ("Employer reply needs your review: " if severity == "urgent" else "Employer replied: ") + (item["subject"] or "Application thread")[:100]
            detail = f"Contact: {redact(item['contact_email'])}. Type: {classification.replace('_', ' ')}. Open the original message in Gmail to review it."
            notify.create(conn, "application_response", title, detail, severity=severity,
                          key="employer-crm:" + hashlib.sha256(item["key"].encode()).hexdigest()[:24])
    conn.execute("INSERT INTO sync_state(key,value,updated_at) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
                 ("employer_crm_sync_health", json.dumps({"last_sync_at": now.isoformat(), "status": "ok", **stats}), now.isoformat()))
    return stats


def sync_mailbox(conn, mailer: Any, now: datetime | None = None) -> dict[str, Any]:
    """Read recent Inbox and Sent Mail, then use UID checkpoints to fetch only future arrivals."""
    now = now or datetime.now(timezone.utc)
    m = mailer._imap()
    old_cursor = db.get_state(conn, "employer_crm_uid_cursor", {}) or {}
    try:
        since = (now - timedelta(days=LOOKBACK_DAYS)).strftime("%d-%b-%Y")
        sent, sent_cursor = _fetch_folder(m, '"[Gmail]/Sent Mail"', since, MAX_PER_FOLDER, old_cursor.get("sent"))
        inbox, inbox_cursor = _fetch_folder(m, "INBOX", since, MAX_PER_FOLDER, old_cursor.get("inbox"))
    finally:
        try:
            m.logout()
        except Exception:  # noqa: BLE001
            pass

    # Advance both folder cursors only after the complete import succeeds. If Inbox fails after
    # Sent Mail was fetched, the next pass re-reads Sent (deduplicated) rather than losing arrivals.
    # SMTP and IMAP can use different addresses (e.g. Zoho sender + Gmail inbox).
    # Direction detection must use the identity of the mailbox actually being synchronized.
    own_mailbox = getattr(mailer, "imap_address", None) or getattr(mailer, "address", "")
    result = sync_messages(conn, sent, inbox, own_mailbox, now)
    new_cursor = {"sent": sent_cursor, "inbox": inbox_cursor, "updated_at": now.isoformat()}
    db.set_state(conn, "employer_crm_uid_cursor", new_cursor)
    health = db.get_state(conn, "employer_crm_sync_health", {}) or {}
    health.update({"incremental": bool(old_cursor), "sent_fetched": len(sent), "inbox_fetched": len(inbox),
                   "uid_checkpointed_at": now.isoformat()})
    db.set_state(conn, "employer_crm_sync_health", health)
    result.update({"sent_fetched": len(sent), "inbox_fetched": len(inbox), "incremental": bool(old_cursor)})
    return result


def view(conn) -> dict[str, Any]:
    """Compact dashboard projection of employer contacts, conversations and sync health."""
    contacts = db.rows(conn.execute("""SELECT email,display_name,domain,last_message_at,message_count,do_not_contact
                                       FROM employer_contacts ORDER BY COALESCE(last_message_at,'') DESC LIMIT 100"""))
    threads = db.rows(conn.execute("""SELECT t.id,t.contact_email,c.display_name,a.title AS application_title,t.application_id,
                                      t.subject,t.status,t.last_direction,t.last_category,t.first_message_at,t.last_message_at,
                                      t.last_message_id
                                      FROM employer_threads t JOIN employer_contacts c ON c.email=t.contact_email
                                      LEFT JOIN applications a ON a.id=t.application_id
                                      ORDER BY COALESCE(t.last_message_at,'') DESC LIMIT 100"""))
    for thread in threads:
        row = conn.execute("""SELECT direction,snippet,sent_at,classification FROM employer_messages
                              WHERE thread_id=? ORDER BY COALESCE(sent_at,'') DESC LIMIT 1""", (thread["id"],)).fetchone()
        thread["last_message"] = dict(row) if row else None
    health = db.get_state(conn, "employer_crm_sync_health", {}) or {}
    summary = {"contacts": conn.execute("SELECT COUNT(*) FROM employer_contacts").fetchone()[0],
               "conversations": conn.execute("SELECT COUNT(*) FROM employer_threads").fetchone()[0],
               "awaiting_reply": conn.execute("SELECT COUNT(*) FROM employer_threads WHERE status='awaiting_reply'").fetchone()[0],
               "needs_action": conn.execute("SELECT COUNT(*) FROM employer_threads WHERE status='needs_action'").fetchone()[0],
               "matched_applications": conn.execute("SELECT COUNT(DISTINCT application_id) FROM employer_threads WHERE application_id IS NOT NULL").fetchone()[0]}
    return {"summary": summary, "sync": health, "contacts": contacts, "threads": threads}
