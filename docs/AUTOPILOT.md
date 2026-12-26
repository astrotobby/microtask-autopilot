# Unattended autopilot — end to end, no human in the loop

One headless command drives the whole permitted pipeline. There is no dashboard to click through
and no per-task approval queue: a cycle runs every stage the platform rules allow, terminates every
item at its furthest permitted state, and writes a report naming exactly what (if anything) still
needs a person and why.

## Commands

```bash
python -m microtask_monitor.autopilot doctor          # one-time setup check, with exact fixes
python -m microtask_monitor.autopilot enable-autonomy # standing authorization for permitted auto-submission
python -m microtask_monitor.autopilot run-once        # one full cycle, then exit (cron-friendly)
python -m microtask_monitor.autopilot daemon          # the same cycle on the scheduler loop, forever
python -m microtask_monitor.autopilot status          # funnel, queue, job states, last cycle
```

Exit codes for `run-once`: `0` cycle completed, `1` cycle completed with a stage error (see the
report's `stage_errors`), `2` fatal (e.g. the database cannot be opened). A stage blocked by a
platform rule or a missing one-time credential is **not** an error — it is recorded with its reason
under `waiting` and the cycle moves on to the next item.

## What one cycle does

| Stage | What happens unattended |
|---|---|
| `prepare` | Schema/policy sync, retired-connection pruning, opportunity backfill |
| `standing_authorization` | Enables automatic submission **only** for platforms whose current permission profile already permits it (re-validated by `control.update_settings`); today that is Whop Workforce, and only while its evidence is fresh |
| `report_sync` | Pulls the latest cloud opportunity report into SQLite (default database only) |
| `discovery` | OpenTrain public API, Whop bounties/submissions via your OAuth token (when connected), manual-import platforms stay import-only — each adapter isolated, rate-limited, circuit-broken |
| `analysis` | Daily earning analysis: eligibility classes, ranking, shortlist, application packets drafted for the top opportunities |
| `intake` | New assignments get eligibility-checked and classified (automation class, category, economics) |
| `execute` | Permitted work runs on local specialists in isolated workspaces; independent QA; clean-QA work is auto-packaged under standing authorization. Direct-client work (your own clients) is the execution lane today |
| `submissions` | Recovers interrupted attempts, reconciles idempotent ones, submits fully-authorized packages through registered adapters (one attempt, never blind-resent) |
| `business` | Direct-client lane: lead discovery, proposals (sent only where the business autonomy flags + SMTP permit), awarded-project delivery, deposit/balance invoices as drafts |
| `maintenance` | Reminders, notifications, today's action list |

The machine-readable report lands at `data/autopilot-report.json` (or `--report PATH`). Its
`waiting` section counts assignments by stage/hold and aggregates the exact blocking reasons for
execution and submission — that is the human-steps ledger, produced by the pipeline itself.

## Run it forever

Local / any Linux host:

```bash
python -m microtask_monitor.autopilot daemon
```

Docker (the image's default `CMD` stays the cloud report service for Render; override it):

```bash
docker build --tag microtask-autopilot:local .
docker run -d --name autopilot -v autopilot-data:/app/data \
  -e AUTOPILOT_RUNTIME=cloud \
  -e AUTOPILOT_SECRET_ENCRYPTION_KEY=<fernet-key> \
  microtask-autopilot:local python -m microtask_monitor.autopilot daemon
```

GitHub Actions: `.github/workflows/autopilot-cycle.yml` runs one cycle hourly and uploads the
report artifact. The SQLite state rides in the Actions cache between runs (best-effort; every
stage is idempotent, so eviction costs history, never correctness). Execution workspaces are not
cached — run the daemon/Docker form for input-file work.

Execution workspaces live beside the database (`<db dir>/executions`); for the default database
that is the historical `data/executions`. Point `--db` anywhere persistent and everything follows.

## One-time setup (advise from `doctor`, never prompted mid-cycle)

- **Whop** (bounty discovery + submission): connect once in the dashboard (Windows Credential
  Manager), or on a headless host set `AUTOPILOT_RUNTIME=cloud` +
  `AUTOPILOT_SECRET_ENCRYPTION_KEY` (Fernet) and seed the chunked token env vars
  `AUTOPILOT_SECRET__WHOP_WORKFORCE__ACCESS_0…`, `__REFRESH_0…` (the OAuth `client_id` is stored
  in the database by the connect flow). Without it the Whop lane is inert; nothing else changes.
- **Email**: `AUTOPILOT_SMTP_HOST/_PORT/_USER/_PASSWORD/_FROM/_TO`. Without it, proposals,
  invoices and handovers are drafted and queued, never sent.
- **AI workers**: a provider key env such as `GEMINI_API_KEY` / `OPENROUTER_API_KEY`
  (see `microtask_monitor/llm_providers.json`). Without one, AI-content tasks are skipped with a
  reason and deterministic tasks still run.
- **Emergency stop**: if engaged, nothing new starts (by design). Release it in Automation
  Settings.

`enable-autonomy` is the only standing-authorization switch the headless flow needs, and it is
deliberately narrow: it flips `auto_submit_platforms` on for platforms that are *already*
permitted by fresh, cited evidence. It cannot enable a prohibited or unverified platform — the
validator refuses, and the refusal is reported.

## What still needs a person — and why it is not a click

No platform in the registry currently permits automated task *completion* (every record is
manual-only, unverified, or explicitly prohibiting bots/agents in logged-in/task areas), and this
program does not manufacture evidence, bypass CAPTCHA/MFA/KYC/geo checks, or fake personal work.
So a small set of acts remains human **by the platforms' own rules**, not by this program's UI:

- taking/performing a task where the platform requires the account holder personally,
- real-world/social/physical steps (posting from your account, recording footage, attending),
- withdrawing money and recording that it arrived (income is only ever a recorded payment).

When an item reaches one of these, the cycle records the exact gate in `waiting`, notifies once,
and proceeds with everything else. The moment the human act exists (a QA-passed package, your
recorded completion), the very next unattended cycle submits/handles it with no further clicks.
