@echo off
cd /d "%~dp0"
set "PYEXE=%~dp0runtime\python.exe"
if not exist "%PYEXE%" (
  echo ERROR: bundled Python not found.
  echo Please keep this whole folder intact.
  echo.
  goto waitclose
)
"%PYEXE%" "%~dp0core\internal-clipboard.py"
echo.
echo ============================================================
echo   Finished. To CLOSE: click the X at the top-right corner.
echo   Pressing Enter will NOT close this window.
echo   Full error details are saved in the log folder.
echo ============================================================
:waitclose
timeout /t 3600 /nobreak >nul
goto waitclose
