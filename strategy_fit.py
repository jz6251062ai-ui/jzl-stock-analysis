"""Strategy-to-pool/sector fit scoring."""
from __future__ import annotations

import pandas as pd


def _num(df: pd.DataFrame, name: str, default: float = 0.0) -> pd.Series:
    if name not in df:
        return pd.Series(default, index=df.index, dtype=float)
    return pd.to_numeric(df[name], errors="coerce").fillna(default)


def evaluate_strategy_fit(metrics_df: pd.DataFrame, pool_name: str | None = None, sector_name: str | None = None) -> pd.DataFrame:
    if metrics_df is None or metrics_df.empty:
        return pd.DataFrame()
    x = metrics_df.copy()
    x["pool_name"] = pool_name or (x["pool_name"] if "pool_name" in x else "当前股票池")
    x["sector_name"] = sector_name or (x["sector_name"] if "sector_name" in x else "")
    group = [c for c in ["strategy_id", "strategy_name", "pool_name", "sector_name"] if c in x]
    agg = x.groupby(group, dropna=False).agg(
        total_return=("total_return", "mean"), excess_return=("excess_return", "mean"),
        max_drawdown=("max_drawdown", "mean"), win_rate=("win_rate", "mean"),
        trade_count=("trade_count", "sum"),
    ).reset_index()
    for col in ["profit_factor", "avg_holding_days", "exposure_pct"]:
        if col in x:
            extra = x.groupby(group, dropna=False)[col].mean().reset_index()
            agg = agg.merge(extra, on=group, how="left")
        else:
            agg[col] = 0.0
    ret = _num(agg, "total_return").clip(-1, 1)
    excess = _num(agg, "excess_return").clip(-1, 1)
    dd = _num(agg, "max_drawdown").abs().clip(0, 1)
    win = _num(agg, "win_rate").clip(0, 1)
    pf = _num(agg, "profit_factor").clip(0, 3) / 3
    trades = _num(agg, "trade_count")
    agg["is_overtrading"] = trades > max(80.0, float(trades.quantile(.9)) if len(trades) > 2 else 80.0)
    agg["beats_buy_hold"] = excess > 0
    agg["stability_score"] = ((1 - dd) * .55 + win * .25 + pf * .20).clip(0, 1) * 100
    agg["fit_score"] = ((ret + 1) / 2 * 22 + (excess + 1) / 2 * 25 + (1 - dd) * 23 + win * 15 + pf * 15).clip(0, 100)
    return agg.sort_values("fit_score", ascending=False).reset_index(drop=True)


def rank_strategies_by_pool(metrics_df: pd.DataFrame) -> pd.DataFrame:
    out = evaluate_strategy_fit(metrics_df)
    if out.empty: return out
    out["rank"] = out.groupby("pool_name")["fit_score"].rank(method="dense", ascending=False).astype(int)
    return out.sort_values(["pool_name", "rank"])


def rank_pools_by_strategy(metrics_df: pd.DataFrame) -> pd.DataFrame:
    out = evaluate_strategy_fit(metrics_df)
    if out.empty: return out
    sid = "strategy_name" if "strategy_name" in out else "strategy_id"
    out["rank"] = out.groupby(sid)["fit_score"].rank(method="dense", ascending=False).astype(int)
    return out.sort_values([sid, "rank"])


def build_strategy_fit_report(metrics_df: pd.DataFrame) -> str:
    ranked = evaluate_strategy_fit(metrics_df)
    if ranked.empty:
        return "# 策略拟合分析\n\n暂无可分析结果。"
    lines = ["# 策略与股票池拟合分析", "", "> 仅用于研究复盘，不构成投资建议。", ""]
    for _, row in ranked.head(20).iterrows():
        lines.append(f"- **{row.get('strategy_name', row.get('strategy_id', '策略'))} × {row.get('pool_name', '股票池')}**：拟合 {row['fit_score']:.1f}，稳定性 {row['stability_score']:.1f}，收益 {row['total_return']:.2%}，回撤 {row['max_drawdown']:.2%}。")
    return "\n".join(lines)
