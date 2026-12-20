# AirCast "Open in player" (Windows): opens the original recording in VLC. Started by the aircastplayer:// link in the browser.
# It only opens a recording file inside this PC's NAS folder (for example Z:\). Nothing else can be started through it.
param([string]$Link)
$ErrorActionPreference = "Stop"
$cfg = Get-Content (Join-Path $PSScriptRoot "player_config.json") -Raw | ConvertFrom-Json
Add-Type -AssemblyName System.Web
$rel = [System.Web.HttpUtility]::ParseQueryString(([uri]$Link).Query)["rel"]
$root = $cfg.nas_root.TrimEnd("\", "/") + "\"
$ok = $rel -and -not $rel.Contains("..") -and -not [System.IO.Path]::IsPathRooted($rel) -and ($rel -match "\.(mxf|mp4|mov)$")
if (-not $ok) { exit 1 }
$path = $root + ($rel -replace "/", "\")
if (-not (Test-Path -LiteralPath $path)) {
  Add-Type -AssemblyName PresentationFramework
  [System.Windows.MessageBox]::Show("The file cannot be reached from this PC:`n$path`n`nCheck that $root opens in File Explorer.", "AirCast") | Out-Null
  exit 1
}
Start-Process -FilePath $cfg.vlc_path -ArgumentList @("--no-one-instance", "`"$path`"")

