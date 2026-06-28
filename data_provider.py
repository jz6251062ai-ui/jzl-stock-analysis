# -*- coding: utf-8 -*-
"""JZL统一数据接口调度层：按配置选择、记录来源并安全降级。"""
from __future__ import annotations

import importlib
import json
import logging
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable

import pandas as pd

from provider_config import ROOT_DIR, get_provider_for_module, load_provider_config, validate_provider_available

LOG_PATH = ROOT_DIR / "logs" / "data_provider.jsonl"
AUTO_PRIORITY = {
    "realtime": ["tencent", "mootdx", "local_cache"],
    "daily": ["local_db", "external_ashare", "tencent", "mootdx", "akshare"],
    "minute": ["tencent", "mootdx", "local_cache"],
    "fund_flow": ["akshare", "tencent", "local_cache"],
    "sector": ["local_db", "akshare", "iwencai"],
    "news": ["akshare", "iwencai", "local_cache"],
    "nl_search": ["iwencai", "disabled"],
}


def _log_call(**event) -> None:
    event = {"time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), **event}
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
    except OSError:
        logging.getLogger(__name__).warning("无法写入数据接口日志")


def _tag(df: pd.DataFrame | None, provider: str, cached: bool = False, fallback: bool = False) -> pd.DataFrame:
    out = df.copy() if isinstance(df, pd.DataFrame) else pd.DataFrame()
    out["source_provider"] = provider
    out.attrs["source_provider"] = provider
    out.attrs["used_cache"] = cached
    out.attrs["fallback"] = fallback
    return out


def _dispatch(data_type: str, provider: str | None, module_name: str, call: Callable[[str], pd.DataFrame], codes_count: int = 0) -> pd.DataFrame:
    requested = provider or get_provider_for_module(module_name, data_type)
    candidates = AUTO_PRIORITY.get(data_type, []) if requested == "auto" else [requested]
    errors: list[str] = []
    for index, candidate in enumerate(candidates):
        ok, reason = validate_provider_available(candidate)
        if not ok:
            errors.append(f"{candidate}: {reason}")
            continue
        try:
            result = call(candidate)
            if isinstance(result, pd.DataFrame) and not result.empty:
                cached = candidate in {"local_cache", "local_db", "external_ashare"}
                out = _tag(result, candidate, cached, index > 0)
                _log_call(provider=candidate, requested_provider=requested, data_type=data_type,
                          module_name=module_name, codes_count=codes_count, success=True, failure_reason="", used_cache=cached,
                          fallback=index > 0)
                return out
            errors.append(f"{candidate}: 未返回数据")
        except Exception as exc:
            errors.append(f"{candidate}: {exc}")
            logging.getLogger(__name__).warning("%s接口失败，尝试降级：%s", candidate, exc)
    _log_call(provider=requested, requested_provider=requested, data_type=data_type, module_name=module_name, codes_count=codes_count,
              success=False, failure_reason="; ".join(errors)[-1000:], used_cache=False, fallback=len(candidates) > 1)
    out = pd.DataFrame()
    out.attrs["source_provider"] = "unavailable"
    out.attrs["used_cache"] = False
    out.attrs["fallback"] = len(candidates) > 1
    out.attrs["error_message"] = "接口不可用，且没有可用缓存。"
    return out


def _read_realtime_cache(codes: list[str]) -> pd.DataFrame:
    path = ROOT_DIR / "data_cache" / "all_a_spot_tencent.csv"
    if not path.exists():
        return pd.DataFrame()
    df = pd.read_csv(path, dtype={"code": str}, encoding="utf-8-sig")
    df["code"] = df["code"].astype(str).str.zfill(6)
    return df[df["code"].isin(codes)].copy()


def _mootdx_quotes(codes: list[str]) -> pd.DataFrame:
    quotes = importlib.import_module("mootdx.quotes").Quotes.factory(market="std", multithread=True)
    symbols = [(0 if str(c).startswith(("0", "3")) else 1, str(c).zfill(6)) for c in codes]
    df = quotes.quotes(symbol=symbols)
    return df.rename(columns={"last_close": "pre_close", "amount": "amount", "price": "price"})


def get_realtime_quotes(codes: Iterable[str], provider: str | None = None, module_name: str = "dashboard") -> pd.DataFrame:
    normalized = []
    for code in codes:
        raw = str(code).strip().lower()
        normalized.append(raw if raw.startswith(("sh", "sz", "bj")) else raw.zfill(6)[-6:])
    codes = list(dict.fromkeys(normalized))
    def call(p: str) -> pd.DataFrame:
        if p == "tencent":
            from data_tencent import fetch_quotes_df
            return fetch_quotes_df(codes)
        if p == "mootdx":
            return _mootdx_quotes(codes)
        if p == "local_cache":
            return _read_realtime_cache(codes)
        return pd.DataFrame()
    return _dispatch("realtime", provider, module_name, call, len(codes))


def _external_daily(code: str, start_date=None, end_date=None) -> pd.DataFrame:
    from stock_pool import external_db_path
    path = external_db_path()
    if not path.exists():
        return pd.DataFrame()
    uri = f"file:{path.resolve().as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        tables = {r[0]: [x[1] for x in conn.execute(f'PRAGMA table_info("{r[0]}")')] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        table = next((t for t, cols in tables.items() if "code" in cols and any(x in cols for x in ("date", "trade_date")) and any(x in cols for x in ("close", "收盘"))), None)
        if not table:
            return pd.DataFrame()
        date_col = "date" if "date" in tables[table] else "trade_date"
        sql, params = f'SELECT * FROM "{table}" WHERE code=?', [code]
        if "adjust" in tables[table]:
            sql += ' AND "adjust"=?'; params.append("qfq")
        if start_date:
            sql += f' AND "{date_col}">=?'; params.append(str(start_date))
        if end_date:
            sql += f' AND "{date_col}"<=?'; params.append(str(end_date))
        sql += f' ORDER BY "{date_col}"'
        df = pd.read_sql_query(sql, conn, params=params)
        if date_col != "date":
            df = df.rename(columns={date_col: "date"})
        return df


def _one_daily(code: str, start_date, end_date, provider: str) -> pd.DataFrame:
    if provider == "local_db":
        from market_db import get_daily_bars as local_daily
        return local_daily(code, start_date, end_date)
    if provider == "external_ashare":
        return _external_daily(code, start_date, end_date)
    if provider == "tencent":
        from data_tencent import fetch_daily_kline_tencent
        df = fetch_daily_kline_tencent(code, limit=2600)
    elif provider == "akshare":
        ak = importlib.import_module("akshare")
        df = ak.stock_zh_a_hist(symbol=code, period="daily", start_date=str(start_date or "19900101").replace("-", ""), end_date=str(end_date or "20991231").replace("-", ""), adjust="qfq")
        df = df.rename(columns={"日期": "date", "开盘": "open", "收盘": "close", "最高": "high", "最低": "low", "成交量": "volume", "成交额": "amount", "涨跌幅": "pct_chg", "换手率": "turnover"})
    elif provider == "mootdx":
        quotes = importlib.import_module("mootdx.quotes").Quotes.factory(market="std")
        market = 0 if code.startswith(("0", "3")) else 1
        df = quotes.bars(symbol=code, frequency=9, offset=0, market=market)
        df = df.rename(columns={"datetime": "date", "vol": "volume"})
    else:
        path = ROOT_DIR / "data_cache" / f"daily_tencent_{code}.csv"
        df = pd.read_csv(path, encoding="utf-8-sig") if path.exists() else pd.DataFrame()
    if df is not None and not df.empty and "date" in df:
        df["date"] = pd.to_datetime(df["date"], errors="coerce")
        if start_date: df = df[df["date"] >= pd.to_datetime(start_date)]
        if end_date: df = df[df["date"] <= pd.to_datetime(end_date)]
    return df


def get_daily_bars(codes: str | Iterable[str], start_date=None, end_date=None, provider: str | None = None, module_name: str = "kline") -> pd.DataFrame:
    code_list = [codes] if isinstance(codes, str) else list(codes)
    code_list = [str(c).zfill(6)[-6:] for c in code_list]
    def call(p: str) -> pd.DataFrame:
        frames = []
        for code in code_list:
            df = _one_daily(code, start_date, end_date, p)
            if df is not None and not df.empty:
                df = df.copy(); df["code"] = code; frames.append(df)
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    return _dispatch("daily", provider, module_name, call, len(code_list))


def get_minute_bars(code: str, period: str = "1m", provider: str | None = None, module_name: str = "kline") -> pd.DataFrame:
    code = str(code).zfill(6)[-6:]
    value = str(period).lower().replace("m", "")
    def call(p: str) -> pd.DataFrame:
        if p == "tencent":
            from data_tencent import fetch_intraday_minute
            return fetch_intraday_minute(code, value)
        if p == "mootdx":
            quotes = importlib.import_module("mootdx.quotes").Quotes.factory(market="std")
            freq = {"1": 8, "5": 0, "15": 1, "30": 2, "60": 3}.get(value, 8)
            return quotes.bars(symbol=code, frequency=freq, offset=0, market=0 if code.startswith(("0", "3")) else 1)
        return pd.DataFrame()
    return _dispatch("minute", provider, module_name, call, 1)


def get_sector_list(provider: str | None = None) -> pd.DataFrame:
    def call(p: str) -> pd.DataFrame:
        if p == "local_db":
            from market_db import get_conn
            with get_conn() as conn:
                exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='stock_sectors'").fetchone()
                return pd.read_sql_query("SELECT DISTINCT sector_name FROM stock_sectors ORDER BY sector_name", conn) if exists else pd.DataFrame()
        if p == "akshare":
            return importlib.import_module("akshare").stock_board_concept_name_em()
        return pd.DataFrame()
    return _dispatch("sector", provider, "dashboard", call)


def get_stock_sector_map(provider: str | None = None) -> pd.DataFrame:
    def call(p: str) -> pd.DataFrame:
        if p == "local_db":
            from market_db import get_conn
            with get_conn() as conn:
                exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='stock_sectors'").fetchone()
                return pd.read_sql_query("SELECT * FROM stock_sectors", conn) if exists else pd.DataFrame()
        return pd.DataFrame()
    return _dispatch("sector", provider, "scanner", call)


def get_fund_flow_snapshot(scope: str = "sector", provider: str | None = None) -> pd.DataFrame:
    def call(p: str) -> pd.DataFrame:
        if p == "akshare":
            ak = importlib.import_module("akshare")
            if scope == "stock":
                return ak.stock_individual_fund_flow_rank(indicator="今日")
            return ak.stock_sector_fund_flow_rank(indicator="今日", sector_type="行业资金流")
        cache_name = "fund_flow_stock_cache.csv" if scope == "stock" else "fund_flow_sector_cache.csv"
        cache = ROOT_DIR / "data" / cache_name
        legacy = ROOT_DIR / "data" / "fund_flow_cache.csv"
        path = cache if cache.exists() else legacy
        return pd.read_csv(path, encoding="utf-8-sig", dtype={"代码": str, "code": str}) if p == "local_cache" and path.exists() else pd.DataFrame()
    return _dispatch("fund_flow", provider, "fund_flow", call)


def get_news_or_announcements(code: str | None = None, provider: str | None = None) -> pd.DataFrame:
    def call(p: str) -> pd.DataFrame:
        if p == "akshare":
            return importlib.import_module("akshare").stock_news_em(symbol=str(code or "000001"))
        cache = ROOT_DIR / "data" / "news_cache.csv"
        return pd.read_csv(cache, encoding="utf-8-sig") if p == "local_cache" and cache.exists() else pd.DataFrame()
    return _dispatch("news", provider, "dashboard", call, 1 if code else 0)


def search_stocks_by_nl(query: str, provider: str | None = None) -> pd.DataFrame:
    def call(p: str) -> pd.DataFrame:
        if p == "disabled": return pd.DataFrame()
        if p == "iwencai":
            try: module = importlib.import_module("pywencai")
            except ImportError: module = importlib.import_module("iwencai")
            result = module.get(query=query)
            return result if isinstance(result, pd.DataFrame) else pd.DataFrame(result)
        return pd.DataFrame()
    return _dispatch("nl_search", provider, "candidate_pool", call)
