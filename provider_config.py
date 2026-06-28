# -*- coding: utf-8 -*-
"""统一数据接口配置、可用性检查与中文显示映射。"""
from __future__ import annotations

import copy
import importlib.util
import json
import logging
import sqlite3
from functools import lru_cache
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent
CONFIG_PATH = ROOT_DIR / "config" / "data_sources.json"
MAIN_DB_PATH = ROOT_DIR / "data" / "market_data.sqlite"
EXTERNAL_DB_PATH = ROOT_DIR / "data" / "external" / "ashare.sqlite"

DEFAULT_PROVIDER_CONFIG: dict[str, Any] = {
    "global": {
        "realtime": "auto", "daily": "local_db", "minute": "auto",
        "fund_flow": "auto", "sector": "local_db", "news": "akshare",
        "nl_search": "iwencai",
    },
    "modules": {
        "dashboard": {},
        "scanner": {"realtime": "auto", "scan_scope": "core_500"},
        "kline": {"daily": "local_db", "minute": "auto"},
        "candidate_pool": {"daily": "local_db", "fund_flow": "auto", "scan_scope": "core_500"},
        "backtest": {"daily": "local_db", "scan_scope": "core_500"},
        "fund_flow": {"fund_flow": "auto"},
        "ai_trader": {"realtime": "auto"},
        "paper_trader": {"realtime": "auto"},
        "watchlist": {},
    },
    "providers": {
        "tencent": {"enabled": True}, "mootdx": {"enabled": True},
        "akshare": {"enabled": True}, "iwencai": {"enabled": True},
        "local_cache": {"enabled": True}, "local_db": {"enabled": True},
        "external_ashare": {"enabled": True},
    },
    "external_ashare_path": str(EXTERNAL_DB_PATH),
    "paths": {"external_ashare_path": str(EXTERNAL_DB_PATH)},
}

PROVIDER_LABELS = {
    "auto": "自动模式", "tencent": "腾讯财经", "mootdx": "mootdx",
    "akshare": "akshare", "iwencai": "i问财", "local_cache": "本地缓存",
    "local_db": "本地数据库", "external_ashare": "外部全市场库", "disabled": "关闭",
}
DATA_TYPE_LABELS = {
    "realtime": "实时行情", "daily": "日K/历史行情", "minute": "分时行情",
    "fund_flow": "资金流", "sector": "板块/概念", "news": "新闻/公告/研报",
    "nl_search": "自然语言搜索",
}
PROVIDER_OPTIONS = {
    "realtime": ["auto", "tencent", "mootdx", "local_cache"],
    "daily": ["local_db", "auto", "external_ashare", "tencent", "mootdx", "akshare"],
    "minute": ["auto", "tencent", "mootdx", "local_cache"],
    "fund_flow": ["auto", "akshare", "tencent", "local_cache"],
    "sector": ["auto", "local_db", "akshare", "iwencai"],
    "news": ["auto", "akshare", "iwencai", "local_cache"],
    "nl_search": ["iwencai", "disabled"],
}
PROVIDER_FUNCTIONS = {
    "tencent": "实时行情、分时、K线", "mootdx": "盘中行情、K线",
    "akshare": "研报、新闻、公告、资金流、历史数据", "iwencai": "自然语言搜索、题材概念",
    "local_cache": "离线行情与最近缓存", "local_db": "本地日K、股票池、板块映射",
    "external_ashare": "外部全市场股票池与日K",
}

_LAST_CONFIG_NOTICE = ""


