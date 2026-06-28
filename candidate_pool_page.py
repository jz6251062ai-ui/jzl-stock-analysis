# -*- coding: utf-8 -*-
"""策略选股 / 候选池页面。"""
from __future__ import annotations
import time
import pandas as pd
import streamlit as st
from ui_components import mark_heavy_action, render_page_header, show_df
from market_db import get_universe_from_db, init_db
from strategy_loader import list_execution_strategies, list_scoring_strategies
from strategy_workbench_page import page_strategy_workbench
from stock_selector import run_stock_scoring, save_candidate_scores, load_latest_candidate_scores
from watchlist_manager import load_watchlist, add_watch
from provider_config import PROVIDER_LABELS, get_provider_for_module, load_provider_config
from scan_controls import render_scan_scope_controls

def _show_df(df: pd.DataFrame, height: int = 420):
    show_df(df, height=height)

_PREFERRED_COLUMNS = [
    "code", "name", "date", "score", "candidate_level", "setup_type", "close",
    "amount_yi", "amount_source", "ret20_pct", "ret60_pct", "distance_ma5_pct",
    "volume_ratio", "sector_net_inflow", "sector_main_net_inflow", "stock_net_inflow",
    "stock_main_net_inflow", "fund_flow_rank", "stale", "stale_days", "reason",
]

def _options_from_universe(df: pd.DataFrame) -> dict[str, str]:
    return {} if df is None or df.empty else {str(r.code).zfill(6): str(r.name) for r in df.itertuples(index=False)}

def _label(code: str, mapping: dict[str, str]) -> str:
    code = str(code).zfill(6)[-6:]
    return f"{code} {mapping.get(code, code)}"

def _parse(label: str) -> str:
    return str(label).split()[0].zfill(6)[-6:]

def _truthy_series(s: pd.Series) -> pd.Series:
    if s.dtype == bool:
        return s.fillna(False)
    return s.fillna(False).astype(str).str.lower().isin(["1", "true", "yes", "stale"])

def _stale_mask(df: pd.DataFrame) -> pd.Series:
    mask = pd.Series(False, index=df.index)
    if "stale" in df.columns:
        mask = mask | _truthy_series(df["stale"])
    if "setup_type" in df.columns:
        mask = mask | (df["setup_type"].astype(str) == "stale_data")
    return mask

def _display_columns(df: pd.DataFrame) -> pd.DataFrame:
    cols = [c for c in _PREFERRED_COLUMNS if c in df.columns]
    rest = [c for c in df.columns if c not in cols]
    return df[cols + rest].copy()

def _show_diagnostics(df: pd.DataFrame) -> None:
    stale = _stale_mask(df)
    scorable = pd.Series(False, index=df.index)
    if "date" in df.columns:
        scorable = df["date"].fillna("").astype(str).str.len() > 0
    if "setup_type" in df.columns:
        scorable = scorable & (df["setup_type"].astype(str) != "error")
    m1, m2, m3, m4 = st.columns(4)
    with m1: st.metric("股票池数量", len(df))
    with m2: st.metric("可评分数量", int(scorable.sum()))
    with m3: st.metric("reject数量", int((df.get("candidate_level", pd.Series(index=df.index, dtype=str)).astype(str) == "reject").sum()))
    with m4: st.metric("stale_data数量", int(stale.sum()))
    m5, m6, m7 = st.columns(3)
    with m5: st.metric("core_candidate数量", int((df.get("candidate_level", pd.Series(index=df.index, dtype=str)).astype(str) == "core_candidate").sum()))
    with m6: st.metric("watch_candidate数量", int((df.get("candidate_level", pd.Series(index=df.index, dtype=str)).astype(str) == "watch_candidate").sum()))
    with m7: st.metric("weak_watch数量", int((df.get("candidate_level", pd.Series(index=df.index, dtype=str)).astype(str) == "weak_watch").sum()))

