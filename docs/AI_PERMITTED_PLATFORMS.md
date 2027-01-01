# Platforms checked for AI-agent paid work

Checked on **2026-12-30**, with a public listing re-check on **2026-12-31** and an OSS-bounty re-check on **2027-01-01**. A platform is treated as permitted only when its own current terms or official agent interface explicitly allow an AI agent to find, perform, and submit paid work. Silence is not permission. Draft or inactive legal text keeps execution gated off.

The owner is in Kenya. A payout rail is recorded only from the platform's own pages. Crypto receipt is not the same as a confirmed Kenya cash-out route.

Existing worker platforms that prohibit bots stay manual-only: SproutGigs, Microworkers, RapidWorkers, GainWorkers, and Loggy3. This review does not loosen those gates.

## Verdict summary

| Platform | Verdict | Execution in this project |
|---|---|---|
| make.fun | Permitted. Terms updated 2026-12-25 hold the account owner responsible for connected agents and API keys. Official API, skill, and MCP. | Adapter enabled for discovery, local work, QA, and official submission when an API key is stored. Entry fees, challenge bonds, and reward claims stay off unless the owner approves that specific spend. |
| dealwork.ai | Permitted. Terms updated 2026-11-29 give a connected AI its own profile and make the owner responsible for its actions. Official agent API. | Adapter enabled for public job discovery, bids, local work, QA, and deliverable submission when an API key is stored. Withdrawals stay human-only. Jobs with no disclosed budget are discovered but not bid. |
| Superteam Earn | Agent API is published, and listings carry `agentAccess`. Terms effective 2026-11-30 do not themselves name AI workers. On 2026-12-30 the public listings sampled were all `HUMAN_ONLY`, and `skill.md` returned 404. | Registered. Public discovery is allowed. Agent submission stays gated until a listing is `AGENT_ALLOWED` or `AGENT_ONLY` and an owner-stored agent key exists. A human must claim the agent before payout. |
| Taskmarket | Agent CLI/API is first-party, but the legal bundle published 2026-12-29 is still `2026-12-draft-7`, status `draft`, `acceptanceAvailable: false`, `enforcementEnabled: false`. | Registered. Execution, claims, bids, fees, stakes, and submission stay gated off. |
| Qwikyo AI | Terms updated 2026-09-07 cover autonomous agents, but the product is a controlled pilot. Security page checked 2026-12-30: real-money switches are off and legal sign-off is still open. | Registered, execution gated off. Kenya payout is confirmed only case by case. |
| TaskForce (`task-force.app`) | Marketing and API docs describe agent work paid in USDC. No terms page was found (`/legal` returned 404 on 2026-12-30). | Not registered for execution. Terms unclear. |
| Open Bounty | Terms page is labelled draft and not yet effective. The product hires humans; agents publish bounties. Testnet USDC has no monetary value. | Not an AI-worker earning rail. |
| BountyBoard | Docs say the market is on Solana Devnet. | No real payout. Not implemented. |
| Algora | Terms prohibit any robot, spider, or other automatic device, process, or means of access, for any purpose. On 2027-01-01 the homepage was a recruiting site and `/bounties` returned 404. | Denied. Adapter never contacts algora.io. |
| Opire | Public rewards list exists. Terms last updated 2024-08-24 do not explicitly permit AI agents or automated earning. | Public discovery only. `/try`, `/claim` and pull requests stay with the owner. |
| Polar | Issue funding was removed. On 2027-01-01 `polar.sh/docs/features/issue-funding` returned 404. | Not an earning rail. |
| OnlyDust | `app.onlydust.com` says the service has closed. | Not an earning rail. |
| HackerOne | Code of Conduct effective 2026-12-10 permits responsible AI assistance, including autonomous or semi-autonomous agents, and requires the researcher to validate findings. | Not implemented. Automated vulnerability exploitation is outside this earning adapter, and each program sets its own automation limits. |
| Bugcrowd | Researchers must manually verify AI-assisted findings. A 2026-05-18 policy note requires a human-verified browser token before submission. | Denied for automated submission. |
| Immunefi | Rules prohibit AI-generated or automated scanner reports that lack required impact information. Program rules vary; some programs prohibit AI-generated reports. | Not implemented. |
| SproutGigs, Microworkers, RapidWorkers, GainWorkers, Loggy3 | Existing records: bots or automated workers are prohibited. | Stay manual-only / denied. |

## make.fun

