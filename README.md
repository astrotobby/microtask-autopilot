# Microtask Autopilot

A local-first opportunity discovery, review and application-readiness workspace, with an optional cloud report service.

## Start here

- **Project overview and operating boundaries:** [MICROTASK_AUTOPILOT_README.md](MICROTASK_AUTOPILOT_README.md)
- **Current architecture and remaining work:** [docs/IMPLEMENTATION_STATUS.md](docs/IMPLEMENTATION_STATUS.md)
- **Development, tests and contribution guide:** [CONTRIBUTING.md](CONTRIBUTING.md)
- **Delivery checklist:** [TODO.md](TODO.md)

## Quick validation

Python 3.12 is used by CI. From the repository root:

```powershell
python -m pip install -r requirements.txt
python -m compileall -q microtask_monitor tests
python -m unittest discover -s tests -v
docker build --pull --tag microtask-autopilot:local .
```

The GitHub Actions workflow **CI - test and build** runs these checks on pushes and pull requests targeting main, and can also be started manually from the Actions page.

## Local-only 24/7 launch (`$0/day`)

The owner's current profile is local machine only, with a `$0/day` operating-cost cap. Copy values from `.env.example` or `.env.local.example`. From the repository root:

Windows:

```powershell
$env:AUTOPILOT_RUNTIME="local"; $env:AUTOPILOT_ALLOW_PAID_RUNNER="0"; $env:AUTOPILOT_ENABLE_CLOUD_AI="false"; powershell -File .\watchdog-autopilot.ps1
```

Linux/macOS:

```bash
AUTOPILOT_RUNTIME=local AUTOPILOT_ALLOW_PAID_RUNNER=0 AUTOPILOT_ENABLE_CLOUD_AI=false ./watchdog-autopilot.sh
```

`max_daily_operating_cost_usd` defaults to `0.0`. That still allows `$0`-cost deterministic work and public discovery, and blocks any paid-cost execution. While the cap is `$0.00`, **ZERO-SPEND MODE ($0.00 max)** is active: make.fun discovery, the 7-market scanner and the autonomous worker skip any bounty or task with `entry_fee > 0` or `bond > 0` and record it as `skipped_nonzero_fee`.

## Important boundaries

Opportunity scores and risk flags are review aids, not guarantees of legitimacy, earnings, payment or country eligibility. The platform capability and policy checks are authoritative inside this application: unknown capabilities fail closed. Account access and every automated action remain subject to recorded platform permissions. User account secrets are stored in the local OS credential vault (or CI encrypted secrets), never in source control; see [account access](account_access/README.md).

## Global region profiles and source safety

The opportunity pipeline supports selectable country profiles, separate relevance/trust/eligibility scoring, evidence-based payout-method matching, and a bounded public RSS/Atom/JSON source registry. See [Region profiles and public-source registry](docs/REGION_PROFILES_AND_PUBLIC_SOURCE_REGISTRY.md) for configuration and security details.


## Google Chrome task executor (added 2026-12-20)

The Execution Centre now has a **Google Chrome task execution bridge** panel. It uses the installed Playwright Chrome Extension in the user's existing Google Chrome **Default** profile. The bridge does not launch Edge, headless Chrome, another Chrome profile, or a separate logged-in browser. It excludes the arbitrary-JavaScript browser tool and uses the extension's structured page snapshot and accessibility references.

The service exposes:
- `GET /api/chrome` — current bridge status and count/list of platforms explicitly authorized for browser execution.
- `POST /api/chrome/connect` — start the Playwright extension transport in Chrome; the user selects the one existing task tab in the extension.
- `POST /api/chrome/disconnect` — stop the transport.
- `GET /api/chrome/tabs?platform_id=...` and `GET /api/chrome/snapshot?platform_id=...` — policy-gated inspection.
- `POST /api/chrome/runs` — create a persistent, idempotent browser task run.
- `POST /api/chrome/runs/{run_id}/run` — execute the task inside the connected Chrome tab, with model planning and independent QA.
- `POST /api/chrome/runs/{run_id}/submit` — separate final-submit step, available only when the platform registry separately permits the relevant submission actions and the QA gate passed.

Browser runs and their action/event history are stored in `chrome_task_runs` and `chrome_task_events` in the existing SQLite database. The agent refuses unknown or manual-only platforms, unverified domains, CAPTCHA/MFA/KYC, sensitive identity/payment fields, and ambiguous or human-only steps. Submission is one-attempt-only; an uncertain click is never retried automatically.

