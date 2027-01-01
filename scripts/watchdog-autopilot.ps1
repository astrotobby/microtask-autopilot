[CmdletBinding()]
param(
    [switch]$Once
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
if (-not (Test-Path -LiteralPath (Join-Path $Root "microtask_monitor\local_server.py"))) {
    $Root = $PSScriptRoot
}
$LogDir = Join-Path $Root "data\goodluck_sales"
$LogPath = Join-Path $LogDir "watchdog-scripts.log"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Write-Log([string]$Message) {
    Add-Content -LiteralPath $LogPath -Value ("{0} {1}" -f (Get-Date -Format o), $Message)
}

function Test-Dashboard {
    try {
        $page = Invoke-WebRequest -Uri "http://127.0.0.1:8765/" -TimeoutSec 3 -UseBasicParsing
        return ($page.StatusCode -ge 200 -and $page.StatusCode -lt 500)
    } catch {
        return $false
    }
}

function Test-DealworkReceiver {
    $running = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
        ($_.Name -eq "python.exe" -or $_.Name -eq "py.exe") -and
        $_.CommandLine -and $_.CommandLine.Contains("microtask_monitor.dealwork_receiver")
    })
    return ($running.Count -gt 0)
}

function Test-DealworkNeeded {
    try {
        $doctor = py -3 -m microtask_monitor.doctor --json | ConvertFrom-Json
        $deal = @($doctor.platforms) | Where-Object { $_.id -eq "dealwork" }
        return ($deal.status -eq "LIVE")
    } catch {
        return $false
    }
}

function Start-AutopilotHidden {
    $launcher = Join-Path $Root "scripts\start-autopilot.ps1"
    if (-not (Test-Path -LiteralPath $launcher)) {
        $launcher = Join-Path $Root "start-autopilot.ps1"
    }
    $existing = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
        $_.CommandLine -and (
            $_.CommandLine.Contains("scripts\start-autopilot.ps1") -or
            $_.CommandLine.Contains("scripts/start-autopilot.ps1") -or
            $_.CommandLine.Contains("microtask_monitor\local_server.py") -or
            $_.CommandLine.Contains("microtask_monitor/local_server.py")
        )
    })
    if ($existing.Count -gt 0 -and (Test-Dashboard)) {
        Write-Log "Dashboard already healthy; duplicate launcher skipped."
        return
    }
    Start-Process -FilePath "powershell.exe" -ArgumentList @(
        "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", $launcher
    ) -WorkingDirectory $Root -WindowStyle Hidden | Out-Null
    Write-Log "Started start-autopilot.ps1 hidden."
}

$dashboardOk = Test-Dashboard
$receiverNeeded = Test-DealworkNeeded
$receiverOk = (-not $receiverNeeded) -or (Test-DealworkReceiver)

if ($dashboardOk -and $receiverOk) {
    Write-Log "Healthy: dashboard and dealwork receiver check passed."
    if ($Once) { exit 0 }
} else {
    Write-Log ("Restart needed. dashboard={0} receiver_needed={1} receiver_ok={2}" -f $dashboardOk, $receiverNeeded, $receiverOk)
    Start-AutopilotHidden
}

if (-not $Once) {
    # The scheduled task also fires every 5 minutes; this loop covers an in-session watchdog process.
    while ($true) {
        Start-Sleep -Seconds 300
        if (-not (Test-Dashboard) -or ((Test-DealworkNeeded) -and -not (Test-DealworkReceiver))) {
            Write-Log "Periodic check failed; restarting only when needed."
            Start-AutopilotHidden
        } else {
            Write-Log "Periodic check healthy."
        }
    }
}
