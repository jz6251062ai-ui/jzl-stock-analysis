# -*- coding: utf-8 -*-
"""Backtest benchmark, metrics, and rule-based diagnostics."""
from __future__ import annotations

from typing import Any
import math
import pandas as pd


def calc_buy_hold_return(daily_df: pd.DataFrame) -> float:
    if daily_df is None or daily_df.empty:
        return 0.0
    x = daily_df.copy().sort_values("date")
    x["open"] = pd.to_numeric(x.get("open"), errors="coerce")
    x["close"] = pd.to_numeric(x.get("close"), errors="coerce")
    x = x.dropna(subset=["open", "close"])
    if x.empty:
        return 0.0
    first_open = float(x.iloc[0]["open"])
    last_close = float(x.iloc[-1]["close"])
    if first_open <= 0:
        return 0.0
    return last_close / first_open - 1


def calc_trade_stats(trades_df: pd.DataFrame) -> dict[str, Any]:
    if trades_df is None or trades_df.empty:
        return {
            "avg_trade_return": None,
            "profit_factor": None,
            "win_rate": None,
            "avg_holding_days": None,
            "unmatched_trades_count": 0,
        }

    returns: list[float] = []
    gross_profit = 0.0
    gross_loss = 0.0
    winning_trades = 0
    matched_trades = 0
    matched_shares = 0
    holding_share_days = 0.0
    unmatched_trades_count = 0

    x = trades_df.copy()
    x["_row_order"] = range(len(x))
    if "datetime" in x.columns:
        x["datetime"] = pd.to_datetime(x["datetime"], errors="coerce")
    if "code" not in x.columns:
        x["code"] = "__single__"
    x["code"] = x["code"].fillna("__missing_code__").astype(str)

    # 每只股票维护独立 FIFO 成本队列，禁止跨股票配对。
    for _code, group in x.groupby("code", sort=False):
        lots: list[dict[str, Any]] = []
        group = group.sort_values(["datetime", "_row_order"], kind="stable", na_position="last")
        for r in group.itertuples(index=False):
            action = str(getattr(r, "action", "")).upper()
            price = float(getattr(r, "price", 0) or 0)
            shares = int(getattr(r, "shares", 0) or 0)
            dt = getattr(r, "datetime", None)
            if price <= 0 or shares <= 0:
                continue
            if action in {"BUY", "ADD"}:
                lots.append({"price": price, "shares": shares, "datetime": dt})
                continue
            if action not in {"SELL", "CLEAR"}:
                continue

            remain = shares
            sell_cost = 0.0
            sell_proceeds = 0.0
            sell_matched_shares = 0
            while remain > 0 and lots:
                lot = lots[0]
                qty = min(remain, int(lot["shares"]))
                sell_cost += float(lot["price"]) * qty
                sell_proceeds += price * qty
                sell_matched_shares += qty
                try:
                    if pd.notna(dt) and pd.notna(lot.get("datetime")):
                        days = max(0.0, float((pd.to_datetime(dt) - pd.to_datetime(lot["datetime"])).days))
                        holding_share_days += days * qty
                except Exception:
                    pass
                lot["shares"] = int(lot["shares"]) - qty
                remain -= qty
                if lot["shares"] <= 0:
                    lots.pop(0)

            if sell_matched_shares > 0 and sell_cost > 0:
                pnl = sell_proceeds - sell_cost
                returns.append(sell_proceeds / sell_cost - 1)
                matched_trades += 1
                matched_shares += sell_matched_shares
                if pnl > 0:
                    winning_trades += 1
                    gross_profit += pnl
                elif pnl < 0:
                    gross_loss += abs(pnl)
            if remain > 0:
                unmatched_trades_count += 1

        # 回测结束仍未卖出的每个买入批次也属于未完整配对。
        unmatched_trades_count += sum(1 for lot in lots if int(lot.get("shares", 0)) > 0)

    profit_factor = None
    if gross_loss > 0:
        profit_factor = gross_profit / gross_loss
    elif gross_profit > 0:
        profit_factor = math.inf

    return {
        "avg_trade_return": None if not returns else sum(returns) / len(returns),
        "profit_factor": profit_factor,
        "win_rate": None if matched_trades <= 0 else winning_trades / matched_trades,
        "avg_holding_days": None if matched_shares <= 0 else holding_share_days / matched_shares,
        "unmatched_trades_count": int(unmatched_trades_count),
    }


