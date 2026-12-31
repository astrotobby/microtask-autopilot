# Implementation status: Microtask Autopilot v2 blueprint

This is a repository-grounded status map, not a claim that every proposed enhancement is complete. It records the existing implementation and the remaining work after inspecting the current main tree.

## Blueprint-to-code map

| Area | Existing implementation | Current boundary / remaining work |
|---|---|---|
| Source adapters | microtask_monitor/discovery.py provides documented public OpenTrain discovery, user-authorised Whop API sync, a policy monitor and manual import. platform_adapters.py exposes the common platform adapter interface. | Other registered platforms remain manual unless their exact interface and permission are verified. |
| Supplementary public feeds | microtask_monitor/feeds.json and scan_feeds.py read configured public RSS/Atom feeds, including We Work Remotely and Himalayas. | This is not a universal feed plugin marketplace. Add sources only after publisher terms and endpoint use are checked. |
| Normalisation and deduplication | opportunity_common.py, intelligence.py and db.py normalise records, score skill matches, track changes and deduplicate listings. | Similarity matching and cross-source consolidation can be expanded with targeted tests. |
| Risk / trust signals | risk.py flags upfront fees, deposits, suspicious transfers, unrealistic guarantees, credential requests, insecure URLs, missing payment/source data and mismatched official domains. | This is heuristic triage, not a guarantee of legitimacy. It does not currently establish WHOIS/domain age, independently validate contact details or prove that an employer will pay. |
| Eligibility and relevance | intelligence.py uses explicit listing evidence and the platform policy registry. It distinguishes Kenya-confirmed, worldwide-confirmed, unverified, unsupported, expired and manual-review states, and stores an explainable score breakdown. | The eligibility model is currently Kenya-centred. Reusable multi-country region profiles and payout-rail matching remain future work; a country mention is never treated as proof of eligibility. |
| Application readiness | db.py, packets.py, profile_answers.py, reminders.py and the application APIs maintain drafts, packets, blockers, follow-ups and reminders. | Packet generation prepares the user to apply; it does not itself submit an application. |
| Task and earnings tracking | The SQLite schema tracks assignments, tasks, work sessions, evidence, submissions, earnings and payment records. | Recorded amounts are not independently verified earnings. User review and proof remain required. |
| Notifications | notify.py supports deduplicated dashboard/desktop notifications and optional SMTP or Telegram channels. Credentials are read from environment variables. | External channels stay disabled in tests and require local configuration. |
| Local dashboard and service | dashboard/index.html, local_server.py, cloud_service.py and sync_reports.py provide local and cloud-facing workspaces/report sync. The local server binds to loopback. | Private local data must remain separate from deliberately published report artifacts. |
| Permission and safety controls | policy.py, capabilities.json, permissions.py, qa_gate.py and related tests enforce documented capability checks and fail-closed defaults. | New integrations must preserve these gates; browser access alone is not permission to automate an account. |
| Build and validation | hourly-opportunity-monitor.yml runs the public scan and publishes sanitised report artifacts to report-data on configured pushes and scheduled/manual runs. It runs its full validation/build on manual dispatch and daily validation only; focused safety tests remain on frequent scheduled scans. | The dedicated ci.yml workflow owns compile, JSON validation, full unit tests and Docker build on every push/PR to main or manual dispatch, avoiding duplicate full validation on ordinary pushes. |

## Concrete gaps retained for future work

1. **Reusable region profiles:** move from Kenya-centred eligibility to explicit country profiles with verified restrictions, languages and supported payout rails.
2. **Broader source packs:** add additional public feeds or official APIs only after verifying the publisher's terms, documented endpoint, rate limits and geographic scope.
3. **Richer triage:** optionally add local-first LLM extraction for pay, requirements and red flags, always labelled AI-assisted and unverified. The current risk assessor is deterministic.
4. **Evidence-backed trust signals:** consider domain-age and contact verification as advisory signals, with source attribution and clear unknown states.
5. **Licensing decision:** no licence has been selected in this change; the repository owner should choose one before presenting the project as licensed for reuse.

## Acceptance checks

The CI workflow checks Python compilation, JSON validity, the complete unittest suite and a production Docker build. The existing scheduled/report workflow remains separate, so CI validation does not trigger extra opportunity discovery runs.

## 24/7 loop hardening (2026-12-31)

The existing scheduler, discovery adapters, orchestrator, QA gate and fail-closed permission engine remain the earning loop. This change adds the missing production accounting and process-resilience pieces without widening platform permissions:

- Recorded operating costs and same-currency net PnL (`operating_costs` table, schema version 15). Advertised rewards and planning estimates never become income or recorded cost.
- Cost-aware ranking and a daily USD operating-cost cap. The local default is `0.0` (`$0/day`): `$0`-cost deterministic work and public discovery stay allowed, and any paid-cost execution is blocked.
- Local API write rate limits, cloud admin rate limits, SIGTERM/SIGINT graceful shutdown, scheduler pass checkpoints, and a Linux watchdog (`watchdog-autopilot.sh`).
- `.env.example` documents host secrets; real values stay in the environment or secret store.

Automated platform execution and submission remain blocked until a platform record carries current, dated evidence. No earnings are fabricated.

## Revenue execution upgrades

The direct-client revenue lane now follows a deposit-backed lifecycle:

1. A confirmed fixed-price direct-client award prepares a 50% deposit invoice (draft only; not sent or counted as income).
2. The execution engine checks that the deposit invoice is marked paid from a recorded payment with a non-sensitive transaction reference before creating or running the work assignment.
3. The awarded scope runs in an isolated workspace and goes through independent QA before a handover is built.
4. The business scheduler now also processes `ready_to_deliver` projects. Email handover is enabled by default only when the award record explicitly selected email as its delivery channel; it still requires a configured owner SMTP mailbox and an eligible client email. Platform/repository/other handovers remain manual.
5. After the owner records client acceptance, the engine prepares a draft balance invoice for the unbilled remainder. A draft is not sent and neither pipeline value nor invoiced value is treated as money received.
6. Actual payment events remain owner-recorded with date, method and reference in the shared payment ledger. Retainer suggestions/invoices remain separate from active contracted revenue.

The automatic proposal-send flag and platform-specific task submission remain disabled unless a source or platform has explicit documented permission. The public discovery and microtask routes continue alongside the direct-client revenue lane.
