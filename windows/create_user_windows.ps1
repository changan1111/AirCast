# windows\create_user_windows.ps1 USERNAME ROLE [Display Name]      ROLE = admin | editor | approver   (asks for the password)
$ErrorActionPreference = "Stop"
. "$PSScriptRoot\_common.ps1"
$Root = Split-Path -Parent $PSScriptRoot
if ($args.Count -lt 2) { throw "usage: create_user_windows.bat USERNAME admin|editor|approver [Display Name]" }
Import-AirCastEnv "$Root\.env.windows"
Push-Location "$Root\backend"
try { Exec "$Root\backend\.venv\Scripts\python.exe" (@("-m", "app.cli", "create-user") + [string[]]$args) } finally { Pop-Location }
