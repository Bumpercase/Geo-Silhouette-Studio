@echo off
setlocal
cd /d "%~dp0"
echo This stops the Studio server only. Any detached render continues and can reconnect when START.bat is run again.
powershell -NoProfile -ExecutionPolicy Bypass -File "%CD%\stop_v5.ps1"
if errorlevel 1 pause
