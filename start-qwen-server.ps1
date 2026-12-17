$ErrorActionPreference = "Stop"
$Runtime = Join-Path $env:LOCALAPPDATA "Microsoft\WindowsApps\llama.exe"
$Model = Join-Path $env:LOCALAPPDATA "Qwen\models\Qwen3-0.6B-Q4_0.gguf"
$Port = 9931
$MutexName = "Local\AstroTobby-Qwen-9931"
$Mutex = [System.Threading.Mutex]::new($false, $MutexName)
$OwnsMutex = $false
try {
    $OwnsMutex = $Mutex.WaitOne(0)
    if (-not $OwnsMutex) {
        Write-Output "Another Qwen launcher owns the singleton lock; exiting."
        exit 0
    }

    if (!(Test-Path -LiteralPath $Runtime)) { throw "llama.cpp runtime is missing: $Runtime" }
    if (!(Test-Path -LiteralPath $Model)) { throw "Qwen GGUF model is missing: $Model" }

    # Require headroom before loading weights so the dashboard and Windows stay responsive.
    $OsMemory = Get-CimInstance Win32_OperatingSystem
    $FreeMemoryGB = [math]::Round($OsMemory.FreePhysicalMemory / 1MB, 2)
    if ($FreeMemoryGB -lt 2.5) {
        Write-Output "Qwen startup deferred: only $FreeMemoryGB GB RAM is free; 2.5 GB is required."
        exit 0
    }

    # A listener check makes repeated logon/watchdog invocations idempotent.
    $Existing = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue
    if ($Existing) {
        Write-Output "Qwen API already has a listener on 127.0.0.1:$Port; not starting a duplicate."
        exit 0
    }

    $Key = [Environment]::GetEnvironmentVariable("QWEN_LOCAL_API_KEY", "User")
    if ([string]::IsNullOrWhiteSpace($Key)) {
        $Bytes = New-Object byte[] 32
        $Rng = [Security.Cryptography.RandomNumberGenerator]::Create()
        try { $Rng.GetBytes($Bytes) } finally { $Rng.Dispose() }
        $Key = ([BitConverter]::ToString($Bytes)).Replace("-", "").ToLowerInvariant()
        [Environment]::SetEnvironmentVariable("QWEN_LOCAL_API_KEY", $Key, "User")
    }
    $env:QWEN_LOCAL_API_KEY = $Key

    Write-Output "Qwen3-0.6B local API starting on 127.0.0.1:$Port (singleton protected)."
    & $Runtime serve --model $Model --alias "qwen3-0.6b" --host 127.0.0.1 --port $Port --api-key $Key --reasoning off --ctx-size 2048 --threads 2 --threads-batch 2 --batch-size 256 --ubatch-size 128 --predict 512
    if ($LASTEXITCODE -ne 0) { throw "llama.cpp exited with code $LASTEXITCODE." }
}
finally {
    if ($OwnsMutex) {
        try { $Mutex.ReleaseMutex() } catch {}
    }
    $Mutex.Dispose()
}
