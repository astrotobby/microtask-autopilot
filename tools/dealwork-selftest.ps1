# Run the dealwork self-test, then print verifiedAt and connection.online.
# The token is read from the environment or Windows Credential Manager and is not printed.

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
py -3 -m microtask_monitor.dealwork_receiver selftest
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "If verifiedAt is still empty, wait for the receiver to answer the system-room ping, then run:"
Write-Host "py -3 -m microtask_monitor.dealwork_receiver status"
