@echo off
title CCTV Person Detection - DO NOT CLOSE
cd /d "%~dp0"
if not exist venv\Scripts\python.exe (
  echo Not installed yet. Run 1_install.bat first.
  pause
  exit /b 1
)
echo ==========================================
echo   CCTV Person Detection
echo   Loading... wait for "SERVER READY" (10-30 seconds)
echo   The browser will open automatically: http://localhost:8000
echo   Default login: admin / admin123  (change it in config.json)
echo   Close this window to stop the app.
echo ==========================================
set OPEN_BROWSER=1
venv\Scripts\python -m app.main
echo.
echo *** The server has stopped. If there is an error above, take a screenshot and send it. ***
pause
