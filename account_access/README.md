# Platform account access and credential safety

This folder documents account access. **Passwords, session cookies, API tokens, recovery codes, and MFA secrets never belong in this repository.**

## Where credentials live

- **Windows/local runs:** the credential helper stores secrets in the operating-system credential vault through Python `keyring` (Windows Credential Manager on Windows). Secrets are not written to JSON, logs, command-line arguments, or source control.
- **CI/cloud runs:** store each secret in the CI provider's encrypted secret store and expose it to the process as an environment variable. Never commit a `.env` file.
- **Account inventory:** runtime metadata belongs in `data/accounts.json` (ignored by Git). It records platform, login URL, username/email, credential reference, status and notes only—not the password.

## Setup

```powershell
python -m pip install -r requirements.txt
```

Add an account; the password is entered using a hidden prompt:

```powershell
python -m microtask_monitor.credential_store set --platform example_platform --username you@example.com --login-url https://example.com/login
```

Check configured account metadata:

```powershell
python -m microtask_monitor.credential_store list
```

Retrieve a secret only when an authorized adapter needs it (output is the secret, so avoid terminals with shared logs):

```powershell
python -m microtask_monitor.credential_store get --platform example_platform --username you@example.com
```

Delete a stored secret:

```powershell
python -m microtask_monitor.credential_store delete --platform example_platform --username you@example.com
```

## Rules

1. Use a unique credential per platform where possible; enable MFA and use passkeys when supported.
2. Store recovery codes separately in a secure password manager.
3. The agent may use credentials only for accounts the user owns or is authorized to operate, and only through documented platform access methods.
4. Login credentials do not grant permission to automate a platform. The platform capability/policy record remains a separate mandatory gate.
5. Never automate CAPTCHA, MFA challenges, identity checks, or location checks. Pause for the account owner when a platform requires them.
6. Never print secrets, include them in exception messages, or attach them to opportunity reports.
7. Do not store browser cookies/session exports in this inventory. Use the platform's supported authentication/API flow.
8. If a device is lost or compromised, revoke sessions/tokens and rotate affected passwords.

The checked-in `accounts.template.json` is a blank metadata example. Actual account inventory is local-only.
