# -*- coding: utf-8 -*-
"""JZL证券分析：DeepSeek云端AI虚拟交易员精简版。"""
from __future__ import annotations

import html
import json
import time
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

from config import (
    APP_NAME,
    APP_SUBTITLE,
    REPORT_DIR,
    DATA_SOURCE_RULES,
    STREAMLIT_HOST,
    STREAMLIT_PORT,
    MAX_PRECISE_SCAN,
)
from data_provider import get_daily_bars, get_minute_bars, get_realtime_quotes
from provider_config import PROVIDER_LABELS, get_provider_for_module, load_provider_config
from trade_journal import (
    add_note,
    add_trade_record,
    closed_position_summary,
    export_notebook,
    export_trades,
    filter_records,
    load_notebook,
    load_trade_records,
    save_trade_records,
)
from ui_components import (
    format_df_for_display,
    inject_css,
    mark_heavy_action,
    metric_card,
    record_ui_perf,
    render_page_header,
    show_df,
)
from watchlist_manager import add_watch, remove_watch, load_watchlist, watchlist_options

st.set_page_config(page_title=APP_NAME, page_icon="📈", layout="wide", initial_sidebar_state="collapsed")


def init_state():
    if "scan_df" not in st.session_state:
        st.session_state.scan_df = pd.DataFrame()
    if "core_df" not in st.session_state:
        st.session_state.core_df = pd.DataFrame()
    if "sector_df" not in st.session_state:
        st.session_state.sector_df = pd.DataFrame()
    if "display_mode" not in st.session_state:
        st.session_state.display_mode = "黑夜模式"
    if "selected_watch_code" not in st.session_state:
        st.session_state.selected_watch_code = ""
    if "current_page" not in st.session_state:
        st.session_state.current_page = "工作台总览"
    if "_heavy_action_triggered" not in st.session_state:
        st.session_state["_heavy_action_triggered"] = False


def current_mode_key() -> str:
    return "light" if st.session_state.get("display_mode") == "白天模式" else "dark"


def universe_options() -> dict[str, str]:
    try:
        from data_fetcher import get_stock_universe

        u = get_stock_universe()
        if u:
            return {str(k).zfill(6): v for k, v in u.items()}
    except Exception:
        pass
    return {}


def option_label(code: str, mapping: dict[str, str]) -> str:
    return f"{code} {mapping.get(code, code)}"


def parse_code_from_label(label: str) -> str:
    return str(label).split()[0].zfill(6)[-6:]


def plot_chart(fig, key: str | None = None):
    from charts import PLOTLY_2K_CONFIG

    st.plotly_chart(fig, width="stretch", config=PLOTLY_2K_CONFIG, key=key)


def _load_json_file(path: Path) -> dict:
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception:
        pass
    return {}


def _current_strategy_id() -> str:
    state = _load_json_file(Path("data") / "ai_auto_trader_state.json")
    return str(state.get("strategy_id") or "未设置")


def _data_update_time() -> str:
    candidates = [Path("data") / "market_data.sqlite", Path("ai_decision_log.csv"), Path("paper_trades.csv")]
    times = []
    for p in candidates:
        try:
            if p.exists():
                times.append(datetime.fromtimestamp(p.stat().st_mtime))
        except Exception:
            pass
    return max(times).strftime("%Y-%m-%d %H:%M:%S") if times else "--"


def _data_mode_label() -> str:
    market_db = Path("data") / "market_data.sqlite"
    if market_db.exists():
        age = (datetime.now() - datetime.fromtimestamp(market_db.stat().st_mtime)).total_seconds()
        return "实时" if age < 900 else "缓存"
    return "离线"


def kline_options(key_prefix: str) -> tuple[dict[str, bool], dict[str, bool]]:
    with st.expander("K线图层", expanded=False):
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            ma5 = st.checkbox("MA5", value=True, key=f"{key_prefix}_ma5")
        with c2:
            ma10 = st.checkbox("MA10", value=True, key=f"{key_prefix}_ma10")
        with c3:
            ma20 = st.checkbox("MA20", value=True, key=f"{key_prefix}_ma20")
        with c4:
            ma60 = st.checkbox("MA60", value=True, key=f"{key_prefix}_ma60")
        d1, d2, d3, d4, d5 = st.columns(5)
        with d1: volume = st.checkbox("成交量", value=True, key=f"{key_prefix}_volume")
        with d2: trades = st.checkbox("买卖点", value=True, key=f"{key_prefix}_trades")
        with d3: signals = st.checkbox("策略信号", value=True, key=f"{key_prefix}_signals")
        with d4: cost = st.checkbox("成本线", value=True, key=f"{key_prefix}_cost")
        with d5: aux = st.checkbox("压力/支撑", value=True, key=f"{key_prefix}_aux")
    return {"MA5": ma5, "MA10": ma10, "MA20": ma20, "MA60": ma60}, {
        "show_volume": volume, "show_trades": trades, "show_signals": signals,
        "show_cost_line": cost, "show_support_lines": aux,
    }


def _paper_cost_price(code: str) -> float | None:
    try:
        from paper_trader import get_position

        pos = get_position(code)
        if pos.get("holding") and pos.get("cost_price"):
            return float(pos.get("cost_price"))
    except Exception:
        pass
    return None


def _strategy_signals_for_code(code: str) -> pd.DataFrame:
    rows: list[dict] = []
    code = str(code).zfill(6)[-6:]
    try:
        from stock_selector import load_latest_candidate_scores

        cdf = load_latest_candidate_scores()
        if cdf is not None and not cdf.empty and "code" in cdf.columns:
            x = cdf[cdf["code"].astype(str).str.zfill(6) == code].copy()
            for _, r in x.iterrows():
                level = str(r.get("candidate_level", ""))
                setup = str(r.get("setup_type", ""))
                if level != "reject" and r.get("date"):
                    rows.append({
                        "date": r.get("date"),
                        "signal": "buy_candidate" if "candidate" in setup else setup or level,
                        "price": r.get("close"),
                        "reason": r.get("reason", ""),
                    })
    except Exception:
        pass
    try:
        from paper_trader import load_ai_logs

        logs = load_ai_logs()
        if logs is not None and not logs.empty and "code" in logs.columns:
            x = logs[logs["code"].astype(str).str.zfill(6) == code].copy().head(80)
            action_map = {"PAPER_BUY": "buy_candidate", "PAPER_ADD": "add", "PAPER_SELL": "reduce", "PAPER_CLEAR": "clear"}
            for _, r in x.iterrows():
                action = str(r.get("final_action") or r.get("raw_action") or "")
                signal = action_map.get(action)
                if signal:
                    rows.append({
                        "date": pd.to_datetime(r.get("datetime"), errors="coerce"),
                        "signal": signal,
                        "price": None,
                        "reason": r.get("audit_status", ""),
                    })
    except Exception:
        pass
    return pd.DataFrame(rows)


