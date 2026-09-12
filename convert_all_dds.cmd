@echo off
setlocal
cd /d "%~dp0"
".venv\Scripts\python.exe" "convert_all_dds.py" --workspace "%CD%"
if errorlevel 1 (
  echo.
  echo DDS conversion failed.
) else (
  echo.
  echo DDS conversion completed.
)
pause
