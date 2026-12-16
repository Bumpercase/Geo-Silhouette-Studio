@echo off
setlocal EnableExtensions
cd /d "%~dp0"
cls
echo ================================================================
echo             GEO-SILHOUETTE STUDIO V4 RELEASE
echo ================================================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo ERROR: The virtual environment is missing. Run SETUP.bat first.
    goto :fail
)
if not exist "geo-silhouette\main.py" (
    echo ERROR: The original rendering engine is missing. Run SETUP.bat first.
    goto :fail
)
set "PYTHON=%CD%\.venv\Scripts\python.exe"
if not exist "geo-silhouette\.studio_v4_patched" (
    echo Applying and validating V4 engine patches...
    "%PYTHON%" patch_engine.py
    if errorlevel 1 goto :patch_failed
)
"%PYTHON%" -c "import fastapi,uvicorn,multipart,psutil" >nul 2>nul
if errorlevel 1 (
    echo ERROR: Studio dependencies are missing. Run SETUP.bat again.
    goto :fail
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%CD%\launch_v4.ps1"
if errorlevel 1 goto :fail
exit /b 0

:patch_failed
echo ERROR: V4 engine patching failed. Keep this console output for troubleshooting.
:fail
echo.
pause
exit /b 1
