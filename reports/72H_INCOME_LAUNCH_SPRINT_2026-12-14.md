# 72-hour income launch sprint — 14 December 2026

## Objective
Build a repeatable operation that discovers Kenya-eligible paid work, prepares applications, executes accepted work where platform rules and client permission allow it, verifies deliverables, records approved earnings and reconciles actual payouts. Initial target: USD 30/day. A first payout within 72 hours is a goal, not guaranteed; selection, task availability, quality review and settlement are external dependencies.

## Continuous monitoring
- Local scheduler is running as a background Python process.
- Local discovery: hourly.
- Report sync: every 15 minutes.
- Opportunity dispatch/reconciliation: every 2 minutes.
- Owner Shorts pipeline: every 5 minutes.
- Submission/payment checks: every 5 minutes / hourly.
- Business lead and inbox scans: every 30 minutes.
- Cloud automation enabled: Kenya Gig and AI Work Monitor, daily at 09:15 Africa/Nairobi. It checks current listings, Kenya eligibility, payout terms, fees, worker-side automation permissions and changes since previous runs. It does not apply, claim tasks or submit deliverables.

## Platform and execution controls
- 27 platform capability records are available locally.
- The capability registry remains the source of truth for worker-side automation permissions.
- OpenTrain account/application/task acceptance/submission remains manual or unverified; no API automation is enabled.
- Whop OAuth is read-only (bounty:basic:read); it does not support claiming or submitting.
- AI execution remains gated by an accepted assignment, task instructions and task-specific AI-use permission.
- Bedrock runner: Claude Opus 4.6 primary, DeepSeek V3.2 fallback. Synthetic assignment and QA were previously verified. OpenCode CLI remains nonfunctional and is not the active runner.
- No assignments, jobs, submissions, earnings or payouts are to be fabricated.

## 72-hour priority routes

### A. Direct client acquisition — quickest cash route if a buyer converts
Astro Tobby Digital packages already configured:
- USD 29: three-clip trial.
- USD 149: ten-clip episode pack.
- USD 397: 30 clips/month.
The existing Whop checkout products and owner Shorts pipeline are configured; no paid orders are verified yet. The owner_outreach scheduler job is disabled after previous SMTP failures. There are already 4 prior sends, 2 bounces and suppression records; never contact bounces, opt-outs, duplicates or manual-hold leads. The approved email template, physical postal footer, sample/clip checks and duplicate prevention remain in force.

Technical changes completed:
- Mailer now supports configurable SMTP/IMAP servers, TLS or SSL and a separate credential slot while preserving Gmail defaults.
- Read-only reply/bounce checks, platform notification import and website enquiry scan can use configured Zoho IMAP.
- connect.py permits owner_zoho/app_password to be stored through the existing clipboard helper in Windows Credential Manager (secret is not logged or saved in project files).
- Business proposal preparation now excludes job-board employment feeds; it only prepares service proposals for direct-client freelancer requests, website/email enquiries or manually added briefs with a contact. Proposals remain drafts and are never sent automatically.
- Backups created in data/backups/pre-zoho-mail-transport-20261214-133223.

Activation still required:
Gmail settings currently shows only chanzeratobias@gmail.com as a verified sender. A Gmail “Send mail as” setup dialog is open for goodluck@astrotobby.site; the values are set to:
- SMTP: smtppro.zoho.com
- Port: 587
- Security: TLS
- Username: goodluck@astrotobby.site
- Password: not entered; never put it in chat.
Enter the Zoho app password directly in the open popup and click Add Account / complete the verification. Then store the same app password using:
py -3 microtask_monitor/connect.py set-key-from-clipboard owner_zoho app_password
The helper writes to Windows Credential Manager and clears the clipboard. After that, configure data/outreach_config.json for the verified business sender, Zoho SMTP/IMAP endpoints and owner_zoho/app_password. Confirm the actual Sent folder name using a read-only IMAP folder listing before switching owner_outreach on. Do not re-enable the scheduler job until SMTP/IMAP authentication succeeds and the sender identity is verified.
Keep the initial outbound cap low (2/day) while checking delivery, replies and bounces.

### B. Kenya-eligible paid AI annotation
Official YPAI listings currently show:
- Data Annotator, Kenya: KES 800–1,200/hour typical project pay; PayPal, Wise or bank transfer; payment after approved work; project invitations may have gaps.
- Image Annotator, Kenya: same typical rate and payout methods; work includes boxes, polygons, masks and keypoints.
- Text and NLP Annotator, Kenya: same typical rate; requires native/near-native proficiency in the chosen language.
No upfront fees. Application links:
- https://freelancer.ypai.ai/jobs/openings/data-annotator-ke
- https://freelancer.ypai.ai/jobs/openings/image-annotator-ke
- https://freelancer.ypai.ai/jobs/openings/text-annotator-ke

### C. OpenTrain Generalist AI Training Contributor
Official listing: https://www.opentrain.ai/jobs/generalist-ai-training-contributor--cmx5x09do000407kza2vruf44/
- Posted December 2, 2026; still open when checked December 14, 2026.
- Kenya is explicitly listed as eligible.
- USD 20–35/hour estimated equivalent, paid per task, not a guaranteed hourly salary.
- Requires fluent English, structured writing, critical feedback and independent judgment.
- No guaranteed task volume. Apply through the platform’s normal manual process.

### D. Existing OpenTrain application
- Application #49: Software Engineer for AI Annotation.
- Interview passed; proposal submitted December 14, 2026 at USD 55/hour.
- Platform state: Waiting on the client; response cutoff December 28, 2026.
- Local follow-up scheduled for December 21, 2026.
- Not an accepted contract or earnings.

