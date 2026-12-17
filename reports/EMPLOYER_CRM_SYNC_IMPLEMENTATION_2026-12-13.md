# Employer CRM Sync — implementation report
**Date:** 13 December 2026  
**Project:** Microtask Autopilot  
**Scope:** This change is confined to `C:\Users\chanz\Downloads\microtask-autopilot`. The separate Goodluck Tech Store SalesOps project was not opened or modified.

## Delivered

- Added database migration v13 with durable `employer_contacts`, `employer_threads` and `employer_messages` tables.
- Added `microtask_monitor/employer_crm.py` for read-only Gmail synchronization, contact/thread deduplication, reply classification, safe message snippets and application matching.
- Added scheduled job `employer_crm_sync` at a 30-minute interval. It runs only when the existing `email_monitor_enabled` setting is enabled.
- Added `GET /api/engine/crm` and `POST /api/engine/crm/sync`.
- Added the Employer CRM dashboard tab with contact counts, conversations, sync health and a manual sync control.
- Kept Gmail access read-only: IMAP selects folders with `readonly=True` and fetches with `BODY.PEEK[]`. The CRM sync path does not use SMTP and does not send, move, delete, label or mark messages read.
- Capped each folder to the newest 50 messages within the 90-day lookback to bound each sync.
- Filters business-prospecting messages such as quote requests, cleaning enquiries, site assessments and maintenance-team prospecting out of the employer CRM.
- Flags sensitive identity/security requests, assessments, interview requests, contract and compensation messages for human review. It does not accept offers or make commitments.
- Tracks opt-outs as do-not-contact and keeps message snippets redacted for common sensitive patterns.

## Live verification

The first read-only Gmail backfill scanned 100 messages (up to 50 from Inbox and 50 from Sent Mail). It identified 28 candidate messages. Four were service-business prospecting messages, which were removed from the employer CRM without changing the original Gmail messages. The retained CRM data is:

| Measure | Result |
|---|---:|
| Employer contacts | 22 |
| Conversation threads | 22 |
| Retained messages | 24 |
| Inbound employer replies found in this scan | 0 |
| Application/task records matched | 0 |
| Application status changes | 0 |

All 24 retained messages came from Sent Mail. The Inbox portion of the fetched batch contained no messages matching the employer job-application filter. No inbound reply was therefore available to update an application.

The current local application table contains 46 records: 40 drafts and 6 withdrawn. The Gmail job applications in this backfill are not linked to Microtask Autopilot task listings, so the dashboard labels them as **Email application** rather than implying that a task record was matched.

The live local agent was restarted and checked through its HTTP API. The CRM endpoint returned 22 contacts and 22 conversations. The scheduler reports `employer_crm_sync` as successful, one initial/manual run recorded, zero consecutive failures, and the next scheduled run 30 minutes after the backfill. The automation pause used for the controlled restart was restored to its previous value (`paused=False`). The existing `email_monitor_enabled=True` and `employer_auto_reply_enabled=True` settings were preserved; the CRM sync itself does not invoke the separate auto-reply function.

## Validation

- `python -m compileall -q microtask_monitor tests`: passed.
- `python -m unittest tests.test_employer_crm tests.test_employer_replies -v`: **19 tests passed**.
- Node.js syntax check for both inline dashboard scripts: passed.
- Live database schema version: **13**.
- Live API checks: CRM summary, scheduler registration and dashboard content passed.

## Remaining end-goal gap

This CRM layer improves employer-message tracking, but it is not proof of completed paid work. At the time of this report the local database still shows:

- Tasks: 0
- Execution jobs: 0
- Submissions: 0
- Earnings records: 0
- Payment records: 0

The next critical milestone is to get a real permitted task into the execution queue, complete it, pass quality assurance, submit it through the permitted platform workflow, and verify an actual payout. The CRM can then associate employer replies with known application records when those records exist and a strong match is available.

## Local change safety

The working tree already contained unrelated uncommitted changes and was three commits behind the remote branch before this work. No pull, reset, commit or push was performed. Timestamped backups of the pre-edit versions of `db.py`, `scheduler.py`, `engine_api.py` and `dashboard/index.html` remain beside those files with suffix `.bak-before-employer-crm-20261213`.
## Incremental Gmail sync hardening — verified live on 13 December 2026

The CRM now persists independent Gmail UIDVALIDITY/last-UID checkpoints for Inbox and Sent Mail. The first checkpoint pass after deploying the incremental implementation completed a bounded 90-day backfill of 50 Inbox and 50 Sent messages (100 scanned; 24 duplicate CRM entries recognised; 70 unrelated messages ignored; no new records). It wrote both folder cursors atomically.

A second live sync completed in 6.5 seconds with `incremental=true`: 1 new Inbox UID and 0 Sent UIDs were fetched, the unrelated message was ignored, and no duplicate or new contact/thread was created. The CRM remained at 22 contacts, 22 threads and 24 retained messages. Subsequent runs therefore retrieve only UIDs newer than their per-folder checkpoints, with a 50-message catch-up batch cap and UIDVALIDITY reset handling.

After the incremental code was loaded, the full combined regression suite passed: **25/25 tests** (15 CRM sync tests and 10 existing employer-reply tests). Python compileall and both inline dashboard JavaScript syntax checks passed.

The local server was restarted and verified through its live HTTP API. Dashboard returned HTTP 200 and includes the Employer CRM tab. The CRM scheduler reports `ok`, zero consecutive failures and a scheduled next run. Automation was restored to its original `paused=False`; Gmail read-only monitoring remains enabled; the existing employer-auto-reply setting and global kill-switch state were preserved. The CRM sync itself sends no email.
