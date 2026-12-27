@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title Endurance Board - Local Training Dashboard

set "PY_CMD="
where py >nul 2>nul
if not errorlevel 1 set "PY_CMD=py -3"
if not defined PY_CMD (
  where python >nul 2>nul
  if not errorlevel 1 set "PY_CMD=python"
)
if not defined PY_CMD (
  echo.
  echo [Startup failed] Python 3 was not found.
  echo Install Python 3.10 or newer and tick "Add python.exe to PATH".
  echo Download: https://www.python.org/downloads/windows/
  echo Then run start.cmd again.
  echo.
  pause
  exit /b 1
)

%PY_CMD% -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if errorlevel 1 (
  echo.
  echo [Startup failed] Python 3.10 or newer is required.
  echo Update Python, then run start.cmd again.
  echo.
  pause
  exit /b 1
)

%PY_CMD% server.py --open %*
if errorlevel 1 (
  echo.
  echo The board exited or failed to start. Read the message above.
  pause
)
endlocal
