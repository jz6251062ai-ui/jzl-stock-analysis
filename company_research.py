"""Local-first company research snapshots; remote refresh is always caller-triggered."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from data_provider import get_daily_bars
from fund_flow import load_stock_history
from stock_pool import get_stocks_by_sectors, get_stock_pool


def resolve_research_universe(source: str, *, manual_codes: str = "", diy_pool_id: str = "",
                              sector_names: list[str] | None = None, limit: int = 20) -> pd.DataFrame:
    mapping = {"核心500": "core_500", "DIY池": "diy_pool", "板块": "sector_pool", "全市场": "all_market",
               "自选股": "watchlist", "虚拟盘持仓": "paper_positions", "手动输入": "manual_input"}
    key = mapping.get(source, source)
    if key == "sector_pool":
        out = get_stocks_by_sectors(sector_names or [])
    else:
        out = get_stock_pool(key, manual_codes=manual_codes, diy_pool_id=diy_pool_id)
    return out.head(max(1, int(limit))).reset_index(drop=True)


def build_company_snapshot(code: str, name: str = "", provider: str | None = None) -> dict[str, Any]:
    code = str(code).zfill(6)[-6:]
    try:
        bars = get_daily_bars(code, provider=provider or "local_db", module_name="company_research")
    except Exception:
        bars = pd.DataFrame()
    try:
        flow = load_stock_history(code)
    except Exception:
        flow = pd.DataFrame()
    sector_df = get_stocks_by_sectors([])
    sector = ""
    concepts: list[str] = []
    if not sector_df.empty and "code" in sector_df:
        rows = sector_df[sector_df["code"].astype(str).str.zfill(6) == code]
        concepts = rows.get("sector_name", pd.Series(dtype=str)).dropna().astype(str).unique().tolist()
        sector = concepts[0] if concepts else ""
    technical: dict[str, Any] = {}
    if bars is not None and not bars.empty:
        x = bars.sort_values("date").copy()
        close = pd.to_numeric(x["close"], errors="coerce")
        technical = {
            "latest_date": str(pd.to_datetime(x["date"].iloc[-1]).date()), "latest_close": float(close.iloc[-1]),
            "return_20d": float(close.pct_change(20).iloc[-1]) if len(x) > 20 and pd.notna(close.pct_change(20).iloc[-1]) else None,
            "ma20": float(close.rolling(20).mean().iloc[-1]) if len(x) >= 20 else None,
            "ma60": float(close.rolling(60).mean().iloc[-1]) if len(x) >= 60 else None,
        }
    return {"code": code, "company_name": name or code, "industry": sector, "concepts": concepts,
            "technical": technical, "daily_bars": bars if bars is not None else pd.DataFrame(),
            "fund_flow": flow if flow is not None else pd.DataFrame(), "sector_performance": {},
            "announcements": [], "news": [], "research_reports": [],
            "data_note": "公告/新闻/研报接口不可用时保持为空，不影响本地行情研究。"}


def batch_company_research(stocks: pd.DataFrame, top_n: int = 10, provider: str | None = None,
                           progress_callback=None) -> list[dict[str, Any]]:
    results = []
    selected = stocks.head(max(1, int(top_n))) if stocks is not None else pd.DataFrame()
    for i, row in selected.iterrows():
        try:
            results.append(build_company_snapshot(str(row.get("code", "")), str(row.get("name", "")), provider))
        except Exception as exc:
            results.append({"code": str(row.get("code", "")), "company_name": str(row.get("name", "")),
                            "error": str(exc), "daily_bars": pd.DataFrame(), "fund_flow": pd.DataFrame()})
        finally:
            if progress_callback: progress_callback(len(results), len(selected), str(row.get("code", "")))
    return results
