@echo off
rem ASCII only - same reason as setup.bat.
rem The previous Tk screens, kept as a fallback while the PySide6 screens
rem (run.bat) settle in. Same data files, same Concur steps.
cd /d "%~dp0"

if not exist venv\Scripts\python.exe goto notyet

venv\Scripts\python.exe -m src.gui > run-log.txt 2>&1
if errorlevel 1 goto crashed
exit /b 0

:crashed
echo.
echo ================================================================
echo   The program stopped with an error.
echo   The same text is saved in run-log.txt next to this file.
echo ================================================================
echo.
type run-log.txt
echo.
pause
exit /b 1

:notyet
echo Not installed yet. Double-click setup.bat first.
pause
exit /b 1
