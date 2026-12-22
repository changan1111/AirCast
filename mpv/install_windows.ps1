# Run ONCE on each Windows editor PC (no administrator rights needed):
#   right-click this file > Run with PowerShell
# 1) puts the AirCast script into mpv   2) writes your settings   3) makes the "Open in mpv" button in AirCast work (aircast-mpv:// link)
$ErrorActionPreference = "Stop"
$here = $PSScriptRoot

# --- find mpv
$mpv = $null
$cmd = Get-Command mpv.exe -ErrorAction SilentlyContinue
if ($cmd) { $mpv = $cmd.Source }
if (-not $mpv) {
  foreach ($c in @("C:\Program Files\mpv\mpv.exe", "C:\mpv\mpv.exe", (Join-Path $env:LOCALAPPDATA "Programs\mpv\mpv.exe"), (Join-Path $env:USERPROFILE "scoop\apps\mpv\current\mpv.exe"))) {
    if (Test-Path $c) { $mpv = $c; break }
  }
}
if (-not $mpv) { $mpv = Read-Host "Full path of mpv.exe" }
if (-not (Test-Path $mpv)) { throw "mpv.exe not found: $mpv" }

# --- ask
$server = Read-Host "AirCast address, exactly as you open it in the browser, with its port (http://NAME:PORT)"
$nas = ""
while (-not $nas) { $nas = (Read-Host "Recordings folder on this PC, for example \\NAS-NAME\INGEST\BASEBAND_INGEST").Trim().Trim('"') }
$token = Read-Host "Your mpv token (AirCast: user menu > My mpv token). Press Enter to add it later"

# --- mpv config folder: a portable_config next to mpv.exe wins, else %APPDATA%\mpv
$portable = Join-Path (Split-Path $mpv) "portable_config"
$conf = if (Test-Path $portable) { $portable } else { Join-Path $env:APPDATA "mpv" }
New-Item -ItemType Directory -Force -Path (Join-Path $conf "scripts"), (Join-Path $conf "script-opts") | Out-Null
Copy-Item (Join-Path $here "aircast.lua") (Join-Path $conf "scripts\aircast.lua") -Force
$cf = Join-Path $conf "script-opts\aircast.conf"
if (Test-Path $cf) { Copy-Item $cf "$cf.bak" -Force }
Set-Content -Path $cf -Encoding ASCII -Value @("server=$server", "token=$token", "nas_root=$nas")

# --- the aircast-mpv:// link (current user only)
$dest = Join-Path $env:LOCALAPPDATA "AirCastMpv"
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Copy-Item (Join-Path $here "aircast_mpv_open.ps1") $dest -Force
@{ nas_root = $nas; mpv_path = $mpv } | ConvertTo-Json | Set-Content (Join-Path $dest "mpv_open_config.json")
$key = "HKCU:\Software\Classes\aircast-mpv"
New-Item -Path $key -Force | Out-Null
Set-ItemProperty -Path $key -Name "(Default)" -Value "URL:AirCast mpv"
New-ItemProperty -Path $key -Name "URL Protocol" -Value "" -Force | Out-Null
New-Item -Path "$key\shell\open\command" -Force | Out-Null
$run = 'powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + (Join-Path $dest "aircast_mpv_open.ps1") + '" "%1"'
Set-ItemProperty -Path "$key\shell\open\command" -Name "(Default)" -Value $run

Write-Host ""
Write-Host "Done."
Write-Host "  mpv:      $mpv"
Write-Host "  settings: $cf"
if (-not $token) { Write-Host "  Add your token to that file (token=...) before you send pieces." }
Write-Host "In AirCast, press 'Open in mpv' in the editor. The first time, the browser asks to allow it: tick 'always allow'."
Read-Host "Press Enter to close"
