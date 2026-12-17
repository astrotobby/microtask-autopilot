# First-earning application hand-off — 14 December 2026

## Verified system state
- Local dashboard: http://127.0.0.1:8765/ — HTTP 200.
- Health API: HTTP 200; database schema 13; latest sync had zero consecutive failures.
- Opportunity feed: 11,102 records.
- Assignments: 121 total; 51 qualified, 67 discovered, 2 cancelled, 1 rejected.
- Execution jobs: 0.
- Submissions: 0.
- Earnings: 0.
- Payments: 0.
- Autonomous earning API: enabled=false; no platform has a verified end-to-end unattended earning contract.
- Whop connection: read-only scope bounty:basic:read; 70 bounties synced; no claim/submit API scope.
- Existing OpenTrain local applications #49–51 are locally approved drafts only; submitted_at is NULL.

## OpenTrain account and application
- Signed into the previously existing OpenTrain account through Google in the existing Chrome profile.
- OpenTrain confirms account name Tobias Chanzera and that a résumé is on file.
- Target role: Software Engineer for AI Annotation.
- Listing status: Open.
- Published pay range: USD 55–110/hour.
- Geographic scope: Global / any location.
- Application sequence: Profile check → AI interview → price and proposal → sent to employer.
- OpenTrain showed "You have not applied yet" before opening the application.
- Interview format shown by the actual app: typed AI chat, about 5–10 minutes; it can be stopped and resumed later. This is not the recorded-voice flow previously seen in the prep notes.
- Current interview question asks what software development or AI response-evaluation projects the applicant has worked on.
- A factual draft was inserted into the answer field but NOT sent. The applicant must review/edit it and submit it in their own words.
- Proposal and price have NOT been submitted. The previously prepared USD 65/hour figure is only a draft value and requires the applicant's confirmation before use.
- No application has been sent to the employer. No task or contract has been awarded or accepted.

## Draft currently in the OpenTrain answer field (not submitted)
I've worked on several independent software and automation projects. My strongest example is Microtask Autopilot, a Python application with a local HTTP API, SQLite persistence, scheduled workflows, task-lifecycle controls and independent QA. I've built API integrations, data validation, retry and deduplication logic, and automated tests. I also work with JavaScript/TypeScript and Node.js on web and backend projects. My AI response-evaluation experience is project-based: I compare generated code and answers with the requirements, check edge cases, run tests, and document defects instead of assuming an AI result is correct. I haven't held a paid AI-annotation role yet, but I can explain my project work and follow the evaluation rubric carefully.

## Evidence screenshots
- reports/opentrain-application-flow-loaded.png
- reports/opentrain-interview-prestart.png
- reports/opentrain-typed-interview-first-screen.png
- reports/opentrain-interview-answer1-draft.png

## Resume point
1. In the existing Chrome tab, review/edit the drafted answer currently in the interview textbox and send it personally.
2. Continue the remaining typed interview questions one at a time. Use truthful project examples; do not claim paid annotation employment or unverified languages/experience.
3. On the price/proposal step, review the exact rate, proposal text, terms, and task arrangement before submitting.
4. Wait for actual employer acceptance/contract and task instructions. Only then create an execution job, confirm task-specific AI-use permission, run Opus/DeepSeek in the isolated workspace, QA deliverables, and follow the platform's permitted submission flow.
5. Record submissions, approvals, earnings and payments only from platform records and payout evidence.

## Important operational boundary
The technical runner and local dashboard are functioning. The earning workflow remains incomplete until a genuine application is sent, an employer accepts a contract/task, work is actually completed and approved, and payment evidence is received. No database stages or earnings were fabricated or manually promoted.
