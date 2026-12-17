# OpenCode mission: first real, safe earnings (2026-11-17)

## Objective
Prioritize the first genuinely approved, withdrawable payment. Do not build decorative features or optimize for the number of logged-in platforms. The owner explicitly authorizes a hybrid approach:
- Automate work only when BOTH the platform's current terms/API and the specific task/employer instructions explicitly permit it.
- For higher-paying work requiring the owner's judgment, identity, voice, screen presence, expertise or account activity, prepare the workbench and involve the owner for those parts.
- Prioritize verified country eligibility, clear acceptance criteria, net reward, realistic time and a payout method usable in Kenya.

## Repository / rules
- Only this repo: https://github.com/astrotobby/microtask-autopilot
- Local path: C:\Users\chanz\Downloads\microtask-autopilot
- Read CLAUDE.md first. $0 budget.
- No paid APIs/hosting/proxies. Do not weaken permissions, lifecycle, hard restrictions, or evidence rules.
- No passwords, cookies, OTPs, tokens, recovery codes or KYC files in source, DB, logs or Git.
- Never bypass CAPTCHA/MFA/KYC, rate limits, geolocation or platform controls. Never simulate real users or generate fake engagement, reviews, views, likes, follows, votes, comments, referrals or time logs.
- Never accept a task, submit work/proof, apply externally, certify declarations, handle KYC or initiate a payout on the owner's behalf. You may prepare/copy/open drafts and checklists; owner performs these steps.
- Do not claim earned income until the owner confirms an actual cleared payment.

## Verified database observations (local SQLite checked 2026-11-17)
- `data/autopilot.sqlite3` contains 2,554 opportunities, 17 application records (draft-only in recent rows), 27 assignments, 0 execution_jobs, 0 earnings, 0 payments.
- No money has yet been recorded as received.
- Whop Workforce is the only source in the current assignments list; many recently imported bounties ask for social engagement and are correctly policy-blocked/human-only. Do not relax those holds.
- Assignment 4, "Build a production-ready website template for a US roofing company using Whop Websites", had already been submitted on 2026-11-05 and Whop later recorded "Denied: Proof missing or unclear". It is stage REJECTED. Do not resubmit or reopen unless the seller explicitly confirms a new attempt is allowed and a new slot exists.
- Assignment 2, "Clip 5 Shane Gillis moments for Whop AI's entertainment tab", reward USD 10 gross / USD 7 net, 78 spots at last DB capture, is `MANUAL_REVIEW_REQUIRED`: the task does not state that AI-assisted completion is allowed. The requested footage is merely described as publicly available; public availability is not a reuse license. Do not download, edit or submit clips until (a) current bounty is confirmed open, (b) seller explicitly confirms AI-assisted editing is permitted, and (c) owner/seller confirms the footage has a license/permission suitable for this commercial use. Prepare a short seller clarification draft only.
- Assignment 27 and assignments 13–26 include social engagement/manipulation; keep blocked/human-only. Do not use AI to create comments/likes/follows or perform account activity.

## First priority: OpenTrain application packet (human-led paid work)
Opportunity already in DB:
- Application record #17 (DRAFT only), title "Prompt & Response Evaluator (English)"
- URL: https://www.opentrain.ai/jobs/ai-conversation-evaluator--cmwdeti2f00hn08l5d6gvfit0/
- Listing says USD 40–70/hour, contract part-time, remote, Kenya appears explicitly in 52 eligible countries; posted Nov 12, 2026.
- Listing window: Nov 15–18, 2026; about 7.5 hours total.
- Required: natural multi-turn conversations with different AI assistants; compare outputs and rate quality, clarity, tone, helpfulness/satisfaction; flag unnatural/repetitive/unnecessary output; brief feedback. Requires fluent clear written English, active ChatGPT Free or Plus, regular ChatGPT use. No coding/professional AI-evaluation experience required.
- Application path from listing: Apply via OpenTrain; upload résumé; complete application on hiring company's site (resume again, LinkedIn, phone, location, 7 screening questions); complete short AI interview. These personal account steps belong to the owner.
- Current OpenTrain payout docs: https://www.opentrain.ai/docs/payments/payout-country-availability/ list Kenya and say freelancer payout setup uses Stripe-hosted flow to a local bank account. Owner still must inspect Settings > Payouts and confirm available method/fees/identity requirements in their own account.
- OpenTrain workflow docs: https://www.opentrain.ai/docs/trainers/overview/ and https://www.opentrain.ai/docs/trainers/managing-work/
Tasks:
1. Inspect application #17 and related draft. Make a clean, truthful application packet in a new report file, with missing-info checklist, tailored profile summary, 7-question preparation framework only if the exact questions are available (otherwise label sample practice prompts), AI interview practice topics, and owner action checklist. Never invent an experience, qualification, portfolio or answer.
2. Verify that listing is still open/current and that Kenya is still included from its live official page; update report with checked timestamp. Do not use stale database flags as final proof.
3. Rank this as time-sensitive, but do not submit.
4. Add a workbench checklist after the owner is accepted: human evaluation workflow; use the owner's real comparisons, no ghostwriting or fabricated answers. AI may organize notes/QA only if the employer permits it in project instructions.

## Second priority: Full-Stack Software Engineer, Testing & Evaluation
- Live page: https://www.opentrain.ai/jobs/full-stack-software-engineer-testing-and-evaluation--cmw8abzvr002z08l4fltxs901/
- Listing says USD 75/hour, contract, remote, 95 countries and explicitly lists Kenya; posted Nov 8, 2026.
- Requirements: practical development/testing, fluent English, one modern language, multi-file projects, Docker or similar containerization, documentation and reproducible test suites.
Tasks:
1. Verify it is still open and country/requirements remain unchanged.
2. Prepare an accurate draft based on real evidence in this repo / owner's existing profile only. Flag Docker experience as UNVERIFIED unless an actual project/work sample shows it.
3. Do not exaggerate seniority or claim Docker if no evidence. Give owner a checklist to confirm skills and select a valid portfolio sample.
4. Do not submit.

## Third priority: candidate Whop bounties
- Use only official Whop documented read-only API for discovery and status. Do not scrape Whop pages or use private endpoints.
- Filter out all engagement manipulation, fake reviews, referrals, spam, mass posting, app installs, account creation, purchase/review bounties and anything asking the owner to misrepresent an authentic experience.
- Only candidate for manual permission enquiry: assignment #2 above (video editing); never start without seller's explicit written AI-permission and copyright/license clarification.
- For any new bounty, require current open state, country eligibility (KE included or documented worldwide), full reward/net fee, actual payout method currently shown to owner's Kenya account, explicit AI-use permission for automation, lawful deliverable rights, clear acceptance evidence and no upfront payment.

## Required output
Create `reports/FIRST_EARNINGS_ACTION_PACK_2026-11-17.md` and include:
- exact live verification timestamps and source URLs;
- first application packet and owner action steps;
- ranked opportunity comparison with reasons for suitability and gaps;
- Whop assignment review with explicit hold decisions;
- payout readiness checklist;
- no more than 3 concrete next actions for the owner.

Then run targeted tests for any code changed and full suite if code changed. Do not alter live account/task records. Do not create an execution job or mark anything accepted/executed/submitted/paid. Report test results and exact files changed.
