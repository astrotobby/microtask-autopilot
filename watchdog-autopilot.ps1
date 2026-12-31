[CmdletBinding()]
param(
    [switch]$Once,
    [ValidateRange(30, 900)]
    [int]$IntervalSeconds = 180
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$target = Join-Path $root "microtask_monitor\local_server.py"
if (-not $env:AUTOPILOT_RUNTIME) { $env:AUTOPILOT_RUNTIME = "local" }
if (-not $env:AUTOPILOT_ALLOW_PAID_RUNNER) { $env:AUTOPILOT_ALLOW_PAID_RUNNER = "0" }
if (-not $env:AUTOPILOT_ENABLE_CLOUD_AI) { $env:AUTOPILOT_ENABLE_CLOUD_AI = "false" }
$logDir = Join-Path $root "data\goodluck_sales"
$logPath = Join-Path $logDir "watchdog.log"
$failurePath = Join-Path $logDir "watchdog-health-failures.txt"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

# Give the logon-triggered agent task a head start before the watchdog probes it.
if (-not $Once) {
    Start-Sleep -Seconds 20
}

function Write-Log([string]$message) {
    Add-Content -LiteralPath $logPath -Value ("{0} {1}" -f (Get-Date -Format o), $message)
}

function Get-FailureCount {
    try {
        return [Math]::Max(0, [int](Get-Content -LiteralPath $failurePath -Raw -ErrorAction Stop))
    } catch {
        return 0
    }
}

function Set-FailureCount([int]$value) {
    Set-Content -LiteralPath $failurePath -Value ([string][Math]::Max(0, $value)) -Encoding ascii
}

function Invoke-WatchdogCycle {
    # Only match the known local server command. Never terminate an unrelated Python process.
    $running = @(Get-CimInstance Win32_Process | Where-Object {
        ($_.Name -eq "python.exe" -or $_.Name -eq "py.exe") -and
        $_.CommandLine -and (
            $_.CommandLine.IndexOf($target, [StringComparison]::OrdinalIgnoreCase) -ge 0 -or
            $_.CommandLine -match '(?i)(^|[\\/])local_server\.py(?:\s|$)'
        )
    })

    # A file-backed heartbeat keeps liveness independent of SQLite contention.
    # Do not call database-backed dashboard/agent views from the watchdog.
    $healthy = $false
    try {
        $health = Invoke-RestMethod -Uri "http://127.0.0.1:8765/api/healthz" -TimeoutSec 3
        $healthy = ($health.ok -eq $true -and $health.scheduler.alive -eq $true)
    } catch {
        $healthy = $false
    }

    if ($healthy) {
        Set-FailureCount 0
        Write-Log "Agent and scheduler healthy; process count=$($running.Count)."
        return
    }

    $failures = (Get-FailureCount) + 1
    Set-FailureCount $failures

    if ($running.Count -gt 0 -and $failures -lt 2) {
        Write-Log "Health check failed ($failures/2); known agent process retained for one recovery interval."
        return
    }

    $knownIds = @($running | ForEach-Object { [int]$_.ProcessId })
    if ($running.Count -gt 0) {
        Write-Log "Health check failed $failures consecutive times; restarting only the known local_server.py process."
        foreach ($process in $running) {
            try {
                Stop-Process -Id ([int]$process.ProcessId) -Force -ErrorAction Stop
            } catch {
                Write-Log "Could not stop known agent PID $($process.ProcessId): $($_.Exception.Message)"
            }
        }
        Start-Sleep -Seconds 3
    }

    # Do not touch an unknown service that happens to own port 8765.
    $listeners = @(Get-NetTCPConnection -State Listen -LocalPort 8765 -ErrorAction SilentlyContinue)
    if ($listeners.Count -gt 0) {
        $unknown = @($listeners | Where-Object { $knownIds -notcontains [int]$_.OwningProcess })
        if ($unknown.Count -gt 0) {
            Write-Log "Port 8765 is owned by an unrecognized process; no process was terminated and no duplicate was launched."
            return
        }
    }

    Write-Log "Agent unavailable; starting start-autopilot.ps1 hidden."
    $launcher = Join-Path $root "start-autopilot.ps1"
    Start-Process -FilePath "powershell.exe" -ArgumentList @(
        "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", $launcher
    ) -WindowStyle Hidden | Out-Null
    Write-Log "Agent launcher started hidden."
}

while ($true) {
    try {
        Invoke-WatchdogCycle
    } catch {
        Write-Log ("Watchdog cycle error: " + $_.Exception.Message)
    }
    if ($Once) {
        break
    }
    Start-Sleep -Seconds $IntervalSeconds
}