# One-time setup on Windows 10/11 (no Docker). Safe to run again.
# Right-click > Run with PowerShell, or double-click setup_windows.bat. Needs internet and the "winget" tool (included in Windows 11).
# -Unattended (used by install_aircast.ps1, the one-click installer): never ask a question; -NasRoot sets the NAS folder; -PgPassword is the
# PostgreSQL "postgres" password (a fresh PostgreSQL is installed silently WITH this password).
param([switch]$Unattended, [string]$NasRoot = "", [string]$PgPassword = "")
$ErrorActionPreference = "Stop"
. "$PSScriptRoot\_common.ps1"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
if ($Root -match "OneDrive") {
    Write-Host "`nWARNING: this folder is inside OneDrive ($Root)." -ForegroundColor Yellow
    Write-Host "AirCast creates thousands of small files (Python and Node packages) and a settings file with passwords. OneDrive would sync all of it to the cloud and can lock files." -ForegroundColor Yellow
    Write-Host "Recommended: close this window, move the whole folder to C:\AirCast, and run setup again from there." -ForegroundColor Yellow
    if ($Unattended) { throw "Move the folder out of OneDrive (for example to C:\AirCast) and run the installer again." }
    if ((Read-Host "Continue here anyway? Type YES to continue") -ne "YES") { throw "Stopped. Move the folder out of OneDrive (for example to C:\AirCast) and run setup again." }
}
function Say([string]$m) { Write-Host "`n== $m" -ForegroundColor Cyan }

Say "1/6 Installing programs (FFmpeg, Node, PostgreSQL). Python is chosen in step 4."
if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
    throw "winget was not found. Update 'App Installer' in the Microsoft Store, or install Python (3.12 to 3.14), FFmpeg, Node.js LTS and PostgreSQL yourself, then run this again."
}
function Install-IfMissing([string]$Name, [scriptblock]$Test, [string]$Id) {
    if (& $Test) { Write-Host "$Name is already installed."; return }
    Write-Host "Installing $Name (winget may ask for permission)..."
    & winget install --id $Id -e --accept-source-agreements --accept-package-agreements
    Update-SessionPath
    if (-not (& $Test)) {
        throw "$Name is still not found after installing. Close this window, open a new one and run setup again (Windows sometimes needs a fresh session to see a new program)."
    }
}
Install-IfMissing "FFmpeg" { [bool](Get-Command ffmpeg -ErrorAction SilentlyContinue) } "Gyan.FFmpeg"
Install-IfMissing "Node.js" { [bool](Get-Command node -ErrorAction SilentlyContinue) } "OpenJS.NodeJS.LTS"
Update-SessionPath
$ff = (Get-Command ffmpeg).Source
$fp = (Get-Command ffprobe).Source

$psql = Find-Psql
if (-not $psql) {
    Write-Host "PostgreSQL is not installed. Installing the newest version with winget." -ForegroundColor Yellow
    if (-not $Unattended) { Write-Host "A setup window opens: keep the defaults and REMEMBER the 'postgres' password you choose." -ForegroundColor Yellow }
    foreach ($id in "PostgreSQL.PostgreSQL.18", "PostgreSQL.PostgreSQL.17", "PostgreSQL.PostgreSQL.16") {
        if ($Unattended -and $PgPassword) {
            # silent install: no windows, the 'postgres' password is the one we were given
            & winget install --id $id -e --accept-source-agreements --accept-package-agreements --override "--mode unattended --unattendedmodeui none --superpassword $PgPassword"
        } else {
            & winget install --id $id -e --accept-source-agreements --accept-package-agreements
        }
        Update-SessionPath
        $psql = Find-Psql
        if ($psql) { break }
    }
}
if (-not $psql) {
    Start-Process "https://www.enterprisedb.com/downloads/postgres-postgresql-downloads"
    throw "PostgreSQL could not be installed automatically. Install the newest version from the page that just opened (keep the defaults and REMEMBER the 'postgres' password), then run this setup again."
}
$svc = Get-Service -Name "postgresql*" -ErrorAction SilentlyContinue | Select-Object -First 1
if ($svc -and $svc.Status -ne "Running") { Start-Service $svc.Name; Start-Sleep 3 }
Write-Host "Using PostgreSQL at $psql"

Say "2/6 Creating the settings file (.env.windows)"
$envFile = Join-Path $Root ".env.windows"
if (-not (Test-Path $envFile)) {
    $tpl = "$PSScriptRoot\env.windows.template"; if (-not (Test-Path $tpl)) { $tpl = "$PSScriptRoot\env.windows" }
    $t = Get-Content -Raw $tpl
    $t = $t.Replace("__DBPASS__", (New-RandomHex 16)).Replace("__TOKENKEY__", (New-FernetKey)).Replace("__ROOT__", $Root)
    $t = $t.Replace("__FFMPEG__", $ff).Replace("__FFPROBE__", $fp)
    [IO.File]::WriteAllText($envFile, $t, (New-Object Text.UTF8Encoding $false))
    & icacls $envFile /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null
    Write-Host "created .env.windows (open it and set AIRCAST_NAS_ROOT to your NAS share)"
} else { Write-Host ".env.windows already exists: kept as it is" }
if ($NasRoot) {      # the NAS folder given to the installer
    $txt = Get-Content -Raw $envFile
    $txt = [regex]::Replace($txt, '(?m)^AIRCAST_NAS_ROOT=.*$', { param($m) 'AIRCAST_NAS_ROOT="' + $NasRoot + '"' })
    [IO.File]::WriteAllText($envFile, $txt, (New-Object Text.UTF8Encoding $false))
}
Import-AirCastEnv $envFile

