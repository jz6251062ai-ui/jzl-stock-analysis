# -*- coding: utf-8 -*-
"""资金流向最小可用页面；页面打开只读本地 SQLite。"""
from __future__ import annotations

import pandas as pd
import plotly.express as px
import streamlit as st

from fund_flow import load_latest_fund_flow, load_sector_history, load_stock_history, refresh_fund_flow
from provider_config import PROVIDER_LABELS, get_provider_for_module
from ui_components import (
    mark_heavy_action,
    render_data_source_badge,
    render_metric_card,
    render_page_header,
    show_df,
)


def _snapshot() -> dict:
    if "fund_flow_snapshot" not in st.session_state:
        st.session_state["fund_flow_snapshot"] = load_latest_fund_flow()
    return st.session_state["fund_flow_snapshot"]


def _to_yi(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for col in ["net_inflow", "main_net_inflow", "super_large_net_inflow", "large_net_inflow", "mid_net_inflow", "small_net_inflow"]:
        if col in out:
            out[f"{col}_yi"] = pd.to_numeric(out[col], errors="coerce") / 1e8
    return out


def page_fund_flow() -> None:
    provider = get_provider_for_module("fund_flow", "fund_flow")
    snapshot = _snapshot()
    sector = snapshot.get("sector", pd.DataFrame())
    stock = snapshot.get("stock", pd.DataFrame())
    source = "本地数据库"
    if sector is not None and not sector.empty:
        source = PROVIDER_LABELS.get(str(sector.iloc[0].get("source_provider", "local_db")), str(sector.iloc[0].get("source_provider", "local_db")))
    render_page_header(
        "资金流向",
        "刷新由按钮显式触发；页面切换只读取最近一次本地缓存。",
        {"当前接口": PROVIDER_LABELS.get(provider, provider), "缓存日期": snapshot.get("trade_date") or "暂无"},
    )

    b1, b2, b3 = st.columns(3)
    with b1:
        if st.button("更新资金流", type="primary", width="stretch"):
            mark_heavy_action()
            from task_manager import TASK_DIR, complete_task, create_task, update_task
            task = create_task("fund_flow", 2, "资金流更新")
            with st.spinner("正在更新板块与个股资金流，请稍候…"):
                result = refresh_fund_flow(provider=None)
            success_count = int(result.get("sector_rows", 0) > 0) + int(result.get("stock_rows", 0) > 0)
            task = update_task(task, processed=2, success=success_count, failed=2-success_count, current_batch="缓存落盘")
            complete_task(task)
            pd.DataFrame([result]).to_csv(TASK_DIR / f"fund_flow_result_{task['task_id']}.csv", index=False, encoding="utf-8-sig")
            st.session_state["fund_flow_last_result"] = result
            st.session_state["fund_flow_snapshot"] = load_latest_fund_flow()
            if result.get("success"):
                st.success(f"资金流已更新：板块 {result.get('sector_rows', 0)} 条，个股 {result.get('stock_rows', 0)} 条。")
            else:
                st.warning("接口不可用，已尝试读取缓存；当前没有可用资金流数据。")
            st.rerun()
    with b2:
        if st.button("读取本地缓存", width="stretch"):
            st.session_state["fund_flow_snapshot"] = load_latest_fund_flow()
            st.success("已读取最近本地缓存。")
            st.rerun()
    with b3:
        export = _to_yi(sector).drop(columns=[c for c in sector.columns if c.endswith("_at")], errors="ignore") if sector is not None else pd.DataFrame()
        st.download_button(
            "导出 CSV", export.to_csv(index=False, encoding="utf-8-sig"),
            file_name="JZL_sector_fund_flow_板块资金流.csv", mime="text/csv", width="stretch",
            disabled=export.empty,
        )

    last_result = st.session_state.get("fund_flow_last_result", {})
    cached = not last_result or bool(last_result.get("used_cache"))
    fallback = bool(last_result.get("fallback"))
    render_data_source_badge(source, cached=cached, fallback=fallback)

    if sector is None or sector.empty:
        st.info("暂无资金流缓存，请点击更新或检查接口。")
        return

    ranked = sector.sort_values("rank") if "rank" in sector else sector.sort_values("net_inflow", ascending=False)
    inflow = ranked.sort_values("net_inflow", ascending=False).iloc[0]
    outflow = ranked.sort_values("net_inflow", ascending=True).iloc[0]
    updated = str(ranked.iloc[0].get("updated_at", "--"))
    m1, m2, m3, m4, m5 = st.columns(5)
    with m1: render_metric_card("更新时间", updated, caption="本地缓存")
    with m2: render_metric_card("数据来源", source)
    with m3: render_metric_card("是否缓存", "是" if cached else "否")
    with m4: render_metric_card("净流入第一", str(inflow.get("sector_name", "--")), caption=f"{float(inflow.get('net_inflow', 0))/1e8:+.2f} 亿")
    with m5: render_metric_card("净流出第一", str(outflow.get("sector_name", "--")), caption=f"{float(outflow.get('net_inflow', 0))/1e8:+.2f} 亿")

    st.markdown("### 板块资金流排行榜")
    st.caption("金额底层按元保存，表格统一换算为亿元；排名仅作辅助观察，不直接决定交易。")
    table = _to_yi(ranked)
    table = table.rename(columns={"sector_name": "板块名称", "net_inflow_yi": "净流入(亿)", "main_net_inflow_yi": "主力净流入(亿)", "rank": "排名"})
    show_df(table[[c for c in ["板块名称", "净流入(亿)", "主力净流入(亿)", "排名", "trade_date", "source_provider"] if c in table]], height=430)

    st.markdown("### 板块资金流曲线")
    top_names = ranked.nlargest(min(10, len(ranked)), "net_inflow")["sector_name"].tolist()
    bottom_names = ranked.nsmallest(min(10, len(ranked)), "net_inflow")["sector_name"].tolist()
    defaults = list(dict.fromkeys(top_names + bottom_names))
    selected = st.multiselect("选择板块", ranked["sector_name"].astype(str).tolist(), default=defaults, key="fund_flow_sector_names")
    history = _to_yi(load_sector_history(selected))
    if not history.empty:
        fig = px.line(history, x="trade_date", y="net_inflow_yi", color="sector_name", markers=True,
                      labels={"trade_date": "时间", "net_inflow_yi": "净流入(亿)", "sector_name": "板块"},
                      title="板块资金净流入趋势")
        st.plotly_chart(fig, width="stretch", config={"displaylogo": False, "scrollZoom": False})
    else:
        st.info("当前缓存历史不足，更新多个交易日后将显示趋势曲线。")

    st.markdown("### 个股资金流查询")
    code = st.text_input("股票代码", value="", max_chars=6, placeholder="例如：600519").strip()
    if code:
        stock_history = _to_yi(load_stock_history(code))
        if stock_history.empty:
            st.info("本地缓存中暂无该股票资金流。")
        else:
            fig = px.line(stock_history.sort_values("trade_date"), x="trade_date", y="main_net_inflow_yi", markers=True,
                          labels={"trade_date": "时间", "main_net_inflow_yi": "主力净流入(亿)"},
                          title=f"{code.zfill(6)} 个股主力资金流")
            st.plotly_chart(fig, width="stretch", config={"displaylogo": False, "scrollZoom": False})
            show_df(stock_history[[c for c in ["trade_date", "code", "name", "net_inflow_yi", "main_net_inflow_yi", "rank", "source_provider"] if c in stock_history]], height=280)
