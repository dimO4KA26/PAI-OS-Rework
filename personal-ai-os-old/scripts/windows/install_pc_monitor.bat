@echo off
REM ============================================================
REM PC Activity Monitor - Installer for Windows Task Scheduler
REM ============================================================
REM Run as Administrator!
REM Creates a task that runs at user logon with highest privileges.
REM ============================================================

setlocal enabledelayedexpansion

:: Check for admin
net session >nul 2>&1
if %errorLevel% neq 0 (
    echo.
    echo ❌ ERROR: This script must be run as Administrator!
    echo.
    echo Right-click this file and select "Run as administrator"
    echo.
    pause
    exit /b 1
)

:: Configuration
set SCRIPT_NAME=pc_activity_monitor.py
set TASK_NAME=PCActivityMonitor
set PYTHON_EXE=python.exe
set VENV_PYTHON=

:: Find the script directory (where this .bat file is)
set SCRIPT_DIR=%~dp0
set SCRIPT_PATH=%SCRIPT_DIR%%SCRIPT_NAME%

:: Check if script exists
if not exist "%SCRIPT_PATH%" (
    echo.
    echo ❌ ERROR: Cannot find %SCRIPT_NAME% in %SCRIPT_DIR%
    echo.
    pause
    exit /b 1
)

:: Try to find python.exe
where python >nul 2>&1
if %errorLevel% neq 0 (
    echo.
    echo ❌ ERROR: python.exe not found in PATH
    echo.
    echo Please install Python 3.10+ and add to PATH
    echo.
    pause
    exit /b 1
)

:: Check for required packages
echo 🔍 Checking dependencies...
python -c "import win32gui, psutil, httpx" 2>nul
if %errorLevel% neq 0 (
    echo.
    echo 📦 Installing required packages...
    pip install pywin32 psutil httpx
    if %errorLevel% neq 0 (
        echo ❌ Failed to install dependencies
        pause
        exit /b 1
    )
    echo ✅ Dependencies installed
)

:: Get the actual python executable path
for /f "tokens=*" %%i in ('where python') do set PYTHON_EXE=%%i
echo ✅ Using Python: %PYTHON_EXE%

:: Create the scheduled task
echo.
echo 📋 Creating Task Scheduler entry...
echo Task Name: %TASK_NAME%
echo Script:    %SCRIPT_PATH%
echo Python:    %PYTHON_EXE%
echo.

:: Delete existing task if any
schtasks /delete /tn "%TASK_NAME%" /f >nul 2>&1

:: Create new task
:: - Run at logon
:: - Highest privileges (needed for GetLastInputInfo)
:: - Run whether user is logged on or not (no, we need interactive session for foreground window)
:: - Actually: Run only when user is logged on, with highest privileges
schtasks /create ^
    /tn "%TASK_NAME%" ^
    /tr "\"%PYTHON_EXE%\" \"%SCRIPT_PATH%\"" ^
    /sc onlogon ^
    /rl highest ^
    /it ^
    /f

if %errorLevel% neq 0 (
    echo.
    echo ❌ Failed to create scheduled task
    echo.
    pause
    exit /b 1
)

echo ✅ Task created successfully!
echo.
echo 📋 Task details:
schtasks /query /tn "%TASK_NAME%" /v /fo list
echo.
echo ============================================================
echo ✅ INSTALLATION COMPLETE
echo ============================================================
echo.
echo The monitor will start automatically on next login.
echo To start it NOW without logging out:
echo   schtasks /run /tn "%TASK_NAME%"
echo.
echo To view logs:
echo   notepad "%APPDATA%\PCActivity\pc_activity.log"
echo.
echo To uninstall, run: uninstall_pc_monitor.bat (as Administrator)
echo.
pause