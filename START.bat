@echo off
setlocal EnableExtensions
cd /d "%~dp0"
cls
echo ================================================================
echo                 GEO-SILHOUETTE STUDIO V3
echo ================================================================
echo.

if not exist ".venv\Scripts\python.exe" goto :setup_missing
if not exist "geo-silhouette\main.py" goto :engine_missing

set "PYTHON=%CD%\.venv\Scripts\python.exe"
if not exist "geo-silhouette\.studio_v3_patched" (
    echo Applying missing V3 engine patches...
    "%PYTHON%" patch_engine.py
    if errorlevel 1 goto :patch_failed
)

echo Checking Studio dependencies...
"%PYTHON%" -c "import fastapi,uvicorn,multipart" >nul 2>nul
if errorlevel 1 goto :dependencies_missing

echo Starting local server at http://127.0.0.1:8765
echo Keep this window open while the Studio is running.
echo Press CTRL+C here to stop the server.
echo.
start "" /min cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:8765"
"%PYTHON%" -m uvicorn server:app --host 127.0.0.1 --port 8765 --no-access-log
if errorlevel 1 goto :server_failed
exit /b 0

:setup_missing
echo ERROR: The virtual environment is missing. Run SETUP.bat first.
goto :fail
:engine_missing
echo ERROR: The original engine is missing. Run SETUP.bat first.
goto :fail
:patch_failed
echo ERROR: The upstream engine could not be patched.
goto :fail
:dependencies_missing
echo ERROR: Studio packages are missing. Run SETUP.bat again.
goto :fail
:server_failed
echo.
echo The local server stopped with an error. Check the message above.
:fail
pause
exit /b 1
