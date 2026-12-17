# OpenCode Task: Microtask Autopilot Runtime Reliability Repair

You are working in the real Windows repository:
C:\Users\chanz\Downloads\microtask-autopilot

This is an execution assignment, NOT a planning exercise. Do not stop after writing a plan or asking the owner to run commands. Inspect the actual code, settings, Windows task, processes, SQLite scheduler state, logs and GitHub Actions evidence. Then implement and test the fixes that are possible. Use OpenCode only; do not invoke Claude Code.

## Mission
Make the existing Microtask Autopilot reliable and observable within the user's strict $0 budget. Prioritize runtime reliability over new features. Preserve the existing project, data, applications, assignments, evidence and earnings records.

## 1. Diagnose before changing
- Check git status/diff and current branch; do not overwrite unrelated user work.
- Inspect the last 7 days of GitHub Actions workflow runs and logs. Compare scheduled runs with expected cadence; distinguish GitHub schedule delays/skips from workflow failures.
- Inspect .github/workflows/hourly-opportunity-monitor.yml and report-data publication.
- Inspect Windows Scheduled Task MicrotaskAutopilotLocalAgent: existence, state, trigger, action, executable, working directory, last/next run and last result.
- Inspect Python processes and verify which one owns 127.0.0.1:8765.
- Inspect SQLite scheduler_jobs, scheduler_heartbeat, sync_health, last_report, kill_switch and autonomy_settings. Identify stale leases, disabled jobs, repeated failures, overdue jobs and whether the global stop or pause is active. Do not silently release the user's global stop, change pause state, or widen platform permissions.
- Review data/logs and any existing logs before deciding the root cause.

## 2. Repair local Windows runtime
- Ensure the local agent can start after Windows sign-in, with a correct absolute Python/script path and working directory.
- Configure safe restart/recovery after unexpected process exit; do not create duplicate agents or steal an occupied port.
- Ensure the scheduler runs independently of whether the browser dashboard is open.
- Preserve missed daily analysis catch-up after the PC returns online.
- Add persistent rotating logs and actionable startup/runtime error reporting.
- Keep the server loopback-only and preserve security protections.
- Back up SQLite before any schema migration or potentially destructive maintenance.

## 3. Repair/measure cloud scheduling
- Investigate actual causes of GitHub schedule gaps. A five-minute cron is best-effort, not guaranteed; do not claim otherwise.
- Preserve public RSS discovery, documented OpenTrain public API, Mindrift public policy checks, report generation/publication, daily 08:00 Nairobi analysis (05:00 UTC), manual dispatch, and $0 operation.
- Make sure report publication has clear success/failure evidence and that local sync can validate freshness.
- Do not add paid services, hosting, APIs, proxies or subscriptions.

## 4. Make runtime health visible
Extend existing health/dashboard APIs and UI to show separate timestamps/statuses for: latest cloud scan, report publication, local report sync, scheduler heartbeat, daily analysis, and each scheduler job. Show last success, next due, running/disabled/paused state, consecutive failures and last error. Flag stale data. A running process alone must not be presented as proof that jobs are running.

## 5. End-to-end verification
Execute real checks, not only unit tests:
1. Verify the Windows scheduled task and local agent startup configuration.
2. Start/verify the local agent and confirm port 8765 responds.
3. Confirm heartbeat timestamps advance and scheduler jobs execute.
4. Confirm successful GitHub report publication and local sync into SQLite.
5. Verify the daily 08:00 Nairobi analysis and missed-run recovery logic.
6. Restart the agent and verify stale leases/recovery safely.
7. Run relevant unit/integration tests and the Windows launcher checks.
8. If GitHub access permits, manually dispatch the cloud workflow and verify the resulting report.
9. Verify dashboard freshness indicators and failure warnings.

## 6. Safety and boundaries
- Keep total spend at $0.
- Never bypass CAPTCHA, MFA, KYC, anti-bot controls, geo restrictions, rate limits or platform terms.
- Never automate applications, assessments, identity declarations, task acceptance, proof submission, withdrawals or transfers without the required explicit user approval.
- Do not enable prohibited platform actions or change user approvals.
- Do not fabricate successful runs, completed work, earnings, platform eligibility or payment.
- If blocked by a required sign-in, permission, user approval or unavailable service, document the exact blocker and continue with independent work.

## 7. Deliver an evidence-based completion report
Make code/config changes directly where safe. Run tests and fix failures caused by your changes. Commit only if the repository workflow and existing user changes make that safe; otherwise leave the working tree changes clearly identified. Report root causes, files changed, backup locations, commands executed, test counts/results, actual cloud run IDs/links, task scheduler state, heartbeat evidence, sync evidence, dashboard evidence and remaining blockers. Clearly separate verified from unverified items.

Definition of done: local agent starts correctly; scheduler heartbeat advances; due jobs demonstrably execute; cloud report publication and local synchronization work; daily analysis is verified or its exact external blocker is documented; dashboard truthfully shows runtime health. Do not claim completion based solely on tests or a successful process launch.