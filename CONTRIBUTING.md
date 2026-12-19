# Contributing

Thanks for helping improve Microtask Autopilot. Changes should preserve the project's local-first design, explainable results and fail-closed platform permission model.

## Development setup

Use Python 3.12.

### Windows PowerShell

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

### Linux / macOS

```bash
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

## Run the checks

From the repository root:

```bash
python -m compileall -q microtask_monitor tests
python -m unittest discover -s tests -v
docker build --pull --tag microtask-autopilot:local .
```

The same compile, JSON-manifest validation, unit-test and Docker-build checks run in GitHub Actions on pushes and pull requests targeting main. Set AUTOPILOT_NO_NOTIFY=1 and AUTOPILOT_NO_SLEEP=1 when running tests locally to suppress external notifications and retry delays.

## Adding or changing a platform

1. Confirm the exact service identity and official domain. Keep uncertain identities explicitly unverified.
2. Update microtask_monitor/platforms.json and the matching capability record in microtask_monitor/capabilities.json. Do not infer permission from a platform being reachable in a browser.
3. Implement a discovery adapter in microtask_monitor/discovery.py only for documented, permitted interfaces. Otherwise retain manual import.
4. Route platform actions through microtask_monitor/policy.py and the capability/permission checks. Unknown platforms and unknown actions must fail closed.
5. Add or update unit tests for identity, permissions, normalisation, duplicate handling, eligibility and failure behaviour.
6. Document the authoritative terms/API evidence and any rate limits. Use the existing cache, health and retry patterns where applicable.

Supplementary RSS/Atom sources belong in microtask_monitor/feeds.json. Add only feeds whose publisher makes the endpoint public and permits the intended use. They supplement the target-platform registry and must never be presented as proof that a target platform has open tasks.

## Security and data handling

- Never commit passwords, API keys, OAuth tokens, cookies, OTPs, identity documents, payment details, local databases, report output or personal account exports.
- Keep credentials in environment variables or the existing local secret store; do not paste secrets into issues, pull requests or logs.
- Treat every listing, feed body, title and URL as untrusted input. Escape content before rendering it in HTML and validate network destinations before fetching them.
- Do not weaken policy.py to force an integration through. CAPTCHA/MFA/KYC bypass, geo-restriction evasion, fabricated evidence and unauthorised account actions remain blocked.
- Keep opportunity preparation separate from submission. A generated draft or packet is not a submitted application.
- Keep notification tests quiet and deterministic. Do not send real email, Telegram or desktop notifications from CI.

## Pull request checklist

- [ ] The change has a focused test or an explanation why no test is needed.
- [ ] The full unit suite passes.
- [ ] JSON files remain valid and Python modules compile.
- [ ] Docker image builds successfully.
- [ ] Public-source permissions and official URLs are documented.
- [ ] No secrets, personal records or generated runtime data are included.
- [ ] No new automated platform action bypasses the capability/policy gate.
