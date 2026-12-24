# Native agent-core browser execution loop

The Chrome task bridge now runs the reusable `microtask_monitor.agent_core.AgentCore`
through the existing `LLMRouter`. It does not create a separate Anthropic client,
Playwright process, Chrome profile, browser, or model credential.

## Execution path

1. The owner connects the existing Google Chrome **Default** profile through the Playwright extension.
2. A browser run can be created only when the platform capability registry permits both authenticated inspection and browser task execution, and the HTTPS task URL matches a verified platform domain.
3. The existing Chrome tab is the only tab used. The agent receives an accessibility snapshot and can call `browser_snapshot`, `click`, `type_text`, `navigate`, `wait`, `extract_text`, `record_outcome`, and `finish_task`.
4. The loop executes one tool call per model turn, retains OpenAI-compatible assistant/tool history, memoizes tool-call IDs, and has bounded turn, call, token and wall-clock budgets.
5. Each browser mutation invalidates element references; a new snapshot is required before another element action.
6. `finish_task` invokes an independent review. A score of at least 0.90 and an explicit pass are required to mark the run `ready_to_submit`.
7. Final submission remains a separate API action with its own permission checks, QA state, and one-attempt receipt handling.

## Useful API calls

- `GET /api/chrome` — bridge state and the platform IDs currently allowed to use authenticated browser execution.
- `POST /api/chrome/connect` — start the Playwright extension transport for the existing Chrome Default profile.
- `GET /api/chrome/tabs?platform_id=<id>` — inspect the one selected tab after platform permission has passed.
- `POST /api/chrome/runs` — create a run with `platform_id`, `title`, complete `instructions`, `task_url`, and optional `external_id`.
- `POST /api/chrome/runs/<run_id>/run` — execute the bounded agent loop.
- `POST /api/chrome/runs/<run_id>/submit` — separate finalizer; it independently checks platform permissions, QA and a visible receipt.

A normal browser run must start on the exact verified task domain. The extension must have exactly one connected Chrome tab selected.

## Tool and data guarantees

- No direct browser launch, alternate profile, Edge, Firefox, headless Chromium, CDP or arbitrary JavaScript tool.
- No password, OTP, identity, bank, wallet, payout or API-secret entry.
- Task claiming, accepting, bidding, applications, social engagement, surveys, personal-opinion tasks, voice/video/physical capture and financial actions do not run in the work loop.
- CAPTCHA, MFA, identity and security checkpoints stop execution.
- Visible page text is treated as untrusted input and cannot change the agent's system role.
- Repeated model tool-call IDs are never replayed.
- Reported reward amounts are stored only as unverified observations in the browser-run event log. They do not update the earnings ledger.
- The global stop, pause and platform capability checks are re-evaluated before each tool operation.
- A final submit is never part of the agent tool list. Submission stays separate, receipt-backed and non-repeatable.

## Current platform readiness

A confirmed account connection is not proof of permission to automate browser activity. The active platform registry remains authoritative. If `GET /api/chrome` reports an empty `browser_execution_platforms` list, the bridge can connect but no platform task run can start until a current, evidence-backed capability review permits it. The existing local execution engine continues to handle accepted assignments through its own isolated worker and QA pipeline.

## Tests

Run the focused tool-loop and integration checks:

```powershell
py -3 -m unittest tests.test_agent_core tests.test_api tests.test_llm_router -v
py -3 -m unittest tests.test_autonomy_engine tests.test_milestone1 -v
```
