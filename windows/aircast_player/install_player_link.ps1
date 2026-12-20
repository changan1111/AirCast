# Run ONCE on each editor PC (no administrator rights needed):
#   right-click this file > Run with PowerShell
# Registers the aircastplayer:// link so the "Open in player" button in AirCast starts VLC.
$ErrorActionPreference = "Stop"
$nas = Read-Host "Where is the NAS recordings folder on this PC? (press Enter for Z:\)"; if (-not $nas) { $nas = "Z:\" }
$vlc = "C:\Program Files\VideoLAN\VLC\vlc.exe"
if (-not (Test-Path $vlc)) { $vlc = Read-Host "Full path of vlc.exe" }
$dest = Join-Path $env:LOCALAPPDATA "AirCastPlayer"
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Copy-Item (Join-Path $PSScriptRoot "aircast_player.ps1") $dest -Force
@{ nas_root = $nas; vlc_path = $vlc } | ConvertTo-Json | Set-Content (Join-Path $dest "player_config.json")
$key = "HKCU:\Software\Classes\aircastplayer"
New-Item -Path $key -Force | Out-Null
Set-ItemProperty -Path $key -Name "(Default)" -Value "URL:AirCast Player"
New-ItemProperty -Path $key -Name "URL Protocol" -Value "" -Force | Out-Null
New-Item -Path "$key\shell\open\command" -Force | Out-Null
$cmd = 'powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + (Join-Path $dest "aircast_player.ps1") + '" "%1"'
Set-ItemProperty -Path "$key\shell\open\command" -Name "(Default)" -Value $cmd
Write-Host "Done. In AirCast, press Open in player on a recording. The first time, the browser asks to allow it: tick 'always allow'."
