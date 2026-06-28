# -*- coding: utf-8 -*-
"""Streamlit页面：行情数据库 / 历史回测。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import json

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from ai_agent import call_ai_json, build_ai_prompt, check_api_key, PROVIDER_DEEPSEEK, PROVIDER_OPENAI
from backtester import BacktestConfig, run_single_stock_backtest, save_backtest_run
from backtest_compare import COMPARE_METRIC_LABELS, comparison_matrix, run_batched_backtest_grid, run_backtest_grid, run_portfolio_backtest
from backtest_ai_review import export_backtest_review_markdown, generate_backtest_ai_review
from backtest_metrics import diagnose_backtest
from charts import make_equity_curve_chart
from equity_explainer import build_equity_explanation
from market_db import (
    DB_PATH,
    UNIVERSE_CSV,
    build_history_for_codes,
    db_stats,
    get_daily_bars,
    get_universe_from_db,
    import_universe_to_db,
    init_db,
    load_stock_universe,
    update_latest_for_codes,
)
from strategy_loader import list_execution_strategies, load_strategy
from watchlist_manager import load_watchlist
from stock_pool import get_stock_pool, import_external_stock_pool, preview_external_database
from scan_controls import render_scan_scope_controls
from task_manager import TASK_DIR, save_backtest_exports
from ui_components import mark_heavy_action, render_page_header, render_task_progress, show_df


def _show_df(df: pd.DataFrame, height: int = 360):
    show_df(df, height=height)


def _copy_backtest_strategy_button(key: str) -> None:
    strategy_id = str(st.session_state.get("last_backtest_strategy_id") or "").split(",")[0].strip()
    if not strategy_id:
        return
    src = Path("strategies") / f"{strategy_id}.yaml"
    if not src.exists():
        return
    if st.button("复制本次回测策略为新策略", width="stretch", key=key):
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dst = Path("strategies") / f"jzl_custom_backtest_{stamp}.yaml"
        text = src.read_text(encoding="utf-8")
        dst.write_text(text, encoding="utf-8")
        st.success(f"已复制为：{dst.name}")


def _options_from_universe(df: pd.DataFrame) -> dict[str, str]:
    if df is None or df.empty:
        return {}
    return {str(r.code).zfill(6): str(r.name) for r in df.itertuples(index=False)}


def _label(code: str, mapping: dict[str, str]) -> str:
    code = str(code).zfill(6)[-6:]
    return f"{code} {mapping.get(code, code)}"


def _parse(label: str) -> str:
    return str(label).split()[0].zfill(6)[-6:]


def _inject_backtest_selector_css():
    st.markdown(
        """
        <style>
        div[data-testid="stExpander"]:has(.jzl-backtest-selector-marker)
        div[data-testid="stMultiSelect"] div[data-baseweb="select"] > div {
            max-height: 220px !important;
            min-height: 42px !important;
            overflow-y: auto !important;
            overflow-x: hidden !important;
            align-content: flex-start !important;
            align-items: flex-start !important;
            padding-right: 8px !important;
        }
        div[data-testid="stExpander"]:has(.jzl-backtest-selector-marker)
        div[data-testid="stMultiSelect"] {
            position: relative !important;
            z-index: 1 !important;
        }
        div[data-testid="stExpander"]:has(.jzl-backtest-selector-marker)
        div[data-baseweb="tag"] {
            flex: 0 0 auto !important;
            max-width: 240px !important;
        }
        .jzl-backtest-selector-marker {
            display: none;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def page_database_backtest():
    render_page_header("行情数据库 / 策略回测", "支持本地主库、外部全市场只读库与自动模式；构建数据、回测和 AI 复盘均由按钮触发。")
    section = st.radio("功能区", ["① 行情数据库", "② 策略回测", "③ AI回测复盘", "④ 使用说明"], horizontal=True, label_visibility="collapsed", key="database_backtest_section")
    if section == "① 行情数据库":
        _page_database()
    elif section == "② 策略回测":
        _page_backtest()
    elif section == "③ AI回测复盘":
        _page_ai_review()
    else:
        _page_help()


def _page_database():
    init_db()
    st.markdown("### 本地行情数据库")
    stats = db_stats()
    c1, c2, c3, c4, c5 = st.columns(5)
    with c1: st.metric("股票池", stats.get("stock_count", 0))
    with c2: st.metric("已覆盖股票", stats.get("covered_stocks", 0))
    with c3: st.metric("日K记录", stats.get("bar_count", 0))
    with c4: st.metric("最早日期", stats.get("min_date") or "--")
    with c5: st.metric("最新日期", stats.get("max_date") or "--")
    st.code(str(DB_PATH), language="text")

    st.markdown("### 股票池导入")
    st.caption("默认读取项目根目录 stock_universe.csv。你刚给的表格已放入这个文件，共约536只股票。")
    local_uni = load_stock_universe(UNIVERSE_CSV)
    st.write(f"当前 stock_universe.csv 股票数：{len(local_uni)}")
    if st.button("导入 / 更新股票池到数据库", type="primary", width="stretch"):
        mark_heavy_action()
        n = import_universe_to_db(UNIVERSE_CSV)
        st.success(f"已导入/更新 {n} 只股票到数据库。")
        st.rerun()
    with st.expander("预览股票池", expanded=False):
        _show_df(local_uni.head(100), height=320)

    st.markdown("### 外部全市场数据库")
    ext = preview_external_database()
    if ext.get("exists"):
        e1, e2, e3, e4, e5 = st.columns(5)
        with e1: st.metric("股票数量", ext.get("stock_count", 0))
        with e2: st.metric("日K数量", ext.get("bar_count", 0))
        with e3: st.metric("最早日期", ext.get("min_date") or "--")
        with e4: st.metric("最新日期", ext.get("max_date") or "--")
        with e5: st.metric("板块映射", ext.get("sector_count", 0))
        st.code(ext.get("path", ""), language="text")
        if st.button("仅导入股票名录到全市场池", width="stretch"):
            mark_heavy_action()
            count = import_external_stock_pool()
            st.success(f"已导入/更新 {count} 只到 all_market；未复制整库日K，也未覆盖核心池。")
    else:
        st.info("未发现 data/external/ashare.sqlite；项目继续使用原主库，不受影响。")

    st.markdown("---")
    st.markdown("### 扫描历史行情并生成数据库")
    st.warning("批量抓 2021年至今 的历史日K会访问腾讯免费接口。536只股票可能需要几分钟，运行期间不要关闭窗口。")
    uni_db = get_universe_from_db()
    if uni_db.empty:
        st.info("请先导入股票池到数据库。")
        return
    mapping = _options_from_universe(uni_db)
    labels = [_label(c, mapping) for c in mapping.keys()]

    col1, col2, col3 = st.columns(3)
    with col1:
        start_date = st.date_input("起始日期", value=pd.to_datetime("2021-01-01").date(), key="db_start")
    with col2:
        end_date = st.date_input("结束日期", value=datetime.now().date(), key="db_end")
    with col3:
        sleep_s = st.number_input("接口间隔/秒", min_value=0.0, max_value=2.0, value=0.12, step=0.02)

    mode = st.radio("更新范围", ["自选收藏", "手动选择", "股票池前N只", "全部股票池"], horizontal=True)
    codes: list[str] = []
    if mode == "自选收藏":
        w = load_watchlist()
        codes = [str(x).zfill(6) for x in w.get("code", pd.Series(dtype=str)).tolist()] if w is not None and not w.empty else []
        st.write(f"当前自选收藏：{len(codes)} 只")
    elif mode == "手动选择":
        selected = st.multiselect("选择要更新的股票", labels, default=labels[:3])
        codes = [_parse(x) for x in selected]
    elif mode == "股票池前N只":
        n = st.number_input("N", min_value=1, max_value=max(1, len(labels)), value=min(30, len(labels)), step=1)
        codes = list(mapping.keys())[:int(n)]
    else:
        codes = list(mapping.keys())

    st.write(f"本次计划更新：{len(codes)} 只")

    b1, b2 = st.columns(2)
    with b1:
        if st.button("开始构建历史数据库", type="primary", width="stretch", disabled=len(codes) == 0):
            mark_heavy_action()
            progress = st.progress(0)
            status = st.empty()
            def cb(i, total, code, bars):
                progress.progress(i / max(1, total))
                status.info(f"{i}/{total} 正在处理 {code}，累计写入/覆盖 {bars} 条日K")
            res = build_history_for_codes(codes, str(start_date), str(end_date), sleep_seconds=float(sleep_s), progress_callback=cb)
            st.success(f"完成：成功{res['ok']}，失败{res['fail']}，写入/覆盖日K {res['bars']} 条。")
            if res.get("errors"):
                st.warning("部分错误预览：")
                st.write(res["errors"])
            st.rerun()
    with b2:
        if st.button("增量更新最新行情", width="stretch", disabled=len(codes) == 0):
            mark_heavy_action()
            progress = st.progress(0)
            status = st.empty()
            def cb(i, total, code, bars):
                progress.progress(i / max(1, total))
                status.info(f"{i}/{total} 正在增量更新 {code}，累计写入/覆盖 {bars} 条日K")
            res = update_latest_for_codes(codes, sleep_seconds=float(sleep_s), progress_callback=cb)
            st.success(f"完成：成功{res['ok']}，失败{res['fail']}，写入/覆盖日K {res['bars']} 条。")
            if res.get("errors"):
                st.warning("部分错误预览：")
                st.write(res["errors"])
            st.rerun()

    st.markdown("### 单股数据库检查")
    if labels:
        label = st.selectbox("查看某只股票日K", labels, index=0)
        code = _parse(label)
        if st.button("读取本地日K", width="stretch", key="db_read_single_daily"):
            st.session_state["db_single_daily"] = get_daily_bars(code).tail(260)
            st.session_state["db_single_daily_code"] = code
        df = st.session_state.get("db_single_daily", pd.DataFrame())
        if df is not None and not df.empty:
            st.caption(f"当前显示：{st.session_state.get('db_single_daily_code', code)}，最近 {len(df)} 根日K。")
            _show_df(df, height=300)
        else:
            st.info("点击“读取本地日K”后显示单股数据。")

def _select_backtest_codes(labels: list[str], mapping: dict[str, str], key_prefix: str, allow_single: bool = False) -> list[str]:
    if allow_single:
        selected_label = st.selectbox("股票", labels, index=0, key=f"{key_prefix}_single_code")
        return [_parse(selected_label)]
    controls = render_scan_scope_controls(
        f"{key_prefix}_scope",
        default="core_500",
        show_filters=True,
        scope_options=["watchlist", "core_500", "all_market", "sector_pool", "diy_pool", "manual_input"],
    )
    if controls["scan_scope"] == "all_market":
        st.caption("全市场范围优先搭配“外部全市场库”或“自动模式”，只读使用 ashare.sqlite，不写入主库。")
    return controls["pool"]["code"].astype(str).tolist() if controls["confirmed"] and not controls["pool"].empty else []


def _show_backtest_period_info(metrics_df: pd.DataFrame, title: str = "真实有效回测区间") -> None:
    if metrics_df is None or metrics_df.empty:
        return
    period_labels = {
        "requested_start_date": "用户请求开始日期",
        "requested_end_date": "用户请求结束日期",
        "database_start_date": "数据库实际最早日期",
        "effective_start_date": "指标预热后有效开始日期",
        "first_trade_date": "第一笔交易日期",
        "last_trade_date": "最后一笔交易日期",
    }
    period_cols = [col for col in period_labels if col in metrics_df.columns]
    if not period_cols:
        return
    identity_cols = [col for col in ["code", "name"] if col in metrics_df.columns]
    view = metrics_df[identity_cols + period_cols].drop_duplicates().rename(columns=period_labels)
    st.markdown(f"### {title}")
    _show_df(view, height=min(360, 84 + 36 * max(1, len(view))))
    if "history_warning" in metrics_df.columns and metrics_df["history_warning"].fillna(False).astype(bool).any():
        st.warning("所选股票历史数据不足，请求区间早于数据库有效区间，回测实际从有效数据开始。")
    st.caption("前60根K线用于指标预热，不产生交易信号。")


def _default_equity_strategies(equity_map: dict[str, pd.DataFrame], metrics_df: pd.DataFrame | None) -> list[str]:
    available = list(equity_map.keys())
    if metrics_df is None or metrics_df.empty or "strategy_name" not in metrics_df.columns:
        return available[:3]
    x = metrics_df.copy()
    x = x[x["strategy_name"].astype(str).isin(available)]
    chosen: list[str] = []
    if "strategy_return" in x.columns:
        x["_strategy_return"] = pd.to_numeric(x["strategy_return"], errors="coerce")
        chosen.extend(x.sort_values("_strategy_return", ascending=False)["strategy_name"].head(3).astype(str).tolist())
    if "max_drawdown" in x.columns:
        x["_drawdown_size"] = pd.to_numeric(x["max_drawdown"], errors="coerce").abs()
        chosen.extend(x.sort_values("_drawdown_size", ascending=True)["strategy_name"].head(2).astype(str).tolist())
    return list(dict.fromkeys(name for name in chosen if name in available)) or available[:3]


def _plot_equity_lines(
    equity_map: dict[str, pd.DataFrame],
    title: str,
    metrics_df: pd.DataFrame | None = None,
) -> None:
    if not equity_map:
        return
    available = [name for name, eq in equity_map.items() if eq is not None and not eq.empty]
    if not available:
        return
    key = "bt_portfolio_equity_strategies"
    if key in st.session_state:
        st.session_state[key] = [name for name in st.session_state[key] if name in available]
    selected = st.multiselect(
        "选择要展示的策略线",
        available,
        default=_default_equity_strategies(equity_map, metrics_df),
        key=key,
    )
    if not selected:
        st.info("请至少选择一条策略资金曲线。")
        return
    fig = go.Figure()
    for name in selected:
        eq = equity_map.get(name)
        if eq is not None and not eq.empty:
            cash = pd.to_numeric(eq.get("cash", pd.Series(index=eq.index, dtype=float)), errors="coerce")
            holding_count = pd.to_numeric(eq.get("holding_count", pd.Series(0, index=eq.index)), errors="coerce").fillna(0).astype(int)
            price_source = eq.get("price_source", pd.Series("close", index=eq.index)).astype(str)
            used_ffill = price_source.eq("ffill_close").map({True: "是", False: "否"})
            customdata = pd.DataFrame({"cash": cash, "holding_count": holding_count, "used_ffill": used_ffill}).to_numpy()
            fig.add_trace(go.Scatter(
                x=eq["date"],
                y=eq["equity"],
                mode="lines",
                name=name,
                line=dict(width=2.2),
                customdata=customdata,
                hovertemplate=(
                    "日期：%{x|%Y-%m-%d}<br>"
                    "总权益：%{y:,.2f}<br>"
                    "现金：%{customdata[0]:,.2f}<br>"
                    "持仓数量：%{customdata[1]}<br>"
                    "使用ffill估值：%{customdata[2]}<extra>%{fullData.name}</extra>"
                ),
            ))
    is_light = st.session_state.get("display_mode") == "白天模式"
    text_color = "#111827" if is_light else "#e5e7eb"
    grid_color = "rgba(17,24,39,.12)" if is_light else "rgba(148,163,184,.16)"
    fig.update_layout(
        title=dict(text=title, x=.015, xanchor="left", font=dict(color=text_color, size=18)),
        template="plotly_white" if is_light else "plotly_dark",
        height=440,
        margin=dict(l=20, r=20, t=76, b=20),
        xaxis_rangeslider_visible=False,
        paper_bgcolor="#ffffff" if is_light else "#05070b",
        plot_bgcolor="#ffffff" if is_light else "#05070b",
        font=dict(color=text_color),
        legend=dict(
            orientation="h", y=1.02, yanchor="bottom", x=1, xanchor="right",
            font=dict(color=text_color, size=11), bgcolor="rgba(0,0,0,0)",
        ),
        hovermode="x unified",
    )
    fig.update_xaxes(gridcolor=grid_color, zeroline=False)
    fig.update_yaxes(gridcolor=grid_color, zeroline=False)
    st.plotly_chart(fig, width="stretch", config={"scrollZoom": False, "displaylogo": False})

    st.markdown("#### 高清资金曲线与解释")
    primary = st.selectbox("重点复盘策略", selected, key="bt_equity_primary")
    s1, s2, s3 = st.columns(3)
    curve_mode = s1.selectbox("曲线模式", ["原始曲线", "视觉平滑曲线", "原始 + 平滑"], index=2, key="bt_equity_curve_mode")
    smooth_method = s2.selectbox("视觉平滑方式", ["rolling", "ewm"], key="bt_equity_smooth_method")
    smooth_window = s3.selectbox("平滑窗口", [3, 5, 10, 20], index=1, key="bt_equity_smooth_window")
    eq = equity_map[primary]
    strategy_trades = st.session_state.get("last_portfolio_trades", pd.DataFrame())
    if isinstance(strategy_trades, pd.DataFrame) and not strategy_trades.empty and "strategy_name" in strategy_trades:
        strategy_trades = strategy_trades[strategy_trades["strategy_name"].astype(str) == str(primary)]
    st.plotly_chart(
        make_equity_curve_chart(eq, strategy_trades, curve_mode=curve_mode, smooth_method=smooth_method,
                                smooth_window=int(smooth_window), mode="light" if is_light else "dark", height=640,
                                title=f"{primary} · 资金曲线 / 回撤"),
        width="stretch", config={"scrollZoom": False, "displaylogo": False},
    )
    st.caption("平滑线仅用于视觉辅助；收益、回撤与交易统计始终使用原始资金曲线。")
    explanation = build_equity_explanation(eq, strategy_trades)
    tabs = st.tabs(["曲线解释", "回撤分析", "空仓分析", "异常点", "AI复盘"])
    with tabs[0]:
        st.write(explanation["summary"])
        for item in explanation["possible_causes"]: st.write(f"- {item}")
    with tabs[1]: _show_df(pd.DataFrame(explanation["drawdown_periods"]), 280)
    with tabs[2]:
        _show_df(pd.DataFrame(explanation["flat_periods"]), 220)
        _show_df(pd.DataFrame(explanation["no_trade_periods"]), 260)
    with tabs[3]: _show_df(pd.DataFrame(explanation["jump_events"]), 280)
    with tabs[4]:
        ai_mode = st.radio("复盘深度", ["light", "deep"], horizontal=True, key="bt_ai_mode_inline")
        if st.button("调用 AI 生成当前组合复盘", type="primary", key="bt_ai_inline"):
            mark_heavy_action()
            review = generate_backtest_ai_review(metrics_df if metrics_df is not None else pd.DataFrame(), strategy_trades, eq, mode=ai_mode)
            st.session_state["last_ai_backtest_review"] = review
            task_id = st.session_state.get("last_backtest_task_id", datetime.now().strftime("%Y%m%d_%H%M%S"))
            path = TASK_DIR / f"backtest_review_{task_id}.md"
            export_backtest_review_markdown(review, path)
            report_path = Path("reports") / "backtest_review" / path.name
            export_backtest_review_markdown(review, report_path)
        review = st.session_state.get("last_ai_backtest_review")
        if review:
            if review.get("error"): st.info(review["error"])
            st.markdown(review.get("review", ""))


def _page_backtest_compare():
    init_db()
    _inject_backtest_selector_css()
    st.markdown("### 策略历史回测 / 横向比较")
    uni = get_universe_from_db()
    if uni.empty:
        st.warning("数据库中没有股票池。请先到【行情数据库】导入股票池并构建历史日K。")
        return
    mapping = _options_from_universe(uni)
    labels = [_label(c, mapping) for c in mapping.keys()]
    strategies = list_execution_strategies()
    if not strategies:
        st.error("未找到可执行策略文件。")
        return
    strategy_label_map = {f"{name}｜{sid}": sid for sid, name in strategies.items()}

    compare_mode = st.radio("比较模式", ["单策略多股票", "多策略单股票", "多策略多股票"], horizontal=True)
    source_label = st.selectbox("回测日K数据源", ["本地主库", "外部全市场库（只读）", "自动模式"], index=2,
                                help="外部全市场库只读使用，不会把5000只日K导入主库。")
    data_source = {"本地主库": "local_db", "外部全市场库（只读）": "external_ashare", "自动模式": "auto"}[source_label]
    c1, c2, c3 = st.columns(3)
    with c1:
        start_date = st.date_input("开始日期", value=pd.to_datetime("2021-01-01").date(), key="bt_cmp_start")
    with c2:
        end_date = st.date_input("结束日期", value=datetime.now().date(), key="bt_cmp_end")
    with c3:
        matrix_metric_label = st.selectbox("矩阵指标", list(COMPARE_METRIC_LABELS.keys()), index=1)
        matrix_metric = COMPARE_METRIC_LABELS[matrix_metric_label]
    st.caption("说明：策略总收益率：策略最终收益率。超额收益率：策略收益率 - 买入持有收益率，负数代表跑输持有。最大回撤：资金曲线从高点回落的最大幅度，越接近0越稳。胜率：盈利交易占总交易的比例。交易次数：策略产生的买卖交易数量。")

    if compare_mode == "单策略多股票":
        selected_strategy_labels = [st.selectbox("选择策略", list(strategy_label_map.keys()), key="bt_cmp_one_strategy")]
        selected_codes = _select_backtest_codes(labels, mapping, "bt_cmp_multi_stock")
    elif compare_mode == "多策略单股票":
        selected_strategy_labels = st.multiselect("选择策略", list(strategy_label_map.keys()), default=list(strategy_label_map.keys())[:2], key="bt_cmp_many_strategy_one")
        selected_codes = _select_backtest_codes(labels, mapping, "bt_cmp_one_stock", allow_single=True)
    else:
        selected_strategy_labels = st.multiselect("选择策略", list(strategy_label_map.keys()), default=list(strategy_label_map.keys())[:2], key="bt_cmp_many_strategy_many")
        selected_codes = _select_backtest_codes(labels, mapping, "bt_cmp_many_stock")
    selected_strategy_ids = [strategy_label_map[x] for x in selected_strategy_labels]

    c4, c5, c6, c7 = st.columns(4)
    with c4:
        initial_cash = st.number_input("初始资金", min_value=1000.0, value=100000.0, step=10000.0, key="bt_cmp_cash")
    with c5:
        fee_rate = st.number_input("手续费率", min_value=0.0, max_value=0.01, value=0.0003, step=0.0001, format="%.4f", key="bt_cmp_fee")
    with c6:
        slippage = st.number_input("滑点比例", min_value=0.0, max_value=0.02, value=0.0, step=0.0005, format="%.4f", key="bt_cmp_slippage")
    with c7:
        max_add_times = st.number_input("最多加仓次数", min_value=0, max_value=10, value=2, step=1, key="bt_cmp_add_times")

    with st.expander("组合模拟参数", expanded=False):
        p1, p2, p3 = st.columns(3)
        with p1:
            run_portfolio = st.checkbox("同时运行组合模拟", value=True)
        with p2:
            portfolio_max_positions = st.number_input("最多持有N只", min_value=1, max_value=30, value=5, step=1)
        with p3:
            max_single_pct = st.number_input("单票最大仓位", min_value=0.01, max_value=1.0, value=0.20, step=0.01, format="%.2f")

    if selected_codes:
        with st.expander(f"查看已选股票（{len(selected_codes)}只）", expanded=False):
            _show_df(pd.DataFrame([{"code": c, "name": mapping.get(c, c)} for c in selected_codes]), height=260)

    disabled = not selected_codes or not selected_strategy_ids
    st.caption(f"请求回测区间：{start_date} 至 {end_date}｜股票数：{len(selected_codes)}｜策略数：{len(selected_strategy_ids)}｜数据来源：{source_label}｜批次：50只")
    if st.button("开始回测", type="primary", width="stretch", disabled=disabled):
        mark_heavy_action()
        progress = st.progress(0)
        status = st.empty()
        task_box = st.empty()
        cfg = BacktestConfig(
            initial_cash=float(initial_cash),
            start_date=str(start_date),
            end_date=str(end_date),
            fee_rate=float(fee_rate),
            slippage_pct=float(slippage),
            max_add_times=int(max_add_times),
        )
        selected_strategies = {sid: load_strategy(sid) for sid in selected_strategy_ids}
        progress.progress(0.02)
        status.info(f"正在分批回测 {len(selected_codes)} 只股票 × {len(selected_strategy_ids)} 个策略")
        def task_progress(task):
            with task_box.container(): render_task_progress(task)
            progress.progress(min(.70, .70 * int(task.get("processed", 0)) / max(1, int(task.get("total", 1)))))
        with st.spinner("正在运行单票/策略矩阵回测；每50只保存一次..."):
            metrics_df, trades_df, task = run_batched_backtest_grid(
                selected_codes, mapping, selected_strategies, cfg, batch_size=50,
                data_source=data_source, progress_callback=task_progress,
            )
        st.session_state["last_backtest_task_id"] = task["task_id"]
        progress.progress(0.72 if run_portfolio else 1.0)
        st.session_state["last_backtest_metrics"] = metrics_df
        st.session_state["last_backtest_trades"] = trades_df
        st.session_state["last_backtest_strategy_id"] = ",".join(selected_strategy_ids)
        st.session_state["last_backtest_matrix_metric"] = matrix_metric

        portfolio_metrics = []
        portfolio_trades = []
        portfolio_equity = {}
        if run_portfolio:
            with st.spinner("正在运行统一资金池组合模拟..."):
                for sid, strategy in selected_strategies.items():
                    res = run_portfolio_backtest(
                        selected_codes,
                        mapping,
                        strategy,
                        cfg,
                        max_positions=int(portfolio_max_positions),
                        max_single_stock_pct=float(max_single_pct),
                        data_source=data_source,
                    )
                    if res.get("error"):
                        portfolio_metrics.append({"strategy_id": sid, "strategy_name": strategies.get(sid, sid), "error": res.get("error")})
                        continue
                    row = dict(res.get("metrics") or {})
                    row.update({"strategy_id": sid, "strategy_name": strategies.get(sid, sid)})
                    portfolio_metrics.append(row)
                    if res.get("trades") is not None and not res["trades"].empty:
                        t = res["trades"].copy()
                        t["strategy_id"] = sid
                        t["strategy_name"] = strategies.get(sid, sid)
                        portfolio_trades.append(t)
                    portfolio_equity[strategies.get(sid, sid)] = res.get("equity")
                    progress.progress(min(0.98, 0.72 + 0.26 * len(portfolio_metrics) / max(1, len(selected_strategies))))
        st.session_state["last_portfolio_metrics"] = pd.DataFrame(portfolio_metrics)
        st.session_state["last_portfolio_trades"] = pd.concat(portfolio_trades, ignore_index=True) if portfolio_trades else pd.DataFrame()
        st.session_state["last_portfolio_equity"] = portfolio_equity
        equity_parts = [eq.assign(strategy_name=name) for name, eq in portfolio_equity.items() if eq is not None and not eq.empty]
        equity_export = pd.concat(equity_parts, ignore_index=True) if equity_parts else pd.DataFrame()
        save_backtest_exports(task["task_id"], metrics_df, comparison_matrix(metrics_df, matrix_metric),
                              st.session_state["last_portfolio_trades"] if run_portfolio else trades_df, equity_export)
        progress.progress(1.0)
        failed = int(metrics_df["error"].notna().sum()) if "error" in metrics_df else 0
        status.success(f"回测完成：结果 {len(metrics_df)}，成功 {max(0, len(metrics_df)-failed)}，失败 {failed}。")

    metrics_df = st.session_state.get("last_backtest_metrics", pd.DataFrame())
    trades_df = st.session_state.get("last_backtest_trades", pd.DataFrame())
    portfolio_metrics = st.session_state.get("last_portfolio_metrics", pd.DataFrame())
    portfolio_trades = st.session_state.get("last_portfolio_trades", pd.DataFrame())
    portfolio_equity = st.session_state.get("last_portfolio_equity", {})

    if metrics_df is not None and not metrics_df.empty:
        _show_backtest_period_info(metrics_df)
        st.markdown("### 回测指标")
        preferred = ["code", "name", "strategy_name", "strategy_return", "buy_hold_return", "excess_return", "max_drawdown", "win_rate", "trade_count", "avg_trade_return", "profit_factor", "avg_holding_days", "exposure_pct", "final_value", "annual_return"]
        cols = [c for c in preferred if c in metrics_df.columns] + [c for c in metrics_df.columns if c not in preferred]
        _show_df(metrics_df[cols], height=360)
        _copy_backtest_strategy_button("copy_strategy_compare")
        st.download_button("下载回测指标CSV", metrics_df.to_csv(index=False, encoding="utf-8-sig"), file_name="jzl_backtest_metrics.csv", mime="text/csv", width="stretch")

        current_metric = st.session_state.get("last_backtest_matrix_metric", matrix_metric)
        metric_labels = list(COMPARE_METRIC_LABELS.keys())
        current_label = next((label for label, field in COMPARE_METRIC_LABELS.items() if field == current_metric), "超额收益率")
        metric_label_now = st.selectbox("切换矩阵指标", metric_labels, index=metric_labels.index(current_label), key="bt_matrix_metric_view")
        metric_now = COMPARE_METRIC_LABELS[metric_label_now]
        st.markdown(f"### 策略横向矩阵 · {metric_label_now}")
        matrix_df = comparison_matrix(metrics_df, metric_now)
        _show_df(matrix_df, height=360)
        st.download_button("下载矩阵CSV", matrix_df.to_csv(index=False, encoding="utf-8-sig"), file_name=f"JZL回测矩阵_{metric_label_now}.csv", mime="text/csv", width="stretch")

        st.markdown("### 基础策略诊断")
        _show_df(diagnose_backtest(metrics_df, trades_df), height=260)

    if portfolio_metrics is not None and not portfolio_metrics.empty:
        _show_backtest_period_info(portfolio_metrics, "组合真实有效回测区间")
        st.markdown("### 组合模拟指标")
        portfolio_display_labels = {
            "strategy_name": "策略",
            "strategy_return": "策略收益",
            "buy_hold_return": "等权持有收益",
            "excess_return": "超额收益",
            "max_drawdown": "最大回撤",
            "win_rate": "胜率",
            "trade_count": "交易次数",
            "unmatched_trades_count": "未配对交易数",
        }
        portfolio_cols = [col for col in portfolio_display_labels if col in portfolio_metrics.columns]
        _show_df(portfolio_metrics[portfolio_cols].rename(columns=portfolio_display_labels), height=260)
        st.download_button("下载组合指标CSV", portfolio_metrics.to_csv(index=False, encoding="utf-8-sig"), file_name="jzl_portfolio_backtest_metrics.csv", mime="text/csv", width="stretch")
        _plot_equity_lines(portfolio_equity, "组合资金曲线", portfolio_metrics)
        if portfolio_trades is not None and not portfolio_trades.empty:
            st.markdown("### 组合交易明细")
            _show_df(portfolio_trades, height=360)
            st.download_button("下载组合交易明细CSV", portfolio_trades.to_csv(index=False, encoding="utf-8-sig"), file_name="jzl_portfolio_backtest_trades.csv", mime="text/csv", width="stretch")

    if trades_df is not None and not trades_df.empty:
        st.markdown("### 单票交易明细")
        _show_df(trades_df, height=360)
        st.download_button("下载交易明细CSV", trades_df.to_csv(index=False, encoding="utf-8-sig"), file_name="jzl_backtest_trades.csv", mime="text/csv", width="stretch")


def _page_backtest():
    return _page_backtest_compare()
    init_db()
    _inject_backtest_selector_css()
    st.markdown("### 策略历史回测")
    uni = get_universe_from_db()
    if uni.empty:
        st.warning("数据库中没有股票池。请先到【行情数据库】导入股票池并构建历史日K。")
        return
    mapping = _options_from_universe(uni)
    labels = [_label(c, mapping) for c in mapping.keys()]
    strategies = list_execution_strategies()
    if not strategies:
        st.error("未找到策略文件。")
        return

    # 回测只允许选择买卖执行策略；选股评分/AI语言策略不参与逐日交易。
    strategy_label_map = {f"{name}｜{sid}": sid for sid, name in strategies.items()}

    c1, c2, c3 = st.columns(3)
    with c1:
        strategy_label = st.selectbox("选择策略", list(strategy_label_map.keys()))
        strategy_id = strategy_label_map[strategy_label]
    with c2:
        start_date = st.date_input("开始日期", value=pd.to_datetime("2021-01-01").date(), key="bt_start")
    with c3:
        end_date = st.date_input("结束日期", value=datetime.now().date(), key="bt_end")

    c4, c5, c6, c7 = st.columns(4)
    with c4:
        initial_cash = st.number_input("初始资金", min_value=1000.0, value=100000.0, step=10000.0)
    with c5:
        fee_rate = st.number_input("手续费率", min_value=0.0, max_value=0.01, value=0.0003, step=0.0001, format="%.4f")
    with c6:
        slippage = st.number_input("滑点比例", min_value=0.0, max_value=0.02, value=0.0, step=0.0005, format="%.4f")
    with c7:
        max_add_times = st.number_input("最多加仓次数", min_value=0, max_value=10, value=2, step=1)

    mode = st.radio("回测范围", ["单只股票", "自选收藏批量", "手动多选", "全部股票池"], horizontal=True)
    selected_codes: list[str] = []
    if mode == "单只股票":
        selected_label = st.selectbox("股票", labels, index=0)
        selected_codes = [_parse(selected_label)]
    elif mode == "自选收藏批量":
        w = load_watchlist()
        selected_codes = [str(x).zfill(6) for x in w.get("code", pd.Series(dtype=str)).tolist()] if w is not None and not w.empty else []
        st.write(f"自选股票：{len(selected_codes)} 只")
    elif mode == "手动多选":
        if "bt_manual_selected" not in st.session_state:
            st.session_state["bt_manual_selected"] = labels[:3]
        with st.expander("选择回测股票（可展开 / 折叠）", expanded=True):
            st.markdown("<div class='jzl-backtest-selector-marker'></div>", unsafe_allow_html=True)
            b1, b2 = st.columns(2)
            with b1:
                if st.button("选择全部股票", width="stretch", key="bt_select_all"):
                    st.session_state["bt_manual_selected"] = labels
                    st.rerun()
            with b2:
                if st.button("清空选择", width="stretch", key="bt_clear_all"):
                    st.session_state["bt_manual_selected"] = []
                    st.rerun()
            selected = st.multiselect("选择股票", labels, key="bt_manual_selected")
        selected_codes = [_parse(x) for x in selected]
    else:
        selected_codes = list(mapping.keys())
        st.info(f"已选择全部股票池，共 {len(selected_codes)} 只；无需展开大量标签。")

    if selected_codes:
        selected_preview = pd.DataFrame(
            [{"code": code, "name": mapping.get(code, code)} for code in selected_codes]
        )
        with st.expander(f"查看已选股票（{len(selected_codes)}只）", expanded=False):
            _show_df(selected_preview, height=300)

    if st.button("运行脚本历史回测", type="primary", width="stretch", disabled=len(selected_codes) == 0):
        strategy = load_strategy(strategy_id)
        cfg = BacktestConfig(
            initial_cash=float(initial_cash),
            start_date=str(start_date),
            end_date=str(end_date),
            fee_rate=float(fee_rate),
            slippage_pct=float(slippage),
            max_add_times=int(max_add_times),
        )
        all_metrics = []
        all_trades = []
        last_equity = pd.DataFrame()
        progress = st.progress(0)
        status = st.empty()
        for i, code in enumerate(selected_codes, start=1):
            progress.progress(i / max(1, len(selected_codes)))
            status.info(f"{i}/{len(selected_codes)} 回测 {code} {mapping.get(code, code)}")
            res = run_single_stock_backtest(code, mapping.get(code, code), strategy, cfg)
            if res.get("error"):
                all_metrics.append({"code": code, "name": mapping.get(code, code), "error": res["error"]})
                continue
            met = res["metrics"].copy()
            met.update({"code": code, "name": mapping.get(code, code)})
            all_metrics.append(met)
            tr = res["trades"]
            if tr is not None and not tr.empty:
                all_trades.append(tr)
            last_equity = res["equity"]
            # 只保存单股回测 run；批量结果另导出CSV
            try:
                save_backtest_run(strategy_id, [code], cfg, res)
            except Exception:
                pass
        metrics_df = pd.DataFrame(all_metrics)
        trades_df = pd.concat(all_trades, ignore_index=True) if all_trades else pd.DataFrame()
        st.session_state["last_backtest_metrics"] = metrics_df
        st.session_state["last_backtest_trades"] = trades_df
        st.session_state["last_backtest_equity"] = last_equity
        st.session_state["last_backtest_strategy_id"] = strategy_id
        status.success("回测完成。")

    metrics_df = st.session_state.get("last_backtest_metrics", pd.DataFrame())
    trades_df = st.session_state.get("last_backtest_trades", pd.DataFrame())
    equity_df = st.session_state.get("last_backtest_equity", pd.DataFrame())

    if metrics_df is not None and not metrics_df.empty:
        st.markdown("### 回测指标")
        _show_df(metrics_df, height=320)
        _copy_backtest_strategy_button("copy_strategy_single")
        csv = metrics_df.to_csv(index=False, encoding="utf-8-sig")
        st.download_button("下载回测指标CSV", csv, file_name="jzl_backtest_metrics.csv", mime="text/csv", width="stretch")
    if trades_df is not None and not trades_df.empty:
        st.markdown("### 交易明细")
        _show_df(trades_df, height=360)
        csv = trades_df.to_csv(index=False, encoding="utf-8-sig")
        st.download_button("下载交易明细CSV", csv, file_name="jzl_backtest_trades.csv", mime="text/csv", width="stretch")
    if equity_df is not None and not equity_df.empty:
        st.markdown("### 单股资金曲线预览")
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=equity_df["date"], y=equity_df["equity"], mode="lines", name="资金曲线", line=dict(width=2.4, shape="spline", smoothing=0.45)))
        is_light = st.session_state.get("display_mode") == "白天模式"
        fig.update_layout(
            template="plotly_white" if is_light else "plotly_dark",
            height=420, margin=dict(l=20, r=20, t=40, b=20), xaxis_rangeslider_visible=False,
            paper_bgcolor="#ffffff" if is_light else "#05070b",
            plot_bgcolor="#ffffff" if is_light else "#05070b",
            font=dict(color="#111827" if is_light else "#e5e7eb"),
        )
        st.plotly_chart(fig, width="stretch", config={"scrollZoom": False, "displaylogo": False})


