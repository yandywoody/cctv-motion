@echo off
title CCTV Person Detection - DO NOT CLOSE
cd /d "%~dp0"
if not exist venv\Scripts\python.exe (
  echo Not installed yet. Run 1_install.bat first.
  pause
  exit /b 1
)
rem Install any library added by an update (e.g. cryptography for HTTPS)
venv\Scripts\python -c "import cryptography" >nul 2>nul || venv\Scripts\python -m pip install -q -r requirements.txt
echo ==========================================
echo   CCTV Person Detection
echo   Loading... wait for "SERVER READY" (10-30 seconds)
echo   The browser will open automatically (http or https://localhost:8000)
echo   Default login: admin / admin123  (change it in config.json)
echo   Close this window to stop the app.
echo ==========================================
set OPEN_BROWSER=1
venv\Scripts\python -m app.main
echo.
echo *** The server has stopped. If there is an error above, take a screenshot and send it. ***
pause
