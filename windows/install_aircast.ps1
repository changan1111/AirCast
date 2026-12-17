# ONE-CLICK installer for Windows 10/11 (no Docker). Double-click Install_AirCast_Windows.bat in the AirCast folder.
# It asks a few questions FIRST, then installs everything by itself: FFmpeg, Node, Python, PostgreSQL, the database, the web screens,
# your admin login, automatic start at login, and (if you say yes) access from other PCs. Safe to run again.
$ErrorActionPreference = "Stop"
. "$PSScriptRoot\_common.ps1"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
New-Item -ItemType Directory -Force -Path "$Root\logs" | Out-Null
try { Start-Transcript -Path "$Root\logs\install.log" -Append | Out-Null } catch { }
function Say([string]$m) { Write-Host "`n== $m" -ForegroundColor Cyan }
function Plain([Security.SecureString]$s) { [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)) }

Write-Host "`nAirCast one-click installer" -ForegroundColor Green
Write-Host "Answer 4 short questions, then leave it running (about 10 to 20 minutes, it downloads programs)." -ForegroundColor Green
Write-Host "Windows may show a few 'Do you want to allow this app to make changes?' windows: say Yes.`n"

# ---------------------------------------------------------------- questions
$nas = (Read-Host "1/4  Folder where the recordings are (a network path like \\NAS-NAME\INGEST\BASEBAND_INGEST)").Trim().Trim('"')
if (-not $nas) { throw "A folder is needed. Run the installer again." }
if ($nas -match '^[A-Za-z]:\\' -and -not ($nas -match '^[Cc]:\\')) {
    Write-Host "A mapped drive letter ($nas) is NOT visible to AirCast running in the background. Use the network path (\\server\share\folder) instead." -ForegroundColor Yellow
    throw "Use the network path, not a drive letter."
}
$nasUser = Read-Host "     NAS user name (press Enter if this PC can already open that folder)"
$nasPass = ""
if ($nasUser) { $nasPass = Plain (Read-Host "     NAS password" -AsSecureString) }

$admin = (Read-Host "2/4  Your AirCast admin user name [admin]").Trim().ToLower()
if (-not $admin) { $admin = "admin" }
if ($admin -notmatch '^[a-z0-9._-]{3,32}$') { throw "The user name must be 3 to 32 letters, digits, dot, dash or underscore." }
while ($true) {
    $p1 = Plain (Read-Host "3/4  Choose your admin password (12 or more characters, with upper and lower case letters and a digit)" -AsSecureString)
    $p2 = Plain (Read-Host "     Type it again" -AsSecureString)
    if ($p1 -ne $p2) { Write-Host "The two passwords are different. Try again." -ForegroundColor Yellow; continue }
    if ($p1.Length -lt 12 -or $p1.ToLower() -ceq $p1 -or $p1.ToUpper() -ceq $p1 -or $p1 -notmatch '\d') {
        Write-Host "Too weak: it needs 12 or more characters, upper AND lower case letters, and a digit." -ForegroundColor Yellow; continue
    }
    break
}
$fw = (Read-Host "4/4  Let other computers in the office open AirCast? [Y/n]").Trim().ToLower()
$openFirewall = ($fw -ne "n" -and $fw -ne "no")

if (-not (Test-Path -LiteralPath $nas)) {
    Write-Host "`nNote: this PC cannot open '$nas' right now. Installation continues; fix the NAS login or path later in .env.windows (AIRCAST_NAS_ROOT)." -ForegroundColor Yellow
}
if ($nasUser) {
    $server = ($nas -replace '^\\\\', '').Split('\')[0]
    if ($server) { & cmdkey /add:$server /user:$nasUser /pass:$nasPass | Out-Null; Write-Host "NAS login stored for $server." }
}

# ---------------------------------------------------------------- install
$pg = New-RandomHex 12          # the password of the new PostgreSQL 'postgres' user; kept only during this installation
Say "Installing (programs, database, web screens). Please wait."
& "$PSScriptRoot\setup_windows.ps1" -Unattended -NasRoot $nas -PgPassword $pg
Import-AirCastEnv "$Root\.env.windows"

Say "Creating your admin login"
$env:AIRCAST_NEW_PASSWORD = $p1
try {
    Push-Location "$Root\backend"
    $out = & "$Root\backend\.venv\Scripts\python.exe" -m app.cli create-user $admin admin "Administrator" 2>&1
    if ($LASTEXITCODE -ne 0) {
        if (($out | Out-String) -match "duplicate|already exists|UniqueViolation") { Write-Host "The user '$admin' already exists: kept as it is (its password is unchanged)." -ForegroundColor Yellow }
        else { throw ("Could not create the admin login: " + ($out | Out-String)) }
    } else { Write-Host ($out | Out-String).Trim() }
} finally { Pop-Location; Remove-Item Env:AIRCAST_NEW_PASSWORD -ErrorAction SilentlyContinue }

Say "Making AirCast start by itself when you log in"
& "$PSScriptRoot\install_autostart.ps1"

if ($openFirewall) {
    Say "Letting other computers in (one more permission window)"
    try {
        Start-Process powershell.exe -Verb RunAs -Wait -ArgumentList "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSScriptRoot\open_firewall.ps1`""
    } catch { Write-Host "Skipped (permission was not given). You can do it later: right-click windows\open_firewall.bat > Run as administrator." -ForegroundColor Yellow }
}

# ---------------------------------------------------------------- wait until it answers, then open it
$port = if ($env:AIRCAST_PORT) { $env:AIRCAST_PORT } else { "8000" }
Say "Waiting for AirCast to start"
$up = $false
for ($i = 0; $i -lt 90; $i++) {
    try { $r = Invoke-RestMethod -Uri "http://localhost:$port/api/health" -TimeoutSec 3; if ($r.ok) { $up = $true; break } } catch { }
    Start-Sleep 2
}
if (-not $up) { Write-Host "AirCast did not answer yet. Look at the newest lines in $Root\logs\*.err.log, or restart the PC and try http://localhost:$port" -ForegroundColor Yellow }
else { Start-Process "http://localhost:$port" }
$ip = $null
try { $ip = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop | Where-Object { $_.IPAddress -notlike "169.254*" -and $_.IPAddress -ne "127.0.0.1" } | Select-Object -First 1).IPAddress } catch { }

Write-Host "`n=====================================================" -ForegroundColor Green
Write-Host " AirCast is installed." -ForegroundColor Green
Write-Host "  On this PC:        http://localhost:$port"
if ($openFirewall -and $ip) { Write-Host "  From other PCs:    http://${ip}:$port" }
Write-Host "  Sign in as:        $admin   (you will be asked to keep or change the password)"
Write-Host "  It starts by itself whenever you log in to this PC. For a PC that must run unattended: turn on automatic sign-in and stop the PC sleeping."
Write-Host "  Install log:       $Root\logs\install.log"
Write-Host "=====================================================" -ForegroundColor Green
try { Stop-Transcript | Out-Null } catch { }
