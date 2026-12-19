$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$currentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$powerShell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
$launcher = Join-Path $root "start-autopilot.ps1"
$watchdog = Join-Path $root "watchdog-autopilot.ps1"

if (-not (Test-Path -LiteralPath $launcher)) { throw "Missing agent launcher: $launcher" }
if (-not (Test-Path -LiteralPath $watchdog)) { throw "Missing watchdog: $watchdog" }

$agentAction = New-ScheduledTaskAction -Execute $powerShell -Argument ('-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}"' -f $launcher) -WorkingDirectory $root
$watchdogAction = New-ScheduledTaskAction -Execute $powerShell -Argument ('-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}"' -f $watchdog) -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$principal = New-ScheduledTaskPrincipal -UserId $currentUser -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask -TaskName "MicrotaskAutopilotLocalAgent" -Action $agentAction -Trigger $trigger -Settings $settings -Principal $principal -Description "Start the local Microtask Autopilot agent at user sign-in." -Force | Out-Null
Register-ScheduledTask -TaskName "MicrotaskAutopilotWatchdog" -Action $watchdogAction -Trigger $trigger -Settings $settings -Principal $principal -Description "Continuously verify and recover the local agent and scheduler." -Force | Out-Null

# On AC power, keep Windows awake so account sessions and scheduled work remain available.
# The battery sleep policy is left unchanged.
& powercfg.exe /change standby-timeout-ac 0
if ($LASTEXITCODE -ne 0) { Write-Warning "Could not change AC sleep timeout; check the active Windows power plan." }

Start-ScheduledTask -TaskName "MicrotaskAutopilotLocalAgent"
Start-Sleep -Seconds 8
Start-ScheduledTask -TaskName "MicrotaskAutopilotWatchdog"
Write-Host "Installed/updated both current-user tasks. The agent and watchdog now start at sign-in."
Write-Host "The watchdog checks HTTP health and scheduler heartbeat every 180 seconds."
Write-Host "This keeps the local engine available while this PC is powered, connected, and the Windows user session is active."