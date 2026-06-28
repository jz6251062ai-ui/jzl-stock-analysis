@echo off
chcp 65001 >nul
title Stop JZL AI Worker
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

"%PYTHON_EXE%" -c "import json,pathlib,datetime; p=pathlib.Path('data/ai_auto_trader_state.json'); p.parent.mkdir(exist_ok=True); d=json.loads(p.read_text(encoding='utf-8')) if p.exists() else {}; d['running']=False; d['shutdown_requested']=True; d['updated_at']=datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'); p.write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf-8'); print('running=false and shutdown_requested=true written to state file')"

echo Stop request has been written.
echo The worker will safely exit after its current network request finishes.
pause
