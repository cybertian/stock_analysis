@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" "scripts\manage_stock_app.py" restart --replace-port-owner --open
if errorlevel 1 pause
