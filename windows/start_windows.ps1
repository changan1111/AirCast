# Starts AirCast in this window. Press Ctrl+C to stop everything. (For always-on use install_autostart.)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
if (-not (Test-Path "$Root\.env.windows")) { throw "Run windows\setup_windows.ps1 first." }
if (Get-ScheduledTask -TaskName "AirCast-*" -ErrorAction SilentlyContinue) { throw "AirCast is installed as automatic tasks. Run windows\uninstall_autostart.bat first, or use Task Scheduler to stop them." }
$procs = @()
foreach ($s in "api", "worker", "indexer") {
    $procs += Start-Process powershell.exe -PassThru -WindowStyle Hidden `
        -ArgumentList "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSScriptRoot\run_service.ps1`"", $s
}
$port = "8000"; $m = Select-String -Path "$Root\.env.windows" -Pattern '^AIRCAST_PORT="?(\d+)' -ErrorAction SilentlyContinue | Select-Object -First 1; if ($m) { $port = $m.Matches[0].Groups[1].Value }
Write-Host "AirCast is starting. Open http://localhost:$port   (logs: $Root\logs)   Ctrl+C to stop."
try {
    while ($true) {
        Start-Sleep 5
        foreach ($p in $procs) {
            if ($p.HasExited) { Write-Host "A process stopped. Look at the newest lines in logs\*.err.log" -ForegroundColor Red; return }
        }
    }
} finally {
    foreach ($p in $procs) { if (-not $p.HasExited) { & taskkill /PID $p.Id /T /F | Out-Null } }
    Write-Host "AirCast stopped."
}
