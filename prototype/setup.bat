@echo off
cd /d "%~dp0"
echo Setting up Tala...

where py >nul 2>nul
if %errorlevel%==0 (
    py -3 -m venv .venv
) else (
    python -m venv .venv
)
if not exist ".venv\Scripts\python.exe" (
    echo.
    echo Python was not found. Install Python 3.11 or 3.12 from https://www.python.org/downloads/
    echo and tick "Add python.exe to PATH" during setup, then run this file again.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if %errorlevel% neq 0 (
    echo.
    echo Installing packages failed. See the messages above.
    pause
    exit /b 1
)

echo.
echo Checking audio devices:
".venv\Scripts\python.exe" meeting_recorder.py --devices
echo.
echo Setup finished. Double-click run.bat to start the app.
pause
