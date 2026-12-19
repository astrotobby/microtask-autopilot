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

Opportunity scores and risk flags are review aids, not guarantees of legitimacy, earnings, payment or country eligibility. The platform capability and policy checks are authoritative inside this application: unknown capabilities fail closed. Account access, accepting or completing work, submitting evidence and handling payments remain subject to the recorded platform permissions and explicit human approval. Secrets and private account data must stay out of source control.
