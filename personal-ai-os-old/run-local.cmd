@echo off
chcp 65001 >nul
cd /d "D:\Hybrid Agent\personal-ai-os"
set PYTHONUNBUFFERED=1
set PYTHONIOENCODING=utf-8
if not exist "data\tmp" mkdir "data\tmp"
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 >> "data\tmp\bot_out.log" 2>&1
