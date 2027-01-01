[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Watchdog = Join-Path $PSScriptRoot "watchdog-autopilot.ps1"
if (-not (Test-Path -LiteralPath $Watchdog)) { throw "Missing watchdog: $Watchdog" }

$currentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$powerShell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
$action = New-ScheduledTaskAction -Execute $powerShell -Argument (
    '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}" -Once' -f $Watchdog
) -WorkingDirectory $Root

$logon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$repeat = New-ScheduledTaskTrigger -Once -At ((Get-Date).AddMinutes(1)) -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration ([TimeSpan]::MaxValue)

# Session unlock (8) covers workstation wake back into the interactive session.
$unlock = New-CimInstance -CimClass (Get-CimClass -Namespace Root/Microsoft/Windows/TaskScheduler -ClassName MSFT_TaskSessionStateChangeTrigger) -ClientOnly
$unlock.Enabled = $true
$unlock.StateChange = 8
$unlock.UserId = $currentUser

$principal = New-ScheduledTaskPrincipal -UserId $currentUser -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask -TaskName "MicrotaskAutopilotWatchdog" -Action $action -Trigger @($logon, $repeat, $unlock) -Settings $settings -Principal $principal -Description "Recover the local Microtask Autopilot dashboard at logon, session unlock, and every 5 minutes." -Force | Out-Null

Start-ScheduledTask -TaskName "MicrotaskAutopilotWatchdog"
Write-Host "Installed/updated MicrotaskAutopilotWatchdog for logon, session unlock, and every 5 minutes."
Write-Host "The task checks http://127.0.0.1:8765/ and the dealwork_receiver process, then restarts scripts/start-autopilot.ps1 only when needed."
