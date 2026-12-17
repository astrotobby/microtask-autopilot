# Microtask Autopilot — local hybrid upgrade

## Source and recovery

The local checkout was updated to the latest GitHub main and the previous local work was preserved in:
- Git branch: backup/local-before-sync-2026-12-17
- Git stash: Preserve local Microtask Autopilot work before 2026-12-17 upstream sync

The active working branch is local/dec17-full-reconciliation. The 27-platform registry from upstream is authoritative; local registry additions were not applied.

## Free-first AI execution

start-autopilot.ps1 now selects the hybrid strategy:
1. OpenCode with opencode/deepseek-v4.1-flash-free.
2. Optional local Qwen3-0.6B through llama.cpp at http://127.0.0.1:9931/v1, enabled only when the loopback URL and local API key are configured.
3. Additional OpenCode models only when listed in AUTOPILOT_OPENCODE_FALLBACK_MODELS; non-free model names are ignored unless paid execution is explicitly enabled.
4. Optional Bedrock/Codex/Claude fallbacks only when AUTOPILOT_ALLOW_PAID_RUNNER=1 and the respective credential is present.

The Qwen adapter only talks to a loopback endpoint. Its tools are limited to listing workspace files, reading non-secret workspace files and writing deliverables under output/; it has no shell or public-network tool. The Windows launcher defers Qwen autostart unless at least 2.5 GB of physical RAM is free, and captures hidden-server stdout/stderr under %LOCALAPPDATA%\Temp; the standalone Qwen launcher repeats the same memory guard. A global OpenCode config that selects a paid model is ignored by the free profile. The hybrid coordinator hashes the output directory before each attempt and only accepts new or changed deliverables, clears partial output before a fallback, honours the remaining time budget, and never starts a fallback after the owner pauses/cancels a task.

The Bedrock runner remains in the repository as an optional tool-calling worker. It is not the default and is not invoked by the free profile.

## Inbox and employer CRM

- Platform notification imports reject authentication/security-code messages and application-status subjects before the content enters the task queue.
- IMAP host, port and mailbox are configurable so Gmail and Zoho can be used without reusing the wrong provider credential.
- Employer CRM sync is a separate read-only scheduler job. It uses the CRM's bounded UID cursor and does not send, move, delete, label or mark messages read.
- Employer auto-replies remain off by default. Interview times, assessments, compensation, contracts, identity/security details and unclear requests stay in the review queue.

## Goodluck sales lane

The existing Goodluck sales lane is connected to the scheduler, but dry_run defaults to true. It can prepare previews and sync replies without sending prospect emails. The existing enabled preference and daily cap are preserved; SMTP is not called while dry-run is on. Do not switch dry_run off until the prospect evidence, sender identity, demo URL, pricing and suppression list have been reviewed.

## Validation and uptime

Run tests from the repository root:
    python -m compileall -q microtask_monitor tests
    python -m unittest discover -s tests -v

The $0 profile runs the task worker on this PC when it is powered on and connected. GitHub Actions remains best-effort discovery, not a persistent host. Continuous execution while the PC is offline requires a separately funded always-on worker host; no free-tier scheduler can guarantee that.