def _filter_candidates(df: pd.DataFrame, key_prefix: str) -> pd.DataFrame:
    x = df.copy()
    c1, c2, c3, c4, c5 = st.columns(5)
    level_order = ["core_candidate", "watch_candidate", "weak_watch", "reject"]
    levels = [v for v in level_order if v in set(x.get("candidate_level", pd.Series(dtype=str)).dropna().astype(str))]
    levels += sorted(set(x.get("candidate_level", pd.Series(dtype=str)).dropna().astype(str)) - set(levels))
    setup_types = sorted(set(x.get("setup_type", pd.Series(dtype=str)).dropna().astype(str)))
    with c1:
        selected_levels = st.multiselect("候选等级", levels, default=levels, key=f"{key_prefix}_levels")
    with c2:
        selected_setups = st.multiselect("形态类型", setup_types, default=setup_types, key=f"{key_prefix}_setups")
    with c3:
        min_score = st.number_input("最低评分", min_value=0.0, max_value=100.0, value=0.0, step=1.0, key=f"{key_prefix}_min_score")
    with c4:
        min_amount = st.number_input("最低成交额(亿)", min_value=0.0, value=0.0, step=0.1, key=f"{key_prefix}_min_amount")
    with c5:
        fresh_only = st.checkbox("只看最新数据", value=False, key=f"{key_prefix}_fresh_only")
    if selected_levels and "candidate_level" in x.columns:
        x = x[x["candidate_level"].astype(str).isin(selected_levels)]
    if selected_setups and "setup_type" in x.columns:
        x = x[x["setup_type"].astype(str).isin(selected_setups)]
    if "score" in x.columns:
        x = x[pd.to_numeric(x["score"], errors="coerce").fillna(0) >= float(min_score)]
    if "amount_yi" in x.columns:
        x = x[pd.to_numeric(x["amount_yi"], errors="coerce").fillna(0) >= float(min_amount)]
    if fresh_only and not x.empty:
        if "stale" in x.columns or "setup_type" in x.columns:
            x = x[~_stale_mask(x)]
        elif "date" in x.columns:
            dates = pd.to_datetime(x["date"], errors="coerce")
            max_date = dates.max()
            x = x[dates == max_date] if pd.notna(max_date) else x
    f1, f2, f3 = st.columns(3)
    with f1:
        sector_positive = st.checkbox("只看板块净流入为正", value=False, key=f"{key_prefix}_sector_positive")
    with f2:
        stock_positive = st.checkbox("只看个股主力净流入为正", value=False, key=f"{key_prefix}_stock_positive")
    with f3:
        rank_top = int(st.number_input("资金流排名前N（0为不限）", min_value=0, max_value=5000, value=0, step=10, key=f"{key_prefix}_flow_rank"))
    if sector_positive and "sector_net_inflow" in x:
        x = x[pd.to_numeric(x["sector_net_inflow"], errors="coerce").fillna(0) > 0]
    if stock_positive and "stock_main_net_inflow" in x:
        x = x[pd.to_numeric(x["stock_main_net_inflow"], errors="coerce").fillna(0) > 0]
    if rank_top > 0 and "fund_flow_rank" in x:
        x = x[pd.to_numeric(x["fund_flow_rank"], errors="coerce").fillna(rank_top + 1) <= rank_top]
    return x


def _attach_cached_fund_flow(df: pd.DataFrame) -> pd.DataFrame:
    """仅合并本地资金流缓存；没有缓存时保持基础评分结果。"""
    out = df.copy()
    for col in ["sector_net_inflow", "sector_main_net_inflow", "stock_net_inflow", "stock_main_net_inflow", "fund_flow_rank"]:
        if col not in out:
            out[col] = None
    try:
        from fund_flow import load_latest_fund_flow
        stock = load_latest_fund_flow().get("stock", pd.DataFrame())
        if stock is not None and not stock.empty and "code" in out:
            out["code"] = out["code"].astype(str).str.zfill(6)
            flow = stock[[c for c in ["code", "net_inflow", "main_net_inflow", "rank"] if c in stock]].copy()
            flow["code"] = flow["code"].astype(str).str.zfill(6)
            flow = flow.rename(columns={"net_inflow": "stock_net_inflow", "main_net_inflow": "stock_main_net_inflow", "rank": "fund_flow_rank"})
            base = out.drop(columns=["stock_net_inflow", "stock_main_net_inflow", "fund_flow_rank"], errors="ignore")
            out = base.merge(flow.drop_duplicates("code"), on="code", how="left")
    except Exception:
        pass
    return out

