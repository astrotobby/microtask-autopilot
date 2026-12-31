"""Authorized research and PoC review packets for bounty programs.

This module never tests a live target, never generates exploit payloads, and never submits a
report. It only checks scope, ranks programs, and prepares a human-review packet.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

LIVE_TEST_RE = re.compile(
    r"(?i)\b(tested on (?:mainnet|production|live)|exploit(?:ed)? (?:the )?live|dumped (?:the )?database|"
    r"ran against production|public testnet exploit)\b"
)
SLOP_RE = re.compile(r"(?i)\b(as an ai|i cannot verify|placeholder poc|lorem ipsum|todo: poc)\b")


def _host(value: str) -> str:
    text = (value or "").strip().lower()
    if not text:
        return ""
    if "://" not in text:
        text = "https://" + text
    try:
        return (urlparse(text).hostname or "").lower()
    except ValueError:
        return ""


def in_scope_assets(program: dict[str, Any]) -> list[str]:
    assets: list[str] = []
    for row in program.get("structured_scopes") or []:
        if isinstance(row, dict) and row.get("eligible_for_submission") is not False:
            ident = str(row.get("asset") or "")
            if ident:
                assets.append(ident)
    for row in program.get("assets") or []:
        if isinstance(row, dict):
            ident = str(row.get("url") or row.get("description") or "")
            if ident:
                assets.append(ident)
    scope = program.get("scope")
    if isinstance(scope, dict):
        attrs = scope.get("attributes") if isinstance(scope.get("attributes"), dict) else scope
        for group in attrs.get("targets") or attrs.get("scope") or []:
            if isinstance(group, dict):
                for target in group.get("targets") or [group]:
                    if isinstance(target, dict):
                        ident = str(target.get("uri") or target.get("name") or target.get("url") or "")
                        if ident:
                            assets.append(ident)
            elif isinstance(group, str):
                assets.append(group)
    return assets


def is_target_in_scope(program: dict[str, Any], target: str) -> dict[str, Any]:
    """Return whether a target matches a recorded in-scope asset. Unknown scope fails closed."""
    wanted = (target or "").strip()
    if not wanted:
        return {"in_scope": False, "reason": "No target was supplied"}
    assets = in_scope_assets(program)
    if not assets:
        return {"in_scope": False, "reason": "No structured in-scope assets are recorded; testing is not authorized"}
    wanted_host = _host(wanted)
    for asset in assets:
        asset_host = _host(asset)
        if wanted.lower() == asset.lower() or (wanted_host and asset_host and wanted_host == asset_host):
            return {"in_scope": True, "matched_asset": asset, "reason": "Target matches a recorded in-scope asset"}
        if asset.startswith("*.") and wanted_host.endswith(asset[1:].lower()):
            return {"in_scope": True, "matched_asset": asset, "reason": "Target matches a recorded wildcard asset"}
    return {"in_scope": False, "reason": "Target is not in the recorded scope"}


def score_program(program: dict[str, Any]) -> float:
    reward = float(program.get("reward") or 0)
    score = min(reward, 100000) / 1000.0
    if program.get("ai_safe_harbor"):
        score += 8
    if program.get("gold_standard_safe_harbor"):
        score += 3
    langs = [str(x).lower() for x in (program.get("language") or [])]
    ecos = [str(x).lower() for x in (program.get("ecosystem") or [])]
    if any(x in {"solidity", "rust", "vyper", "move"} or "sol" in x for x in langs + ecos):
        score += 4
    if program.get("kyc"):
        score -= 1
    if program.get("updated"):
        score += 1
    return round(max(0.0, score), 4)


def anti_slop_gate(packet: dict[str, Any]) -> dict[str, Any]:
    checks = []
    steps = str(packet.get("reproduction_steps") or "").strip()
    impact = str(packet.get("impact_proof") or "").strip()
    poc = packet.get("poc_checklist") if isinstance(packet.get("poc_checklist"), dict) else {}
    checks.append({"name": "reproduction_steps", "status": "pass" if len(steps) >= 40 else "fail"})
    checks.append({"name": "impact_proof", "status": "pass" if len(impact) >= 20 else "fail"})
    needed = ("runnable_poc", "no_live_mainnet", "no_public_testnet", "in_scope_only")
    missing = [k for k in needed if poc.get(k) is not True]
    checks.append({"name": "poc_checklist", "status": "fail" if missing else "pass", "detail": missing})
    blob = " ".join(str(packet.get(k) or "") for k in ("reproduction_steps", "impact_proof", "notes"))
    checks.append({"name": "no_live_testing_claim", "status": "fail" if LIVE_TEST_RE.search(blob) else "pass"})
    checks.append({"name": "no_slop_markers", "status": "fail" if SLOP_RE.search(blob) else "pass"})
    scope = packet.get("scope_check") if isinstance(packet.get("scope_check"), dict) else {}
    checks.append({"name": "in_scope", "status": "pass" if scope.get("in_scope") else "fail"})
    signed = packet.get("human_review_signoff") is True
    checks.append({"name": "human_review_signoff", "status": "pass" if signed else "fail",
                   "detail": "A person must sign off before any submission"})
    failed = [c["name"] for c in checks if c["status"] != "pass"]
    return {"status": "FAIL" if failed else "PASS", "checks": checks,
            "submission_allowed": False,
            "summary": ("Failed: " + ", ".join(failed)) if failed else "Packet is ready for human review; submission stays manual"}


def prepare_packet(program: dict[str, Any], target: str = "") -> dict[str, Any]:
    assets = in_scope_assets(program)
    chosen = target or (assets[0] if assets else "")
    scope = is_target_in_scope(program, chosen) if chosen else {"in_scope": False, "reason": "No in-scope asset recorded"}
    poc_rules = program.get("poc_rules") or []
    packet = {
        "platform_id": program.get("platform_id"),
        "external_id": program.get("external_id"),
        "title": program.get("title"),
        "url": program.get("url"),
        "reward_advertised": program.get("reward"),
        "currency": program.get("currency"),
        "ai_safe_harbor": program.get("ai_safe_harbor"),
        "kyc": program.get("kyc"),
        "assets_in_scope": assets[:40],
        "target": chosen,
        "scope_check": scope,
        "reproduction_steps": "",
        "impact_proof": "",
        "poc_checklist": {
            "runnable_poc": False,
            "no_live_mainnet": True,
            "no_public_testnet": True,
            "in_scope_only": bool(scope.get("in_scope")),
            "local_fork_required": program.get("platform_id") == "immunefi",
            "poc_rules": poc_rules,
        },
        "human_review_signoff": False,
        "automatic_submission": False,
        "notes": "Authorized research packet only. Do not test live mainnet or public testnet. Do not submit until a human validates a reproducible PoC.",
    }
    packet["quality_gate"] = anti_slop_gate(packet)
    return packet


def _github_repo(target: str) -> tuple[str, str] | None:
    host = _host(target)
    if host not in {"github.com", "www.github.com"}:
        return None
    path = urlparse(target if "://" in target else "https://" + target).path.strip("/")
    parts = [p for p in path.split("/") if p]
    if len(parts) < 2:
        return None
    return parts[0], parts[1].removesuffix(".git")


def read_only_recon(program: dict[str, Any], target: str, http=None) -> dict[str, Any]:
    """Scope-checked public reads only. Never tests a live app, never sends a payload, never submits."""
    scope = is_target_in_scope(program, target)
    if not scope.get("in_scope"):
        return {"ok": False, "in_scope": False, "reason": scope.get("reason"), "notes": []}
    notes = [f"Target {target} matches recorded scope asset {scope.get('matched_asset')}."]
    repo = _github_repo(target)
    if not repo:
        notes.append("No public GitHub repository is recorded for this target. Live-host probing is not performed.")
        return {"ok": True, "in_scope": True, "reason": scope.get("reason"), "notes": notes, "github": None}
    owner, name = repo
    url = f"https://api.github.com/repos/{owner}/{name}"
    getter = http
    if getter is None:
        try:
            from microtask_monitor import agent_http
        except ImportError:  # pragma: no cover
            import agent_http
        getter = agent_http.request_json
    try:
        status, payload = getter("GET", url, {"Accept": "application/vnd.github+json"})
    except Exception as exc:
        notes.append(f"Public GitHub metadata could not be read: {exc}")
        return {"ok": False, "in_scope": True, "reason": "GitHub metadata read failed", "notes": notes, "github": None}
    if status != 200 or not isinstance(payload, dict):
        notes.append(f"Public GitHub metadata returned HTTP {status}.")
        return {"ok": False, "in_scope": True, "reason": "GitHub metadata was unavailable", "notes": notes, "github": None}
    meta = {
        "full_name": payload.get("full_name"),
        "language": payload.get("language"),
        "default_branch": payload.get("default_branch"),
        "archived": payload.get("archived"),
        "html_url": payload.get("html_url"),
    }
    notes.append(
        f"Public repository {meta.get('full_name') or owner + '/' + name} "
        f"language={meta.get('language') or 'unknown'} archived={bool(meta.get('archived'))}."
    )
    notes.append("Static notes only. No clone of private code, no live-target test, and no exploit payload.")
    return {"ok": True, "in_scope": True, "reason": scope.get("reason"), "notes": notes, "github": meta}


def submit_packet(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
    return {"ok": False, "submitted": False,
            "reason": "Bounty submission is human-only. Packets never auto-submit."}
