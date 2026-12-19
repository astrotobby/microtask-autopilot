"""Region profiles and evidence-based eligibility/payout matching.

The selected country controls presentation and eligibility checks. A remote label or reachable
website is never proof that a worker's country is eligible. Missing evidence remains UNKNOWN.
Owner payout methods are supplied locally through AUTOPILOT_PAYOUT_METHODS; they are never
committed to this repository.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "microtask_monitor" / "region_profiles.json"

# Canonical ISO-3166 alpha-2 codes and common display-name aliases. Unknown valid ISO codes
# are still supported as a region selection; they simply receive no assumed platform access.
_COUNTRIES: dict[str, tuple[str, tuple[str, ...], str]] = {
    "AU": ("Australia", ("australia", "australian"), "AUD"),
    "BD": ("Bangladesh", ("bangladesh",), "BDT"),
    "BR": ("Brazil", ("brazil", "brasil"), "BRL"),
    "CA": ("Canada", ("canada", "canadian"), "CAD"),
    "DE": ("Germany", ("germany", "deutschland", "german"), "EUR"),
    "EG": ("Egypt", ("egypt",), "EGP"),
    "ES": ("Spain", ("spain", "spanish"), "EUR"),
    "FR": ("France", ("france", "french"), "EUR"),
    "GH": ("Ghana", ("ghana", "ghanaian"), "GHS"),
    "IN": ("India", ("india", "indian"), "INR"),
    "ID": ("Indonesia", ("indonesia",), "IDR"),
    "IE": ("Ireland", ("ireland", "irish"), "EUR"),
    "IT": ("Italy", ("italy", "italian"), "EUR"),
    "JP": ("Japan", ("japan", "japanese"), "JPY"),
    "KE": ("Kenya", ("kenya", "kenyan"), "KES"),
    "MX": ("Mexico", ("mexico", "mexican"), "MXN"),
    "NG": ("Nigeria", ("nigeria", "nigerian"), "NGN"),
    "NL": ("Netherlands", ("netherlands", "dutch"), "EUR"),
    "NZ": ("New Zealand", ("new zealand",), "NZD"),
    "PK": ("Pakistan", ("pakistan", "pakistani"), "PKR"),
    "PH": ("Philippines", ("philippines", "filipino"), "PHP"),
    "PL": ("Poland", ("poland", "polish"), "PLN"),
    "PT": ("Portugal", ("portugal", "portuguese"), "EUR"),
    "RW": ("Rwanda", ("rwanda", "rwandan"), "RWF"),
    "SA": ("Saudi Arabia", ("saudi arabia",), "SAR"),
    "SG": ("Singapore", ("singapore",), "SGD"),
    "UG": ("Uganda", ("uganda", "ugandan"), "UGX"),
    "US": ("United States", ("united states", "united states of america", "usa", "american"), "USD"),
    "GB": ("United Kingdom", ("united kingdom", "great britain", "britain", "british", "england", "scotland", "wales", "northern ireland", "uk"), "GBP"),
    "ZA": ("South Africa", ("south africa", "south african"), "ZAR"),
    "TZ": ("Tanzania", ("tanzania", "tanzanian"), "TZS"),
    "AE": ("United Arab Emirates", ("united arab emirates", "uae"), "AED"),
    "VN": ("Vietnam", ("vietnam", "vietnamese"), "VND"),
}

_ALIAS_TO_CODE = {
    alias: code
    for code, (_name, aliases, _currency) in _COUNTRIES.items()
    for alias in aliases
}


def normalize_country_code(value: Any) -> str | None:
    """Accept ISO alpha-2 codes or known country names/aliases; never guess from a URL."""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    upper = raw.upper()
    if upper == "UK":
        return "GB"
    if re.fullmatch(r"[A-Z]{2}", upper):
        return upper
    return _ALIAS_TO_CODE.get(re.sub(r"\s+", " ", raw.casefold()))


def country_name(code: str | None) -> str | None:
    if not code:
        return None
    item = _COUNTRIES.get(code.upper())
    return item[0] if item else code.upper()


def country_currency(code: str | None) -> str | None:
    item = _COUNTRIES.get((code or "").upper())
    return item[2] if item else None


def load_config(path: Path | str | None = None) -> dict[str, Any]:
    try:
        data = json.loads(Path(path or CONFIG_PATH).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def active_region(profile: dict[str, Any] | None = None, *, country_code: str | None = None,
                  environ: dict[str, str] | None = None, config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Resolve explicit env override -> profile country -> configured default, in that order."""
    env = os.environ if environ is None else environ
    cfg = load_config() if config is None else config
    owner_profile = profile
    if owner_profile is None:
        profile_path = Path(os.environ.get("AUTOPILOT_PROFILE_PATH") or (ROOT / "microtask_monitor" / "profile.json"))
        try:
            owner_profile = json.loads(profile_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            owner_profile = {}
    owner_profile = owner_profile or {}
    selected = country_code or env.get("AUTOPILOT_COUNTRY_CODE") or owner_profile.get("country_code") or owner_profile.get("country")
    selected = selected or cfg.get("default_country_code") or "KE"
    code = normalize_country_code(selected)
    if not code:
        code = "KE"
    region = (cfg.get("profiles") or {}).get(code, {})
    return {
        "country_code": code,
        "country_name": region.get("country_name") or country_name(code),
        "currency": region.get("currency") or country_currency(code),
        "timezone": region.get("timezone") or "UTC",
        "languages": list(region.get("languages") or []),
        "profile_configured": bool(region),
    }


def normalize_country_list(values: Any) -> set[str]:
    """Normalize a structured country list. An empty result means 'no usable evidence'."""
    if not isinstance(values, (list, tuple, set)):
        return set()
    return {code for value in values if (code := normalize_country_code(value))}


def detect_country_restriction(text: str, selected_country: str) -> dict[str, str] | None:
    """Find an explicit country-only restriction for a different country, with source phrase."""
    target = normalize_country_code(selected_country)
    low = (text or "").casefold()
    if not low or not target:
        return None
    # Longer aliases first to avoid matching a short phrase inside a longer country name.
    aliases = sorted(
        ((alias, code) for code, (_name, values, _currency) in _COUNTRIES.items() for alias in values),
        key=lambda item: len(item[0]), reverse=True
    )
    for alias, code in aliases:
        if code == target:
            continue
        escaped = re.escape(alias)
        patterns = (
            rf"\b{escaped}\b\s+(?:residents?\s+|citizens?\s+)?only\b",
            rf"\b(?:only|available to|open to)\s+(?:residents? of\s+|citizens? of\s+|applicants? in\s+)?{escaped}\b",
            rf"\bmust\s+(?:be\s+based|reside|live)\s+in\s+{escaped}\b",
            rf"\b(?:based|located)\s+in\s+{escaped}\s+only\b",
        )
        for pattern in patterns:
            match = re.search(pattern, low, re.I)
            if match:
                return {"country_code": code, "country_name": country_name(code) or code, "phrase": match.group(0)}
    return None


def platform_country_status(platform_record: dict[str, Any] | None, code: str) -> str:
    """Return supported/unsupported only when the platform record says so; otherwise UNKNOWN."""
    record = platform_record or {}
    eligibility = record.get("country_eligibility") or {}
    candidates = (code.lower(), code.upper(), (country_name(code) or "").lower())
    value = next((eligibility.get(key) for key in candidates if key in eligibility), None)
    if isinstance(value, dict):
        value = value.get("status")
    if value in ("eligible", "confirmed", "supported"):
        return "supported"
    if value in ("unsupported", "restricted", "ineligible"):
        return "unsupported"
    return "unknown"


def classify_listing(item: dict[str, Any], code: str, platform_record: dict[str, Any] | None = None) -> tuple[str, str, str]:
    """Classify a non-default region without conflating Kenya-specific facts with other countries."""
    code = normalize_country_code(code) or "KE"
    if platform_country_status(platform_record, code) == "unsupported":
        return "COUNTRY_UNSUPPORTED", "high", f"the platform record lists {country_name(code)} as unsupported"

    allowed = normalize_country_list(
        item.get("allowed_countries") or item.get("country_codes") or item.get("countries")
    )
    if allowed:
        if code in allowed:
            return "COUNTRY_CONFIRMED", "high", f"the listing's country list includes {country_name(code)}"
        return "COUNTRY_UNSUPPORTED", "high", f"the listing's country list does not include {country_name(code)}"

    excluded = normalize_country_list(item.get("excluded_countries"))
    if code in excluded:
        return "COUNTRY_UNSUPPORTED", "high", f"the listing explicitly excludes {country_name(code)}"

    raw_value = item.get("country_eligibility") or item.get("global_eligibility")
    if not raw_value and code == "KE":
        raw_value = item.get("kenya_eligibility")
    elif not raw_value and str(item.get("kenya_eligibility") or "").casefold() == "worldwide_eligible":
        # A worldwide claim is region-neutral; every other legacy Kenya label is not.
        raw_value = "worldwide_eligible"
    raw = str(raw_value or "").casefold()
    declared_code = normalize_country_code(item.get("eligibility_country_code") or item.get("country_code"))
    if raw in ("worldwide_eligible", "worldwide_confirmed", "global_confirmed") or item.get("global_scope_verified") is True:
        return "WORLDWIDE_CONFIRMED", "medium", "the listing explicitly states it is open worldwide"
    if raw in ("country_explicitly_eligible", "country_confirmed") and declared_code == code:
        return "COUNTRY_CONFIRMED", "high", f"the listing explicitly confirms {country_name(code)}"
    if raw in ("country_restricted", "restricted_other_countries", "restricted_for_user_location"):
        return "COUNTRY_UNSUPPORTED", "high", f"the listing does not include {country_name(code)}"
    if raw in ("remote_scope_unverified", "location_unverified", "country_eligibility_unspecified"):
        return "COUNTRY_UNVERIFIED", "low", f"the listing does not establish eligibility for {country_name(code)}"

    restriction = detect_country_restriction(" ".join(str(item.get(k) or "") for k in ("title", "summary", "description")), code)
    if restriction:
        return "COUNTRY_UNSUPPORTED", "high", f"the listing is restricted to {restriction['country_name']}: {restriction['phrase']}"

    # A Kenya-specific positive claim is not transferable to another country.
    return "COUNTRY_UNVERIFIED", "low", f"the listing does not establish eligibility for {country_name(code)}"


def eligibility_score(class_name: str) -> int:
    return {
        "KENYA_CONFIRMED": 100, "COUNTRY_CONFIRMED": 100, "WORLDWIDE_CONFIRMED": 85,
        "KENYA_UNVERIFIED": 20, "COUNTRY_UNVERIFIED": 20, "MANUAL_REVIEW_REQUIRED": 12,
        "KENYA_UNSUPPORTED": 0, "COUNTRY_UNSUPPORTED": 0, "EXPIRED": 0,
    }.get(class_name, 10)


def owner_payout_methods(environ: dict[str, str] | None = None) -> list[str]:
    """Load optional owner's payout preferences from a local environment variable, never source control."""
    env = os.environ if environ is None else environ
    raw = env.get("AUTOPILOT_PAYOUT_METHODS", "")
    return sorted({re.sub(r"\s+", " ", v.strip().casefold()) for v in raw.split(",") if v.strip()})


def payout_compatibility(platform_record: dict[str, Any] | None, owner_methods: list[str] | None = None,
                         code: str | None = None) -> dict[str, Any]:
    """Compare documented platform payout methods with locally configured owner methods."""
    record = platform_record or {}
    payout = record.get("payment_verification") or {}
    methods = payout.get("supported_methods") or payout.get("methods") or []
    platform_methods = {
        re.sub(r"\s+", " ", str(v).strip().casefold())
        for v in methods if isinstance(v, str) and v.strip()
    } if isinstance(methods, list) else set()
    owner = {re.sub(r"\s+", " ", str(v).strip().casefold()) for v in (owner_methods or []) if str(v).strip()}
    status = payout.get("status")
    if status != "documented" or not platform_methods:
        result = "unknown"
        reason = "platform payout methods are not fully documented"
    elif not owner:
        result = "owner_methods_unconfigured"
        reason = "platform payout methods are documented, but no owner payout preference has been configured locally"
    elif platform_methods & owner:
        result = "compatible"
        reason = "at least one documented platform payout method matches a locally configured owner preference"
    else:
        result = "no_match"
        reason = "documented platform payout methods do not match the locally configured owner preferences"
    return {
        "status": result, "country_code": normalize_country_code(code) if code else None,
        "platform_methods": sorted(platform_methods), "matched_methods": sorted(platform_methods & owner),
        "reason": reason,
    }
