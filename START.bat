@echo off
setlocal EnableExtensions
cd /d "%~dp0"
cls
echo ================================================================
echo             GEO-SILHOUETTE STUDIO V5.0.0
echo ================================================================
echo.
if not exist ".venv\Scripts\python.exe" (
    echo ERROR: The virtual environment is missing. Run SETUP.bat first.
    goto :fail
)
if not exist "engine\main.py" (
    echo ERROR: The bundled rendering engine is missing. Re-extract V5 and run SETUP.bat.
    goto :fail
)
if not exist "engine\engine_info.json" (
    echo ERROR: Engine metadata is missing. Re-extract V5 and run SETUP.bat.
    goto :fail
)
set "PYTHON=%CD%\.venv\Scripts\python.exe"
"%PYTHON%" -c "import fastapi,uvicorn,multipart,psutil,numpy,cv2,rasterio,geopandas,shapely" >nul 2>nul
if errorlevel 1 (
    echo ERROR: Studio or engine dependencies are missing. Run SETUP.bat again.
    goto :fail
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%CD%\launch_v5.ps1"
if errorlevel 1 goto :fail
exit /b 0
:fail
echo.
pause
exit /b 1
