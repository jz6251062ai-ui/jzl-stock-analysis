# -*- coding: utf-8 -*-
"""资金流数据标准化、缓存与本地数据库读写。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd

from data_provider import get_fund_flow_snapshot
from market_db import (
    DB_PATH,
    get_conn,
    init_db,
    read_sector_fund_flow_daily,
    read_sector_fund_flow_intraday,
    read_stock_fund_flow_daily,
    upsert_sector_fund_flow_daily,
    upsert_sector_fund_flow_intraday,
    upsert_stock_fund_flow_daily,
    upsert_stock_fund_flow_intraday,
)

ROOT_DIR = Path(__file__).resolve().parent
SECTOR_CACHE = ROOT_DIR / "data" / "fund_flow_sector_cache.csv"
STOCK_CACHE = ROOT_DIR / "data" / "fund_flow_stock_cache.csv"


def _find_column(df: pd.DataFrame, *needles: str) -> str | None:
    for col in df.columns:
        text = str(col)
        if all(token in text for token in needles):
            return col
    return None


def _numeric(df: pd.DataFrame, column: str | None, default: float = 0.0) -> pd.Series:
    if not column or column not in df:
        return pd.Series(default, index=df.index, dtype=float)
    return pd.to_numeric(df[column], errors="coerce").fillna(default)


def normalize_sector_snapshot(raw: pd.DataFrame, provider: str = "unknown") -> pd.DataFrame:
    if raw is None or raw.empty:
        return pd.DataFrame()
    now = datetime.now()
    name_col = "名称" if "名称" in raw else (_find_column(raw, "行业") or _find_column(raw, "板块"))
    rank_col = "序号" if "序号" in raw else _find_column(raw, "排名")
    main_col = _find_column(raw, "主力净流入", "净额") or _find_column(raw, "净额")
    super_col = _find_column(raw, "超大单净流入", "净额")
    large_col = _find_column(raw, "大单净流入", "净额")
    mid_col = _find_column(raw, "中单净流入", "净额")
    small_col = _find_column(raw, "小单净流入", "净额")
    out = pd.DataFrame({
        "trade_date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M:%S"),
        "sector_type": "行业资金流",
        "sector_name": raw[name_col].astype(str) if name_col else "未命名板块",
        "main_net_inflow": _numeric(raw, main_col),
        "super_large_net_inflow": _numeric(raw, super_col),
        "large_net_inflow": _numeric(raw, large_col),
        "mid_net_inflow": _numeric(raw, mid_col),
        "small_net_inflow": _numeric(raw, small_col),
        "rank": _numeric(raw, rank_col).astype(int) if rank_col else range(1, len(raw) + 1),
        "source_provider": provider,
        "updated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
    })
    # 官方板块排名以主力净流入为核心指标；统一字段保留 net_inflow 便于页面与后续接口兼容。
    out["net_inflow"] = out["main_net_inflow"]
    return out


def normalize_stock_snapshot(raw: pd.DataFrame, provider: str = "unknown") -> pd.DataFrame:
    if raw is None or raw.empty:
        return pd.DataFrame()
    now = datetime.now()
    code_col = "代码" if "代码" in raw else _find_column(raw, "代码")
    name_col = "名称" if "名称" in raw else _find_column(raw, "名称")
    rank_col = "序号" if "序号" in raw else _find_column(raw, "排名")
    main_col = _find_column(raw, "主力净流入", "净额") or _find_column(raw, "净额")
    pct_col = _find_column(raw, "涨跌幅")
    if not code_col:
        return pd.DataFrame()
    out = pd.DataFrame({
        "trade_date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M:%S"),
        "code": raw[code_col].astype(str).str.extract(r"(\d{6})", expand=False).str.zfill(6),
        "name": raw[name_col].astype(str) if name_col else raw[code_col].astype(str),
        "main_net_inflow": _numeric(raw, main_col),
        "pct_chg": _numeric(raw, pct_col),
        "rank": _numeric(raw, rank_col).astype(int) if rank_col else range(1, len(raw) + 1),
        "source_provider": provider,
        "updated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
    })
    out["net_inflow"] = out["main_net_inflow"]
    out["amount"] = None
    return out.dropna(subset=["code"])


def _persist_snapshot(sector: pd.DataFrame, stock: pd.DataFrame) -> dict:
    counts = {"sector_rows": 0, "stock_rows": 0}
    if sector is not None and not sector.empty:
        daily_cols = ["trade_date", "sector_type", "sector_name", "net_inflow", "main_net_inflow", "rank", "source_provider", "updated_at"]
        intraday_cols = ["trade_date", "time", "sector_type", "sector_name", "net_inflow", "main_net_inflow", "super_large_net_inflow", "large_net_inflow", "mid_net_inflow", "small_net_inflow", "source_provider", "updated_at"]
        counts["sector_rows"] = upsert_sector_fund_flow_daily(sector[daily_cols])
        upsert_sector_fund_flow_intraday(sector[intraday_cols])
    if stock is not None and not stock.empty:
        daily_cols = ["trade_date", "code", "name", "net_inflow", "main_net_inflow", "rank", "source_provider", "updated_at"]
        intraday_cols = ["trade_date", "time", "code", "name", "net_inflow", "main_net_inflow", "amount", "pct_chg", "source_provider", "updated_at"]
        counts["stock_rows"] = upsert_stock_fund_flow_daily(stock[daily_cols])
        upsert_stock_fund_flow_intraday(stock[intraday_cols])
    return counts


def refresh_fund_flow(provider: str | None = None) -> dict:
    """只应由用户按钮调用。接口失败时返回最近本地缓存，不抛出长异常。"""
    raw_sector = get_fund_flow_snapshot("sector", provider=provider)
    raw_stock = get_fund_flow_snapshot("stock", provider=provider)
    source = raw_sector.attrs.get("source_provider", provider or "auto") if isinstance(raw_sector, pd.DataFrame) else (provider or "auto")
    sector = normalize_sector_snapshot(raw_sector, str(source))
    stock_source = raw_stock.attrs.get("source_provider", provider or "auto") if isinstance(raw_stock, pd.DataFrame) else (provider or "auto")
    stock = normalize_stock_snapshot(raw_stock, str(stock_source))
    if not sector.empty:
        SECTOR_CACHE.parent.mkdir(parents=True, exist_ok=True)
        raw_sector.to_csv(SECTOR_CACHE, index=False, encoding="utf-8-sig")
    if not stock.empty:
        raw_stock.to_csv(STOCK_CACHE, index=False, encoding="utf-8-sig")
    counts = _persist_snapshot(sector, stock)
    return {
        **counts,
        "success": not sector.empty or not stock.empty,
        "source_provider": source,
        "used_cache": bool(getattr(raw_sector, "attrs", {}).get("used_cache", False)),
        "fallback": bool(getattr(raw_sector, "attrs", {}).get("fallback", False)),
        "failure_reason": "" if not sector.empty or not stock.empty else "接口不可用，已尝试读取本地缓存。",
    }


def load_latest_fund_flow() -> dict:
    """仅读取 SQLite 缓存；页面切换不会触发网络请求。"""
    init_db()
    with get_conn(DB_PATH) as conn:
        sector_date = conn.execute("SELECT MAX(trade_date) FROM sector_fund_flow_daily").fetchone()[0]
        stock_date = conn.execute("SELECT MAX(trade_date) FROM stock_fund_flow_daily").fetchone()[0]
    sector = read_sector_fund_flow_daily(trade_date=sector_date) if sector_date else pd.DataFrame()
    stock = read_stock_fund_flow_daily(trade_date=stock_date) if stock_date else pd.DataFrame()
    return {"sector": sector, "stock": stock, "trade_date": sector_date or stock_date}


def load_sector_history(sector_names: list[str] | None = None, limit: int = 10000) -> pd.DataFrame:
    init_db()
    with get_conn(DB_PATH) as conn:
        df = pd.read_sql_query(
            "SELECT trade_date, sector_name, net_inflow, main_net_inflow, source_provider, updated_at "
            "FROM sector_fund_flow_daily ORDER BY trade_date, sector_name LIMIT ?", conn, params=[int(limit)]
        )
    if sector_names:
        df = df[df["sector_name"].isin(sector_names)]
    return df


def load_stock_history(code: str) -> pd.DataFrame:
    return read_stock_fund_flow_daily(code=str(code).zfill(6)[-6:], limit=5000)


def load_sector_intraday(sector_name: str) -> pd.DataFrame:
    return read_sector_fund_flow_intraday(sector_name=sector_name, limit=5000)
