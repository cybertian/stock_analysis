@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" "scripts\manage_stock_app.py" start --replace-port-owner %*
exit /b %errorlevel%
