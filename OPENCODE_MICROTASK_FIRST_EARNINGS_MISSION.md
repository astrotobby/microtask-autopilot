# OpenCode Mission — Microtasks First, Every Positive Reward Included
Date: 2026-11-17

## Owner's updated priorities
- Primary goal: actual approved and withdrawable income, not listing counts or platform logins.
- Focus on microtask platforms first, including rewards as low as USD 0.05 (or any positive amount). NEVER filter out a task solely because the reward is small.
- Also keep higher-paying opportunities in a separate lane when they do NOT require a live webcam interview. The owner's camera is not working; do not prioritize or funnel him into a webcam-required Micro1 interview. Do not attempt to bypass video identity or interview controls.
- If a task needs the owner's genuine judgment, hands, voice, screen recording, account actions, or experience, prepare the work and bring the owner in. The owner is willing to participate.
- Only automate the exact actions that are permitted by BOTH the platform's current terms/API and the task's own instructions. "Connected", "logged in", "public listing", or "AI-friendly site" is not authorization to automate a worker account.

## Repository boundary
- ONLY: https://github.com/astrotobby/microtask-autopilot
- Local folder: C:\Users\chanz\Downloads\microtask-autopilot
- Never touch the unrelated astro-blog-job-agent repo.
- Read CLAUDE.md and current reports first. Preserve DB, migration history, user work, and safety rules.
- Budget strictly $0. No paid APIs/services, subscriptions, hosting, VPS, proxies, deposits, or paid task unlocks.
- Never store passwords, cookies, OTPs, tokens, KYC or recovery codes in source, SQLite, localStorage, reports or Git.
- Never bypass CAPTCHA, MFA, KYC, identity, anti-bot, geo rules, account restrictions or rate limits.
- No fake reviews/ratings, fake engagement, likes/follows/views/votes/comments, misleading signups/referrals, spam, duplicate accounts, fabricated evidence/time/experience, purchases or upfront deposits.
- Never accept/claim tasks, click final submit, upload proof, submit an application, sign a contract, complete KYC or withdraw funds for the owner. Prepare and guide; the owner performs all final account actions.
- No financial actions or changes to worker account settings without owner action.
- Do not claim earned income until the owner confirms money actually cleared into an accessible payout method.

## Critical task inclusion rule
- Keep every genuine task with reward > 0, including $0.05, $0.10, $0.25, etc.
- Do not apply a minimum-pay exclusion filter. Display gross reward, net after known fees, expected approval probability (only when evidence exists), time estimate, net hourly equivalent, country, deadline, risk, withdrawal threshold, payout route, balance progress to withdrawal.
- Rank tasks by realistic net value / minute, approval confidence, legality/platform safety, eligibility, payout usability, and user effort; but keep low-paid tasks visible and discoverable.
- If no duration is known, show "time unknown"; do not invent an hourly rate.
- Show the number of same-type accepted/approved/rejected tasks only from actual records.
- The $0.05 reward is worth displaying; also show how many approved tasks are needed to reach the withdrawal threshold, without implying the user can earn that many.

## Current platform rules already observed — verify again before modifying classifications
- SproutGigs Terms revised Oct 31, 2026: prohibit bots, scripts, browser extensions, AI agents, or automated/semi-automated tools to browse logged-in jobs, hold/start tasks, complete tasks or submit proofs; worker tasks must be completed personally. Logged-in task content must not be scraped/collected by AI agents. Keep all account task workflows manual. Do not send its logged-in task content to AI if terms prohibit supplying that content to AI.
  Official source: https://sproutgigs.com/terms.php
- Microworkers terms prohibit robots, spiders, scrapers or other automated means to access the service; no automated logged-in access. Account and task operations stay manual.
  Official source: https://www.microworkers.com/terms.php
- GainWorkers Terms dated July 20, 2026 say workers must not use bots, fake accounts, stolen content or misleading submissions; scraping/reverse engineering also prohibited. No bot access/completion. Read only official terms and manual account use.
  Official source: https://www.gainworkers.com/terms
