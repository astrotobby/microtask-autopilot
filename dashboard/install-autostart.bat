@echo off
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-autopilot-24x7.ps1"
if errorlevel 1 (
  echo Could not install 24/7 startup and watchdog tasks. Inspect the PowerShell error above.
  pause
  exit /b 1
)
echo 24/7 agent startup and watchdog are installed for the current Windows user.
pause
endlocal