def _page_ai_review():
    st.markdown("### AI 回测复盘")
    st.caption("默认先生成规则复盘；只有点击按钮才调用“AI接口”页配置的默认服务。")
    metrics_df = st.session_state.get("last_backtest_metrics", pd.DataFrame())
    trades_df = st.session_state.get("last_portfolio_trades", st.session_state.get("last_backtest_trades", pd.DataFrame()))
    equity_map = st.session_state.get("last_portfolio_equity", {})
    if metrics_df is None or metrics_df.empty:
        st.info("请先在【策略回测】运行一次回测。")
        return
    if not equity_map:
        st.info("本次没有组合资金曲线；请在回测时勾选“同时运行组合模拟”。")
        return
    strategy = st.selectbox("复盘资金曲线", list(equity_map), key="ai_review_equity_strategy")
    equity_df = equity_map[strategy]
    selected_trades = trades_df
    if isinstance(trades_df, pd.DataFrame) and not trades_df.empty and "strategy_name" in trades_df:
        selected_trades = trades_df[trades_df["strategy_name"].astype(str) == str(strategy)]
    explanation = build_equity_explanation(equity_df, selected_trades)
    st.write(explanation["summary"])
    mode = st.radio("复盘模式", ["light", "deep"], horizontal=True)
    if st.button("调用AI生成回测复盘", type="primary", width="stretch"):
        mark_heavy_action()
        review = generate_backtest_ai_review(metrics_df, selected_trades, equity_df, mode=mode)
        st.session_state["last_ai_backtest_review"] = review
        task_id = st.session_state.get("last_backtest_task_id", datetime.now().strftime("%Y%m%d_%H%M%S"))
        export_backtest_review_markdown(review, TASK_DIR / f"backtest_review_{task_id}.md")
        export_backtest_review_markdown(review, Path("reports") / "backtest_review" / f"backtest_review_{task_id}.md")
    review = st.session_state.get("last_ai_backtest_review")
    if isinstance(review, dict):
        st.markdown("### AI复盘结果")
        if review.get("error"): st.info(review["error"])
        st.markdown(review.get("review", ""))


def _page_help():
    st.markdown("""
### 这个模块怎么用

**第一步：导入股票池**

- 使用项目根目录 `stock_universe.csv`
- 点击“导入 / 更新股票池到数据库”

**第二步：构建历史数据库**

- 起始日期选 `2021-01-01`
- 更新范围先选“自选收藏”或“股票池前N只”测试
- 确认没问题后再选“全部股票池”

**第三步：增量更新**

- 每天或每周点击“增量更新最新行情”
- 系统会从数据库里已有的最新日期往前回看一段，并覆盖写入，避免漏数据

**第四步：策略回测**

- 使用 `strategies/jzl_wave_core_v1.yaml`
- 回测按“当日收盘产生信号、下一交易日开盘执行”处理，尽量避免未来函数
- 当前是研究级回测，不含涨停买不到、跌停卖不出、停牌等完整交易约束

**第五步：AI回测复盘**

- 脚本负责可复现回测
- AI只负责读回测结果，分析问题和建议调参

### 为什么不让AI逐日历史回测？

逐日调用AI会：

- 成本高
- 速度慢
- 不可复现
- 容易产生理解波动

所以正确流程是：

`脚本回测 → 得到交易明细和收益曲线 → AI复盘策略质量`
""")