- RapidWorkers is the user's confirmed domain: https://rapidworkers.io/ (NOT rapidworkers.net). Current Terms and Conditions (Aug 2024) incorporate the Acceptable Use Policy and Anti-Spam Policy; the accessible terms we checked do not themselves settle worker-side automation permission. Marketing pages say real human completion, no bots/spam, worker microtasks can start at $0.05 and usual task pay is $0.05-$0.85, but its public worker guide states a $20 minimum withdrawal and different payout methods from the homepage FAQ. The public task page is largely employer-facing. Treat worker task discovery and execution as MANUAL until the full incorporated AUP/Anti-Spam rules and task-specific permissions are verified. Ask owner to confirm the live withdrawal route/options inside their account.
  Sources: https://www.rapidworkers.io/terms-and-conditions/ ; https://www.rapidworkers.io/for-workers/ ; https://www.rapidworkers.io/
- OpenTrain AI public jobs API is for READ-ONLY listing discovery. Its trainer workflow requires profile/proposal and contract; work instructions are employer-specific. API discovery does not authorize automating any work, interviews, proposals, worker actions or submission.
  Docs: https://www.opentrain.ai/docs/trainers/overview/ ; https://www.opentrain.ai/docs/trainers/managing-work/
- Whop Workforce documented API access is read-only for open bounties and own submission status. Submission and task performance are manual; do not use Whop web page scraping or private APIs.
- For every other platform (Clickworker, Atlas Capture, OneForma, TELUS Digital AI Community, CrowdGen, Hive Micro, Neevo, TimeBucks, Swagbucks, PaidViewpoint, REWORKIO, Braintrust, AfterQuery, UserTesting, etc.), review its own current official terms before changing capability. Keep UNVERIFIED where terms, account country access or payout not yet proven. Do not assume all platforms have the same rule.

## Microtask platforms to audit — no task reward floor
Check the current platform registry, capability records, integrations, account connection states, and official sources for every platform already registered, especially:
Atlas Capture, Clickworker, Microworkers, RapidWorkers.io, SproutGigs, GainWorkers, Hive Micro, TimeBucks, Neevo, OneForma, TELUS Digital AI Community, CrowdGen, PaidViewpoint, Swagbucks, UserTesting, REWORKIO, OpenTrain AI, Whop Workforce, Braintrust, AfterQuery Experts.
Don't add a duplicate platform or a second repo.

## Task types to prioritize
- Data entry, spreadsheet formatting/validation, categorization, duplicate checking, transcription, translation where qualified, image/audio/video annotation, genuine AI-response evaluation, factual web research, accessibility/usability testing, bug reproduction, search/result classification, document formatting, simple coding/test tasks, real surveys, and real product/app tests where owner genuinely used the product and can give honest feedback.
- Include low-paying tasks. Show expected minutes and minimum cashout.
- Exclude fake reviews/ratings, fake signups, fraudulent referrals, forced purchases, account rentals, social manipulation, engagement farming, posting spam, false claims of product use, and anything asking for passwords or unnecessary sensitive data.
- Camera: avoid interview or task types that require a working webcam. Do not auto-reject tasks requiring owner participation by phone/audio/screen share if those are workable; ask him when a genuine opportunity requires it.

## Automation levels per platform AND per task
- A — AUTOMATION_ALLOWED: platform's current official policy explicitly permits the precise automation method AND this task explicitly allows AI/automation. Only then automate that specified subtask; log both evidence URLs/clauses.
- B — AI_ASSISTED_OWNER_COMPLETES: AI may prepare drafts/checklists/formatting/research where allowed; owner reviews and performs the authentic task and submits. Use where employer/platform permits assistive AI or has not prohibited it.
- C — HUMAN_ONLY: site or task demands actual human experience/opinion/identity/hand/voice/presence, or terms disallow automated worker activity. The assistant may give instructions outside prohibited logged-in data access; owner does all platform actions.
- D — BLOCKED: fake/deceptive engagement, reviews, spam, illegal, unsafe, paid-to-join, upfront deposits, KYC/geo bypass, false personal claims, malicious code or policy evasion.
- Unknown/unverified is not A. Default to B or C, or stop pending official clarification. Never raise level or remove policy holds without citing current official evidence.