def _deep_merge(base: dict, incoming: dict) -> dict:
    result = copy.deepcopy(base)
    for key, value in incoming.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def save_provider_config(config: dict) -> dict:
    """校验并原子保存配置；返回补齐默认字段后的最终配置。"""
    if not isinstance(config, dict):
        raise ValueError("接口配置必须是字典")
    final = _deep_merge(DEFAULT_PROVIDER_CONFIG, config)
    external_path = str(final.get("external_ashare_path") or final.get("paths", {}).get("external_ashare_path") or EXTERNAL_DB_PATH)
    final["external_ashare_path"] = external_path
    final.setdefault("paths", {})["external_ashare_path"] = external_path
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(final, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(CONFIG_PATH)
    _read_config_cached.cache_clear()
    return copy.deepcopy(final)


@lru_cache(maxsize=8)
def _read_config_cached(path_text: str, modified_ns: int) -> dict:
    raw = json.loads(Path(path_text).read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        raise ValueError("配置根节点不是对象")
    return _deep_merge(DEFAULT_PROVIDER_CONFIG, raw)


def load_provider_config() -> dict:
    """读取配置；缺失时创建，损坏时备份后恢复默认配置。"""
    global _LAST_CONFIG_NOTICE
    _LAST_CONFIG_NOTICE = ""
    if not CONFIG_PATH.exists():
        _LAST_CONFIG_NOTICE = "接口配置不存在，已自动创建默认配置。"
        return save_provider_config(DEFAULT_PROVIDER_CONFIG)
    try:
        config = _read_config_cached(str(CONFIG_PATH.resolve()), CONFIG_PATH.stat().st_mtime_ns)
        external_path = str(config.get("external_ashare_path") or config.get("paths", {}).get("external_ashare_path") or EXTERNAL_DB_PATH)
        config["external_ashare_path"] = external_path
        config.setdefault("paths", {})["external_ashare_path"] = external_path
        return copy.deepcopy(config)
    except Exception as exc:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        broken = CONFIG_PATH.with_name(f"data_sources.broken_{stamp}.json")
        try:
            CONFIG_PATH.replace(broken)
        except OSError:
            pass
        _LAST_CONFIG_NOTICE = f"接口配置损坏，已恢复默认配置：{exc}"
        logging.getLogger(__name__).warning(_LAST_CONFIG_NOTICE)
        return save_provider_config(DEFAULT_PROVIDER_CONFIG)


def get_config_notice() -> str:
    return _LAST_CONFIG_NOTICE


def get_provider_for_module(module_name: str, data_type: str) -> str:
    config = load_provider_config()
    module = config.get("modules", {}).get(module_name, {})
    return str(module.get(data_type) or config.get("global", {}).get(data_type) or "auto")


def get_external_ashare_path(config: dict | None = None) -> Path:
    config = config or load_provider_config()
    return Path(config.get("external_ashare_path") or config.get("paths", {}).get("external_ashare_path") or EXTERNAL_DB_PATH)


def _dependency_installed(provider: str) -> bool:
    if provider == "iwencai":
        return bool(importlib.util.find_spec("pywencai") or importlib.util.find_spec("iwencai"))
    if provider in {"mootdx", "akshare"}:
        return importlib.util.find_spec(provider) is not None
    return True


def validate_provider_available(provider: str, config: dict | None = None) -> tuple[bool, str]:
    config = config or load_provider_config()
    if provider in {"auto", "disabled"}:
        return True, "可用"
    if not config.get("providers", {}).get(provider, {}).get("enabled", True):
        return False, "已禁用"
    if not _dependency_installed(provider):
        return False, "未安装依赖"
    if provider == "local_db" and not MAIN_DB_PATH.exists():
        return False, "主数据库不存在"
    if provider == "external_ashare":
        path = get_external_ashare_path(config)
        if not path.exists():
            return False, "外部全市场库未找到，请先运行 build_ashare_sqlite.py。"
    return True, "可用"


def provider_health_check(provider: str | None = None, network_test: bool = False) -> list[dict]:
    """返回状态表。网络测试只在用户点击测试按钮时执行。"""
    config = load_provider_config()
    providers = [provider] if provider else list(PROVIDER_FUNCTIONS)
    rows: list[dict] = []
    tested_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for key in providers:
        installed = _dependency_installed(key)
        enabled = config.get("providers", {}).get(key, {}).get("enabled", True)
        ok, reason = validate_provider_available(key, config)
        if ok and network_test and key == "tencent":
            try:
                from data_tencent import fetch_quotes_df
                ok = not fetch_quotes_df(["000001"]).empty
                reason = "测试成功" if ok else "接口未返回数据"
            except Exception as exc:
                ok, reason = False, str(exc)
        elif ok:
            reason = "就绪（未发起网络请求）"
        rows.append({
            "provider": key, "接口名称": PROVIDER_LABELS.get(key, key),
            "是否启用": "是" if enabled else "否", "是否已安装依赖": "是" if installed else "未安装",
            "最近测试时间": tested_at, "测试结果": "可用" if ok else "不可用",
            "失败原因": "" if ok else reason, "适用功能": PROVIDER_FUNCTIONS.get(key, ""),
        })
    return rows
