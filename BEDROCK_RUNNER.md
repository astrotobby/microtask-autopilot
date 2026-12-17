# Amazon Bedrock runner

The Microtask Autopilot uses a direct Bedrock tool-calling runner for assignment work because the installed OpenCode CLI v2.4.2 repeatedly stalled while starting its private `serve --stdio` process. The existing OpenCode installation, global configuration, and Chrome profile are preserved.

## Runtime

- Primary model: Claude Opus 4.6 (`claude-opus-4-6`).
- First-request fallback: DeepSeek V3.2 (`deepseek.v3.2`).
- Authentication: inherited `AWS_BEARER_TOKEN_BEDROCK` environment variable.
- Paid execution gate: `AUTOPILOT_ALLOW_PAID_RUNNER=1`.
- Default token ceiling: 24,000 input + output tokens per assignment; override with `AUTOPILOT_BEDROCK_TOKEN_LIMIT`.
- Model request timeout: 120 seconds by default; override with `AUTOPILOT_BEDROCK_REQUEST_TIMEOUT`.
- Startup: `start-autopilot.ps1` selects `AUTOPILOT_AI_RUNNER=bedrock`.

## Tool boundary

The model receives only these local tools:

- List workspace files.
- Read text files within the assignment workspace.
- Write deliverables under `output/` only.
- Run `python`, `py`, `node`, or `npm test` commands in the workspace. `npm` is restricted to its test command.

The runner does not provide a browser or a work-platform API. Assignment instructions still prohibit platform contact, login, submission, and invented evidence. The platform's own rules and the engine's human-approval gates remain in force.

## Verification on 2026-12-14

- Direct Bedrock API connectivity: Claude Opus 4.6 passed; DeepSeek V3.2 passed.
- Function/tool calling: both models returned the expected tool-use structure.
- Synthetic software assignment through `AgentWorker` + Claude Opus: generated a Python module, nine tests, and notes; six model turns; 14,207 tokens.
- Independent test rerun: 9/9 unit tests passed.
- Targeted runner + execution tests: 55 tests passed.
- Full project suite: 804 tests passed, 1 skipped, 0 failures.
- Local dashboard: HTTP 200 at `http://127.0.0.1:8765/`.
- Local API status: HTTP 200; database present; 10,996 opportunities and 115 reports.

## Current earning state

The runner and local service are operational, but the account has no accepted assignments or execution jobs and no recorded earnings/payments. The current opportunity pipeline contains qualified items, but the autonomy endpoint reports zero eligible platforms and `enabled=false`. A qualified listing is not an accepted task. The user must take a real task on its platform and follow its AI and submission rules; the Autopilot can then prepare the work in its isolated workspace after the required approvals.
