"""Company research page linked to reusable stock pools."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from company_research import batch_company_research, build_company_snapshot, resolve_research_universe
from company_research_ai import export_company_research_markdown, generate_company_research_ai
from stock_pool import get_diy_pool_members, get_stocks_by_sectors, list_diy_pools, list_sector_names
from task_manager import complete_task, create_task, update_task
from ui_components import mark_heavy_action, render_page_header, render_task_progress, show_df

ROOT = Path(__file__).resolve().parent


def _latest_csv(pattern: str) -> pd.DataFrame:
    files = sorted(ROOT.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files: return pd.DataFrame()
    try: return pd.read_csv(files[0], dtype={"code": str}, encoding="utf-8-sig")
    except Exception: return pd.DataFrame()


def _universe(source: str, manual: str, diy_id: str, sectors: list[str], limit: int) -> pd.DataFrame:
    if source == "DIY池": return get_diy_pool_members(diy_id).head(limit)
    if source == "指定板块": return get_stocks_by_sectors(sectors).head(limit)
    if source == "候选池结果": return _latest_csv("exports/**/*candidate*.csv").head(limit)
    if source == "回测结果": return _latest_csv("exports/tasks/backtest_metrics_*.csv").drop_duplicates("code").head(limit)
    return resolve_research_universe(source, manual_codes=manual, limit=limit)


def render_company_research_page(ai_focus: bool = False) -> None:
    render_page_header("AI 公司研究" if ai_focus else "公司研究", "从手动输入、核心500、全市场、板块、DIY池、候选池、回测结果或虚拟盘持仓选股。",
                       {"AI": "仅按钮触发", "缺失资讯": "保留为空"})
    sources = ["手动输入", "核心500", "全市场", "指定板块", "DIY池", "候选池结果", "回测结果", "虚拟盘持仓"]
    source = st.selectbox("股票来源", sources, index=4 if st.session_state.get("selected_diy_pool_id") else 0, key=f"research_source_{ai_focus}")
    manual = st.text_area("股票代码", placeholder="600000, 000001", key=f"research_manual_{ai_focus}") if source == "手动输入" else ""
    pools = list_diy_pools()
    diy_id = ""
    if source == "DIY池":
        labels = {str(r.pool_name): r.pool_id for r in pools.itertuples()}
        if labels:
            defaults = list(labels)
            selected_id = st.session_state.get("selected_diy_pool_id")
            idx = next((i for i, n in enumerate(defaults) if labels[n] == selected_id), 0)
            diy_id = labels[st.selectbox("DIY池", defaults, index=idx, key=f"research_diy_{ai_focus}")]
        else: st.warning("尚未创建 DIY 池。")
    sector_df = list_sector_names() if source == "指定板块" else pd.DataFrame()
    sectors = st.multiselect("板块", sector_df["sector_name"].astype(str).drop_duplicates().tolist(), key=f"research_sectors_{ai_focus}") if source == "指定板块" else []
    limit = st.number_input("最多股票数", 1, 200, 20, key=f"research_limit_{ai_focus}")
    if st.button("加载研究股票清单", type="primary", key=f"research_load_{ai_focus}"):
        mark_heavy_action()
        try: st.session_state[f"research_universe_{ai_focus}"] = _universe(source, manual, diy_id, sectors, int(limit))
        except Exception as exc: st.error(f"加载失败：{exc}")
    universe = st.session_state.get(f"research_universe_{ai_focus}", pd.DataFrame())
    show_df(universe, 260)
    if isinstance(universe, pd.DataFrame) and not universe.empty:
        labels = {f"{r.get('code')} {r.get('name', '')}": r for _, r in universe.iterrows()}
        chosen = st.selectbox("研究公司", list(labels), key=f"research_stock_{ai_focus}")
        if st.button("生成本地基础研究快照", key=f"research_snapshot_btn_{ai_focus}"):
            mark_heavy_action()
            row = labels[chosen]
            with st.spinner("读取本地行情、技术结构和资金流..."):
                st.session_state[f"research_snapshot_{ai_focus}"] = build_company_snapshot(str(row.get("code")), str(row.get("name", "")))
        snapshot = st.session_state.get(f"research_snapshot_{ai_focus}")
        if snapshot:
            st.subheader(f"{snapshot['company_name']}（{snapshot['code']}）")
            st.json({k: v for k, v in snapshot.items() if not isinstance(v, pd.DataFrame)}, expanded=False)
            show_df(snapshot.get("daily_bars", pd.DataFrame()).tail(120), 320)
            show_df(snapshot.get("fund_flow", pd.DataFrame()).tail(60), 260)
            mode = st.selectbox("AI 报告类型", ["轻量粗筛", "深度研究", "交易观察计划"], key=f"research_ai_mode_{ai_focus}")
            if st.button("调用 AI 生成研究报告", type="primary" if ai_focus else "secondary", key=f"research_ai_btn_{ai_focus}"):
                mark_heavy_action()
                with st.spinner("AI 正在整理研究资料..."):
                    report = generate_company_research_ai(snapshot, mode)
                st.session_state[f"research_report_{ai_focus}"] = report
                if report.get("content"):
                    out = ROOT / "reports" / "company_research" / f"{snapshot['code']}_{datetime.now():%Y%m%d_%H%M%S}.md"
                    export_company_research_markdown(report, out)
                    st.success(f"已保存：{out}")
                elif report.get("error"): st.info(report["error"])
            report = st.session_state.get(f"research_report_{ai_focus}")
            if report and report.get("content"): st.markdown(report["content"])
        top_n = st.number_input("批量研究 Top N", 1, min(200, len(universe)), min(10, len(universe)), key=f"batch_research_n_{ai_focus}")
        if st.button("批量生成基础研究", key=f"batch_research_btn_{ai_focus}"):
            mark_heavy_action()
            task = create_task("company_research", int(top_n), f"批量公司研究 Top {int(top_n)}")
            box = st.empty()
            def progress(done, total, code):
                nonlocal task
                task = update_task(task, processed=done, success=done, current_batch=code)
                with box.container(): render_task_progress(task)
            try:
                results = batch_company_research(universe, int(top_n), progress_callback=progress)
                task = complete_task(task)
                st.session_state["batch_company_results"] = results
                with box.container(): render_task_progress(task)
            except Exception as exc:
                update_task(task, failure=str(exc)); st.error(str(exc))
