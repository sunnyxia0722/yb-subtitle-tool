@echo off
cd /d "%~dp0"
set "PYEXE=%~dp0runtime\python.exe"
if not exist "%PYEXE%" (
  echo ERROR: bundled Python not found.
  echo Please keep this whole folder intact.
  echo.
  pause
  exit /b 1
)
"%PYEXE%" "%~dp0core\internal-gui.py"
