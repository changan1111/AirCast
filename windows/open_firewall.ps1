# Lets other computers on the office network open AirCast (the port in .env.windows). Run as Administrator (use open_firewall.bat).
$ErrorActionPreference = "Stop"
if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Right-click open_firewall.bat and choose 'Run as administrator'."
}
$Root = Split-Path -Parent $PSScriptRoot
$port = "8000"; $m = Select-String -Path "$Root\.env.windows" -Pattern '^AIRCAST_PORT="?(\d+)' -ErrorAction SilentlyContinue | Select-Object -First 1; if ($m) { $port = $m.Matches[0].Groups[1].Value }
New-NetFirewallRule -DisplayName "AirCast web ($port)" -Direction Inbound -Protocol TCP -LocalPort $port -Action Allow -Profile Private,Domain | Out-Null
Write-Host "Port $port is open for Private and Domain networks."
