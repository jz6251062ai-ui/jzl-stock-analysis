@echo off
chcp 65001 >nul
title JZL Securities Analysis - DeepSeek AI

set "PROJECT_DIR=%~dp0"
set "PYTHON_EXE=E:\Anaconda\envs\stock\python.exe"
set "STREAMLIT_PORT=8501"

cd /d "%PROJECT_DIR%"

if not exist "app.py" (
    echo ERROR: app.py not found.
    echo.
    echo 当前启动目录不正确：
    echo %PROJECT_DIR%
    echo.
    echo 请确认 start_terminal.bat 与 app.py 位于同一个 JZL证券分析 文件夹。
    echo.
    pause
    exit /b 1
)

if not exist "%PYTHON_EXE%" (
    where python >nul 2>nul
    if errorlevel 1 (
        echo ERROR: python.exe not found.
        echo 请先安装 Python，或修改 BAT 里的 PYTHON_EXE。
        pause
        exit /b 1
    )
    set "PYTHON_EXE=python"
)

echo ========================================
echo JZL证券分析
echo DeepSeek 云端AI交易员版
echo ========================================
echo 项目路径：%PROJECT_DIR%
echo Python路径：%PYTHON_EXE%
echo Streamlit地址：http://127.0.0.1:%STREAMLIT_PORT%
echo.
echo 说明：AI只做虚拟盘，不连接券商，不真实下单。
echo.

start "" "http://127.0.0.1:%STREAMLIT_PORT%"
"%PYTHON_EXE%" -m streamlit run app.py --server.address 127.0.0.1 --server.port %STREAMLIT_PORT%

echo.
echo 软件已停止或启动失败。
pause
