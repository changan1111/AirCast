# AirCast "Open in mpv" (Windows). Started by the aircast-mpv:// link in the browser.
# It only opens a recording file (.mxf .mp4 .mov) inside this PC's NAS folder, paused at the playhead. Nothing else can be started through it.
param([string]$Link)
$ErrorActionPreference = "Stop"
$cfg = Get-Content (Join-Path $PSScriptRoot "mpv_open_config.json") -Raw | ConvertFrom-Json
Add-Type -AssemblyName System.Web
$q = [System.Web.HttpUtility]::ParseQueryString(([uri]$Link).Query)
$rel = $q["rel"]
$t = $q["t"]
if (-not ($t -match '^[0-9]+(\.[0-9]+)?$')) { $t = "0" }
$root = $cfg.nas_root.TrimEnd("\", "/") + "\"
$ok = $rel -and -not $rel.Contains("..") -and -not [System.IO.Path]::IsPathRooted($rel) -and ($rel -match "\.(mxf|mp4|mov)$")
if (-not $ok) { exit 1 }
$path = $root + ($rel -replace "/", "\")
if (-not (Test-Path -LiteralPath $path)) {
  Add-Type -AssemblyName PresentationFramework
  [System.Windows.MessageBox]::Show("The file cannot be reached from this PC:`n$path`n`nCheck that $root opens in File Explorer.", "AirCast") | Out-Null
  exit 1
}
Start-Process -FilePath $cfg.mpv_path -ArgumentList @("--pause", "--start=$t", ('"' + $path + '"'))
