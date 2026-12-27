@echo off
if not exist "%~dp0connection.json" (
  echo Create connection.json as described in docs/cockpit.md first.
  pause
  exit /b 1
)
start "" /b pythonw.exe -B "%~dp0cockpit_sync.py"
python -B "%~dp0open_panel.py"
if errorlevel 1 pause
