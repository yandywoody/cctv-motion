@echo off
title Install - CCTV Person Detection
cd /d "%~dp0"
echo ==========================================
echo   INSTALL - CCTV Person Detection
echo ==========================================
echo.

set PY=
rem Prefer the best-tested Python version when several are installed
for %%V in (3.12 3.13 3.11 3.14 3.10) do (
  if not defined PY py -%%V -c "pass" >nul 2>nul && set PY=py -%%V
)
if not defined PY where python >nul 2>nul && set PY=python
if not defined PY goto nopython

%PY% -c "import sys; exit(0 if (3,10) <= sys.version_info[:2] <= (3,14) else 1)"
if errorlevel 1 goto badversion
echo Using Python:
%PY% --version
echo.

echo [1/4] Creating virtual environment...
if not exist venv %PY% -m venv venv
if errorlevel 1 goto fail

echo [2/4] Updating pip...
venv\Scripts\python -m pip install --upgrade pip
if errorlevel 1 goto fail

echo [3/4] Installing libraries (AI, web server). This can take 5-15 minutes depending on your internet...
venv\Scripts\python -m pip install -r requirements.txt
if errorlevel 1 goto fail

echo [4/4] Preparing the person detection AI models...
if not exist models mkdir models
cd models
..\venv\Scripts\python -c "from ultralytics import YOLO; [YOLO(m) for m in ('yolo26n.pt','yolo26s.pt')]; print('Models ready')"
cd ..
if errorlevel 1 goto fail

echo.
echo ==========================================
echo   INSTALL COMPLETE
echo   Run 2_start.bat to launch the app.
echo ==========================================
pause
exit /b 0

:nopython
echo Python is not installed.
echo Download Python 3.12 from https://www.python.org/downloads/windows/
echo IMPORTANT: during setup, tick "Add python.exe to PATH".
echo Then run this file again.
pause
exit /b 1

:badversion
echo Unsupported Python version. Python 3.10 - 3.14 is required.
%PY% --version
echo Download Python 3.12 from https://www.python.org/downloads/windows/
pause
exit /b 1

:fail
echo.
echo *** INSTALL FAILED. Check the error message above and your internet connection. ***
pause
exit /b 1
