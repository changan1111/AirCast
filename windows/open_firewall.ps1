# Lets other computers on the office network open AirCast (port 8000). Run as Administrator (use open_firewall.bat).
$ErrorActionPreference = "Stop"
if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Right-click open_firewall.bat and choose 'Run as administrator'."
}
New-NetFirewallRule -DisplayName "AirCast web (8000)" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private,Domain | Out-Null
Write-Host "Port 8000 is open for Private and Domain networks."