def page_candidate_pool():
    init_db()
    render_page_header("策略选股 / 候选池", "先选择扫描范围，再由按钮运行评分；资金流只作辅助显示与过滤。")
    section = st.radio("功能区", ["① 运行评分", "② 候选池", "③ 策略工坊", "④ DIY说明"], horizontal=True, label_visibility="collapsed", key="candidate_section")
    if section == "① 运行评分":
        _page_score()
    elif section == "② 候选池":
        _page_candidates()
    elif section == "③ 策略工坊":
        page_strategy_workbench()
    else:
        _page_help()

def _page_score():
    controls = render_scan_scope_controls("candidate_score", default=load_provider_config()["modules"]["candidate_pool"].get("scan_scope", "core_500"))
    uni = controls["pool"]
    daily_provider = get_provider_for_module("candidate_pool", "daily")
    fund_provider = get_provider_for_module("candidate_pool", "fund_flow")
    use_fund_flow = st.checkbox("启用资金流辅助显示", value=False, help="只读取本地资金流缓存；字段为空时基础趋势/量价评分仍照常运行。")
    st.caption(f"行情数据来源：{PROVIDER_LABELS.get(daily_provider, daily_provider)}｜资金流接口：{PROVIDER_LABELS.get(fund_provider, fund_provider)}")
    if daily_provider != "local_db":
        st.info("候选评分使用本地日K快照保证可复现；所选网络接口用于补充数据，不会让评分因接口失败而中断。")
    if uni.empty:
        st.warning("当前扫描范围没有股票。请改选核心池、自选股或先导入全市场股票池。")
        return
    mapping = _options_from_universe(uni)
    labels = [_label(c, mapping) for c in mapping.keys()]
    scoring_keys = list_scoring_strategies() or {"jzl_stock_scoring_v1": "JZL全市场趋势波段评分策略"}
    trade_keys = list_execution_strategies() or {"jzl_wave_core_v1": "JZL趋势波段完整执行策略"}
    c1, c2, c3 = st.columns(3)
    with c1:
        scoring_label_map = {f"{v}｜{k}": k for k, v in scoring_keys.items()}
        scoring_id = scoring_label_map[st.selectbox("选股评分策略", list(scoring_label_map.keys()))]
    with c2:
        trade_label_map = {f"{v}｜{k}": k for k, v in trade_keys.items()}
        trade_id = trade_label_map[st.selectbox("执行策略参考", list(trade_label_map.keys()))]
    with c3:
        start_date = st.date_input("历史数据起点", value=pd.to_datetime("2021-01-01").date(), key="score_start")
    codes = list(mapping.keys())
    st.write(f"计划评分：{len(codes)} 只")
    if st.button("运行候选池评分", type="primary", width="stretch", disabled=len(codes) == 0 or not controls["confirmed"]):
        mark_heavy_action()
        from task_manager import TASK_DIR, complete_task, create_task, update_task
        task = create_task("candidate_scoring", len(codes), f"候选池评分（{len(codes)}只）")
        started = time.perf_counter()
        progress = st.progress(0)
        status = st.empty()
        def cb(i, total, code):
            progress.progress(i / max(1, total))
            status.info(f"{i}/{total} 正在评分 {code}")
            if i == total or i % 10 == 0:
                update_task(task, processed=i, success=i, current_batch=f"{i}/{total} {code}")
        with st.spinner("正在运行候选池评分…"):
            df = run_stock_scoring(codes, scoring_id, trade_id, str(start_date), None, progress_callback=cb)
        if use_fund_flow:
            df = _attach_cached_fund_flow(df)
        elapsed = time.perf_counter() - started
        sid = save_candidate_scores(df)
        st.session_state["last_candidate_scores"] = df
        st.session_state["last_candidate_meta"] = {"scope": controls["scan_scope"], "count": len(codes), "provider": daily_provider, "fund_flow": use_fund_flow, "elapsed": elapsed}
        failed = int((df.get("setup_type", pd.Series(dtype=str)).astype(str) == "error").sum()) if not df.empty else len(codes)
        task = update_task(task, processed=len(codes), success=max(0, len(codes)-failed), failed=failed, current_batch="结果落盘")
        df.to_csv(TASK_DIR / f"candidate_result_{task['task_id']}.csv", index=False, encoding="utf-8-sig")
        complete_task(task)
        status.success(f"评分完成：处理 {len(codes)}，成功 {max(0, len(codes)-failed)}，失败 {failed}，耗时 {elapsed:.2f} 秒。")
        st.success(f"候选池已生成，快照ID：{sid}。")
    df = st.session_state.get("last_candidate_scores", pd.DataFrame())
    if df is not None and not df.empty:
        st.markdown("### 本次评分结果")
        meta = st.session_state.get("last_candidate_meta", {})
        if meta:
            st.caption(f"扫描范围：{meta.get('scope')}｜股票数：{meta.get('count')}｜日K来源：{PROVIDER_LABELS.get(meta.get('provider'), meta.get('provider'))}｜资金流辅助：{'是' if meta.get('fund_flow') else '否'}｜耗时：{meta.get('elapsed', 0):.2f} 秒")
        _show_diagnostics(df)
        filtered = _filter_candidates(df, "run")
        _show_df(_display_columns(filtered), height=520)
        st.download_button("下载候选池CSV", filtered.to_csv(index=False, encoding="utf-8-sig"), file_name="jzl_candidate_scores.csv", mime="text/csv", width="stretch")
        topn = st.number_input("加入自选Top N", min_value=1, max_value=min(50, len(df)), value=min(10, len(df)), step=1)
        if st.button("把Top N加入收藏自选", width="stretch"):
            added = 0
            for r in df.head(int(topn)).itertuples(index=False):
                if str(getattr(r, 'candidate_level', '')) != 'reject':
                    add_watch(str(r.code).zfill(6), str(r.name), "策略候选", str(getattr(r, 'reason', '')))
                    added += 1
            st.success(f"已加入/更新 {added} 只到收藏自选。")

