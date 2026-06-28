"""Strategy × sector / DIY pool fit analysis page."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from strategy_fit import build_strategy_fit_report, evaluate_strategy_fit, rank_pools_by_strategy, rank_strategies_by_pool
from ui_components import render_page_header, show_df

ROOT = Path(__file__).resolve().parent


def render_strategy_fit_page() -> None:
    render_page_header("策略拟合分析", "研究某策略更适合哪些板块或 DIY 股票池；评分用于横向实验，不代表未来收益。")
    files = sorted((ROOT / "exports" / "tasks").glob("backtest_metrics_*.csv"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        st.info("请先在数据库回测页完成一次回测。")
        return
    path = st.selectbox("回测指标文件", files, format_func=lambda p: p.name)
    metrics = pd.read_csv(path, dtype={"code": str}, encoding="utf-8-sig")
    pool_name = st.text_input("股票池/板块名称（用于本次标记）", value="当前股票池")
    fit = evaluate_strategy_fit(metrics, pool_name=pool_name)
    tabs = st.tabs(["拟合评分", "策略 × 股票池", "股票池 × 策略", "Markdown复盘"])
    with tabs[0]: show_df(fit, 440)
    with tabs[1]: show_df(rank_strategies_by_pool(metrics.assign(pool_name=pool_name)), 440)
    with tabs[2]: show_df(rank_pools_by_strategy(metrics.assign(pool_name=pool_name)), 440)
    with tabs[3]:
        report = build_strategy_fit_report(metrics.assign(pool_name=pool_name))
        st.markdown(report)
        st.download_button("导出 Markdown", report.encode("utf-8"), file_name="strategy_fit_report.md")

