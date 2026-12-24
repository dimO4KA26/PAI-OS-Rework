@echo off
REM ============================================================
REM PC Activity Monitor - Uninstaller
REM ============================================================
REM Run as Administrator!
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

set TASK_NAME=PCActivityMonitor

echo.
echo 🗑️  Uninstalling PC Activity Monitor...
echo.

:: Stop running task
schtasks /end /tn "%TASK_NAME%" >nul 2>&1

:: Delete scheduled task
schtasks /delete /tn "%TASK_NAME%" /f >nul 2>&1

if %errorLevel% equ 0 (
    echo ✅ Scheduled task removed
) else (
    echo ⚠️  Task was not found or already removed
)

:: Ask about data removal
echo.
set /p CONFIRM="Remove all data (config, logs, pending reports)? [y/N]: "
if /i "%CONFIRM%"=="y" (
    if exist "%APPDATA%\PCActivity" (
        rmdir /s /q "%APPDATA%\PCActivity"
        echo ✅ Data directory removed: %APPDATA%\PCActivity
    )
) else (
    echo ℹ️  Data preserved in %APPDATA%\PCActivity
)

echo.
echo ✅ Uninstall complete
echo.
pause