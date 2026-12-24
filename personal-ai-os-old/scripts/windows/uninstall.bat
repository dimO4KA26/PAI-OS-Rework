@echo off
REM Personal AI OS - Windows Screen Time Sync Uninstallation Script

echo ============================================
echo Personal AI OS - Screen Time Sync Uninstaller
echo ============================================
echo.

SET SCRIPT_DIR=%~dp0
SET PYTHON_EXE=python.exe

where %PYTHON_EXE% >nul 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] Python not found in PATH.
    pause
    exit /b 1
)

echo [INFO] Uninstalling Windows Task Scheduler task...
%PYTHON_EXE% "%SCRIPT_DIR%screen_time_sync.py" --uninstall

echo.
echo [INFO] Task uninstalled. Configuration files preserved.
echo [INFO] You can manually delete the folder if desired:
echo %SCRIPT_DIR%
echo.
pause