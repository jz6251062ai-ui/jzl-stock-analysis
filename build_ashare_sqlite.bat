@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHON=E:\Anaconda\envs\stock\python.exe"
if not exist "%PYTHON%" set "PYTHON=python"

echo [1/3] 检查 AkShare 依赖...
"%PYTHON%" -c "import akshare,pandas,numpy,requests; print('依赖检查通过')"
if errorlevel 1 (
  echo 依赖缺失，请先阅读 docs\A股全市场库生成教程.md
  exit /b 1
)

echo [2/3] 开始生成/续跑外部 A 股全市场库...
"%PYTHON%" build_ashare_sqlite.py --db data\external\ashare.sqlite --start 20210101 --adjust qfq --resume
if errorlevel 1 exit /b 1

echo [3/3] 校验数据库...
"%PYTHON%" check_ashare_sqlite.py data\external\ashare.sqlite
if errorlevel 1 exit /b 1

echo 完成后请进入 设置 → 数据接口 → 重新检测外部全市场库。
pause