### E. Exclude from cash forecast until verified
- handshake.co.ke advertises high KES/hour and weekly M-Pesa payouts, but company identity and payout evidence are not independently established. Keep out of actionable recommendations until verified.
- Low-value Whop opportunities (often USD 0.35–7 net) and tasks requiring personal video, lived experience, real audience reach or livestream proof are not autonomous and are not the route to USD 30/day.

## Verified project state at time of writing
- Opportunity database last checked at 11,102 records.
- 27 platform capability records.
- Assignment stages included 51 qualified, 67 discovered, 2 cancelled, 1 rejected, 0 accepted.
- Execution jobs 0, work submissions 0, recorded earnings 0, payments 0.
- OpenTrain #49 is the only confirmed newly submitted client application in this workflow.
- Direct-client service orders: 0.
- Owner outreach worker remains disabled pending sender/credential verification.

## Verification after code changes
- py_compile passed for modified modules.
- Mail transport + outreach tests: 22 passed.
- Business engine tests: 50 passed.
- Full project suite: 810 passed, 1 skipped, 0 failures. Runtime approximately 241 seconds.
- This test result validates the code, not live Zoho mailbox authentication or outbound delivery.

## 72-hour execution checklist
1. Complete Gmail “Send mail as” setup for goodluck@astrotobby.site using the Zoho app password directly in the popup. Keep the password out of chat.
2. Store that password through the protected clipboard helper; test Zoho SMTP and IMAP login, then verify the Sent folder name.
3. Update business sender configuration to the verified address; re-enable owner_outreach only after authentication and mailbox folder tests pass.
4. Keep low-volume targeted outreach, preserve bounces/opt-outs/duplicates, and verify sample quality before a free sample offer goes out.
5. Apply to the YPAI Data Annotator and Image Annotator roles and the Kenya-eligible OpenTrain Generalist AI Training Contributor through official manual flows.
6. Monitor OpenTrain #49 and new Kenya-eligible roles; do not treat high advertised rates as guaranteed income.
7. On actual contract acceptance, capture task instructions and AI-use permission, run the isolated Bedrock worker, independently QA and package deliverables, and submit under platform rules.
8. Record earnings only after approval; record payments only when payout evidence is available.

## Daily scorecard
Track separately: new eligible opportunities, prepared drafts, applications actually submitted, interview invitations, accepted assignments, execution jobs, QA-passed deliverables, confirmed submissions, accepted work, expected payments, received payments and net income.


## Additional work completed — 14 December, later sprint session

### Continuous monitoring
- Cloud automation "Kenya Gig and AI Work Monitor" is enabled for daily 09:15 Africa/Nairobi runs.
- The local scheduler was restarted from start-autopilot.ps1 after the code updates.
- The live heartbeat advanced to 2026-12-14T10:42:35Z, indicating the restarted scheduler is running.
- Discovery, orchestrator, Shorts, report sync, submission monitoring, payment checks, email import, employer CRM and freelance-business jobs all reported ok with zero current failure streaks.
- owner_outreach remains disabled intentionally pending the business sender's SMTP/IMAP verification.

### New OpenTrain opportunity draft
- Generalist AI Training Contributor (English), opportunity explicitly classifies Kenya as eligible.
- Posted December 2, 2026; currently open in the local opportunity feed; listed task-based compensation USD 20-35/hour equivalent (feed maximum USD 35); deadline January 13, 2027.
- Local application #52 / draft #52 created.
- Draft tailored to the candidate's real content strategy, AI-assisted content work, Python project and AI quality-review experience.
- It explicitly says no paid third-party annotation role has been held.
- The draft contains full name, contact, Kenya location, English fluency, availability up to 6 hours/day and rate expectation; missing-info list cleared.
- Status remains draft, approved=false, submitted_at=NULL. No application was sent. The platform requires human review and submission.

### Gmail / Zoho business sender configuration
- Chrome remains on Gmail "Add another email address" SMTP configuration for goodluck@astrotobby.site.
- SMTP Server: smtppro.zoho.com.
- Username: goodluck@astrotobby.site.
- Port: 587; TLS selected.
- Password field intentionally empty; no password entered, copied into chat, or saved in project files.
- A Chrome password-autofill popup appeared, showing an unrelated saved M-Pesa statement entry; do not select it.
- Next owner action: copy the Zoho app password from the local "Zoho app password" note and paste it directly into the open password field, then click "Add Account". Complete the verification link/code sent to that mailbox. Once Gmail shows the new address as a verified Send mail as identity, use the protected clipboard command: py -3 microtask_monitor/connect.py set-key-from-clipboard owner_zoho app_password
- The helper stores the password in Windows Credential Manager and clears the clipboard. Before enabling outreach, test authenticated SMTP and IMAP connections and inspect the Zoho Sent folder name. Then configure data/outreach_config.json to use Zoho, and only then re-enable owner_outreach with a low initial sending cap. Keep it disabled until the identity is verified.


### Sender identity verification checkpoint
- The current outreach config still uses chanzeratobias@gmail.com as the From address; an owner_gmail app password exists in Windows Credential Manager.
- The user specified goodluck@astrotobby.site for business outreach, so the Gmail credential is deliberately not used as a fallback sender for the sales lane.
- owner_zoho/app_password is not yet present in Credential Manager; Gmail Send mail as verification has not been completed.
- The Gmail alias SMTP dialog is currently open with the corrected Zoho server, username, port and TLS. The Zoho app password field is empty and focused. The visible Chrome autofill suggestion is an unrelated saved M-Pesa statement credential and must not be selected.
