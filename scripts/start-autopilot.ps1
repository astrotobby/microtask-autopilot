$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $Root

$env:AUTOPILOT_RUNTIME = "local"
$env:AUTOPILOT_ALLOW_PAID_RUNNER = "0"
$env:AUTOPILOT_ENABLE_CLOUD_AI = "false"
$env:AUTOPILOT_LLM_ROUTER_ENABLED = "1"

Write-Output "Running credential doctor (secrets are never printed)..."
py -3 -m microtask_monitor.doctor

function Test-Healthy {
    try {
        $health = Invoke-RestMethod -Uri "http://127.0.0.1:8765/api/healthz" -TimeoutSec 3
        return ($health.ok -eq $true)
    } catch {
        return $false
    }
}

function Start-DealworkReceiver {
    $tokenPresent = $false
    try {
        $doctor = py -3 -m microtask_monitor.doctor --json | ConvertFrom-Json
        $deal = @($doctor.platforms) | Where-Object { $_.id -eq "dealwork" }
        $tokenPresent = ($deal.status -eq "LIVE")
    } catch {
        $tokenPresent = $false
    }
    if (-not $tokenPresent) {
        Write-Output "Dealwork receiver skipped: no agent token is stored."
        return
    }
    $existing = Get-CimInstance Win32_Process -Filter "Name='py.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine.Contains("microtask_monitor.dealwork_receiver") }
    if ($existing) {
        Write-Output "Dealwork receiver already running."
        return
    }
    Start-Process -FilePath "py" -ArgumentList @("-3", "-m", "microtask_monitor.dealwork_receiver", "run") -WorkingDirectory $Root -WindowStyle Hidden | Out-Null
    Write-Output "Dealwork receiver start requested."
}

function Start-LocalServer {
    if (Test-Healthy) {
        Write-Output "Local dashboard already healthy on http://127.0.0.1:8765/"
        return
    }
    Start-Process -FilePath "py" -ArgumentList @("-3", "-u", ".\microtask_monitor\local_server.py") -WorkingDirectory $Root -WindowStyle Hidden | Out-Null
    Start-Sleep -Seconds 4
}

Start-DealworkReceiver
Start-LocalServer

$failures = 0
while ($true) {
    if (Test-Healthy) {
        $failures = 0
        try {
            $target = Invoke-RestMethod -Uri "http://127.0.0.1:8765/api/daily-target" -TimeoutSec 5
            Write-Output ("`$10/day recorded progress: received ${0:N2} remaining ${1:N2}" -f [double]$target.received_usd_today, [double]$target.remaining_usd)
        } catch {
            Write-Output "Daily target endpoint is not reachable yet."
        }
        Start-DealworkReceiver
    } else {
        $failures += 1
        Write-Output "Health check failed ($failures). Restarting the local server and receiver if needed."
        Start-LocalServer
        Start-DealworkReceiver
    }
    Start-Sleep -Seconds 60
}
