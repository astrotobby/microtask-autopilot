# Microtask Autopilot

A local-first opportunity discovery, review and application-readiness workspace, with an optional cloud report service.

## Start here

- **Project overview and operating boundaries:** [MICROTASK_AUTOPILOT_README.md](MICROTASK_AUTOPILOT_README.md)
- **Current architecture and remaining work:** [docs/IMPLEMENTATION_STATUS.md](docs/IMPLEMENTATION_STATUS.md)
- **Development, tests and contribution guide:** [CONTRIBUTING.md](CONTRIBUTING.md)
- **Delivery checklist:** [TODO.md](TODO.md)

## Quick validation

Python 3.12 is used by CI. From the repository root:

```powershell
python -m pip install -r requirements.txt
python -m compileall -q microtask_monitor tests
python -m unittest discover -s tests -v
docker build --pull --tag microtask-autopilot:local .
```

The GitHub Actions workflow **CI - test and build** runs these checks on pushes and pull requests targeting main, and can also be started manually from the Actions page.

## Important boundaries

Opportunity scores and risk flags are review aids, not guarantees of legitimacy, earnings, payment or country eligibility. The platform capability and policy checks are authoritative inside this application: unknown capabilities fail closed. Account access and every automated action remain subject to recorded platform permissions. User account secrets are stored in the local OS credential vault (or CI encrypted secrets), never in source control; see [account access](account_access/README.md).

## Global region profiles and source safety

The opportunity pipeline supports selectable country profiles, separate relevance/trust/eligibility scoring, evidence-based payout-method matching, and a bounded public RSS/Atom/JSON source registry. See [Region profiles and public-source registry](docs/REGION_PROFILES_AND_PUBLIC_SOURCE_REGISTRY.md) for configuration and security details.
