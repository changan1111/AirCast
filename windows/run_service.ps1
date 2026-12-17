# Runs ONE AirCast process:  run_service.ps1 api | worker | indexer   (used by start_windows.ps1 and by Task Scheduler)
param([Parameter(Mandatory = $true)][ValidateSet("api", "worker", "indexer")][string]$Service)
. "$PSScriptRoot\_common.ps1"
$Root = Split-Path -Parent $PSScriptRoot
Import-AirCastEnv "$Root\.env.windows"
$py = "$Root\backend\.venv\Scripts\python.exe"
$port = if ($env:AIRCAST_PORT) { $env:AIRCAST_PORT } else { "8000" }
$args2 = switch ($Service) {
    "api"     { @("-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", $port, "--proxy-headers") }
    "worker"  { @("-m", "app.worker") }
    "indexer" { @("-m", "app.indexer") }
}
New-Item -ItemType Directory -Force -Path "$Root\logs" | Out-Null
$out = "$Root\logs\$Service.out.log"; $err = "$Root\logs\$Service.err.log"
foreach ($f in $out, $err) { if (Test-Path $f) { Move-Item -Force $f "$f.prev" } }     # keep the previous run's log
$p = Start-Process -FilePath $py -ArgumentList $args2 -WorkingDirectory "$Root\backend" -NoNewWindow -Wait -PassThru `
        -RedirectStandardOutput $out -RedirectStandardError $err
exit $p.ExitCode
