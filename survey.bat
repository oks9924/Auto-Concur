@echo off
rem ASCII only - same reason as setup.bat.
rem
rem Concur API survey (read-only). Separate from run.bat on purpose: run.bat is
rem the program window everyone uses; this is a one-off investigation tool.
rem
rem It opens the browser. Log in and open the expense list of the report to
rem survey. It only READS from Concur and writes one file:
rem   inspect-out\api-survey-YYYYMMDD-HHMMSS.json
rem The file holds shapes and relations only - no names, amounts or IDs.
rem
rem If the report lacks data the survey needs (an expense with attendees, a
rem foreign-currency expense), it lists the test data it would create and
rem asks. Nothing is written unless you type START. Use an UNSUBMITTED report
rem and remove the test data afterwards (the console tells you what).
rem
rem Optional: pass the work folder (e.g. 2026-11-01_2026-11-30) to compare
rem foreign-currency amounts with its card slips. Without it, the folder and
rem period last used in the program window are used.
cd /d "%~dp0"

if not exist venv\Scripts\python.exe goto notyet

venv\Scripts\python.exe -m src.api_survey %*
echo.
echo Send the api-survey-*.json file from the inspect-out folder.
pause
exit /b 0

:notyet
echo Not installed yet. Double-click setup.bat first.
pause
exit /b 1
