@echo off
setlocal
cd /d "%~dp0"
title Geo-Silhouette Studio V4 - Tile Cache Hotfix

echo ============================================================
echo Geo-Silhouette Studio V4 - Windows Tile Cache Hotfix
echo ============================================================
echo.
echo Close Geo-Silhouette Studio before continuing.
echo This reapplies the V4 engine patches from the saved upstream backups.
echo.
if not exist ".venv\Scripts\python.exe" (
    echo ERROR: The Studio virtual environment was not found.
    echo Run SETUP.bat successfully first.
    goto failed
)
if not exist "geo-silhouette\tile_bank.py" (
    echo ERROR: The downloaded engine was not found.
    echo Run SETUP.bat successfully first.
    goto failed
)

".venv\Scripts\python.exe" patch_engine.py
if errorlevel 1 goto failed

echo.
echo SUCCESS: Windows-safe tile caching has been installed.
echo You can now run START.bat and try the retained frame archive or a short test render.
echo.
pause
exit /b 0

:failed
echo.
echo HOTFIX FAILED. Keep this console output for troubleshooting.
echo.
pause
exit /b 1
