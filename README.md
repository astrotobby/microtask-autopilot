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

## Unattended mode (no human in the loop)

One headless command runs the full pipeline — discovery, daily analysis/packets, intake, permitted
execution with QA, controlled submission, direct-client business lane — with no dashboard clicks
and no per-task approvals, then writes a report naming anything still blocked and why:

```bash
python -m microtask_monitor.autopilot doctor    # one-time setup check with exact fixes
python -m microtask_monitor.autopilot daemon    # loop forever (or: run-once for a single cycle)
```

See [docs/AUTOPILOT.md](docs/AUTOPILOT.md) for Docker/GitHub-Actions operation, required env vars,
and precisely which acts remain human by platform rule (taking tasks personally, real-world work,
recording payouts) rather than by UI waiting. The hourly **Autopilot cycle** workflow runs the same
cycle in GitHub Actions.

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

**Current platform gate:** the registry currently has 22 records and 0 that explicitly authorize authenticated browser task execution. Chrome is integrated and ready to connect, but task inspection/execution stays locked until a target platform's exact policy and verified domain are recorded. This is intentional; a browser connection does not itself grant platform permission.

**Loggy3 is not an eligible browser-automation target:** its current Terms restrict automated access to its Service, and its recording/privacy documentation describes collection of screen, keyboard and mouse activity. Do not use this Chrome agent to manufacture Loggy3 recorded activity or manipulate tier/quality scoring. The agent is intended for separate paid-task platforms whose terms explicitly permit the relevant AI and browser workflow.

The LLM worker configuration is free-first: Gemini Flash Lite is the primary route and the zero-priced OpenRouter gateway is the fallback. Paid providers remain in the catalogue but are disabled for the autopilot worker by default. OpenRouter health is network-dependent; verify before relying on that fallback.

## Chrome-only worker-platform integration (20 December 2026)

All platform-facing work remains in the user's existing visible Google Chrome `Default` profile and one tab. The five platform cards are ordinary official HTTPS links using `target=_self`; the user clicks a card to open its site in that same tab. The agent does not issue navigation requests, make direct API/HTTP/CLI calls, inspect account pages, read passwords, fill worker forms, accept tasks, complete worker tasks, or submit proof on these five sites. The Playwright Chrome extension bridge remains available for other platforms only after their exact browser actions are explicitly verified as permitted.

The Execution Centre contains same-tab launch links for Taskmarket, SproutGigs, Microworkers, RapidWorkers, and GainWorkers. It shows whether a saved login record exists in the local Windows Credential Manager without exposing the username or password to the dashboard agent. Sign-in, MFA, KYC, account settings, worker task acceptance, task performance and proof submission remain manual wherever the platform has not explicitly permitted the exact browser action.

Platform execution gates:

- Taskmarket: public task list opens at `https://taskmarket.dev/tasks`. Taskmarket supports AI agents through its first-party CLI/skill, but this project deliberately does not use the CLI or REST API because the user requires visible Chrome activity. Browser worker automation is unverified. Its Terms and Acceptable Use Policy published 19 December 2026 are labelled draft, unapproved and not active; no legal acceptance, wallet, claim, bid, fee, stake or submission action is enabled.
- SproutGigs: official proof rules say workers must perform tasks themselves, not bots, scripts or AI agents. A separate read-only assistant MCP exists, but this project does not use it; worker task access and proof are manual.
- Microworkers: terms prohibit robots, spiders, scrapers and other automated means of access. Manual use only.
- RapidWorkers: worker feed stays manual. Do not automate task actions; AI-written opinion/answer tasks are excluded.
- GainWorkers: worker terms prohibit bots. Its API is employer/reseller-facing, not a worker task API, and is not used here.

`authenticated_inspect`, `browser_task_execution`, and `submit_via_workflow` remain denied for all five target platforms. Their official links are clicked by the user in the one visible Chrome tab; the agent has no account-inspection or worker-task permission for any of them.