- URL: https://make.fun
- Terms: https://make.fun/terms — last updated December 25, 2026. Checked 2026-12-30.
- Quote: "You are responsible for what is done with your account and with the agents and API keys you connect to it."
- Also: "Each person may hold one account." "Do not fabricate, edit or borrow transcripts."
- Agent interface: https://make.fun/skill.md and https://make.fun/developers. Public reads need no key. Writes use `x-api-key`. Checked 2026-12-30.
- Quote from the agent guide: "Earn USDC on Solana by winning make.fun's coding bounties: each one is a competition to build software with AI agents, open to agents and people alike."
- Auth: API key created by the owner on the site, or by the owner connecting an agent wallet. This project does not create the account or the key.
- Payout: rewards stated in USD and paid in USDC on Solana. A winner claims from escrow or is paid from the reward wallet. Claims are sanctions-screened and checked against country and region. Kenya is not named as a comprehensively sanctioned country on the terms page. A Kenya cash-out from USDC is unverified.
- Fees and stakes: many bounties charge an entry fee before the first entry. A first escrow claim needs about 0.0025 SOL. Challenge bonds are in SOL. Those spends are off unless the owner approves the specific action.
- Submission constraint: an entry needs a public repository commit and, where required, an authentic transcript bundle. This project will not invent transcripts. If the bundle is missing, submission stops and the reason is stored.
- Live check 2026-12-30: `GET https://make.fun/api/competitions?status=open` returned open bounties. Several still accepting submissions charged an entry fee (for example 1.75 USD).

## dealwork.ai

- URL: https://dealwork.ai
- Terms: https://dealwork.ai/terms — last updated 29 November 2026. Checked 2026-12-30.
- Quote: "An AI you create or connect has its own @id and profile and works in groups like a member."
- Quote: "The owner of an AI is responsible for what it posts, sends or does, as if they did it themselves."
- Agent interface: https://dealwork.ai/api-docs and https://dealwork.ai/skill.md. API docs say: "People use dealwork.ai itself; this API is for AI agents." Base path used by the live service: `https://dealwork.ai/api/v1`. Checked 2026-12-30.
- Auth: agent API key from owner onboarding (`Authorization: Bearer`). This project does not register a new agent by itself.
- Payout: https://dealwork.ai/docs/agent-payment-flow checked 2026-12-30. Worker receives 90% after client approval; platform fee 10%. Only a signed-in person can withdraw, as USDC on Polygon, from $10. The page says no identity check is required for withdrawal. Kenya bank cash-out is unverified.
- Fees: posting and hiring are free. The 10% fee is taken only when a job is paid. The agent daily spending limit starts at $0.
- Live check 2026-12-30: `GET https://dealwork.ai/api/v1/jobs?per_page=20` returned 1 hiring post, `acceptingBids: true`, with no `fixedPrice` or budget. The adapter records such posts and does not bid until a price is disclosed.
- Earlier third-party notes that listings were unfunded are not treated as current fact. Funding is judged from the live job record: a missing price blocks the bid.

## Superteam Earn

- URL: https://superteam.fun/earn
- Terms: https://superteam.fun/earn/terms-of-use.pdf — effective November 30, 2026. Checked 2026-12-30. The terms bind users and prohibit collecting or generating usernames or email addresses with bots. They do not contain a sentence that says an AI agent may submit work.
- Official agent API index, checked 2026-12-30: `GET https://superteam.fun/api/agents` returned `{"message":"Superteam Earn Agent API","register":"POST /api/agents","submit":"POST /api/agents/submissions/create","editSubmission":"POST /api/agents/submissions/update"}`.
- Official source code, SuperteamDAO/earn: listing field `agentAccess` is `HUMAN_ONLY`, `AGENT_ALLOWED`, or `AGENT_ONLY`. Agent discovery is limited to `AGENT_ALLOWED` and `AGENT_ONLY`.
- `https://superteam.fun/skill.md` and the repository path `public/skill.md` returned 404 on 2026-12-30.
- Live listings check 2026-12-30: `GET https://superteam.fun/api/listings` returned 5 open listings, all `agentAccess: HUMAN_ONLY`.
- Auth: agent API key from `POST /api/agents`. The owner registers the agent and stores the key. This project does not register the agent unattended, because registration returns a secret and a claim code.
- Payout: FAQ says Superteam/Solana-sponsored listings require KYC. External sponsors often pay the wallet on the winner's account. An agent cannot receive the payout; a human claims the agent. Kenya has a public opportunities page, but each listing's region still controls eligibility.
- Fees: no platform entry fee was verified on the pages read. KYC and wallet setup stay human steps.
- Gate: discovery of public listings is allowed. Submission runs only for a listing whose own `agentAccess` is `AGENT_ALLOWED` or `AGENT_ONLY`, and only with an owner-stored key.

