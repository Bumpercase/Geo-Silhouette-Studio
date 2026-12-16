@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo ERROR: Run SETUP.bat first.
  pause
  exit /b 1
)
set "PYTHON=%CD%\.venv\Scripts\python.exe"
echo [1/3] Compiling Studio Python files...
"%PYTHON%" -m py_compile server.py patch_engine.py tests\test_runtime.py
if errorlevel 1 goto :failed
if exist "geo-silhouette\main.py" (
  echo [2/3] Compiling patched engine Python files...
  "%PYTHON%" -m py_compile geo-silhouette\main.py geo-silhouette\tile_bank.py geo-silhouette\journey.py geo-silhouette\audio_video.py geo-silhouette\frame_cache.py
  if errorlevel 1 goto :failed
) else (
  echo [2/3] Engine not installed; skipping engine compilation.
)
echo [3/3] Running runtime regression tests...
"%PYTHON%" -m unittest discover -s tests -v
if errorlevel 1 goto :failed
where node >nul 2>nul
if errorlevel 1 (
  echo Node.js not found; skipping the optional JavaScript syntax check.
) else (
  node --check web\app.js
  if errorlevel 1 goto :failed
)
echo.
echo ALL AVAILABLE CHECKS PASSED.
pause
exit /b 0
:failed
echo.
echo CHECKS FAILED. Keep this console output for troubleshooting.
pause
exit /b 1
