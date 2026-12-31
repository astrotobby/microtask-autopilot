$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

# Idempotent startup: reuse a healthy local agent instead of spawning duplicate schedulers.
try {
    $ExistingHealth = Invoke-RestMethod -Uri "http://127.0.0.1:8765/api/healthz" -TimeoutSec 3
    if ($ExistingHealth.ok -eq $true) {
        Write-Output "Microtask Autopilot is already healthy on 127.0.0.1:8765; startup skipped."
        exit 0
    }
} catch {
    # No healthy listener: continue with the normal free-first startup path.
}
$ExistingListener = Get-NetTCPConnection -State Listen -LocalPort 8765 -ErrorAction SilentlyContinue
if ($ExistingListener) {
    throw "Port 8765 is occupied by an unhealthy process. Inspect it before starting a second agent."
}

# Create a per-user local API key once. It is stored in Windows user environment, never in project files.
$QwenApiKey = [Environment]::GetEnvironmentVariable("QWEN_LOCAL_API_KEY", "User")
if ([string]::IsNullOrWhiteSpace($QwenApiKey)) {
    $Bytes = New-Object byte[] 32
    $Rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $Rng.GetBytes($Bytes) } finally { $Rng.Dispose() }
    $QwenApiKey = ([BitConverter]::ToString($Bytes)).Replace("-", "").ToLowerInvariant()
    [Environment]::SetEnvironmentVariable("QWEN_LOCAL_API_KEY", $QwenApiKey, "User")
}
$env:QWEN_LOCAL_API_KEY = $QwenApiKey

# Local-only $0/day profile: no paid cloud host, no paid runner, no cloud AI.
$env:AUTOPILOT_RUNTIME = "local"
$env:AUTOPILOT_ENABLE_CLOUD_AI = "false"
# Free-first hybrid worker: LLMRouter (Gemini Flash Lite, then OpenRouter Free), followed by the configured OpenCode fallback. Paid providers stay disabled in the LLM worker config.
$env:AUTOPILOT_AI_STRATEGY = "hybrid"
$env:AUTOPILOT_LLM_ROUTER_ENABLED = "1"
$env:AUTOPILOT_AI_RUNNER = "opencode"
$env:AUTOPILOT_OPENCODE_MODEL = "opencode/deepseek-v4.1-flash-free"
$env:AUTOPILOT_ALLOW_PAID_RUNNER = "0"
$env:AUTOPILOT_AI_PROVIDER = "llama_cpp"
$env:AUTOPILOT_LLAMACPP_URL = "http://127.0.0.1:9931/v1"
$env:AUTOPILOT_LLAMACPP_MODEL = "qwen3-0.6b"
$env:AUTOPILOT_LLAMACPP_API_KEY = $QwenApiKey
$env:AUTOPILOT_BEDROCK_TOKEN_LIMIT = "24000"

# Keep the small PC responsive: Qwen is an optional local fallback, not a reason to starve Windows.
# A 2.5 GB free-memory floor protects the dashboard, scheduler and desktop from model-load pressure.
$QwenMinimumFreeMemoryGB = 2.5
$QwenFreeMemoryGB = 0.0
try {
    $OsMemory = Get-CimInstance Win32_OperatingSystem
    $QwenFreeMemoryGB = [math]::Round($OsMemory.FreePhysicalMemory / 1MB, 2)
} catch {
    Write-Output "Qwen autostart skipped: free-memory check was unavailable."
}
$QwenListener = Get-NetTCPConnection -State Listen -LocalPort 9931 -ErrorAction SilentlyContinue
if ($QwenListener) {
    Write-Output "Qwen API already listening on 127.0.0.1:9931; not starting a duplicate."
} elseif ($QwenFreeMemoryGB -ge $QwenMinimumFreeMemoryGB) {
    $QwenLauncher = Join-Path $PSScriptRoot "start-qwen-server.ps1"
    $QwenStdOut = Join-Path $env:LOCALAPPDATA "Temp\microtask-autopilot-qwen.log"
    $QwenStdErr = Join-Path $env:LOCALAPPDATA "Temp\microtask-autopilot-qwen-error.log"
    Start-Process -FilePath "powershell.exe" -WindowStyle Hidden -RedirectStandardOutput $QwenStdOut -RedirectStandardError $QwenStdErr -ArgumentList @("-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-ExecutionPolicy", "Bypass", "-File", $QwenLauncher) | Out-Null
    Write-Output "Qwen fallback launch requested; diagnostics: $QwenStdOut"
} else {
    Write-Output ("Qwen autostart deferred: only {0} GB RAM is free (requires {1} GB). OpenCode remains primary." -f $QwenFreeMemoryGB, $QwenMinimumFreeMemoryGB)
}

Write-Output "Microtask Autopilot worker runner: Gemini Flash Lite / OpenRouter Free first, OpenCode / DeepSeek fallback"
Write-Output "Application drafting assistant: local Qwen3-0.6B via llama.cpp (rules fallback if unavailable)"
Write-Output "Paid model fallback: disabled (set AUTOPILOT_ALLOW_PAID_RUNNER=1 only when deliberately funding API usage)"

py -3 -u .\microtask_monitor\local_server.py
