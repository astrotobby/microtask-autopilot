# Region profiles, payout matching and public-source registry

This document describes the reusable region and discovery layer added to Microtask Autopilot. It is a configuration and evidence layer, not a claim that any specific platform accepts every country or payout method.

## Active region

The active region is resolved in this order:

1. AUTOPILOT_COUNTRY_CODE environment variable (ISO 3166-1 alpha-2, for example KE, GB, NG).
2. country_code in the local worker profile.
3. country in the local worker profile.
4. default_country_code in microtask_monitor/region_profiles.json (KE by default).

The region profile provides locale defaults such as currency, timezone and language tags. It does not grant platform access. A valid ISO code without a curated locale entry is still selectable, but its locale falls back to the code/UTC and platform eligibility remains unknown until evidence is recorded.

Example Windows PowerShell configuration for a different region:

    $env:AUTOPILOT_COUNTRY_CODE = "GB"

For a persistent user-level setting:

    [Environment]::SetEnvironmentVariable("AUTOPILOT_COUNTRY_CODE", "GB", "User")

Restart the application after changing the environment. No account login, VPN, proxy, or location spoofing is performed.

## Eligibility logic

Eligibility is evaluated separately at the platform and listing levels:

- An explicit allowed-country list can confirm the active country or exclude it.
- An explicit worldwide claim is marked worldwide-eligible, subject to the project's existing confidence level.
- A platform country restriction is a hard exclusion for the selected region.
- A legacy Kenya-only label is never transferred to another country.
- A generic remote, anywhere, or website-reachable signal is not proof of country eligibility.
- Missing or ambiguous evidence remains unverified/manual review.

The execution policy continues to use the existing fail-closed permission records. Region selection does not grant permission to log in, accept a task, complete prohibited work, upload evidence, or submit anything.

## Independent scores

Enriched opportunities now include three separate values in score_breakdown_json:

- relevance: role/task fit, compensation, availability and freshness.
- trust: source provenance and data-quality evidence already present in the record.
- eligibility: confidence that the active region is included.

The trust score does not claim domain-age checks, personal identity checks, guaranteed legitimacy, or payment confirmation. Risk flags remain separately visible. A high relevance score cannot override a low-trust or ineligible record.

## Payout compatibility

Platform payout methods are compared with optional local owner preferences.

Set the local environment variable AUTOPILOT_PAYOUT_METHODS to a comma-separated list of methods you can receive, for example:

    $env:AUTOPILOT_PAYOUT_METHODS = "paypal,payoneer,bank transfer,mobile money,crypto,stripe"

This setting contains method names only. Never put account numbers, wallet addresses, passwords, API keys, or payment credentials in this variable or in source control.

Payout matching has four outcomes:

- compatible: a documented platform payout method matches a locally configured preference.
- no_match: methods are documented and none matches.
- owner_methods_unconfigured: platform methods are documented, but local preferences are empty.
- unknown: the platform's payout methods are not documented.

None of these estimates is recorded as income. The earnings ledger remains driven by verified work and actual payment records.

## Public source manifest

microtask_monitor/feeds.json is an extensible source registry. Each enabled source can define:

| Field | Meaning |
|---|---|
| id | Stable unique source identifier |
| name | Human-readable publisher/source name |
| url | Public HTTPS feed/API endpoint |
| source_type | rss_atom or json_api |
| respect_robots | Defaults to true; robots.txt is checked before fetching |
| rate_limit_seconds | Per-source cooldown; persisted locally across scanner restarts |
| timeout_seconds | Request timeout, capped at 30 seconds |
| max_bytes | Response-size limit, capped at 2 MB |

The json_api adapter uses items_path and field_map dotted paths to map publisher data into the normalized listing model. It accepts HTTPS listing links only and caps each response at 500 items. New sources should be added only after checking the publisher's current API documentation, usage limits, robots.txt and attribution rules.

## Fetch security

Public-source requests use a shared boundary that:

- permits HTTPS only and rejects embedded URL credentials and non-standard ports;
- blocks localhost, private/reserved IP literals, local hostnames and hostnames resolving to private/reserved addresses;
- revalidates redirect destinations;
- checks robots.txt by default and stops when the feed is disallowed or robots access is blocked;
- enforces timeouts and bounded response sizes;
- records per-source cooldowns in microtask_monitor/cache/source_registry_state.json (override the path with AUTOPILOT_SOURCE_STATE_PATH).

This is defense in depth for configured public feeds; it is not a substitute for reviewing each source's terms and access policy. No logged-in pages, browser cookies, private platform APIs, CAPTCHA or access controls are scraped or bypassed.

## Zero-budget operating model

No paid AI API, proxy, VPN, domain-age API, or data provider is required by this layer. Local optional model providers remain loopback-only under the existing assistant policy. All positive task rewards remain eligible for ranking when the configured minimum reward is zero. Estimated earnings are never presented as received income.

## Tests

Run:

    python -m unittest discover -s tests -p "test_regions.py" -v

    python -m unittest discover -s tests -p "test_source_registry.py" -v

The full repository CI suite remains the merge gate.
