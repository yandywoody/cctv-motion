@echo off
title Autostart Setup - CCTV Person Detection
cd /d "%~dp0"

net session >nul 2>&1
if errorlevel 1 (
  echo Please run this file with right-click - "Run as administrator".
  pause
  exit /b 1
)

set APPDIR=%~dp0
set APPDIR=%APPDIR:~0,-1%

rem Remove the task created by the older (Indonesian) version, if any
schtasks /Delete /TN "DeteksiOrangCCTV" /F >nul 2>&1
netsh advfirewall firewall delete rule name="Deteksi Orang CCTV" >nul 2>&1

echo Creating a scheduled task so the app starts automatically with Windows...
schtasks /Create /F /TN "CCTVPersonDetection" /SC ONSTART /RU SYSTEM /RL HIGHEST /DELAY 0000:30 ^
  /TR "cmd /c cd /d \"%APPDIR%\" && venv\Scripts\python.exe -m app.main >> \"%APPDIR%\data\server.log\" 2>&1"
if errorlevel 1 goto fail

echo Opening port 8000 in Windows Firewall so other PCs can access it...
netsh advfirewall firewall delete rule name="CCTV Person Detection" >nul 2>&1
netsh advfirewall firewall add rule name="CCTV Person Detection" dir=in action=allow protocol=TCP localport=8000

echo Starting it now...
schtasks /Run /TN "CCTVPersonDetection"

echo.
echo DONE. The app will start automatically every time Windows restarts.
echo Access from other PCs: http://THIS-SERVER-IP:8000
echo Log file: data\server.log
echo To remove autostart: schtasks /Delete /TN "CCTVPersonDetection" /F
pause
exit /b 0

:fail
echo Failed to create the autostart task.
pause
exit /b 1
