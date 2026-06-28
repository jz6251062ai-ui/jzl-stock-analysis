@echo off
chcp 65001 >nul
title JZL AI Worker
cd /d "%~dp0"

set "PYTHON_EXE=E:\Anaconda\envs\stock\python.exe"

if not exist "%PYTHON_EXE%" (
    where python >nul 2>nul
    if errorlevel 1 (
        echo ERROR: python.exe not found: %PYTHON_EXE%
        pause
        exit /b 1
    )
    set "PYTHON_EXE=python"
)

if not exist "ai_auto_worker.py" (
    echo ERROR: ai_auto_worker.py not found.
    echo Please run this BAT inside the JZL project folder.
    pause
    exit /b 1
)

echo ========================================
echo JZL AI Worker is starting...
echo Keep this window open during market hours.
echo To stop: click Stop in web page or run stop_ai_worker.bat.
echo ========================================
echo.

"%PYTHON_EXE%" -u ai_auto_worker.py

echo.
echo JZL AI Worker stopped.
pause
