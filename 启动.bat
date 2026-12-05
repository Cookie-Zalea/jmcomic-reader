@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"

if not exist ".venv\Scripts\pythonw.exe" (
    echo First run: installing dependencies...
    call install.bat
    if not exist ".venv\Scripts\pythonw.exe" exit /b 1
)

start "" ".venv\Scripts\pythonw.exe" "app.py"
exit /b 0
