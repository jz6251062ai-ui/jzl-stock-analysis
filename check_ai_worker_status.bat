@echo off
chcp 65001 >nul
title Check JZL AI Worker Status
cd /d "%~dp0"
set "PYTHON_EXE=E:\Anaconda\envs\stock\python.exe"
if not exist "%PYTHON_EXE%" (
    echo ERROR: python.exe not found: %PYTHON_EXE%
    pause
    exit /b 1
)
"%PYTHON_EXE%" check_ai_worker_status.py
pause