Say "3/6 Creating the database"
if ($PgPassword) { $env:PGPASSWORD = $PgPassword } else {
    $secure = Read-Host "Password of the PostgreSQL 'postgres' user (chosen when PostgreSQL was installed)" -AsSecureString
    $env:PGPASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
}
$q = { param($sql) (& $psql -h localhost -U postgres -d postgres -tAc $sql) }
& $psql -h localhost -U postgres -d postgres -tAc "SELECT 1" | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Could not log in to PostgreSQL. Check the password and that the PostgreSQL service is running." }
if (-not ((& $q "SELECT 1 FROM pg_roles WHERE rolname='aircast'") -match "1")) { Exec $psql @("-h","localhost","-U","postgres","-d","postgres","-qc","CREATE ROLE aircast LOGIN") }
Exec $psql @("-h","localhost","-U","postgres","-d","postgres","-qc","ALTER ROLE aircast PASSWORD '$($env:AIRCAST_DB_PASSWORD)'")
if (-not ((& $q "SELECT 1 FROM pg_database WHERE datname='aircast'") -match "1")) { Exec $psql @("-h","localhost","-U","postgres","-d","postgres","-qc","CREATE DATABASE aircast OWNER aircast") }
Remove-Item Env:PGPASSWORD

Say "4/6 Choosing Python and installing the packages"
function Get-PythonCandidates {
    # Newest first: 3.14, 3.13, 3.12. Only Pythons that are already installed; others are left alone.
    $found = @()
    foreach ($v in "3.14", "3.13", "3.12") {
        $hit = $null
        $old = $ErrorActionPreference; $ErrorActionPreference = "Continue"       # "py -3.x" prints an error when that version is missing
        try {
            if (Get-Command py -ErrorAction SilentlyContinue) {
                $out = & py "-$v" -c "import sys;print(sys.executable)" 2>&1
                if ($LASTEXITCODE -eq 0 -and $out) {
                    $p = ($out | Select-Object -Last 1).ToString().Trim()
                    if (Test-Path $p) { $hit = $p }
                }
            }
        } finally { $ErrorActionPreference = $old }
        if (-not $hit) {
            $nodot = $v.Replace(".", "")
            foreach ($c in @("$env:LOCALAPPDATA\Programs\Python\Python$nodot\python.exe", "C:\Program Files\Python$nodot\python.exe", "C:\Python$nodot\python.exe")) {
                if (Test-Path $c) { $hit = $c; break }
            }
        }
        if ($hit) { $found += $hit }
    }
    return $found
}
function Try-Python([string]$PyExe) {
    Write-Host "Trying $PyExe ..."
    if (Test-Path "$Root\backend\.venv") { Remove-Item -Recurse -Force "$Root\backend\.venv" }
    try {
        Exec $PyExe @("-m", "venv", "$Root\backend\.venv")
        $v = "$Root\backend\.venv\Scripts\python.exe"
        Exec $v @("-m", "pip", "install", "-q", "--upgrade", "pip")
        Exec $v @("-m", "pip", "install", "-q", "-r", "$Root\backend\requirements.txt")
        return $true
    } catch {
        Write-Host "  The packages did not install on this Python ($($_.Exception.Message)). Trying the next one." -ForegroundColor Yellow
        return $false
    }
}
$used = $null
foreach ($c in (Get-PythonCandidates)) { if (Try-Python $c) { $used = $c; break } }
if (-not $used) {
    foreach ($id in "Python.Python.3.14", "Python.Python.3.13", "Python.Python.3.12") {
        Write-Host "Installing $id with winget (it may ask for permission)..."
        & winget install --id $id -e --accept-source-agreements --accept-package-agreements
        Update-SessionPath
        foreach ($c in (Get-PythonCandidates)) { if (Try-Python $c) { $used = $c; break } }
        if ($used) { break }
    }
}
if (-not $used) { throw "No Python 3.12 to 3.14 could install the AirCast packages. Send me the messages above." }
Write-Host "Using Python at $used"
$vpy = "$Root\backend\.venv\Scripts\python.exe"

Say "5/6 Building the web screens"
Push-Location "$Root\frontend"
try { Exec "npm.cmd" @("ci", "--no-audit", "--no-fund"); Exec "npm.cmd" @("run", "build") } finally { Pop-Location }

Say "6/6 Preparing folders and the database tables"
New-Item -ItemType Directory -Force -Path $env:AIRCAST_DATA_DIR, "$Root\logs" | Out-Null
Push-Location "$Root\backend"
try { Exec $vpy @("-m", "app.cli", "migrate") } finally { Pop-Location }

$port = if ($env:AIRCAST_PORT) { $env:AIRCAST_PORT } else { "8000" }
if (-not $Unattended) { Write-Host @"

Setup finished. Next:
  1. Open .env.windows and set AIRCAST_NAS_ROOT to your NAS share, e.g. \\NAS-NAME\INGEST\BASEBAND_INGEST
  2. Create your admin login:   windows\create_user_windows.bat admin admin
  3. Start AirCast:             windows\start_windows.bat
  4. Open  http://localhost:$port
  5. Other PCs need the firewall opened once (run as Administrator): windows\open_firewall.bat
  6. Optional, to start automatically when you log in:  windows\install_autostart.bat
"@
}
