@echo off
setlocal
cd /d "%~dp0"
title Geo-Silhouette Studio V5 - Tile Cache Check
echo ============================================================
echo Geo-Silhouette Studio V5 - Tile Cache Check
echo ============================================================
echo.
echo Close Geo-Silhouette Studio before continuing.
echo This check does not delete downloaded imagery or rebuild tile banks.
echo.
if not exist ".venv\Scripts\python.exe" (
  echo ERROR: Run SETUP.bat successfully first.
  goto failed
)
if not exist "engine\tile_bank.py" (
  echo ERROR: Bundled engine source is missing.
  goto failed
)
".venv\Scripts\python.exe" -c "from pathlib import Path; p=Path('engine/cache/esri_tiles'); p.mkdir(parents=True,exist_ok=True); t=p/'.studio_write_test.tmp'; t.write_bytes(b'ok'); t.unlink(); print('Cache path is writable:',p.resolve())"
if errorlevel 1 goto failed
echo.
echo SUCCESS: Engine cache folder is present and writable.
echo Existing cached tiles and tile-bank files have been left untouched.
echo.
pause
exit /b 0
:failed
echo.
echo CACHE CHECK FAILED. Keep this console output for troubleshooting.
echo.
pause
exit /b 1
