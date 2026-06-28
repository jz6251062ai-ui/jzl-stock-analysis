@echo off
chcp 65001 >nul
echo ==========================================
echo JZL证券分析 - 恢复本地运行目录
echo ==========================================
if not exist data mkdir data
if not exist data\external mkdir data\external
if not exist logs mkdir logs
if not exist exports mkdir exports
if not exist exports\tasks mkdir exports\tasks
if not exist reports mkdir reports
if not exist reports\company_research mkdir reports\company_research
if not exist reports\backtest_review mkdir reports\backtest_review
if not exist config mkdir config

echo.
echo 已创建运行目录。
echo 请确认以下文件存在：
echo   data\market_data.sqlite
echo   data\external\ashare.sqlite
echo.
echo 如果 ashare.sqlite 不存在，可运行：
echo   python build_ashare_sqlite.py --start 20210101 --adjust qfq --resume
echo.
pause
