@echo off
REM Personal AI OS - Windows Screen Time Sync Installation Script
REM Run as Administrator for best results (though not strictly required)

echo ============================================
echo Personal AI OS - Screen Time Sync Installer
echo ============================================
echo.

SET SCRIPT_DIR=%~dp0
SET PYTHON_EXE=python.exe

REM Check if python is available
where %PYTHON_EXE% >nul 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] Python not found in PATH.
    echo Please install Python 3.11+ from https://python.org or Microsoft Store.
    pause
    exit /b 1
)

echo [INFO] Python found: %PYTHON_EXE%

REM Check for required packages
echo [INFO] Checking dependencies...
%PYTHON_EXE% -c "import httpx" >nul 2>nul
if %errorlevel% neq 0 (
    echo [INFO] Installing httpx...
    %PYTHON_EXE% -m pip install httpx --quiet
    if %errorlevel% neq 0 (
        echo [ERROR] Failed to install httpx
        pause
        exit /b 1
    )
)

REM Create config.env from example if it doesn't exist
if not exist "%SCRIPT_DIR%config.env" (
    if exist "%SCRIPT_DIR%config.env.example" (
        copy "%SCRIPT_DIR%config.env.example" "%SCRIPT_DIR%config.env" >nul
        echo [INFO] Created config.env from example.
        echo [IMPORTANT] Edit config.env and add your DEVICE_TOKEN!
    ) else (
        echo [ERROR] config.env.example not found
        pause
        exit /b 1
    )
) else (
    echo [INFO] config.env already exists.
)

echo.
echo [INFO] Installing Windows Task Scheduler task...
%PYTHON_EXE% "%SCRIPT_DIR%screen_time_sync.py" --install

echo.
echo ============================================
echo Installation complete!
echo ============================================
echo.
echo Next steps:
echo 1. Edit %SCRIPT_DIR%config.env
echo 2. Set DEVICE_TOKEN (get from /api/v1/captures/devices)
echo 3. Set API_BASE_URL if different from default
echo 4. Verify iCloud Drive path exists: %USERPROFILE%\iCloudDrive\ScreenTime\pending
echo 5. Run "%PYTHON_EXE% "%SCRIPT_DIR%screen_time_sync.py" --once" to test
echo 6. Or reboot to start automatic sync at logon
echo.
pause