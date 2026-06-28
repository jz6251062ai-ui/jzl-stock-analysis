"""Rule-based equity-curve diagnostics used by charts and AI reviews."""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd


def _normalise(equity_df: pd.DataFrame | None) -> pd.DataFrame:
    if equity_df is None or equity_df.empty:
        return pd.DataFrame(columns=["date", "total_equity"])
    x = equity_df.copy()
    value_col = "total_equity" if "total_equity" in x else "equity" if "equity" in x else None
    if value_col is None:
        return pd.DataFrame(columns=["date", "total_equity"])
    if "date" not in x:
        x["date"] = x.index
    x["date"] = pd.to_datetime(x["date"], errors="coerce")
    x["total_equity"] = pd.to_numeric(x[value_col], errors="coerce")
    x = x.dropna(subset=["date", "total_equity"]).sort_values("date").reset_index(drop=True)
    if x.empty:
        return x
    x["daily_return"] = pd.to_numeric(x.get("daily_return"), errors="coerce") if "daily_return" in x else x["total_equity"].pct_change()
    peak = x["total_equity"].cummax().replace(0, np.nan)
    x["drawdown"] = pd.to_numeric(x.get("drawdown"), errors="coerce") if "drawdown" in x else x["total_equity"] / peak - 1
    for col, default in {
        "cash": np.nan, "position_value": np.nan, "holding_count": 0, "trade_count": 0,
        "signal_count": 0, "used_ffill_count": 0, "missing_price_count": 0,
        "is_flat": False, "flat_reason": "",
    }.items():
        if col not in x:
            x[col] = default
    return x


def _period_rows(mask: pd.Series, x: pd.DataFrame, min_days: int = 3) -> list[dict[str, Any]]:
    periods: list[dict[str, Any]] = []
    start = None
    for i, active in enumerate(mask.fillna(False).astype(bool).tolist() + [False]):
        if active and start is None:
            start = i
        elif not active and start is not None:
            end = i - 1
            if end - start + 1 >= min_days:
                periods.append({
                    "start_date": x.iloc[start]["date"].strftime("%Y-%m-%d"),
                    "end_date": x.iloc[end]["date"].strftime("%Y-%m-%d"),
                    "days": end - start + 1,
                })
            start = None
    return periods


def detect_flat_periods(equity_df: pd.DataFrame) -> list[dict[str, Any]]:
    x = _normalise(equity_df)
    if x.empty:
        return []
    tolerance = max(float(x["total_equity"].median()) * 1e-7, 0.01)
    flat = x["total_equity"].diff().abs().fillna(0) <= tolerance
    periods = _period_rows(flat, x, min_days=3)
    for period in periods:
        seg = x[(x["date"] >= period["start_date"]) & (x["date"] <= period["end_date"])]
        reason = "持仓但价格无变化"
        if pd.to_numeric(seg["holding_count"], errors="coerce").fillna(0).max() == 0:
            reason = "空仓现金"
        if pd.to_numeric(seg["signal_count"], errors="coerce").fillna(0).sum() == 0:
            reason = "无交易信号" if reason != "空仓现金" else "空仓且无交易信号"
        if pd.to_numeric(seg["used_ffill_count"], errors="coerce").fillna(0).sum() > 0:
            reason += "；期间使用前收盘估值"
        period["reason"] = reason
        period["equity"] = round(float(seg["total_equity"].iloc[-1]), 2)
    return periods


def detect_drawdown_periods(equity_df: pd.DataFrame) -> list[dict[str, Any]]:
    x = _normalise(equity_df)
    if x.empty:
        return []
    periods = _period_rows(x["drawdown"].fillna(0) < -0.01, x, min_days=2)
    for period in periods:
        seg = x[(x["date"] >= period["start_date"]) & (x["date"] <= period["end_date"])]
        trough = seg.loc[seg["drawdown"].idxmin()]
        period.update({
            "max_drawdown": round(float(trough["drawdown"]), 4),
            "trough_date": trough["date"].strftime("%Y-%m-%d"),
            "reason": "持仓市值回落" if int(trough.get("holding_count", 0) or 0) else "费用或清仓导致权益回落",
        })
    return sorted(periods, key=lambda p: p["max_drawdown"])[:10]


