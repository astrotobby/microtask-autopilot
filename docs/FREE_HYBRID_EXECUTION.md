# Free-first hybrid execution

## Operating decision

This configuration keeps the existing platform registry and permission evidence unchanged.

- **Local execution worker:** the owner's PC runs the OpenCode CLI with the configured free model (default: `opencode/deepseek-v4.1-flash-free`). It uses the existing isolated task workspace, task-specific AI-use check, independent QA, and task kill switch.
- **Optional cloud execution:** the cloud service can run Codex only when `AUTOPILOT_ENABLE_CLOUD_AI=true` and a dedicated `CODEX_API_KEY` is present. This is deliberately off in the $0 profile because API usage may incur charges.
- **Fallback:** in hybrid mode, a configured cloud/paid Codex CLI fallback is included only when `AUTOPILOT_ALLOW_PAID_RUNNER=1` and `CODEX_API_KEY` are both present. It is never silently enabled.
- **Discovery:** the existing GitHub Actions workflow remains a best-effort public discovery monitor. It is not a persistent worker, durable database host, or guarantee of 24/7 execution.
- **Submission:** each platform's separate submission authorization remains enforced. No platform permission is inferred from a model's ability to operate a browser.

## Local PC configuration

Hybrid routing is the default for local execution. Set these environment variables explicitly if you want the configuration visible in your launcher:

```powershell
$env:AUTOPILOT_RUNTIME = "local"
$env:AUTOPILOT_AI_STRATEGY = "hybrid"
$env:AUTOPILOT_OPENCODE_MODEL = "opencode/deepseek-v4.1-flash-free"
$env:AUTOPILOT_ALLOW_PAID_RUNNER = "0"
```

Install/sign in to OpenCode and verify that the selected model is available to the account. The engine will select OpenCode first. If no local OpenCode executable is found, it reports that no runner is available rather than silently switching to a billable model.

## Cloud configuration

The cloud container remains in discovery/coordination mode in the $0 profile:

```text
AUTOPILOT_RUNTIME=cloud
AUTOPILOT_AI_STRATEGY=hybrid
AUTOPILOT_ENABLE_CLOUD_AI=false
```

The current `render.yaml` requests a Starter service and persistent disk, so it is **not** a $0 deployment. GitHub-hosted scheduled runners are best-effort and cannot replace a continuously running service with persistent storage. A true free-only setup therefore means cloud discovery plus a local PC execution worker whenever the PC and internet are available; it does not promise uninterrupted execution while the PC is offline.

## What this does not change

- No platform was added, removed, or reclassified.
- No task execution, AI-use, account access, or submission permission is fabricated.
- CAPTCHA, MFA/KYC, geo-restriction bypass, fake engagement, personal attestations, and financial actions remain human-only or blocked.
- A job is not counted as submitted or paid until the existing evidence and ledger workflows confirm it.
