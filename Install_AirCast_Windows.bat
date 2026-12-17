@echo off
rem One-click installer for Windows. Double-click this file. (Keep the AirCast folder somewhere simple like C:\AirCast, NOT inside OneDrive.)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows\install_aircast.ps1"
if errorlevel 1 echo. & echo Something went wrong. Read the message above, or send logs\install.log to support.
pause