def _page_candidates():
    df = load_latest_candidate_scores()
    st.markdown("### 最近一次候选池")
    if df is None or df.empty:
        st.info("暂无候选池。请先运行一次全市场评分。")
        return
    _show_diagnostics(df)
    filtered = _filter_candidates(df, "latest")
    _show_df(_display_columns(filtered), height=560)
    st.download_button("下载候选池CSV", filtered.to_csv(index=False, encoding="utf-8-sig"), file_name="jzl_latest_candidate_scores.csv", mime="text/csv", width="stretch")
    if not filtered.empty:
        c1, c2 = st.columns(2)
        with c1:
            topn = st.number_input("加入自选Top N", min_value=1, max_value=min(50, len(filtered)), value=min(10, len(filtered)), step=1, key="latest_watch_topn")
        with c2:
            if st.button("把当前筛选Top N加入自选", width="stretch"):
                added = 0
                for r in filtered.sort_values("score", ascending=False).head(int(topn)).itertuples(index=False):
                    if str(getattr(r, "candidate_level", "")) != "reject":
                        add_watch(str(r.code).zfill(6), str(r.name), "策略候选", str(getattr(r, "reason", "")))
                        added += 1
                st.success(f"已加入/更新 {added} 只到收藏自选。")
        if st.button("用当前候选Top10进入AI交易员", width="stretch"):
            selected = []
            for r in filtered.sort_values("score", ascending=False).head(10).itertuples(index=False):
                code = str(getattr(r, "code", "")).zfill(6)[-6:]
                name = str(getattr(r, "name", code))
                if code:
                    selected.append(f"{code} {name}")
            st.session_state["ai_watch_manual_selected"] = selected
            st.session_state["ai_watch_selection_mode"] = "手动多选"
            st.session_state["current_page"] = "AI交易员"
            st.rerun()

def _page_help():
    st.markdown("""
### 策略选股和执行的分工

**选股评分策略**：`strategies/jzl_stock_scoring_v1.yaml`

负责从全市场或股票池中筛候选，不直接买入。可以DIY：
- `score_items`：改评分维度和权重
- `filters.must_pass`：改硬过滤
- `risk_penalty`：改风险扣分
- `candidate_level`：改候选分层阈值

**买卖执行策略**：`strategies/jzl_wave_core_v1.yaml`

负责候选股什么时候买、加、减、清。

**AI执行语言策略**：`strategies/jzl_ai_execution_v1.yaml`

负责AI怎么解释、怎么输出JSON、什么时候降低confidence。

推荐闭环：`全市场评分 → 候选池 → 自选收藏 → AI交易员持续运行 → 虚拟盘记录 → 数据库回测 → AI复盘 → 修改YAML`
""")
