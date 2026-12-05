@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"

echo.
echo  JMComic Reader - setup
echo  ---------------------
echo.

set "PY=python"
py -3.11 -c "import sys" >nul 2>nul
if not errorlevel 1 set "PY=py -3.11"

if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment...
    %PY% -m venv .venv
    if errorlevel 1 goto fail
)

echo Installing core dependencies...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto fail

echo.
echo Installing optional window component (pywebview)...
".venv\Scripts\python.exe" -m pip install -r requirements-webview.txt
if errorlevel 1 (
    echo.
    echo [note] pywebview failed to install. The reader will use Edge app mode.
    echo        You can retry later: .venv\Scripts\python.exe -m pip install pywebview
)

echo.
echo Done. Double-click the launcher or the desktop shortcut.
echo.
pause
exit /b 0

:fail
echo.
echo Setup failed. Check Python 3.11 and your network / proxy.
echo.
pause
exit /b 1
