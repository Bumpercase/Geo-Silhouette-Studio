@echo off
setlocal EnableExtensions
cd /d "%~dp0"
echo ================================================================
echo       GEO-SILHOUETTE STUDIO V4 - ENGINE PATCH HOTFIX
echo ================================================================
echo.
if not exist ".venv\Scripts\python.exe" (
    echo ERROR: The Studio virtual environment was not found.
    echo Run SETUP.bat first, or restore the .venv folder.
    goto :fail
)
if not exist "geo-silhouette\main.py" (
    echo ERROR: The upstream engine was not found.
    echo Run SETUP.bat to download it first.
    goto :fail
)
echo Applying the corrected V4 source patches...
"%CD%\.venv\Scripts\python.exe" patch_engine.py
if errorlevel 1 goto :fail
echo.
echo PATCH COMPLETED. Run START.bat to launch the Studio.
pause
exit /b 0
:fail
echo.
echo PATCH FAILED. Keep this window open and share the complete error.
pause
exit /b 1
