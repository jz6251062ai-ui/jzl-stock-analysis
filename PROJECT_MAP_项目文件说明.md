# JZL Project Map｜项目文件说明

> 核心 Python 文件保留英文名，避免破坏模块导入、启动脚本和历史数据兼容；中文用途写在本索引中。目录和说明文档采用“English_中文”命名。

## 启动与界面｜Application & UI

| 文件 | 中文用途 |
|---|---|
| `app.py` | Streamlit 主入口、左侧导航、页面懒加载与页面性能日志 |
| `ui_components.py` | 全局 CSS、统一标题/卡片/徽章、中文表格与 UI 性能记录 |
| `provider_settings_page.py` | 设置中心的数据接口、外部数据库和按需导入界面 |
| `candidate_pool_page.py` | 策略选股、候选池评分、资金流辅助筛选 |
| `database_backtest_page.py` | 本地行情数据库、历史回测、策略比较与 AI 复盘 |
| `fund_flow_page.py` | 资金流排行榜、趋势曲线、个股资金流查询 |
| `ai_virtual_trader_page.py` | AI 交易员、虚拟盘运行控制、持仓和日志界面 |

## 数据与股票池｜Data & Stock Pools

| 文件 | 中文用途 |
|---|---|
| `data_provider.py` | 统一数据接口调度、来源标记、缓存降级和接口日志 |
| `provider_config.py` | 数据接口配置、可用性检查和中文名称映射 |
| `market_db.py` | 主 SQLite、日K、回测和资金流四张表的读写 |
| `stock_pool.py` | 核心池/全市场/自选/板块/手动股票池与外部库导入 |
| `scan_controls.py` | 各页面共用扫描范围控件和全市场二次确认 |
| `data_fetcher.py` | 腾讯行情与本地 CSV 缓存兼容层 |
| `data_tencent.py` | 腾讯实时、分时和日K底层请求 |
| `fund_flow.py` | AkShare 资金流标准化、本地缓存和数据库读写 |
| `build_ashare_sqlite.py` | 可断点续跑的完整 A 股外部 SQLite 生成器 |
| `check_ashare_sqlite.py` | 外部全市场库表结构、数量、日期和完整性校验 |
| `build_ashare_sqlite.bat` | 依赖检查、全量续跑与校验的一键脚本 |

## 扫描、策略与回测｜Scanner, Strategy & Backtest

| 文件 | 中文用途 |
|---|---|
| `scanner.py` | 实时扫描与基础技术评分 |
| `stock_selector.py` | 候选池批量评分和快照保存 |
| `scoring_engine.py` | 选股评分规则执行 |
| `strategy_loader.py` | 缓存读取与保存策略 YAML |
| `strategy_engine.py` | 买卖执行策略判断 |
| `strategy_workbench_page.py` | 策略工坊界面 |
| `backtester.py` | 单股历史回测引擎 |
| `backtest_compare.py` | 多股票、多策略与组合回测比较 |
| `backtest_metrics.py` | 回测指标与诊断 |
| `equity_explainer.py` | 资金曲线横盘、回撤、跳变、无交易区间规则解释 |
| `strategy_fit.py` | 策略与板块/DIY 股票池的拟合评分和排名 |
| `strategy_fit_page.py` | 策略拟合矩阵、排名和 Markdown 复盘页面 |
| `task_manager.py` | 长任务状态、剩余时间、失败明细与分批结果落盘 |
| `long_task_page.py` | 扫描/回测/研究/资金流任务中心 |

## AI 与虚拟交易｜AI & Paper Trading

| 文件 | 中文用途 |
|---|---|
| `ai_agent.py` | DeepSeek/OpenAI 调用与提示词构建 |
| `ai_decision_audit.py` | AI 决策硬规则审计 |
| `ai_auto_worker.py` | AI 自动运行后台守护 |
| `market_state_builder.py` | 通过统一接口构建 AI 行情状态 |
| `paper_trader.py` | 虚拟盘成交、持仓、风控与离线估值 |
| `trade_journal.py` | 买卖点记录和交易本子 |
| `ai_provider.py` | 多 AI 配置、OpenAI 兼容调用、Key 掩码和安全审计日志 |
| `ai_settings_page.py` | AI 接口新增、启停、默认项与按钮式连接测试 |
| `backtest_ai_review.py` | 回测轻量/深度 AI 复盘与 Markdown 导出 |
| `company_research.py` | 公司本地行情、技术结构、资金流和股票池联动快照 |
| `company_research_ai.py` | 公司研究 AI 报告与 Markdown 导出 |
| `company_research_page.py` | DIY/板块/候选/回测/虚拟盘联动公司研究页面 |
| `pool_manager_page.py` | DIY 股票池、板块组合、合并、预览和 CSV 导出页面 |
| `system_diagnostics_page.py` | 主库、核心池、外部库和配置的只读诊断页面 |

## 图表与报告｜Charts & Reports

| 文件 | 中文用途 |
|---|---|
| `charts.py` | K线、分时、高清资金曲线、回撤和交易/异常标记图表 |
| `indicators.py` | 均线等技术指标 |
| `sector_analyzer.py` | 板块强度聚合 |
| `reporting.py` | Excel/PDF 报告导出 |

## 目录｜Folders

| 目录 | 中文用途 |
|---|---|
| `config/` | 接口等 JSON 配置 |
| `data/` | 主数据库、状态文件和业务缓存；不要手工删除 |
| `data_cache/` | 腾讯行情 CSV 缓存 |
| `strategies/` | 评分与买卖策略 YAML；不要覆盖整目录 |
| `logs/` | 接口、页面性能和运行日志 |
| `reports/` | 生成的分析报告 |
| `exports/tasks/` | 分批回测、扫描、候选池、资金流和失败明细产物 |
| `reports/backtest_review/` | 回测 AI 复盘 Markdown |
| `reports/company_research/` | 公司研究 AI 报告 Markdown |
| `output/` | 临时导出文件 |
| `tools/` | 冒烟测试等维护工具 |
| `docs_项目说明/` | 版本说明和稳定性修复文档 |
| `backups_历史备份/` | 本轮备份与旧版备份归档 |

## 验证命令｜Verification

```powershell
python -m compileall .
python tools\smoke_test.py
```