## What to implement / improve
1. Inspect all current microtask platform entries, integrations, connection states and task discovery adapters. Determine what the system can actually read, and what must be manually reviewed.
2. Do a platform-by-platform terms/payout/eligibility matrix. Clearly separate:
   - account is connected;
   - country accepts account;
   - task targets Kenya;
   - automation allowed by platform;
   - automation allowed by that individual task;
   - payout route currently accessible.
3. Implement or refine a **Microtask Inbox** that accepts only:
   - permitted documented public read-only listing feeds/APIs;
   - owner-entered/manual task details;
   - manual CSV/JSON/text exports saved locally by the owner where permitted.
   Never use browser automation/scrapers to collect logged-in task data where prohibited.
4. No reward threshold: make sure task ingestion, database queries, APIs, dashboard filters, sorting and daily report do not drop tasks because they pay less than $0.05 or $0.10. Explicitly test $0.05, $0.01 and $0.50 sample tasks in isolated temp DB only.
5. Add a task economics engine using only observed or explicitly labelled assumptions: gross, platform fee, currency, net reward, time estimate/source, acceptance rate/source, rejection conditions, cashout minimum, cashout fees, withdrawal method availability, amount to cashout. Do not invent estimates.
6. Add per-task "owner required" badges/reasons and a clear Start/Prepare/Owner action checklist. A safe task can be prepared by AI but owner submits final work.
7. Add a daily/always-on "small tasks first" queue that surfaces tasks suitable for short sessions and does not bury them under $40/hour roles.
8. Add camera requirement flag to opportunities (none/audio/webcam/screen recording/identity camera/unknown) and let user choose no-webcam first.
9. Prepare RapidWorkers onboarding notes: official URL, manual login profile (already connected and user-confirmed), task types likely relevant, task-specific Kenya eligibility, payout details to confirm from user's own page. Do not automate task-page access or task execution until policy verified. Keep account connection.
10. Build a concise daily action report: top available manual microtasks, tasks that AI may assist with, owner-required tasks, gross/net, minutes, cashout progress, blockers. Include low-paid tasks explicitly.
11. Ensure scheduler/daily report uses actual DB, doesn't fake availability or task counts, deduplicates by canonical URL/id, and never auto-accepts/submits.
12. Write tests in temp DB; preserve existing user DB. Run full test suite when code is changed. Never create fake earnings or task completion records.

## First earning validation
- Identify at least 10 current candidate microtasks across permitted source feeds and manual account review, without inventing availability.
- If no actual task listings are lawfully machine-readable, create an owner-facing "Manual Review Needed" flow rather than scraping.
- Prepare candidates sorted by net/minute and cashout readiness; include tasks paying $0.05.
- The owner must perform manual login/task acceptance/completion and proof submission where required. OpenCode prepares only what the owner can lawfully delegate.
- Do not require webcam or interview as precondition for microtask lanes.
- Never mark an opportunity "paid" before an actual cleared payout is confirmed.

## Required deliverables
- Update or create `reports/MICROTASK_FIRST_EARNINGS_AUDIT_2026-11-17.md` with all current official sources, verified platform-by-platform restrictions, microtask availability limitations, camera-aware opportunities, low-reward inclusion and payout thresholds.
- Report exact code/docs/files changed; identify tests run and outputs.
- Keep changes uncommitted/unpushed until the user asks.
- No login, CAPTCHA, task acceptance, live task completion, proof submission, application submission, purchase, KYC, withdrawal or any financial action.
