# OpenCode handoff: RapidWorkers login connection

Repository: https://github.com/astrotobby/microtask-autopilot
Local working tree: C:\Users\chanz\Downloads\microtask-autopilot

## Current verified state (2026-11-17)
- `rapidworkers` already exists in platforms.json, capabilities.json, integrations.json and platform_guidance.json.
- `connections.py` already implements dedicated browser-profile login for any registered platform, user-only sign-in, and explicit "I'm signed in" confirmation.
- The local connection API was invoked for `rapidworkers`. It returned `status=login_in_progress`, `profile_exists=true`, and the official site root `https://rapidworkers.io/`.
- A dedicated browser window/profile should now be open. The user must complete sign-in manually and then confirm in the dashboard. Do not claim connected until that confirmation is recorded.
- Current automation status remains `prohibited_or_unverified`; session connection does NOT grant permission to scrape, automate logged-in task discovery, accept tasks, complete tasks, manipulate engagement, or submit proof.
- Kenya eligibility is task-specific/unverified and payout route is unverified.
- Terms/FAQ were reviewed previously, but the incorporated Acceptable Use and Anti-Spam policies remain unread. Keep policy unverified until checked against current official pages.

## Requested OpenCode work
1. Inspect current dashboard Platform Monitor / connection controls and confirm RapidWorkers has a working "Open login" and "I'm signed in" path.
2. Run a safe end-to-end local test using a temporary DB and fake launcher. Confirm it does not read cookies/passwords, does not expose secrets, and does not open remote-debugging/automation flags.
3. Confirm `data/browser-profiles/rapidworkers` is gitignored and not included in reports/backups/commits.
4. Review current official RapidWorkers Terms, Acceptable Use Policy, Anti-Spam Policy and FAQ. Record exact URLs, clauses and review date. Do not elevate automation permissions unless explicit current wording allows it.
5. Preserve manual-only boundaries. Skip social engagement manipulation tasks (likes, views, follows, votes, fake reviews). Do not scrape worker task pages or reverse engineer private endpoints.
6. Verify the user's explicit confirmation updates SQLite and dashboard state to `CONNECTED` while automation remains `AUTOMATION_NOT_PERMITTED` or `POLICY_UNVERIFIED` as appropriate.
7. Add/update regression tests only if needed; run targeted tests and full suite. Do not alter user data or commit browser profiles/secrets.

## Important
Do not request or write passwords, cookies, OTPs, recovery codes, KYC documents or tokens. If CAPTCHA/MFA/KYC appears, stop and let the user complete it. Do not submit applications, accept tasks, submit proof or make payments.
