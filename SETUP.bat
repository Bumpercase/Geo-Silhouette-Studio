@echo off
setlocal EnableExtensions
cd /d "%~dp0"
cls
echo ================================================================
echo           GEO-SILHOUETTE STUDIO V4 - FIRST TIME SETUP
echo ================================================================
echo.

where py >nul 2>nul
if errorlevel 1 goto :no_python_launcher
py -3.11 --version >nul 2>nul
if errorlevel 1 goto :no_python

py -3.11 -c "import struct,sys; print('Python',sys.version.split()[0], '|', struct.calcsize('P')*8, 'bit'); raise SystemExit(0 if struct.calcsize('P') == 8 else 1)"
if errorlevel 1 goto :python_32bit

where git >nul 2>nul
if errorlevel 1 goto :no_git

if not exist ".venv\Scripts\python.exe" (
    echo [1/6] Creating Python 3.11 virtual environment...
    py -3.11 -m venv .venv
    if errorlevel 1 goto :venv_failed
) else (
    echo [1/6] Existing virtual environment found.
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
echo [2/6] Updating pip...
"%PYTHON%" -m pip install --upgrade pip
if errorlevel 1 goto :pip_failed

echo.
echo [3/6] Installing Studio dependencies...
"%PYTHON%" -m pip install -r requirements.txt
if errorlevel 1 goto :studio_deps_failed

set "ENGINE_COMMIT=e804e8ccd818c550f9bd10135b93b58721044188"
if not exist "geo-silhouette\main.py" (
    echo.
    echo [4/6] Downloading the tested Geo-Silhouette engine revision...
    if exist "geo-silhouette" rmdir /s /q "geo-silhouette"
    git init "geo-silhouette"
    if errorlevel 1 goto :clone_failed
    git -C "geo-silhouette" remote add origin https://github.com/minsdevv/geo-silhouette.git
    if errorlevel 1 goto :clone_failed
    git -C "geo-silhouette" fetch --depth 1 origin %ENGINE_COMMIT%
    if errorlevel 1 goto :clone_failed
    git -C "geo-silhouette" checkout --detach FETCH_HEAD
    if errorlevel 1 goto :clone_failed
) else (
    echo.
    echo [4/6] Existing upstream engine found.
)

if not exist "geo-silhouette\requirements.txt" goto :engine_files_missing
echo.
echo [5/6] Installing upstream engine dependencies.
echo This can take several minutes; geospatial packages are large.
"%PYTHON%" -m pip install -r "geo-silhouette\requirements.txt"
if errorlevel 1 goto :engine_deps_failed

echo.
echo [6/6] Applying and validating V4 engine patches...
"%PYTHON%" patch_engine.py
if errorlevel 1 goto :patch_failed

where ffmpeg >nul 2>nul
if errorlevel 1 goto :ffmpeg_warning
where ffprobe >nul 2>nul
if errorlevel 1 goto :ffprobe_warning

echo.
echo ================================================================
echo SETUP COMPLETED SUCCESSFULLY
echo Run START.bat to open Geo-Silhouette Studio V4.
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
:no_git
echo ERROR: Git for Windows was not found on PATH.
echo Install it from https://git-scm.com/download/win and reopen this window.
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
:clone_failed
echo ERROR: The upstream engine could not be downloaded.
echo Check internet access and Git, then run SETUP.bat again.
goto :fail
:engine_files_missing
echo ERROR: The downloaded engine is incomplete. Delete geo-silhouette and retry setup.
goto :fail
:engine_deps_failed
echo ERROR: Upstream engine dependencies failed to install.
echo Review the pip error above before trying again.
goto :fail
:patch_failed
echo ERROR: V4 could not safely patch the upstream source.
echo The patcher stopped rather than modifying unexpected code.
echo Please keep this console output for troubleshooting.
goto :fail
:ffmpeg_warning
echo.
echo WARNING: FFmpeg was not found on PATH.
echo Single-frame renders can work, but MP4 encoding requires FFmpeg.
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
:finish
pause
exit /b 1