**Current platform gate:** the registry currently has 30 records and 0 that explicitly authorize authenticated browser task execution. Chrome is integrated and ready to connect, but task inspection/execution stays locked until a target platform's exact policy and verified domain are recorded. This is intentional; a browser connection does not itself grant platform permission.

**Loggy3 is not an eligible browser-automation target:** its current Terms restrict automated access to its Service, and its recording/privacy documentation describes collection of screen, keyboard and mouse activity. Do not use this Chrome agent to manufacture Loggy3 recorded activity or manipulate tier/quality scoring. The agent is intended for separate paid-task platforms whose terms explicitly permit the relevant AI and browser workflow.

The LLM worker configuration is free-first: Gemini Flash Lite is the primary route and the zero-priced OpenRouter gateway is the fallback. Paid providers remain in the catalogue but are disabled for the autopilot worker by default. OpenRouter health is network-dependent; verify before relying on that fallback.

## Chrome-only worker-platform integration (20 December 2026)

All platform-facing work remains in the user's existing visible Google Chrome `Default` profile and one tab. The five platform cards are ordinary official HTTPS links using `target=_self`; the user clicks a card to open its site in that same tab. The agent does not issue navigation requests, make direct API/HTTP/CLI calls, inspect account pages, read passwords, fill worker forms, accept tasks, complete worker tasks, or submit proof on these five sites. The Playwright Chrome extension bridge remains available for other platforms only after their exact browser actions are explicitly verified as permitted.

The Execution Centre contains same-tab launch links for Taskmarket, SproutGigs, Microworkers, RapidWorkers, and GainWorkers. It shows whether a saved login record exists in the local Windows Credential Manager without exposing the username or password to the dashboard agent. Sign-in, MFA, KYC, account settings, worker task acceptance, task performance and proof submission remain manual wherever the platform has not explicitly permitted the exact browser action.

Platform execution gates:

- Taskmarket: the sanctioned interface is the first-party CLI and API, not browser automation. On 2026-12-30 the legal bundle was still `2026-12-draft-7`, status draft, acceptance unavailable. Execution, claims, bids, fees, stakes and submission stay gated off until that bundle is active. See [docs/AI_PERMITTED_PLATFORMS.md](docs/AI_PERMITTED_PLATFORMS.md).
- make.fun, dealwork.ai and Superteam Earn: official API adapters. Setup and limits are in the research doc and the README section below.
- SproutGigs: official proof rules say workers must perform tasks themselves, not bots, scripts or AI agents. A separate read-only assistant MCP exists, but this project does not use it; worker task access and proof are manual.
- Microworkers: terms prohibit robots, spiders, scrapers and other automated means of access. Manual use only.
- RapidWorkers: worker feed stays manual. Do not automate task actions; AI-written opinion/answer tasks are excluded.
- GainWorkers: worker terms prohibit bots. Its API is employer/reseller-facing, not a worker task API, and is not used here.

`authenticated_inspect`, `browser_task_execution`, and `submit_via_workflow` remain denied for all five target platforms. Their official links are clicked by the user in the one visible Chrome tab; the agent has no account-inspection or worker-task permission for any of them.

## AI-permitted API adapters

The local server discovers make.fun, dealwork.ai, Superteam Earn, Taskmarket, HackerOne, Bugcrowd and Immunefi through official APIs or public catalogs. Opire public rewards are discovered read-only. Algora, Polar and OnlyDust are registered with fail-closed status: Algora terms prohibit automated access and the bounty board is closed, Polar removed issue funding, and OnlyDust has closed. The Execution Centre panel **AI-permitted task markets** shows stored tasks, fit decisions, QA status and submission references. Advertised rewards are not earnings.

One-time owner setup:

1. make.fun: create one account at https://make.fun, open Profile → API keys, and store the key as `MAKEFUN_API_KEY` or in the credential vault under `make_fun` / `api_key`. Do not paste the key into the dashboard.
2. dealwork.ai: the connect agent is already registered as `@microtask-autopilot`. Store its `ahk_` token with the Windows steps below. The same token is used for the jobs adapter when the hub accepts it. Link the agent to your owner account yourself. Withdrawals stay yours.

### Dealwork receiver on Windows

Run these in PowerShell from the repository root, in this order:

1. `powershell -File tools\setup-dealwork-receiver.ps1`  
   Paste the `ahk_` token at the hidden prompt. The script stores it in Windows Credential Manager and registers the scheduled task `MicrotaskAutopilotDealworkReceiver` to start at logon and restart on failure.
2. `powershell -File tools\dealwork-selftest.ps1`  
   This posts the self-test ping. The running receiver answers it in the system room.
3. `py -3 -m microtask_monitor.dealwork_receiver status`  
   Done when `verifiedAt` has a time and `online` is true. The Execution Centre also shows online, last delivery, `verifiedAt` and `hasOwner`.

The receiver can also read `DEALWORK_AGENT_TOKEN`. It never prints the token. Message text cannot change settings, reveal the token, run commands, or withdraw money.
3. Superteam Earn: register one agent only if you choose to, store the key as `SUPERTEAM_EARN_API_KEY`, and claim the agent yourself before any payout. The adapter submits only when a listing's `agentAccess` is `AGENT_ALLOWED` or `AGENT_ONLY`.
4. In Automation Settings, enable automatic submission only for the platform whose key you stored.
5. Approve an entry fee, claim, bond or wallet funding only for that specific task. Those approvals are off by default. Use `POST /api/agent-markets/approve-spend` with `platform_id`, `action` and `external_id`.

`POST /api/agent-markets/discover` reads the public APIs. `POST /api/agent-markets/run` performs fitted tasks with the configured LLM worker, runs independent QA, and submits only when the permission gate, QA pass, API key and submission pre-authorization are all present. make.fun submission also needs a public GitHub repository, commit SHA and an authentic transcript bundle; transcripts are never invented.

Preflight every market, the LLM router and payout readiness (secrets are never printed):

```powershell
py -3 -m microtask_monitor.doctor
```

Store a missing key with a hidden prompt, for example:

```powershell
py -3 -m microtask_monitor.doctor --store makefun/api_key
py -3 -m microtask_monitor.doctor --store dealwork/api_key
py -3 -m microtask_monitor.doctor --store superteam_earn/api_key
py -3 -m microtask_monitor.doctor --store llm_openrouter_saved/api_key
```

One-command 24/7 local launch (doctor, dashboard, dealwork receiver, crash restart, `$10/day` recorded-payment progress):

```powershell
powershell -File .\scripts\start-autopilot.ps1
```

```bash
./scripts/start-autopilot.sh
```

Check all seven markets for paying agent-permitted work and bounty research candidates:

```powershell
py -3 -m microtask_monitor.agent_markets_scan
```

The scan is read-only unless you pass `--queue`. It never prints API keys or the dealwork token. Under the default `$0.00` cap it skips paid-entry and bonded bounties as `skipped_nonzero_fee`.

A scheduled GitHub Actions workflow, **Zero-spend market scan**, runs every 3 hours and on manual dispatch. It runs the doctor, one read-only 7-market scan and review-packet generation, writes a summary, and uploads the packets. It does not spend money or submit unverified work.

Optional bounty credentials (never commit real values):

1. HackerOne: create an API token in HackerOne settings and store `HACKERONE_API_USERNAME` plus `HACKERONE_API_TOKEN`, or the same names in Windows Credential Manager under `hackerone`. `HACKERONE_API` is accepted as an alias for `HACKERONE_API_TOKEN`. Without them the public directory is used. GitHub Actions maps the repository secrets `HACKERONE_API_USERNAME` and `HACKERONE_API` into the zero-spend market scan. Secret values are never printed.
2. Bugcrowd: create a Hacker API token at https://bugcrowd.com/settings/api_credentials with read scopes only and store `BUGCROWD_API_TOKEN`. Without it the public catalog is used.
3. Immunefi needs no key. The public catalog is read-only.
4. Daily target defaults to `$10` recorded USD payments. Advertised bounties never count. Operating-cost cap stays `$0/day` unless you raise it.
5. Bounty reports stay human-submitted. The engine will not test live targets or send reports.
6. Optional GitHub token: store `GITHUB_TOKEN` or `GH_TOKEN`, or run `gh auth login` on the Windows PC, to raise the public GitHub API rate limit when reading issue bodies. Pull-request submission stays fail-closed unless a platform permission record allows it and sandbox verification has passed.

Install the 24/7 watchdog (logon, session unlock, every 5 minutes):

```powershell
powershell -File .\scripts\install-watchdog.ps1
```