def detect_equity_jumps(equity_df: pd.DataFrame) -> list[dict[str, Any]]:
    x = _normalise(equity_df)
    if len(x) < 2:
        return []
    ret = x["daily_return"].replace([np.inf, -np.inf], np.nan).fillna(0)
    threshold = max(0.03, float(ret.abs().quantile(0.99)))
    rows: list[dict[str, Any]] = []
    for _, row in x.loc[ret.abs() >= threshold].iterrows():
        ffill = int(row.get("used_ffill_count", 0) or 0)
        missing = int(row.get("missing_price_count", 0) or 0)
        trades = int(row.get("trade_count", 0) or 0)
        reason = "数据缺失/ffill估值" if ffill or missing else "批量买卖" if trades >= 3 else "持仓市值单日大幅波动"
        rows.append({
            "date": row["date"].strftime("%Y-%m-%d"), "daily_return": round(float(row["daily_return"]), 4),
            "equity": round(float(row["total_equity"]), 2), "reason": reason,
        })
    return rows[:30]


def detect_no_trade_periods(equity_df: pd.DataFrame, trades_df: pd.DataFrame | None) -> list[dict[str, Any]]:
    x = _normalise(equity_df)
    if x.empty:
        return []
    trade_dates: set[str] = set()
    if trades_df is not None and not trades_df.empty:
        date_col = next((c for c in ["trade_date", "datetime", "date"] if c in trades_df), None)
        if date_col:
            trade_dates = set(pd.to_datetime(trades_df[date_col], errors="coerce").dropna().dt.strftime("%Y-%m-%d"))
    mask = ~x["date"].dt.strftime("%Y-%m-%d").isin(trade_dates)
    periods = _period_rows(mask, x, min_days=10)
    for period in periods:
        seg = x[(x["date"] >= period["start_date"]) & (x["date"] <= period["end_date"])]
        signals = int(pd.to_numeric(seg["signal_count"], errors="coerce").fillna(0).sum())
        holdings = int(pd.to_numeric(seg["holding_count"], errors="coerce").fillna(0).max())
        if holdings == 0 and signals == 0:
            cause = "策略条件未满足；也可能处于数据预热期"
        elif holdings == 0:
            cause = "信号可能被风控或最大持仓限制过滤"
        else:
            cause = "已有持仓，期间未触发加减仓条件"
        period.update({"signal_count": signals, "max_holding_count": holdings, "reason": cause})
    return periods[:20]


def analyze_equity_curve(equity_df: pd.DataFrame, trades_df: pd.DataFrame, signals_df: pd.DataFrame | None = None) -> dict[str, Any]:
    x = _normalise(equity_df)
    if x.empty:
        return {"summary": "暂无可分析的资金曲线。", "flat_periods": [], "drawdown_periods": [], "jump_events": [], "no_trade_periods": [], "possible_causes": ["回测未产生有效权益数据"], "review_notes": ["检查日期范围、股票池和行情数据。"]}
    flat = detect_flat_periods(x)
    drawdowns = detect_drawdown_periods(x)
    jumps = detect_equity_jumps(x)
    no_trades = detect_no_trade_periods(x, trades_df)
    total_ret = float(x["total_equity"].iloc[-1] / x["total_equity"].iloc[0] - 1) if x["total_equity"].iloc[0] else 0.0
    max_dd = float(x["drawdown"].min())
    trade_count = int(len(trades_df)) if trades_df is not None else 0
    possible: list[str] = []
    if no_trades:
        possible.append("长时间无交易通常来自策略条件严格、预热期、量能/趋势未满足或风控过滤。")
    if flat:
        possible.append("横盘段主要由空仓现金、无信号或持仓价格不变造成。")
    if jumps:
        possible.append("跳变需结合当日持仓波动、批量成交及缺失价格估值检查。")
    if not possible:
        possible.append("曲线未发现显著规则异常。")
    return {
        "summary": f"区间收益 {total_ret:.2%}，最大回撤 {max_dd:.2%}，成交记录 {trade_count} 条；识别横盘 {len(flat)} 段、显著回撤 {len(drawdowns)} 段、跳变 {len(jumps)} 个。",
        "flat_periods": flat, "drawdown_periods": drawdowns, "jump_events": jumps,
        "no_trade_periods": no_trades, "possible_causes": possible,
        "review_notes": ["优先核对最大回撤起止和贡献持仓。", "ffill 仅用于持仓估值，不参与信号生成。", "规则解释用于定位问题，不等同于投资建议。"],
    }


def build_equity_explanation(equity_df: pd.DataFrame, trades_df: pd.DataFrame, signals_df: pd.DataFrame | None = None) -> dict[str, Any]:
    return analyze_equity_curve(equity_df, trades_df, signals_df)

