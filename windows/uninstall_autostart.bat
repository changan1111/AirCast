@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall_autostart.ps1" %*
if errorlevel 1 echo. & echo Something went wrong. Read the message above.
pause
