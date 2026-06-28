# JZL证券分析

## 固定路径约定

以后项目文件夹统一命名为：

```text
JZL证券分析
```

推荐固定放置路径：

```text
E:\jzl\证券分析\JZL证券分析
```

后续升级包仍保持这个文件夹名不变，直接覆盖同名文件夹即可，BAT 文件路径不需要反复修改。


## 版本定位

本版本是 JZL证券分析固定路径版，当前功能版本为 V3.3 DeepSeek 精简升级版：

- 默认只使用 DeepSeek API，不再默认使用本地 LM Studio。
- 预留 OpenAI / ChatGPT API 接口，后续设置 `OPENAI_API_KEY` 后可切换。
- 删除锚定行情小窗、小窗口精简布局、白天模式、交易剧本页面、趋势池/回踩池/突破池独立页面。
- 保留黑夜模式、专业K线/分时、买卖点复盘、交易本子、AI虚拟交易员。
- 新增自选收藏 `watchlist.csv`，K线页与 AI 虚拟交易员优先读取自选。
- AI虚拟交易动作可同步到买卖点复盘CSV，在K线图显示 B/S 点和AI理由。

## API Key

DeepSeek：

```powershell
setx DEEPSEEK_API_KEY "sk-你的DeepSeek新Key"
```

OpenAI预留：

```powershell
setx OPENAI_API_KEY "sk-你的OpenAI新Key"
```

设置后需要重新打开 PowerShell / 重新启动 BAT。

## 启动

先运行一次：

```bat
install_deps.bat
```

再运行：

```bat
start_terminal.bat
```

## 风控边界

- 只做虚拟盘，不连接券商，不真实下单。
- AI只输出建议，最终动作必须经过 `ai_decision_audit.py` 审计。
- 默认盘中不要每10秒无条件调用AI；应由策略引擎触发后再调用。


## V3.4 策略执行说明

- 固定项目路径：`E:\jzl\证券分析\JZL证券分析`。
- 默认AI：DeepSeek，读取系统环境变量 `DEEPSEEK_API_KEY`。
- OpenAI / ChatGPT API 已预留，读取 `OPENAI_API_KEY`。
- 页面精简为：市场总览、股票实时扫描信息、收藏自选、分时拼盘、复盘、AI交易员、历史记录、设置。
- 自选收藏默认为空，不再自动弹出任何默认股票。
- 主要策略文件：`strategies/jzl_wave_core_v1.yaml`。
- AI输出JSON结构在 `ai_agent.py` 的 `build_ai_prompt()` 中调整；策略硬规则优先在 YAML 中调整。

## V3.5 自动运行与策略设置

- AI交易员页面支持“开始持续运行 / 停止持续运行”。
- 持续运行时，系统按设定间隔进行脚本粗筛；只有策略触发时才调用AI。
- 策略文件设置说明见：`策略文件设置说明.md`。


## V3.6 行情数据库 / 策略回测

新增页面：`数据库/回测`。

使用流程：
1. 先进入 `数据库/回测 -> 行情数据库`。
2. 点击 `导入 / 更新股票池到数据库`。
3. 先用 `股票池前N只` 测试历史数据构建，再运行全部股票池。
4. 后续每天或每周使用 `增量更新最新行情`，把腾讯新行情写入本地 SQLite。
5. 进入 `策略回测`，选择 `jzl_wave_core_v1` 策略和股票，运行脚本回测。
6. 进入 `AI回测复盘`，让 DeepSeek / OpenAI 读取回测结果并提出策略优化建议。

数据库路径：`data/market_data.sqlite`。

注意：历史日线数据来自腾讯免费接口，只适合学习研究和虚拟回测，不是交易所级别数据。当前回测为日线级脚本回测，默认按当日收盘产生信号、下一交易日开盘执行。
