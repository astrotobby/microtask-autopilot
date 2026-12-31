# One-time setup for the dealwork.ai connect receiver on this Windows PC.
# The token is read with a hidden prompt and stored in Windows Credential Manager.
# It is never written to the repository, the task definition, or the console.

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$secure = Read-Host -AsSecureString "Paste the dealwork agent token (input is hidden)"
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
try {
    $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    if (-not $plain) { throw "No token was entered." }
    $plain | py -3 -m microtask_monitor.dealwork_receiver store-token
    if ($LASTEXITCODE -ne 0) { throw "The token was not stored." }
}
finally {
    if ($bstr -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
    $plain = $null
}

$python = (Get-Command py -ErrorAction Stop).Source
$action = New-ScheduledTaskAction -Execute $python -Argument "-3 -m microtask_monitor.dealwork_receiver run" -WorkingDirectory $Root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "MicrotaskAutopilotDealworkReceiver" -Action $action -Trigger $trigger -Settings $settings -Description "Dealwork connect receiver for Microtask Autopilot" -Force | Out-Null
Start-ScheduledTask -TaskName "MicrotaskAutopilotDealworkReceiver"
Write-Host "Receiver task registered and started. The token was not displayed."
Write-Host "Next: powershell -File tools\dealwork-selftest.ps1"
