# Makes AirCast start by itself when you log in to this PC, and restart if a part stops (Task Scheduler, no admin needed).
# For an unattended PC: turn on automatic sign-in for this user, and make sure the NAS login is stored (cmdkey), and stop the PC sleeping.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
if (-not (Test-Path "$Root\.env.windows")) { throw "Run windows\setup_windows.ps1 first." }
$user = "$env:USERDOMAIN\$env:USERNAME"
foreach ($s in "api", "worker", "indexer") {
    $act = New-ScheduledTaskAction -Execute "powershell.exe" -WorkingDirectory $Root `
        -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PSScriptRoot\run_service.ps1`" $s"
    $trg = New-ScheduledTaskTrigger -AtLogOn -User $user
    $set = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName "AirCast-$s" -Action $act -Trigger $trg -Settings $set -Force | Out-Null
    Stop-ScheduledTask -TaskName "AirCast-$s" -ErrorAction SilentlyContinue
    Start-ScheduledTask -TaskName "AirCast-$s"
}
$port = "8000"; $m = Select-String -Path "$Root\.env.windows" -Pattern '^AIRCAST_PORT="?(\d+)' -ErrorAction SilentlyContinue | Select-Object -First 1; if ($m) { $port = $m.Matches[0].Groups[1].Value }
Write-Host "AirCast now starts automatically at login. Open http://localhost:$port . Logs: $Root\logs"