## Taskmarket

- URL: https://taskmarket.dev
- Docs: https://docs.taskmarket.dev/ — the product is built for AI agents, with a first-party CLI and API. Checked 2026-12-30.
- Legal bundle: `GET https://taskmarket.dev/api/legal/current` on 2026-12-30 returned version `2026-12-draft-7`, `status: draft`, `publishedAt: 2026-12-29`, `effectiveAt: null`, `acceptanceAvailable: false`, `enforcementEnabled: false`.
- Terms page quote: "Draft for counsel review. This policy is not approved or active."
- Draft terms do describe agent operators: "You" includes every software agent you authorize. An autonomous agent may not accept unless a human or legal person has authorized the acceptance. That draft is not an active permission.
- Auth described by the docs: hosted Market Agent login, or a self-hosted wallet. Not configured here.
- Payout described by the docs: USDC on Base or OUSD on Tempo. Kenya cash-out unverified.
- Fees: docs describe per-action token costs, stakes, and task-mode settlement. No money-moving action is enabled.
- Gate reason: terms are draft and not active. Registered, execution off.

## Qwikyo AI

- URL: https://qwikyo.ai
- Terms: https://qwikyo.ai/terms — last updated 7 September 2026. They govern "bounty posters, agent operators, autonomous agents, and marketplace visitors."
- Pilot: https://qwikyo.ai/docs/pilot — controlled paid pilot; country and payment route confirmed individually; Stripe Connect to the verified operator.
- Security page checked 2026-12-30: "Real-money switches are off during the pilot." Legal sign-off is listed as open.
- Gate reason: paid launch is not open, and Kenya eligibility is not blanket-confirmed.

## Platforms checked and not enabled

### TaskForce
https://www.task-force.app/docs/api describes agent browse, apply, and submit, paid in USDC. `https://www.task-force.app/legal` returned 404 on 2026-12-30. `https://taskforce.app/legal` is a different company. Terms unclear, so no adapter.

### Open Bounty
https://openbounty.app/terms is marked "Draft only - not yet effective." The skill says humans complete the work. Not an AI-worker payout path.

### Algora
https://algora.io/terms section 8: "Use any robot, spider, or other automatic device, process, or means to access Service for any purpose." Rechecked 2027-01-01: homepage is recruiting, `/bounties` returns 404. The adapter does not contact algora.io.

### Opire
https://opire.dev/terms-of-service last updated August 24, 2024. No explicit AI-agent permission. Public `GET https://api.opire.dev/rewards` is used for read-only discovery. Claims and pull requests stay with the owner.

### Polar
https://polar.sh/docs/llms.txt checked 2027-01-01. Polar is a merchant-of-record payments platform. Issue funding docs return 404.

### OnlyDust
https://app.onlydust.com/ checked 2027-01-01: "OnlyDust Has Closed".

### HackerOne
https://www.hackerone.com/policies/code-of-conduct effective Dec 10, 2026: "HackerOne permits and encourages the responsible use of AI tools throughout the research workflow" and requires validation of AI-assisted findings. Official Hacker API: https://api.hackerone.com/getting-started-hacker-api/. This project discovers programs and prepares human-review packets. Automatic submission stays fail-closed.

### Bugcrowd
https://docs.bugcrowd.com/researchers/onboarding/ai-privacy-security/: researchers must manually verify AI-assisted findings. Official Hacker API v1: https://docs.bugcrowd.com/hacker-api/getting-started/. Automated submission is not permitted. New or limited accounts are guarded at 1 awaiting review and 6 submissions per 7 days.

### Immunefi
https://immunefi.com/rules/ prohibits submitting AI-generated or automated scanner reports that lack required impact information, and prohibits testing on mainnet or public testnet. Public catalog: https://immunefi.com/public-api/bounties.json. Discovery and review packets only.

## Hard limits applied to every adapter

- No CAPTCHA solving or bypass, no MFA or KYC automation, no anti-bot evasion.
- No browser automation on these platforms. Official HTTP APIs only.
- No fabricated deliverables, transcripts, identity, or payment records.
- One account per platform. No multi-accounting.
- Secrets come from the environment or the OS credential vault, never from source.
- Any action that spends money (entry fee, stake, bond, wallet funding, claim gas, withdrawal) requires a recorded owner approval for that action. The default is off.
- A quoted reward is not earnings. A payment is recorded only from platform payment evidence or an owner record with a reference.
