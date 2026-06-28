# AI 复盘使用说明

## 配置

在“数据与设置 → AI接口”新增一个或多个 OpenAI 兼容配置：名称、Base URL、Model、API Key 或环境变量名。支持云端和本地服务；Key 只以密码框输入，列表仅显示掩码。

## 回测复盘

先运行组合回测，在资金曲线下方选择“AI复盘”，再选择 light/deep 并点击生成。无可用 AI 时自动输出规则复盘，不报错。报告保存到：

- `exports/tasks/backtest_review_{task_id}.md`
- `reports/backtest_review/`

## 公司研究

从手工、核心500、全市场、板块、DIY、候选池、回测结果或虚拟盘持仓加载股票。基础研究只读本地数据；点击 AI 按钮后可生成轻量粗筛、深度研究或交易观察计划，保存到 `reports/company_research/`。

## 安全

- 页面打开不会自动调用 AI。
- `logs/ai_calls.jsonl` 只记录时间、用途、provider_id、model、状态和截断错误，不记录 Key。
- 所有 AI 报告都包含：**仅用于研究复盘，不构成投资建议。**
