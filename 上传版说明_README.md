# JZL证券分析 上传版说明

生成时间：2026-06-28 04:01:32

这个压缩包用于上传给 ChatGPT / Codex 检查代码，已排除大文件，确保小于 25MB。

## 已排除内容

- `*.sqlite`
- `*.db`
- `*.zip`
- `__pycache__`
- `logs/`
- `exports/`
- `reports/`
- `data/external/ashare.sqlite`
- `data/market_data.sqlite`
- `ai_decision_log.csv`
- 历史备份目录 `backup_codex_*`、`backups_历史备份/`

## 不影响什么

这些文件主要是数据库、缓存、日志、历史输出和备份，不是项目源码。  
项目代码、策略 YAML、配置、工具脚本均保留。

## 本地运行需要

你本地仍应保留：

```text
data/market_data.sqlite
data/external/ashare.sqlite
```

如果没有 `ashare.sqlite`，可运行：

```bat
python build_ashare_sqlite.py --start 20210101 --adjust qfq --resume
```

## 给 Codex 的说明

数据库文件太大，不要要求上传。请直接在本地读取：

```text
E:\jzl\证券分析\JZL证券分析\data\market_data.sqlite
E:\jzl\证券分析\JZL证券分析\data\external\ashare.sqlite
```
