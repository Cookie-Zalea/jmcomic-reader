@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"

if not exist ".venv\Scripts\python.exe" (
    echo First run: installing dependencies...
    call install.bat
)

".venv\Scripts\python.exe" "app.py" --debug
echo.
echo Reader exited. Log: data\app.log
pause
