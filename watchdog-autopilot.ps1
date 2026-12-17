$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$target = Join-Path $root "microtask_monitor\local_server.py"
$logDir = Join-Path $root "data\goodluck_sales"
$logPath = Join-Path $logDir "watchdog.log"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

function Write-Log([string]$message) {
    Add-Content -LiteralPath $logPath -Value ("{0} {1}" -f (Get-Date -Format o), $message)
}

try {
    # Check the real local HTTP service first. The launcher uses a relative
    # script path, so comparing only the absolute target path caused false
    # "process missing" results and repeated duplicate launch attempts.
    $running = @(Get-CimInstance Win32_Process | Where-Object {
        ($_.Name -eq "python.exe" -or $_.Name -eq "py.exe") -and
        $_.CommandLine -and (
            $_.CommandLine.IndexOf($target, [StringComparison]::OrdinalIgnoreCase) -ge 0 -or
            $_.CommandLine -match '(?i)(^|[\\/])local_server\.py(?:\s|$)'
        )
    })

    $healthy = $false
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:8765/" -TimeoutSec 6
        $healthy = ($response.StatusCode -eq 200)
    } catch {
        $healthy = $false
    }

    if ($healthy) {
        if ($running.Count -gt 0) {
            Write-Log "Agent healthy (HTTP 200); process count=$($running.Count)."
        } else {
            Write-Log "Agent healthy (HTTP 200); relative-path process not attributed. No duplicate started."
        }
        exit 0
    }

    if ($running.Count -gt 0) {
        Write-Log "Agent process exists but HTTP health check failed; leaving it intact for this pass."
        exit 0
    }

    Write-Log "Agent missing and HTTP health check failed; starting start-autopilot.ps1."
    $launcher = Join-Path $root "start-autopilot.ps1"
    Start-Process -FilePath "powershell.exe" -ArgumentList @(
        "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", $launcher
    ) -WindowStyle Hidden | Out-Null
    Write-Log "Agent launcher started hidden."
} catch {
    Write-Log ("Watchdog error: " + $_.Exception.Message)
    exit 1
}
