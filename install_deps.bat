@echo off
chcp 65001 >nul
title Install JZL证券分析 Dependencies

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

"%PYTHON_EXE%" -m pip install -U streamlit pandas numpy requests plotly openpyxl reportlab openai pyyaml pydantic -i https://pypi.tuna.tsinghua.edu.cn/simple
"%PYTHON_EXE%" -c "import streamlit, pandas, plotly, openai, yaml, pydantic; print('JZL证券分析依赖正常')"

pause
