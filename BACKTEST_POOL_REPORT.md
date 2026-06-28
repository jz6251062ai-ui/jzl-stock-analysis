# 回测与股票池报告

1. **core_500 是否保留**：是，实测 536 条，初始化逻辑只在空池时复制，不覆盖。
2. **all_market 是否只读可用**：是。外部库存在时直接只读股票名录与日K；不存在时安全返回空结果。
3. **DIY 池是否可用**：是。支持新建、说明/标签、加减成分、合并、预览和 CSV 导出。
4. **板块回测是否可用**：是。支持本地/外部映射、多板块并集、预览并保存 DIY 池。
5. **5000 只回测是否支持长任务**：是。选项覆盖 300/500/1000/3000/5000+；超过 1000 需输入确认文本，默认批次 50。
6. **是否避免全量导入主库**：是。外部库优先只读，主动复制日K硬上限 200。
7. **资金曲线解释是否可用**：是。输出 summary、flat_periods、drawdown_periods、jump_events、no_trade_periods、possible_causes、review_notes。

分批产物：metrics、matrix、trades、equity、review 均使用 `backtest_*_{task_id}` 命名写入 `exports/tasks/`。

