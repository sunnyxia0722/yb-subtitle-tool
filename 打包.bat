@echo off
cd /d "%~dp0"
python pack.py
if errorlevel 1 (
  echo Please install Python 3 and add it to PATH first.
)
echo.
pause
