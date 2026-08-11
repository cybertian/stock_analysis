@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" "scripts\manage_stock_app.py" stop --replace-port-owner
if errorlevel 1 pause
