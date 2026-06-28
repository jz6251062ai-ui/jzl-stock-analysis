# JZL 证券分析审计报告

审计日期：2026-06-27

## 结论

- `data/market_data.sqlite` 原文件保留；未执行删除、清库或覆盖 core_500 的操作。
- core_500 实测 536 条，回测与扫描仍可用。
- 页面导入保持轻量；`app.py` 导入不触发扫描、回测、AI 或资金流刷新。
- 外部 `ashare.sqlite` 不存在时安全降级；存在时股票名录和日K以只读方式用于全市场回测。
- 主库主动日K导入设硬上限 200 只；默认不复制 5000+ 全市场日K。
- AI 调用只由按钮触发，审计日志 `logs/ai_calls.jsonl` 不包含 API Key。

## 验证

- Python 全量编译：通过。
- 无网络 smoke：46 项通过，`SMOKE_TEST_OK`。
- Streamlit AppTest：14 个主要/新增页面无异常。
- 浏览器：分组折叠、股票池、AI 接口、数据库回测、公司研究、专业 K 线均通过；控制台 0 error。

## 数据安全边界

所有新增表均通过 `CREATE TABLE IF NOT EXISTS` 建立；DIY 池只保存轻量成员关系，外部全市场库按只读连接使用。ffill 仅用于持仓估值，不参与交易信号生成。