def calc_exposure_pct(equity_df: pd.DataFrame) -> float:
    if equity_df is None or equity_df.empty or "shares" not in equity_df.columns:
        return 0.0
    return float((pd.to_numeric(equity_df["shares"], errors="coerce").fillna(0) > 0).mean())


def diagnose_backtest(metrics_df: pd.DataFrame, trades_df: pd.DataFrame | None = None) -> pd.DataFrame:
    if metrics_df is None or metrics_df.empty:
        return pd.DataFrame(columns=["诊断", "证据", "建议"])

    x = metrics_df.copy()
    for col in ["strategy_return", "total_return", "buy_hold_return", "excess_return", "max_drawdown", "win_rate", "trade_count", "avg_trade_return", "avg_holding_days"]:
        if col in x.columns:
            x[col] = pd.to_numeric(x[col], errors="coerce")

    rows: list[dict[str, str]] = []
    avg_trades = float(x.get("trade_count", pd.Series(dtype=float)).mean() or 0)
    avg_excess = float(x.get("excess_return", pd.Series(dtype=float)).mean() or 0)
    avg_win = float(x.get("win_rate", pd.Series(dtype=float)).mean() or 0)
    avg_ret = float(x.get("strategy_return", x.get("total_return", pd.Series(dtype=float))).mean() or 0)
    worst_dd = float(x.get("max_drawdown", pd.Series(dtype=float)).min() or 0)
    avg_hold = float(x.get("avg_holding_days", pd.Series(dtype=float)).mean() or 0)

    if avg_trades > 30:
        rows.append({"诊断": "交易过多", "证据": f"平均交易次数 {avg_trades:.1f}", "建议": "提高买入命中数或放宽减仓触发后的冷静条件。"})
    if avg_win >= 0.60 and avg_ret < 0.05:
        rows.append({"诊断": "胜率高但收益低", "证据": f"平均胜率 {avg_win:.1%}，平均收益 {avg_ret:.1%}", "建议": "检查过早减仓、止盈太敏感或单次仓位过低。"})
    if worst_dd <= -0.20:
        rows.append({"诊断": "回撤过大", "证据": f"最大回撤 {worst_dd:.1%}", "建议": "收紧清仓条件，降低单票仓位或减少加仓次数。"})
    if avg_excess < 0:
        rows.append({"诊断": "没跑赢买入持有", "证据": f"平均超额收益 {avg_excess:.1%}", "建议": "比较买入信号是否太晚，或卖出规则是否错过主升段。"})
    if avg_trades < 2:
        rows.append({"诊断": "信号太少", "证据": f"平均交易次数 {avg_trades:.1f}", "建议": "降低 required_min_count，或放宽均线/量能接近条件。"})

    if trades_df is not None and not trades_df.empty and "action" in trades_df.columns:
        actions = trades_df["action"].astype(str)
        buy_count = int((actions == "BUY").sum())
        add_count = int((actions == "ADD").sum())
        sell_count = int((actions == "SELL").sum())
        clear_count = int((actions == "CLEAR").sum())
        if buy_count and add_count / max(1, buy_count) > 1.0:
            rows.append({"诊断": "加仓过多", "证据": f"BUY {buy_count} 次，ADD {add_count} 次", "建议": "降低 max_add_times 或缩小 add position_pct。"})
        if buy_count and sell_count / max(1, buy_count) > 2.0:
            rows.append({"诊断": "减仓过敏", "证据": f"BUY {buy_count} 次，SELL {sell_count} 次", "建议": "提高 far_above_ma5_reduce_pct 或放宽上影线阈值。"})
        if clear_count == 0 and worst_dd <= -0.12 and avg_hold > 40:
            rows.append({"诊断": "清仓过慢", "证据": f"平均持仓 {avg_hold:.1f} 天，最大回撤 {worst_dd:.1%}", "建议": "增加趋势破坏后的强制清仓或缩短等待确认。"})

    if not rows:
        rows.append({"诊断": "暂无明显结构性问题", "证据": "基础指标未触发风险阈值", "建议": "继续用多股票、多策略矩阵观察稳定性。"})
    return pd.DataFrame(rows)
