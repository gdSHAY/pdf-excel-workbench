@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo See README.md for the initial installation.
  pause
  exit /b 1
)
for %%G in (data\tmp data\models data\jobs data\exports) do if not exist %%G mkdir %%G
set "RAPIDOCR_HOME=%CD%\data\models"
set "TEMP=%CD%\data\tmp"
set "TMP=%TEMP%"
start "" http://127.0.0.1:8795
".venv\Scripts\python.exe" app.py --host 127.0.0.1 --port 8795
pause
