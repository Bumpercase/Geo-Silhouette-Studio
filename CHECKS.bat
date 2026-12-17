@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo ERROR: Run SETUP.bat first.
  pause
  exit /b 1
)
set "PYTHON=%CD%\.venv\Scripts\python.exe"
echo [1/4] Compiling Studio Python files...
"%PYTHON%" -m py_compile server.py tests\test_runtime.py
if errorlevel 1 goto :failed
echo [2/4] Compiling independent engine modules...
"%PYTHON%" -m py_compile engine\main.py engine\tile_bank.py engine\vietnam_data.py engine\renderer.py engine\matcher.py engine\journey.py engine\audio_video.py engine\frame_cache.py
if errorlevel 1 goto :failed
echo [3/4] Running Studio runtime regression tests...
"%PYTHON%" -m unittest discover -s tests -v
if errorlevel 1 goto :failed
echo [4/4] Checking browser JavaScript...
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
