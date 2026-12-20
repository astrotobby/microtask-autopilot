"""Low-volume public business discovery for Goodluck Tech Store.

One bounded Overpass query per day, then a small robots-aware homepage check.
Only corporate records with generic public inboxes and a visible booking-workflow
gap are emitted. No personal inboxes are collected.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path

try:
    from microtask_monitor import db
except ImportError:  # pragma: no cover
    import db

LOG = logging.getLogger("microtask_autopilot.goodluck_discovery")
ENDPOINT = "https://maps.vk.com/osm/tools/overpass/api/interpreter"
USER_AGENT = "GoodluckTechStoreLeadDiscovery/1.0 (+mailto:goodluck@astrotobby.site)"
TIMEOUT_SECONDS = 12
MAX_PAGE_BYTES = 600_000
MAX_ROBOTS_BYTES = 120_000
MAX_RESPONSE_BYTES = 2_500_000
DEFAULT_INTERVAL_HOURS = 24
DEFAULT_MAX_ELEMENTS = 60
DEFAULT_MAX_SITE_REVIEWS = 8
DATA = Path(db.DATA_DIR) / "goodluck_sales"
STATE_FILE = DATA / "osm_discovery_state.json"
OUTPUT_FILE = DATA / "osm_prospects.jsonl"
_LOCK = threading.Lock()

# Global-first English-language markets, rotated one market per daily query.
# Bounding boxes use Overpass order: south, west, north, east.
MARKETS = (
    {"city": "London", "country": "United Kingdom", "bbox": (51.30, -0.50, 51.70, 0.30)},
    {"city": "Toronto", "country": "Canada", "bbox": (43.58, -79.64, 43.86, -79.12)},
    {"city": "Sydney", "country": "Australia", "bbox": (-34.10, 150.70, -33.60, 151.40)},
    {"city": "Dublin", "country": "Ireland", "bbox": (53.20, -6.45, 53.45, -6.05)},
    {"city": "Melbourne", "country": "Australia", "bbox": (-38.00, 144.70, -37.50, 145.30)},
    {"city": "Auckland", "country": "New Zealand", "bbox": (-37.10, 174.50, -36.60, 175.00)},
    {"city": "Singapore", "country": "Singapore", "bbox": (1.20, 103.60, 1.48, 104.05)},
    {"city": "Cape Town", "country": "South Africa", "bbox": (-34.10, 18.20, -33.75, 18.70)},
    {"city": "New York", "country": "United States", "bbox": (40.55, -74.10, 40.92, -73.70)},
    {"city": "Vancouver", "country": "Canada", "bbox": (49.18, -123.28, 49.32, -123.00)},
)

GENERIC_MAILBOXES = {
    "info", "hello", "contact", "admin", "office", "enquiries", "enquiry",
    "bookings", "booking", "reception", "appointments", "frontdesk",
    "support", "team", "sales", "services", "mail", "general",
}
EMAIL_RX = re.compile(
    r"^[a-z0-9.!#$%&'*+/=?^_{|}~-]+@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$", re.I
)
LEGAL_RX = re.compile(
    r"\b([A-Z0-9][A-Za-z0-9&.,'’() \-/]{2,90}?\s+"
    r"(?:Limited|Ltd\.?|LLC|Inc\.?|Incorporated|Corporation|Corp\.?|"
    r"Pty\.?\s+Ltd\.?|Pte\.?\s+Ltd\.?|GmbH|Sdn\.?\s+Bhd\.?|B\.V\.|S\.A\.R\.L\.))\b",
    re.I,
)
BOOKING_RX = re.compile(
    r"\b(?:book(?:ing)?(?:\s+(?:now|online|appointment))?|appointments?|"
    r"reserve|reservation|schedule\s+(?:online|an appointment)|"
    r"fresha|vagaro|mindbody|acuity|setmore|treatwell|timely|square appointments)\b",
    re.I,
)
NO_SOLICIT_RX = re.compile(
    r"\b(?:no unsolicited|no marketing|no sales enquiries|no commercial email|do not solicit)\b",
    re.I,
)
CATEGORY_MAP = {
    "beauty": "beauty salon", "hairdresser": "hair salon",
    "nail_salon": "nail salon", "massage": "massage service",
    "spa": "spa", "dentist": "dental clinic", "clinic": "clinic",
    "physiotherapist": "physiotherapy clinic",
}


class _PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text = []
        self.links = []
        self.anchor = None
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.skip += 1
        if tag == "a":
            values = dict(attrs)
            self.anchor = [str(values.get("href") or ""), str(values.get("aria-label") or "")]

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self.skip:
            self.skip -= 1
        if tag == "a" and self.anchor is not None:
            self.links.append(" ".join(self.anchor))
            self.anchor = None

    def handle_data(self, data):
        if self.skip:
            return
        value = " ".join(str(data).split())
        if value:
            self.text.append(value)
            if self.anchor is not None:
                self.anchor.append(value)


def _utc(now=None):
    value = now or datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _read_json(path):
    if not path.exists():
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return value


def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def _generic_email(value):
    raw = str(value or "").split(";")[0].split(",")[0].strip().strip("<> ").lower()
    if not EMAIL_RX.fullmatch(raw):
        return None
    return raw if raw.split("@", 1)[0] in GENERIC_MAILBOXES else None


def _has_legal_form(value):
    return bool(LEGAL_RX.search(str(value or "")))


def _words(value):
    ignored = {"the", "and", "company", "co", "limited", "ltd", "llc", "inc", "corp"}
    return {x for x in re.findall(r"[a-z0-9]+", str(value or "").lower()) if len(x) > 1 and x not in ignored}


def _related_brand(brand, legal_name):
    a, b = _words(brand), _words(legal_name)
    return bool(a and b and a.intersection(b))


def _legal_entity(tags, page_text):
    brand = str(tags.get("name") or "").strip()
    for candidate in (tags.get("operator"), tags.get("name")):
        candidate = str(candidate or "").strip()
        if _has_legal_form(candidate) and _related_brand(brand, candidate):
            return candidate[:140]
    for match in LEGAL_RX.finditer(page_text):
        candidate = " ".join(match.group(1).split())
        if _related_brand(brand, candidate):
            return candidate[:140]
    return None


def _fetch(url, limit):
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/json,text/plain;q=0.9,*/*;q=0.5"},
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        final_url = response.geturl()
        body = response.read(limit + 1)
    if len(body) > limit:
        raise ValueError(f"Response exceeded {limit} bytes")
    return final_url, body


def _review_homepage(website, now=None):
    parsed = urllib.parse.urlparse(str(website or ""))
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return None
    host = parsed.hostname.lower()
    origin = f"https://{parsed.netloc}"
    try:
        robots_final, robots_body = _fetch(origin + "/robots.txt", MAX_ROBOTS_BYTES)
        if (urllib.parse.urlparse(robots_final).hostname or "").lower() != host:
            return None
        robots = urllib.robotparser.RobotFileParser()
        robots.parse(robots_body.decode("utf-8", "replace").splitlines())
        if not robots.can_fetch(USER_AGENT, "/"):
            return None
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            return None
    except Exception:
        return None
    try:
        final_url, body = _fetch(website, MAX_PAGE_BYTES)
    except Exception:
        return None
    final = urllib.parse.urlparse(final_url)
    if final.scheme != "https" or (final.hostname or "").lower() != host:
        return None
    parser = _PageParser()
    try:
        parser.feed(body.decode("utf-8", "replace"))
    except Exception:
        return None
    page_text = " ".join(parser.text)[:80_000]
    nav_text = " ".join(parser.links)[:20_000]
    if not page_text or BOOKING_RX.search(nav_text + " " + page_text) or NO_SOLICIT_RX.search(page_text):
        return None
    return {
        "page_text": page_text,
        "reviewed_at": _utc(now).date().isoformat(),
        "evidence": "The HTTPS homepage was reviewed; no online booking or appointment route was visible in its public text or links.",
    }


def _overpass_query(market, limit):
    south, west, north, east = market["bbox"]
    box = f"{south},{west},{north},{east}"
    return f"""[out:json][timeout:25];
