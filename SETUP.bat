@echo off
setlocal EnableExtensions
cd /d "%~dp0"
cls
echo ================================================================
echo          GEO-SILHOUETTE STUDIO V5 - FIRST TIME SETUP
echo ================================================================
echo.
echo V5 includes its own rendering engine source. Git is not required.
echo.

where py >nul 2>nul
if errorlevel 1 goto :no_python_launcher
py -3.11 --version >nul 2>nul
if errorlevel 1 goto :no_python
py -3.11 -c "import struct,sys; print('Python',sys.version.split()[0], '|', struct.calcsize('P')*8, 'bit'); raise SystemExit(0 if struct.calcsize('P') == 8 else 1)"
if errorlevel 1 goto :python_32bit

if not exist "engine\main.py" goto :engine_missing
if not exist "engine\engine_info.json" goto :engine_manifest_missing

if not exist ".venv\Scripts\python.exe" (
    echo [1/5] Creating Python 3.11 virtual environment...
    py -3.11 -m venv .venv
    if errorlevel 1 goto :venv_failed
) else (
    echo [1/5] Existing virtual environment found.
)
set "PYTHON=%CD%\.venv\Scripts\python.exe"
"%PYTHON%" -c "import sys; raise SystemExit(0 if sys.version_info[:2] == (3,11) else 1)" >nul 2>nul
if errorlevel 1 (
    echo Existing .venv does not use Python 3.11. Recreating it...
    rmdir /s /q .venv
    py -3.11 -m venv .venv
    if errorlevel 1 goto :venv_failed
    set "PYTHON=%CD%\.venv\Scripts\python.exe"
)

echo.
echo [2/5] Updating pip...
"%PYTHON%" -m pip install --upgrade pip
if errorlevel 1 goto :pip_failed

echo.
echo [3/5] Installing Studio dependencies...
"%PYTHON%" -m pip install -r requirements.txt
if errorlevel 1 goto :studio_deps_failed

echo.
echo [4/5] Installing the bundled engine dependencies...
echo Geospatial packages may take several minutes to install.
"%PYTHON%" -m pip install -r engine\requirements.txt
if errorlevel 1 goto :engine_deps_failed

echo.
echo [5/5] Checking the independent engine source...
"%PYTHON%" -c "import pathlib,py_compile; root=pathlib.Path('engine'); files=['main.py','tile_bank.py','vietnam_data.py','renderer.py','matcher.py','journey.py','audio_video.py','frame_cache.py']; [py_compile.compile(str(root/f),doraise=True) for f in files]; print('Engine source checks passed.')"
if errorlevel 1 goto :engine_check_failed

where ffmpeg >nul 2>nul
if errorlevel 1 goto :ffmpeg_warning
where ffprobe >nul 2>nul
if errorlevel 1 goto :ffprobe_warning

echo.
echo ================================================================
echo V5 SETUP COMPLETED SUCCESSFULLY
echo Run START.bat to open Geo-Silhouette Studio V5.
echo ================================================================
pause
exit /b 0

:no_python_launcher
echo ERROR: The Windows Python launcher (py.exe) was not found.
echo Install Python 3.11 64-bit from https://www.python.org/downloads/windows/.
goto :fail
:no_python
echo ERROR: Python 3.11 was not found through the Windows Python launcher.
echo Install Python 3.11 64-bit, then run SETUP.bat again.
goto :fail
:python_32bit
echo ERROR: Python 3.11 must be 64-bit for this engine setup.
goto :fail
:engine_missing
echo ERROR: Bundled engine\main.py is missing. Re-extract the full V5 package.
goto :fail
:engine_manifest_missing
echo ERROR: Bundled engine manifest is missing. Re-extract the full V5 package.
goto :fail
:venv_failed
echo ERROR: Could not create the .venv environment.
goto :fail
:pip_failed
echo ERROR: pip could not be upgraded. Check internet access and try again.
goto :fail
:studio_deps_failed
echo ERROR: Studio dependencies failed to install. The error is shown above.
goto :fail
:engine_deps_failed
echo ERROR: Bundled engine dependencies failed to install.
echo Review the pip error above before trying again.
goto :fail
:engine_check_failed
echo ERROR: The bundled engine source did not pass compilation checks.
goto :fail
:ffmpeg_warning
echo.
echo WARNING: FFmpeg was not found on PATH. MP4 export requires FFmpeg.
echo Install FFmpeg and add its bin folder to PATH, then reopen START.bat.
goto :complete_with_warning
:ffprobe_warning
echo.
echo WARNING: ffprobe was not found on PATH. Some source-audio checks may be limited.
goto :complete_with_warning
:complete_with_warning
echo.
echo Setup completed with the warning shown above. You can run START.bat.
pause
exit /b 0
:fail
echo.
echo SETUP FAILED. Read the error above; this window will remain open.
pause
exit /b 1