def render_header():
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    page = st.session_state.get("current_page", "市场总览")
    strategy_id = _current_strategy_id()
    updated_at = _data_update_time()
    data_mode = _data_mode_label()
    c1, c2 = st.columns([6.6, 1.4], vertical_alignment="top")
    with c1:
        st.markdown(
            f"""
            <div class="jzl-app-header">
                <div>
                    <div class="jzl-app-kicker">JZL WORKSTATION</div>
                    <div class="jzl-app-title">{html.escape(APP_NAME)}</div>
                    <div class="jzl-app-subtitle">{html.escape(APP_SUBTITLE)}</div>
                </div>
                <div class="jzl-app-meta">
                    <div class="jzl-app-page">{html.escape(str(page))}</div>
                    <div>{now}</div>
                </div>
            </div>
            <div class="jzl-context-bar">
                <span>当前页面：{html.escape(str(page))}</span>
                <span>数据更新时间：{html.escape(updated_at)}</span>
                <span>当前策略：{html.escape(strategy_id)}</span>
                <span>当前模式：{html.escape(data_mode)}</span>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with c2:
        if st.button("刷新数据", width="stretch"):
            st.cache_data.clear()
            st.success("已刷新。")


def render_pin_panel():
    return


def get_market_summary(provider: str = "local_cache") -> dict:
    try:
        from stock_pool import get_stock_pool

        pool = get_stock_pool("core_500")
        codes = pool.get("code", pd.Series(dtype=str)).astype(str).tolist()
        spot = get_realtime_quotes(codes, provider=provider, module_name="dashboard")
        up_count = int((spot["pct_chg"] > 0).sum()) if "pct_chg" in spot.columns else 0
        down_count = int((spot["pct_chg"] < 0).sum()) if "pct_chg" in spot.columns else 0
        total_amount = float(spot["amount"].sum()) if "amount" in spot.columns else 0
        return {"上涨家数": up_count, "下跌家数": down_count, "成交额": f"{total_amount / 1e8:.1f} 亿", "扫描样本": len(spot)}
    except Exception:
        return {"上涨家数": 0, "下跌家数": 0, "成交额": "--", "扫描样本": 0}


def _latest_candidates_top10() -> pd.DataFrame:
    try:
        from stock_selector import load_latest_candidate_scores

        df = load_latest_candidate_scores()
        if df is None or df.empty:
            return pd.DataFrame()
        x = df[df.get("candidate_level", "").astype(str) != "reject"].copy() if "candidate_level" in df.columns else df.copy()
        cols = [c for c in ["code", "name", "date", "score", "candidate_level", "setup_type", "close", "amount_yi", "reason"] if c in x.columns]
        return x.sort_values("score", ascending=False).head(10)[cols]
    except Exception:
        return pd.DataFrame()


def _watchlist_moves(provider: str = "local_cache") -> pd.DataFrame:
    try:
        mapping = universe_options()
        wmap = watchlist_options(mapping)
        codes = list(wmap.keys())[:80]
        if not codes:
            return pd.DataFrame()
        q = get_realtime_quotes(codes, provider=provider, module_name="dashboard")
        if q is None or q.empty:
            return pd.DataFrame()
        if "pct_change" in q.columns:
            q["_abs_move"] = pd.to_numeric(q["pct_change"], errors="coerce").abs()
            q = q.sort_values("_abs_move", ascending=False)
        cols = [c for c in ["code", "name", "price", "pct_change", "amount_yi", "high", "low", "update_time"] if c in q.columns]
        return q.head(10)[cols]
    except Exception:
        return pd.DataFrame()


def _paper_account_snapshot() -> dict:
    try:
        from paper_trader import build_portfolio_snapshot

        return build_portfolio_snapshot(offline_mode=True)
    except Exception:
        return {}


def _latest_ai_decisions() -> pd.DataFrame:
    try:
        from paper_trader import load_ai_logs

        df = load_ai_logs()
        cols = [c for c in ["datetime", "code", "name", "strategy_id", "raw_action", "final_action", "audit_status"] if c in df.columns]
        return df.head(10)[cols] if cols else pd.DataFrame()
    except Exception:
        return pd.DataFrame()


def page_market_overview():
    render_page_header("工作台总览", "默认显示最近本地缓存；实时行情只在点击更新后请求。")
    if "dashboard_summary" not in st.session_state:
        st.session_state["dashboard_summary"] = get_market_summary("local_cache")
    if "dashboard_watch_moves" not in st.session_state:
        st.session_state["dashboard_watch_moves"] = _watchlist_moves("local_cache")
    if st.button("更新工作台行情", type="primary", width="stretch"):
        mark_heavy_action()
        with st.spinner("正在更新工作台行情…"):
            st.session_state["dashboard_summary"] = get_market_summary("auto")
            st.session_state["dashboard_watch_moves"] = _watchlist_moves("auto")
            try:
                from data_fetcher import get_indices_overview
                from sector_analyzer import analyze_sector_strength
                st.session_state["dashboard_indices"] = get_indices_overview()
                st.session_state["dashboard_sector"] = analyze_sector_strength()
            except Exception:
                st.session_state["dashboard_indices"] = pd.DataFrame()
                st.session_state["dashboard_sector"] = pd.DataFrame()
        st.success("工作台行情已更新。")
    summary = st.session_state["dashboard_summary"]
    c1, c2, c3, c4 = st.columns(4)
    with c1: metric_card("上涨家数", str(summary["上涨家数"]), "腾讯实时股票池样本")
    with c2: metric_card("下跌家数", str(summary["下跌家数"]), "腾讯实时股票池样本")
    with c3: metric_card("样本成交额", summary["成交额"], "不作为交易结论")
    with c4: metric_card("扫描样本", str(summary["扫描样本"]), "实时接口返回数")

    left, right = st.columns([1.08, 0.92], gap="medium")
    with left:
        st.markdown("### 候选池Top10")
        candidates = _latest_candidates_top10()
        if candidates.empty:
            st.info("暂无候选池快照，请先在策略选股页运行一次评分。")
        else:
            show_df(candidates, height=330)
        st.markdown("### 自选异动")
        moves = st.session_state.get("dashboard_watch_moves", pd.DataFrame())
        if moves.empty:
            st.info("暂无自选异动数据。")
        else:
            show_df(moves, height=300)

    with right:
        st.markdown("### 虚拟盘账户")
        snap = _paper_account_snapshot()
        if snap:
            a1, a2 = st.columns(2)
            with a1:
                metric_card("账户总权益", f"{float(snap.get('total_equity', 0)):,.0f}", f"现金 {float(snap.get('cash_balance', 0)):,.0f}")
            with a2:
                metric_card("总收益率", f"{float(snap.get('total_return_pct', 0)):+.2f}%", f"仓位 {float(snap.get('position_pct', 0)):.2f}%")
            a3, a4 = st.columns(2)
            with a3:
                metric_card("持仓市值", f"{float(snap.get('holding_market_value', 0)):,.0f}", f"{snap.get('holding_count', 0)} 只持仓")
            with a4:
                metric_card("今日交易", str(snap.get("today_trade_count", 0)), "虚拟盘成交次数")
        else:
            st.info("暂无虚拟盘账户数据。")

        st.markdown("### 最新AI决策")
        ai_df = _latest_ai_decisions()
        show_df(ai_df, height=260) if not ai_df.empty else st.info("暂无AI决策日志。")

        st.markdown("### 最新回测结果")
        metrics_df = st.session_state.get("last_backtest_metrics", pd.DataFrame())
        if metrics_df is not None and not metrics_df.empty:
            cols = [c for c in ["code", "name", "strategy_name", "strategy_return", "excess_return", "max_drawdown", "win_rate", "trade_count"] if c in metrics_df.columns]
            show_df(metrics_df[cols].head(10), height=260)
        else:
            st.info("本次会话暂无回测结果。")

    with st.expander("市场状态明细", expanded=False):
        st.markdown("### 指数总览")
        indices = st.session_state.get("dashboard_indices", pd.DataFrame())
        show_df(indices, height=160) if not indices.empty else st.info("尚未主动更新指数行情。")
        st.markdown("### 板块热度")
        sector_df = st.session_state.get("dashboard_sector", pd.DataFrame())
        st.session_state.sector_df = sector_df
        show_df(sector_df.head(20), height=420) if not sector_df.empty else st.info("尚未主动更新板块热度。")


def page_full_scan():
    from reporting import export_excel, export_pdf
    from scan_controls import render_scan_scope_controls
    from scanner import run_market_scan

    render_page_header("股票实时扫描信息", "先选择扫描范围；页面切换不会自动刷新行情或重跑扫描。")
    realtime_provider = get_provider_for_module("scanner", "realtime")
    controls = render_scan_scope_controls("realtime_scan", default=load_provider_config()["modules"]["scanner"].get("scan_scope", "core_500"))
    st.caption(f"实时行情接口：{PROVIDER_LABELS.get(realtime_provider, realtime_provider)}")
    c1, c2, c3 = st.columns(3)
    with c1: metric_card("精筛上限", str(MAX_PRECISE_SCAN), "config.py 可调")
    with c2: metric_card("股票池数量", str(len(controls["pool"])), "当前扫描范围")
    with c3: metric_card("数据模式", PROVIDER_LABELS.get(realtime_provider, realtime_provider), "统一数据接口")
    if st.button("开始扫描", type="primary", width="stretch", disabled=not controls["confirmed"] or controls["pool"].empty):
        mark_heavy_action()
        from task_manager import TASK_DIR, complete_task, create_task, update_task
        started = time.perf_counter()
        progress = st.progress(0)
        status = st.empty()
        task = create_task("market_scan", len(controls["pool"]), f"全市场扫描（{len(controls['pool'])}只）")
        with st.spinner("正在扫描所选股票池…"):
            try:
                df = run_market_scan(progress_bar=progress, status_text=status, scan_scope=controls["scan_scope"],
                                     provider=realtime_provider, pool=controls["pool"], max_count=controls["max_count"])
                failed_count = max(0, len(controls["pool"]) - len(df))
                task = update_task(task, processed=len(controls["pool"]), success=len(df), failed=failed_count, current_batch="结果落盘")
                (TASK_DIR / f"scan_result_{task['task_id']}.csv").parent.mkdir(parents=True, exist_ok=True)
                df.to_csv(TASK_DIR / f"scan_result_{task['task_id']}.csv", index=False, encoding="utf-8-sig")
                task = complete_task(task)
            except Exception as exc:
                update_task(task, failure=str(exc), failed=len(controls["pool"]), current_batch="失败")
                raise
        st.session_state.scan_df = df
        st.session_state.core_df = df.head(100).copy() if df is not None and not df.empty else pd.DataFrame()
        st.session_state["last_scan_meta"] = {
            "scope": controls["scan_scope"], "requested": len(controls["pool"]), "returned": len(df),
            "provider": df.attrs.get("source_provider", realtime_provider) if isinstance(df, pd.DataFrame) else realtime_provider,
            "used_cache": bool(df.attrs.get("used_cache", False)) if isinstance(df, pd.DataFrame) else False,
            "fallback": bool(df.attrs.get("fallback", False)) if isinstance(df, pd.DataFrame) else False,
        }
        status.success(f"扫描完成：处理 {len(controls['pool'])}，返回 {len(df)}，失败 {max(0, len(controls['pool'])-len(df))}，耗时 {time.perf_counter()-started:.2f} 秒。")

    df = st.session_state.scan_df
    if df is not None and not df.empty:
        meta = st.session_state.get("last_scan_meta", {})
        if meta:
            st.caption(f"实际范围：{meta.get('scope')}｜股票数：{meta.get('requested')}｜数据接口：{PROVIDER_LABELS.get(meta.get('provider'), meta.get('provider'))}｜缓存：{'是' if meta.get('used_cache') else '否'}｜降级：{'是' if meta.get('fallback') else '否'}｜返回：{meta.get('returned')}")
        c1, c2, c3, c4 = st.columns(4)
        with c1: metric_card("候选数量", str(len(df)), "通过基础技术评分")
        with c2: metric_card("可加仓", str((df["suggestion"] == "可加仓").sum()), "≥75分")
        with c3: metric_card("可试仓", str((df["suggestion"] == "可试仓").sum()), "55~74分")
        with c4: metric_card("回踩票", str(df["is_pullback"].sum()), "缩量靠近MA10/20")
        show_df(df, height=560)
        st.markdown("### 导出报告")
        col1, col2 = st.columns(2)
        with col1:
            if st.button("导出 Excel", width="stretch"):
                st.success(f"Excel已生成：{export_excel(st.session_state.scan_df, st.session_state.core_df, st.session_state.sector_df)}")
        with col2:
            if st.button("导出 PDF", width="stretch"):
                st.success(f"PDF已生成：{export_pdf(st.session_state.scan_df, st.session_state.core_df, st.session_state.sector_df, get_market_summary())}")
        for p in sorted(REPORT_DIR.glob("*")):
            with open(p, "rb") as f:
                st.download_button(f"下载 {p.name}", f, file_name=p.name, width="stretch")
    else:
        st.info("尚未扫描。点击上方按钮开始。")



def page_professional_chart():
    from charts import make_kline_chart, make_minute_chart
    from indicators import add_indicators

    render_page_header("专业K线 / 分时", "日K默认读取本地主库；实时行情与分时由按钮或明确开启自动刷新后请求。")
    mapping = universe_options()
    watch_map = watchlist_options(mapping)
    source = st.radio("股票来源", ["自选收藏", "完整股票池"], horizontal=True, index=0)
    source_map = watch_map if source == "自选收藏" and watch_map else mapping
    labels = [option_label(c, source_map) for c in source_map.keys()]
    if not labels:
        st.warning("暂无可选股票，请先到【自选收藏】添加。")
        return
    focus_code = str(st.session_state.get("chart_focus_code") or "").zfill(6)[-6:]
    default_code = focus_code if focus_code in source_map else ("603876" if "603876" in source_map else list(source_map.keys())[0])
    default_idx = labels.index(option_label(default_code, source_map)) if default_code in source_map else 0
    selected_label = st.selectbox("选择单只股票", labels, index=default_idx)
    code = parse_code_from_label(selected_label)
    name = mapping.get(code, source_map.get(code, code))
    fav1, fav2 = st.columns([1, 3])
    with fav1:
        if st.button("⭐ 加入/更新自选", width="stretch"):
            add_watch(code, name, group="自选", note="从K线页添加")
            st.success(f"已加入自选：{code} {name}")

    daily_provider = get_provider_for_module("kline", "daily")
    minute_provider = get_provider_for_module("kline", "minute")
    st.caption(f"日K：{PROVIDER_LABELS.get(daily_provider, daily_provider)}｜分时：{PROVIDER_LABELS.get(minute_provider, minute_provider)}")
    c1, c2, c3, c4 = st.columns([1.2, 1.2, 1.2, 1.4])
    with c1:
        k_range = st.selectbox("K线显示范围", ["最近120日", "最近180日", "最近260日", "全部历史"], index=1)
    with c2:
        minute_period = st.selectbox("分时周期", ["1", "5", "15", "30", "60"], index=0)
    with c3:
        auto = st.checkbox("自动刷新分时", value=False)
    with c4:
        interval = st.selectbox("刷新间隔", [20, 30, 60], index=0, format_func=lambda x: f"{x}秒")

    daily_key = f"kline_daily_{code}"
    if daily_key not in st.session_state:
        st.session_state[daily_key] = get_daily_bars(code, provider="local_db", module_name="kline")
    if st.button("按当前接口刷新日K", width="stretch", key=f"refresh_daily_{code}"):
        mark_heavy_action()
        with st.spinner("正在刷新日K…"):
            st.session_state[daily_key] = get_daily_bars(code, provider=daily_provider, module_name="kline")
    k_raw = st.session_state[daily_key]
    k = add_indicators(k_raw)
    st.caption(f"当前日K数据来自：{PROVIDER_LABELS.get(k_raw.attrs.get('source_provider', ''), k_raw.attrs.get('source_provider', '未知'))}")
    if not k.empty and k_range != "全部历史":
        n = int(k_range.replace("最近", "").replace("日", ""))
        k = k.tail(n)
    trades = filter_records(load_trade_records(), code=code)
    signals = _strategy_signals_for_code(code)
    ma_visible, layer_options = kline_options(f"pro_k_{code}")
    plot_chart(
        make_kline_chart(
            k,
            f"{code} {name} 专业日K图",
            trades=trades,
            signals=signals,
            mode=current_mode_key(),
            height=940,
            ma_visible=ma_visible,
            **layer_options,
            cost_price=_paper_cost_price(code),
        ),
        key=f"pro_k_{code}_{k_range}_{ma_visible}_{layer_options}",
    )

    live_requested = st.button("刷新实时行情与分时", type="primary", width="stretch", key=f"refresh_live_{code}_{minute_period}")
    if live_requested:
        mark_heavy_action()

    @st.fragment(run_every=int(interval) if auto else None)
    def _render_professional_live():
        q_key, minute_key = f"kline_quote_{code}", f"kline_minute_{code}_{minute_period}"
        if auto or live_requested:
            st.session_state[q_key] = get_realtime_quotes([code], module_name="kline")
            st.session_state[minute_key] = get_minute_bars(code, minute_period, provider=minute_provider, module_name="kline")
        q = st.session_state.get(q_key, pd.DataFrame())
        if q is not None and not q.empty:
            qr = q.iloc[0].to_dict()
            q1, q2, q3, q4, q5 = st.columns(5)
            with q1: metric_card("当前价", str(qr.get("price", "--")), str(qr.get("update_time", "--")))
            with q2: metric_card("涨跌幅", f"{qr.get('pct_change', '--')}%", "腾讯快照")
            with q3: metric_card("最高", str(qr.get("high", "--")), "日内")
            with q4: metric_card("最低", str(qr.get("low", "--")), "日内")
            with q5: metric_card("成交额", f"{qr.get('amount_yi', '--')} 亿", "约值")

        minute = st.session_state.get(minute_key, pd.DataFrame())
        if minute is not None and not minute.empty:
            plot_chart(make_minute_chart(minute, f"{code} {name} {minute_period}分钟分时图", mode=current_mode_key(), height=600), key=f"pro_m_{code}_{minute_period}")
        elif not (auto or live_requested):
            st.info("点击“刷新实时行情与分时”后显示最新分时。")

    _render_professional_live()


def page_multi_minute_watch():
    from charts import make_minute_chart

    render_page_header("分时拼盘", "分时数据由刷新按钮触发；自动刷新默认关闭。")
    mapping = universe_options()
    labels = [option_label(c, mapping) for c in mapping.keys()]
    watch_map = watchlist_options(mapping)
    default_codes = list(watch_map.keys())[:5] if watch_map else []
    default_labels = [option_label(c, mapping) for c in default_codes]
    selected = st.multiselect("选择最多5只股票，建议先在【收藏自选】添加", labels, default=default_labels)
    if len(selected) > 5:
        st.warning("最多同时查看5只，系统已自动截取前5只。")
        selected = selected[:5]
    c1, c2 = st.columns(2)
    with c1:
        auto = st.checkbox("20秒自动刷新", value=False)
    with c2:
        period = st.selectbox("分钟周期", ["1", "5", "15"], index=0)
    if not selected:
        st.info("请选择股票。")
        return
    codes = [parse_code_from_label(x) for x in selected]
    live_requested = st.button("刷新分时拼盘", type="primary", width="stretch")
    if live_requested:
        mark_heavy_action()

    @st.fragment(run_every=20 if auto else None)
    def _render_multi_minute_live():
        q_key = "multi_minute_quotes_" + "_".join(codes)
        if auto or live_requested:
            st.session_state[q_key] = get_realtime_quotes(codes, module_name="kline")
        q = st.session_state.get(q_key, pd.DataFrame())
        if q is not None and not q.empty:
            show_df(q[["code", "name", "price", "pct_change", "amount_yi", "high", "low", "update_time"]], height=180)
        cols = st.columns(2)
        for idx, code in enumerate(codes):
            name = mapping.get(code, code)
            with cols[idx % 2]:
                minute_key = f"multi_minute_{code}_{period}"
                if auto or live_requested:
                    st.session_state[minute_key] = get_minute_bars(code, period, module_name="kline")
                minute = st.session_state.get(minute_key, pd.DataFrame())
                if minute is not None and not minute.empty:
                    plot_chart(make_minute_chart(minute, f"{code} {name} {period}分钟分时", mode=current_mode_key(), height=460), key=f"multi_m_{code}_{period}_{idx}")
        if not (auto or live_requested) and (q is None or q.empty):
            st.info("点击“刷新分时拼盘”后加载行情。")

    _render_multi_minute_live()


def page_trade_points():
    from charts import make_kline_chart
    from indicators import add_indicators

    st.subheader("买卖点复盘")
    mapping = universe_options()
    labels = [option_label(c, mapping) for c in mapping.keys()]
    left, right = st.columns([0.92, 2.08])

    with left:
        st.markdown("<div class='v3-section-title'>📒 买卖点录入</div>", unsafe_allow_html=True)
        selected_label = st.selectbox("股票", labels, index=0, key="trade_stock")
        code = parse_code_from_label(selected_label)
        name = mapping.get(code, code)
        trade_date = st.date_input("日期", value=datetime.now().date())
        side = st.radio("方向", ["买入", "卖出"], horizontal=True)
        action_type = st.selectbox("操作类型", ["建仓", "加仓", "接回", "减仓", "清仓", "止损", "止盈", "其他"])
        price = st.number_input("成交价", min_value=0.0, value=0.0, step=0.01, format="%.3f")
        volume = st.number_input("数量/股", min_value=0, value=100, step=100)
        status_default = "已清仓" if action_type == "清仓" else "持仓中"
        status = st.selectbox("状态", ["持仓中", "已清仓"], index=1 if status_default == "已清仓" else 0)
        reason = st.text_input("当时理由", placeholder="例如：突破、回踩、压力位止盈、破位降仓")
        note = st.text_area("交易本子", height=120, placeholder="把你和我复盘后的内容、当时盘面、心态、执行情况写在这里。")
        if st.button("保存买卖点", type="primary", width="stretch"):
            if price <= 0 or volume <= 0:
                st.error("价格和数量必须大于0。")
            else:
                add_trade_record(trade_date, code, name, side, action_type, price, volume, reason, note, status)
                st.cache_data.clear()
                st.success("已保存到 trade_records.csv。")
                st.rerun()

    with right:
        st.markdown("<div class='v3-section-title'>📈 日K + B/S点</div>", unsafe_allow_html=True)
        selected_code = parse_code_from_label(st.session_state.get("trade_stock", labels[0])) if labels else "603876"
        selected_name = mapping.get(selected_code, selected_code)
        trades_all = load_trade_records()
        trades = filter_records(trades_all, code=selected_code)
        signals = _strategy_signals_for_code(selected_code)
        k = add_indicators(get_daily_bars(selected_code, provider="local_db", module_name="kline"))
        view_mode = st.radio("显示范围", ["交易日前后60日", "最近120日", "最近260日", "全部历史"], horizontal=True)
        if not k.empty:
            if view_mode == "最近120日":
                k = k.tail(120)
            elif view_mode == "最近260日":
                k = k.tail(260)
            elif view_mode == "交易日前后60日" and trades is not None and not trades.empty:
                start = trades["date"].min() - pd.Timedelta(days=90)
                end = trades["date"].max() + pd.Timedelta(days=90)
                k = k[(k["date"] >= start) & (k["date"] <= end)]
        ma_visible, layer_options = kline_options(f"trade_k_{selected_code}")
        plot_chart(
            make_kline_chart(
                k,
                f"{selected_code} {selected_name} 买卖点复盘图",
                trades=trades,
                signals=signals,
                mode=current_mode_key(),
                height=860,
                ma_visible=ma_visible,
                **layer_options,
                cost_price=_paper_cost_price(selected_code),
            ),
            key=f"trade_k_{selected_code}_{view_mode}_{ma_visible}_{layer_options}",
        )
        st.caption("图表右上角相机按钮可导出2K高清PNG；已关闭滚轮误缩放，使用工具栏缩放/平移更稳定。")

    st.markdown("---")
    st.markdown("### 交易记录")
    records = load_trade_records()
    if records.empty:
        st.info("暂无买卖点记录。")
    else:
        f1, f2, f3, f4 = st.columns(4)
        with f1:
            q_code = st.text_input("按代码查询", value="")
        with f2:
            q_status = st.selectbox("状态", ["全部", "持仓中", "已清仓"])
        with f3:
            q_start = st.date_input("开始日期", value=(datetime.now() - timedelta(days=365)).date())
        with f4:
            q_end = st.date_input("结束日期", value=datetime.now().date())
        fdf = filter_records(records, code=q_code if q_code else None, start_date=q_start, end_date=q_end, status=q_status)
        show_df(fdf, height=330)
        st.markdown("#### 记录维护")
        if not fdf.empty:
            delete_options = {
                f"{r.get('date').strftime('%Y-%m-%d') if hasattr(r.get('date'), 'strftime') else r.get('date')}｜{r.get('code')}｜{r.get('name')}｜{r.get('side')}｜{r.get('action_type')}｜{r.get('price')}｜{r.get('id')}": r.get('id')
                for _, r in fdf.iterrows()
            }
            del_label = st.selectbox("选择要删除的记录", list(delete_options.keys()))
            if st.button("删除选中记录", width="stretch"):
                del_id = delete_options[del_label]
                new_df = records[records["id"].astype(str) != str(del_id)].copy()
                save_trade_records(new_df)
                st.success("已删除。")
                st.rerun()
        e1, e2 = st.columns(2)
        with e1:
            if st.button("导出买卖点 Excel", width="stretch"):
                path = export_trades(records, fmt="xlsx")
                st.success(f"已生成：{path}")
        with e2:
            if st.button("导出买卖点 CSV", width="stretch"):
                path = export_trades(records, fmt="csv")
                st.success(f"已生成：{path}")
        for p in sorted(Path("output").glob("trade_records_export_*"), reverse=True):
            with open(p, "rb") as f:
                st.download_button(f"下载 {p.name}", f, file_name=p.name, width="stretch")

    st.markdown("### 已清仓股票 / 粗略收益率")
    closed = closed_position_summary(load_trade_records())
    if closed.empty:
        st.info("暂无已清仓记录。清仓收益率只做粗略计算，不含印花税、佣金、滑点。")
    else:
        show_df(closed, height=260)
        st.caption("粗略收益率 = 清仓卖出均价 ÷ 买入均价 - 1；不含印花税、佣金、过户费、分批仓位误差。")


def page_trade_notebook():
    st.subheader("交易本子")
    st.caption("这里不是自动评分区，只用于保存你和我复盘后的文字、交易想法、阶段总结。")
    mapping = universe_options()
    labels = ["无关联股票"] + [option_label(c, mapping) for c in mapping.keys()]
    c1, c2 = st.columns([0.9, 2.1])
    with c1:
        st.markdown("### 新增本子记录")
        note_date = st.date_input("记录日期", value=datetime.now().date(), key="note_date")
        n_label = st.selectbox("关联股票", labels, key="note_stock")
        if n_label == "无关联股票":
            code, name = "", ""
        else:
            code = parse_code_from_label(n_label)
            name = mapping.get(code, code)
        title = st.text_input("标题", placeholder="例如：某只股票清仓复盘")
        tags = st.text_input("标签", placeholder="例如：清仓/卖飞/纪律/回踩")
        content = st.text_area("本子内容", height=260, placeholder="把我们复盘后的结论、你自己的想法、后续规则写在这里。")
        if st.button("保存到交易本子", type="primary", width="stretch"):
            if not content.strip():
                st.error("本子内容不能为空。")
            else:
                add_note(note_date, code, name, title or "交易笔记", content, tags)
                st.success("已保存。")
                st.rerun()
    with c2:
        notes = load_notebook()
        st.markdown("### 查询本子")
        if notes.empty:
            st.info("暂无本子记录。")
            return
        f1, f2, f3 = st.columns(3)
        with f1:
            keyword = st.text_input("关键词", placeholder="标题/内容/标签")
        with f2:
            n_start = st.date_input("起始日期", value=(datetime.now() - timedelta(days=365)).date(), key="n_start")
        with f3:
            n_end = st.date_input("结束日期", value=datetime.now().date(), key="n_end")
        out = notes[(notes["date"] >= pd.to_datetime(n_start)) & (notes["date"] <= pd.to_datetime(n_end))]
        if keyword:
            mask = out[["title", "content", "tags", "code", "name"]].astype(str).apply(lambda s: s.str.contains(keyword, case=False, na=False)).any(axis=1)
            out = out[mask]
        show_df(out, height=520)
        if st.button("导出交易本子 Excel", width="stretch"):
            path = export_notebook(out)
            st.success(f"已生成：{path}")


def page_pools(pool_name: str):
    st.subheader(pool_name)
    df = st.session_state.scan_df
    if df is None or df.empty:
        st.info("请先在【腾讯股票池扫描】页面运行扫描。")
        return
    show_df(classify_pools(df).get(pool_name, pd.DataFrame()), height=560)




def _history_category(path: Path) -> str:
    name = path.name.lower()
    parent = str(path.parent).lower()
    if "ai_auto_worker" in name or "heartbeat" in name or "auto_trader_state" in name:
        return "后台守护"
    if "ai_decision" in name:
        return "AI决策日志"
    if name.startswith("paper_") or "paper_trades" in name or "paper_positions" in name:
        return "虚拟盘记录"
    if "trade_records" in name or "trade_notebook" in name:
        return "复盘记录"
    if "reports" in parent or "report" in name or path.suffix.lower() in {".pdf", ".xlsx"}:
        return "扫描报告"
    if "output" in parent:
        return "导出文件"
    if "logs" in parent or path.suffix.lower() in {".log"}:
        return "系统日志"
    if path.suffix.lower() == ".json":
        return "状态文件"
    return "其他"


def _format_file_size(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / 1024 / 1024:.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size} B"


def _collect_history_files() -> list[dict]:
    roots = [REPORT_DIR, Path("output"), Path("logs"), Path("data")]
    root_files = [
        Path("ai_decision_log.csv"),
        Path("paper_positions.csv"),
        Path("paper_trades.csv"),
        Path("trade_records.csv"),
        Path("trade_notebook.csv"),
    ]
    paths: list[Path] = []
    for root in roots:
        if root.exists():
            paths.extend([p for p in root.glob("*") if p.is_file()])
    paths.extend([p for p in root_files if p.exists() and p.is_file()])

    seen: set[str] = set()
    rows: list[dict] = []
    for p in paths:
        if p.suffix.lower() in {".tmp", ".sqlite", ".db", ".pyc"}:
            continue
        key = str(p.resolve())
        if key in seen:
            continue
        seen.add(key)
        try:
            stat = p.stat()
        except OSError:
            continue
        rows.append({
            "path": p,
            "name": p.name,
            "category": _history_category(p),
            "mtime": datetime.fromtimestamp(stat.st_mtime),
            "size": stat.st_size,
        })
    return sorted(rows, key=lambda x: x["mtime"], reverse=True)


def page_history():
    st.subheader("历史记录")
    files = _collect_history_files()
    if not files:
        st.info("暂无历史报告。")
        return

    categories = ["全部", "扫描报告", "AI决策日志", "后台守护", "虚拟盘记录", "复盘记录", "导出文件", "系统日志", "状态文件", "其他"]
    counts = {cat: sum(1 for x in files if cat == "全部" or x["category"] == cat) for cat in categories}
    labels = [f"{cat} · {counts[cat]}" for cat in categories if counts[cat] > 0]
    selected_label = st.radio("历史小目录", labels, horizontal=True, label_visibility="collapsed")
    selected_cat = selected_label.split(" · ")[0]
    view = [x for x in files if selected_cat == "全部" or x["category"] == selected_cat]

    c1, c2, c3 = st.columns(3)
    with c1:
        metric_card("当前分类", selected_cat, f"{len(view)} 个文件")
    with c2:
        metric_card("最新时间", view[0]["mtime"].strftime("%Y-%m-%d %H:%M:%S"), view[0]["name"])
    with c3:
        metric_card("总文件数", str(len(files)), "报告 / 日志 / 导出")

    for item in view:
        p = item["path"]
        mtime = item["mtime"].strftime("%Y-%m-%d %H:%M:%S")
        row_time, row_info, row_action = st.columns([1.15, 3.3, 1.1], vertical_alignment="center")
        with row_time:
            st.markdown(f"<div class='jzl-history-time'>{html.escape(mtime)}</div>", unsafe_allow_html=True)
        with row_info:
            st.markdown(
                f"<div class='jzl-history-name'>{html.escape(item['name'])}</div>"
                f"<div class='jzl-history-meta'>{html.escape(item['category'])} · {_format_file_size(item['size'])} · {html.escape(str(p))}</div>",
                unsafe_allow_html=True,
            )
        with row_action:
            with open(p, "rb") as f:
                st.download_button("下载", f, file_name=p.name, width="stretch", key=f"hist_{str(p.resolve())}")


def page_settings():
    from provider_settings_page import render_provider_settings
    from ui_components import read_recent_jsonl

    render_page_header("设置中心", "接口配置保存后对新请求立即生效；健康检查和导入任务均由按钮触发。")
    basic_tab, data_tab, ai_tab, path_tab = st.tabs(["基础设置", "数据接口", "AI接口", "路径说明"])
    with basic_tab:
        st.markdown("### 本地端口")
        st.code(f"http://{STREAMLIT_HOST}:{STREAMLIT_PORT}", language="text")
        st.caption("端口由 .streamlit/config.toml 控制；如 8501 被占用，可改成 8502。")
        st.markdown("### 数据源分工")
        show_df(pd.DataFrame([{"场景": k, "接口分配": v} for k, v in DATA_SOURCE_RULES.items()]), height=220)
    with data_tab:
        render_provider_settings()
        with st.expander("最近接口与页面性能日志", expanded=False):
            st.markdown("#### 最近 50 条接口日志")
            show_df(read_recent_jsonl(Path("logs") / "data_provider.jsonl", 50), height=300)
            st.markdown("#### 最近 50 条页面性能日志")
            show_df(read_recent_jsonl(Path("logs") / "ui_perf.jsonl", 50), height=300)
    with ai_tab:
        st.markdown("### AI 接口")
        st.write("默认使用 DeepSeek：读取 DEEPSEEK_API_KEY。OpenAI / ChatGPT API 读取 OPENAI_API_KEY。")
        st.warning("本项目只做纸面模拟，不连接券商、不真实下单；AI动作必须经过代码审计器。")
    with path_tab:
        st.markdown("### 关键路径")
        root = Path(__file__).resolve().parent
        paths = {
            "项目根目录": root,
            "主行情数据库": root / "data" / "market_data.sqlite",
            "外部全市场库": load_provider_config().get("external_ashare_path", ""),
            "策略目录": root / "strategies",
            "接口配置": root / "config" / "data_sources.json",
            "运行日志": root / "logs",
            "历史备份": root / "backups_历史备份",
        }
        show_df(pd.DataFrame([{"用途": k, "路径": str(v)} for k, v in paths.items()]), height=320)



def render_single_stock_dashboard(code: str, name: str, mapping: dict[str, str]):
    """自选股票单股主页：日K、实时行情、分时直接展示。"""
    from charts import make_kline_chart, make_minute_chart
    from indicators import add_indicators

    if not code:
        return
    st.markdown(f"### {code} {name} 单股主页")
    c1, c2, c3 = st.columns([1.1, 1.1, 1.2])
    with c1:
        k_range = st.selectbox("日K范围", ["最近120日", "最近180日", "最近260日", "全部历史"], index=1, key=f"wl_k_range_{code}")
    with c2:
        minute_period = st.selectbox("分时周期", ["1", "5", "15", "30", "60"], index=0, key=f"wl_minute_{code}")
    with c3:
        auto = st.checkbox("自动刷新分时", value=False, key=f"wl_auto_{code}")

    k = add_indicators(get_daily_bars(code, provider="local_db", module_name="watchlist"))
    if not k.empty and k_range != "全部历史":
        n = int(k_range.replace("最近", "").replace("日", ""))
        k = k.tail(n)
    trades = filter_records(load_trade_records(), code=code)
    signals = _strategy_signals_for_code(code)
    ma_visible, layer_options = kline_options(f"wl_k_{code}")
    plot_chart(
        make_kline_chart(
            k,
            f"{code} {name} 日K与B/S点",
            trades=trades,
            signals=signals,
            mode=current_mode_key(),
            height=760,
            ma_visible=ma_visible,
            **layer_options,
            cost_price=_paper_cost_price(code),
        ),
        key=f"wl_k_{code}_{k_range}_{current_mode_key()}_{ma_visible}_{layer_options}",
    )

    live_requested = st.button("刷新该股实时行情与分时", type="primary", width="stretch", key=f"wl_refresh_{code}_{minute_period}")
    if live_requested:
        mark_heavy_action()

    @st.fragment(run_every=20 if auto else None)
    def _render_watch_live():
        q_key, minute_key = f"watch_quote_{code}", f"watch_minute_{code}_{minute_period}"
        if auto or live_requested:
            st.session_state[q_key] = get_realtime_quotes([code], module_name="watchlist")
            st.session_state[minute_key] = get_minute_bars(code, minute_period, module_name="watchlist")
        q = st.session_state.get(q_key, pd.DataFrame())
        if q is not None and not q.empty:
            qr = q.iloc[0].to_dict()
            m1, m2, m3, m4, m5 = st.columns(5)
            with m1: metric_card("当前价", str(qr.get("price", "--")), str(qr.get("update_time", "--")))
            with m2: metric_card("涨跌幅", f"{qr.get('pct_change', '--')}%", "腾讯快照")
            with m3: metric_card("最高", str(qr.get("high", "--")), "日内")
            with m4: metric_card("最低", str(qr.get("low", "--")), "日内")
            with m5: metric_card("成交额", f"{qr.get('amount_yi', '--')} 亿", "约值")

        minute = st.session_state.get(minute_key, pd.DataFrame())
        if minute is not None and not minute.empty:
            plot_chart(make_minute_chart(minute, f"{code} {name} {minute_period}分钟分时", mode=current_mode_key(), height=480), key=f"wl_m_{code}_{minute_period}_{current_mode_key()}")
        elif not (auto or live_requested):
            st.info("点击刷新按钮后显示实时行情与分时。")

    _render_watch_live()



def page_watchlist():
    st.subheader("收藏自选")
    mapping = universe_options()
    left, right = st.columns([0.72, 2.28])
    with left:
        st.markdown("### 添加 / 更新")
        raw_code = st.text_input("股票代码", value="", max_chars=6, placeholder="例如：603876").strip()
        code = raw_code.zfill(6)[-6:] if raw_code else ""
        name = st.text_input("股票名称", value=mapping.get(code, "") if code else "")
        group = st.text_input("分组", value="自选")
        note = st.text_area("备注", height=80, placeholder="例如：回踩观察/有色/AI硬件")
        c1, c2 = st.columns(2)
        with c1:
            if st.button("保存", type="primary", width="stretch"):
                if not code:
                    st.error("请先输入股票代码。")
                else:
                    add_watch(code, name or mapping.get(code, code), group, note)
                    st.session_state.selected_watch_code = code
                    st.success("已保存。")
                    st.rerun()
        with c2:
            if st.button("删除", width="stretch") and code:
                remove_watch(code)
                if st.session_state.get("selected_watch_code") == code:
                    st.session_state.selected_watch_code = ""
                st.warning("已删除。")
                st.rerun()

        st.markdown("### 当前自选")
        wdf = load_watchlist()
        if wdf.empty:
            st.info("暂无自选。")
        else:
            for _, r in wdf.iterrows():
                c = str(r.get("code", "")).zfill(6)[-6:]
                n = str(r.get("name", "")) or mapping.get(c, c)
                if st.button(f"{c}  {n}", key=f"watch_open_{c}", width="stretch"):
                    st.session_state.selected_watch_code = c
                    st.rerun()

    with right:
        selected_code = st.session_state.get("selected_watch_code")
        wmap = watchlist_options(mapping)
        if not selected_code and wmap:
            selected_code = list(wmap.keys())[0]
            st.session_state.selected_watch_code = selected_code
        if selected_code:
            selected_name = mapping.get(selected_code, wmap.get(selected_code, selected_code))
            b1, b2 = st.columns(2)
            with b1:
                if st.button("用这只股票进入AI交易员", width="stretch", key=f"watch_to_ai_{selected_code}"):
                    st.session_state["ai_watch_manual_selected"] = [f"{selected_code} {selected_name}"]
                    st.session_state["ai_watch_selection_mode"] = "手动多选"
                    st.session_state["current_page"] = "AI交易员"
                    st.rerun()
            with b2:
                if st.button("查看专业K线", width="stretch", key=f"watch_to_k_{selected_code}"):
                    st.session_state["chart_focus_code"] = selected_code
                    st.session_state["current_page"] = "专业K线 / 分时"
                    st.rerun()
            render_single_stock_dashboard(selected_code, selected_name, mapping)
        else:
            st.info("点击左侧自选股票后，这里会直接显示该股票的日K、B/S点和分时。")


def page_review():
    st.subheader("复盘")
    tab1, tab2 = st.tabs(["买卖点复盘", "交易本子"])
    with tab1:
        page_trade_points()
    with tab2:
        page_trade_notebook()


PAGES = [
    "工作台总览",
    "系统诊断", "任务中心",
    "股票实时扫描信息",
    "专业K线 / 分时",
    "资金流向",
    "策略选股",
    "收藏自选",
    "分时拼盘",
    "复盘",
    "AI交易员",
    "数据库/回测",
    "股票池管理", "DIY板块组合", "板块浏览", "策略实验室", "策略拟合分析",
    "虚拟盘", "交易复盘", "公司研究", "AI公司研究", "量化学习",
    "数据接口", "AI接口", "路径与端口", "日志",
    "历史记录",
    "设置",
]

PAGE_GROUPS = {
    "工作台": ["工作台总览", "系统诊断", "任务中心"],
    "行情与扫描": ["股票实时扫描信息", "专业K线 / 分时", "资金流向", "收藏自选"],
    "股票池与板块": ["股票池管理", "DIY板块组合", "板块浏览"],
    "策略与回测": ["策略选股", "策略实验室", "数据库/回测", "策略拟合分析"],
    "交易训练": ["AI交易员", "虚拟盘", "交易复盘"],
    "研究与学习": ["公司研究", "AI公司研究", "量化学习"],
    "数据与设置": ["数据接口", "AI接口", "路径与端口", "日志"],
}


def _select_page(page: str) -> None:
    st.session_state["current_page"] = page
    st.session_state["page"] = page


def render_left_menu() -> str:
    """内置左侧菜单：不再依赖 Streamlit 官方 st.sidebar。

    官方侧边栏收起状态会被浏览器缓存；部分 Streamlit 版本里展开按钮也可能被主题样式影响。
    因此从 v3.9.9 开始，导航菜单放在主页面左列，刷新/缓存/收起状态都不会导致菜单消失。
    """
    st.markdown("<div class='jzl-left-menu-title'>JZL 工作台</div>", unsafe_allow_html=True)
    st.markdown("<div class='jzl-left-menu-subtitle'>主题</div>", unsafe_allow_html=True)
    st.radio(
        "主题",
        ["黑夜模式", "白天模式"],
        key="display_mode",
        label_visibility="collapsed",
    )
    current = st.session_state.get("current_page", "工作台总览")
    for group, pages in PAGE_GROUPS.items():
        with st.expander(group, expanded=current in pages or group == "工作台"):
            for page in pages:
                st.button(
                    page,
                    key=f"nav_{page}",
                    type="primary" if page == current else "secondary",
                    width="stretch",
                    on_click=_select_page,
                    args=(page,),
                )
    return st.session_state.get("current_page", "工作台总览")


def route_page(page: str) -> None:
    if page in {"市场总览", "工作台总览"}:
        page_market_overview()
    elif page == "系统诊断":
        from system_diagnostics_page import render_system_diagnostics_page
        render_system_diagnostics_page()
    elif page == "任务中心":
        from long_task_page import render_long_task_page
        render_long_task_page()
    elif page in {"股票实时扫描信息", "实时扫描"}:
        page_full_scan()
    elif page == "专业K线 / 分时":
        page_professional_chart()
    elif page == "策略选股":
        from candidate_pool_page import page_candidate_pool

        page_candidate_pool()
    elif page == "资金流向":
        from fund_flow_page import page_fund_flow

        page_fund_flow()
    elif page == "收藏自选":
        page_watchlist()
    elif page == "分时拼盘":
        page_multi_minute_watch()
    elif page in {"复盘", "交易复盘"}:
        page_review()
    elif page == "AI交易员":
        from ai_virtual_trader_page import page_ai_virtual_trader

        page_ai_virtual_trader(universe_options_func=universe_options, option_label_func=option_label, parse_code_func=parse_code_from_label)
    elif page in {"数据库/回测", "数据库回测"}:
        from database_backtest_page import page_database_backtest

        page_database_backtest()
    elif page in {"股票池管理", "DIY板块组合", "板块浏览"}:
        from pool_manager_page import render_pool_manager_page
        render_pool_manager_page(page)
    elif page == "策略实验室":
        from strategy_workbench_page import page_strategy_workbench
        page_strategy_workbench()
    elif page == "策略拟合分析":
        from strategy_fit_page import render_strategy_fit_page
        render_strategy_fit_page()
    elif page == "虚拟盘":
        from ai_virtual_trader_page import page_ai_virtual_trader
        page_ai_virtual_trader(universe_options_func=universe_options, option_label_func=option_label, parse_code_func=parse_code_from_label)
    elif page in {"公司研究", "AI公司研究"}:
        from company_research_page import render_company_research_page
        render_company_research_page(ai_focus=page == "AI公司研究")
    elif page == "量化学习":
        render_page_header("量化学习", "把策略假设、回测证据和下一轮实验串起来。")
        st.info("建议顺序：策略实验室 → 数据库回测 → 曲线解释 → 策略拟合分析 → 交易复盘。所有结论都需样本外验证。")
    elif page == "数据接口":
        from provider_settings_page import render_provider_settings
        render_provider_settings()
    elif page == "AI接口":
        from ai_settings_page import render_ai_settings_page
        render_ai_settings_page()
    elif page in {"历史记录", "日志"}:
        page_history()
    elif page in {"设置", "路径与端口"}:
        page_settings()
    else:
        st.session_state.current_page = "工作台总览"
        page_market_overview()


def main():
    init_state()
    inject_css(current_mode_key(), False)

    left_col, content_col = st.columns([0.17, 0.83], gap="medium")
    with left_col:
        page = render_left_menu()
    with content_col:
        render_header()
        started = time.perf_counter()
        try:
            route_page(page)
        except Exception as exc:
            st.error(f"页面加载失败：{exc}")
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            heavy = bool(st.session_state.get("_heavy_action_triggered", False))
            record_ui_perf(page, elapsed_ms, heavy)
            st.session_state["_heavy_action_triggered"] = False


if __name__ == "__main__":
    main()