(
  nwr({box})["shop"~"^(beauty|hairdresser|nail_salon|massage)$"]["name"]["website"]["email"];
  nwr({box})["shop"~"^(beauty|hairdresser|nail_salon|massage)$"]["name"]["website"]["contact:email"];
  nwr({box})["amenity"~"^(spa|dentist|clinic)$"]["name"]["website"]["email"];
  nwr({box})["amenity"~"^(spa|dentist|clinic)$"]["name"]["website"]["contact:email"];
  nwr({box})["healthcare"="physiotherapist"]["name"]["website"]["email"];
  nwr({box})["healthcare"="physiotherapist"]["name"]["website"]["contact:email"];
);
out center tags {max(1, min(100, int(limit)))};"""


def _overpass(market, limit):
    form = urllib.parse.urlencode({"data": _overpass_query(market, limit)}).encode("ascii")
    request = urllib.request.Request(
        ENDPOINT,
        data=form,
        headers={"User-Agent": USER_AGENT, "Content-Type": "application/x-www-form-urlencoded; charset=utf-8",
                 "Accept": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=45) as response:
        body = response.read(MAX_RESPONSE_BYTES + 1)
    if len(body) > MAX_RESPONSE_BYTES:
        raise ValueError("Overpass response exceeded the configured size limit")
    elements = json.loads(body.decode("utf-8")).get("elements")
    if not isinstance(elements, list):
        raise ValueError("Overpass response did not include an elements array")
    return elements


def _record(element, market, now=None):
    tags = element.get("tags") or {}
    brand = str(tags.get("name") or "").strip()
    website = str(tags.get("website") or tags.get("contact:website") or "").strip()
    email = _generic_email(tags.get("contact:email") or tags.get("email") or "")
    if not brand or not website.startswith("https://") or not email:
        return None
    category = next(
        (CATEGORY_MAP.get(str(tags.get(key) or "").lower()) for key in ("shop", "amenity", "healthcare")
         if CATEGORY_MAP.get(str(tags.get(key) or "").lower())),
        None,
    )
    if not category:
        return None
    reviewed = _review_homepage(website, now)
    if not reviewed:
        return None
    legal = _legal_entity(tags, reviewed["page_text"])
    if not legal:
        return None
    object_type = str(element.get("type") or "")
    object_id = int(element.get("id") or 0)
    if object_type not in {"node", "way", "relation"} or object_id <= 0:
        return None
    source_url = f"https://www.openstreetmap.org/{object_type}/{object_id}"
    host = urllib.parse.urlparse(website).hostname or ""
    seed = hashlib.sha256(f"{host}|{category}".encode("utf-8")).hexdigest()
    price = 20 + int(seed[:8], 16) % 81
    evidence = (
        f"Public OSM listing identifies {brand} as a {category} and lists a generic business inbox. "
        f"{reviewed['evidence']} The site's public legal text identifies {legal}. "
        f"OSM source data is © OpenStreetMap contributors (ODbL): {source_url}."
    )
    return {
        "business_name": brand,
        "country": market["country"],
        "subscriber_type": "corporate",
        "category": category,
        "website": website,
        "source_url": source_url,
        "public_email": email,
        "evidence": evidence,
        "opportunity": (
            "The public homepage does not expose an online appointment route. "
            "A lightweight booking request, confirmation and reminder workflow may reduce manual enquiry handling."
        ),
        "offer": (
            "A branded booking request flow with customer confirmations, appointment reminders and an owner-facing "
            "enquiry log, designed around the tools the business already uses."
        ),
        "price_usd": float(price),
    }


def _existing_emails():
    if not OUTPUT_FILE.exists():
        return set()
    emails = set()
    for line in OUTPUT_FILE.read_text(encoding="utf-8").splitlines()[-1500:]:
        try:
            item = json.loads(line)
            emails.add(str(item.get("public_email") or "").lower())
        except (ValueError, AttributeError):
            continue
    return emails


def discover_if_due(cfg, now=None):
    """One small public-directory query per interval, with no concurrent requests."""
    if not cfg.get("public_lead_discovery_enabled", True):
        return {"status": "disabled", "qualified": 0}
    if not _LOCK.acquire(blocking=False):
        return {"status": "already_running", "qualified": 0}
    try:
        now_utc = _utc(now)
        interval = max(24, min(168, int(cfg.get("public_lead_discovery_interval_hours", DEFAULT_INTERVAL_HOURS))))
        retry_hours = max(2, min(interval, int(cfg.get("public_lead_discovery_retry_hours", 6))))
        state = _read_json(STATE_FILE)
        last_attempt = state.get("last_attempt_at")
        if last_attempt:
            try:
                last = datetime.fromisoformat(last_attempt)
                cooldown_hours = retry_hours if state.get("status") == "error" else interval
                if now_utc - last < timedelta(hours=cooldown_hours):
                    return {"status": "cooldown", "qualified": 0,
                            "next_due": (last + timedelta(hours=cooldown_hours)).isoformat()}
            except (TypeError, ValueError):
                return {"status": "state_error", "qualified": 0, "reason": "Discovery state timestamp is invalid."}

        allowed_countries = set(cfg.get("public_lead_discovery_countries") or ("United Kingdom", "United States"))
        markets = [item for item in MARKETS if item["country"] in allowed_countries]
        if not markets:
            return {"status": "no_allowed_markets", "qualified": 0}
        index = int(state.get("market_index", 0)) % len(markets)
        market = markets[index]
        state.update({
            "last_attempt_at": now_utc.isoformat(),
            "market_index": (index + 1) % len(markets),
            "last_market": market["city"],
            "status": "running",
        })
        _write_json(STATE_FILE, state)
        try:
            elements = _overpass(market, int(cfg.get("public_lead_discovery_max_results", DEFAULT_MAX_ELEMENTS)))
            seen = _existing_emails()
            records = []
            site_checks = 0
            max_sites = max(1, min(12, int(cfg.get("public_lead_discovery_max_site_checks", DEFAULT_MAX_SITE_REVIEWS))))
            for element in elements[:DEFAULT_MAX_ELEMENTS]:
                tags = element.get("tags") or {}
                addr = _generic_email(tags.get("contact:email") or tags.get("email") or "")
                website = str(tags.get("website") or tags.get("contact:website") or "").strip()
                if not addr or addr in seen or not website.startswith("https://"):
                    continue
                if site_checks >= max_sites:
                    break
                site_checks += 1
                try:
                    record = _record(element, market, now_utc)
                except Exception as exc:
                    LOG.info("Skipping OSM candidate after bounded review: %s", type(exc).__name__)
                    continue
                if record and record["public_email"] not in seen:
                    records.append(record)
                    seen.add(record["public_email"])
            if records:
                OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
                with OUTPUT_FILE.open("a", encoding="utf-8", newline="\n") as handle:
                    for record in records:
                        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            state.update({
                "status": "ok",
                "last_success_at": now_utc.isoformat(),
                "last_market": market["city"],
                "elements_seen": len(elements),
                "homepage_checks": site_checks,
                "qualified": len(records),
                "last_error": None,
            })
            _write_json(STATE_FILE, state)
            return {"status": "ok", "market": market["city"], "elements_seen": len(elements),
                    "homepage_checks": site_checks, "qualified": len(records)}
        except Exception as exc:
            state.update({"status": "error", "last_error": f"{type(exc).__name__}: {str(exc)[:240]}"})
            _write_json(STATE_FILE, state)
            LOG.warning("Public business discovery failed in %s: %s", market["city"], exc)
            return {"status": "error", "market": market["city"], "qualified": 0, "reason": state["last_error"]}
    finally:
        _LOCK.release()
