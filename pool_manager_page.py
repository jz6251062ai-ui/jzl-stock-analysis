"""DIY stock-pool and sector-combination workspace."""
from __future__ import annotations

import pandas as pd
import streamlit as st

import stock_pool as sp
from ui_components import mark_heavy_action, render_info_box, render_page_header, render_warning_box, show_df


def _pool_choice(pools: pd.DataFrame, key: str) -> str | None:
    if pools.empty:
        st.info("请先新建一个 DIY 股票池。")
        return None
    labels = {f"{r.pool_name}（{int(r.member_count)}只）": r.pool_id for r in pools.itertuples()}
    return labels[st.selectbox("当前 DIY 池", list(labels), key=key)]


def render_pool_manager_page(default_tab: str = "股票池管理") -> None:
    render_page_header("股票池与板块工作台", "把股票、板块、候选池、资金流 Top 和回测结果组合成可复用研究池。",
                       {"存储": "本地主库轻量元数据", "全市场": "外部库只读"})
    render_info_box("本页不会自动扫描或导入全市场日K。所有构建、合并和统计操作均由按钮触发。")
    tabs = st.tabs(["股票池管理", "DIY板块组合", "板块浏览", "策略适配结果"])
    with tabs[0]:
        with st.expander("新建 DIY 池", expanded=True):
            c1, c2 = st.columns(2)
            name = c1.text_input("名称", key="diy_new_name")
            tags = c2.text_input("标签", key="diy_new_tags", placeholder="趋势,观察")
            desc = st.text_area("说明", key="diy_new_desc", height=70)
            if st.button("新建股票池", type="primary", key="diy_create"):
                if not name.strip(): st.warning("请输入名称。")
                else:
                    sp.create_diy_pool(name, desc, tags)
                    st.success("已新建。")
                    st.rerun()
        pools = sp.list_diy_pools()
        pool_id = _pool_choice(pools, "diy_manage_pool")
        if pool_id:
            current = pools[pools["pool_id"] == pool_id].iloc[0]
            c1, c2 = st.columns(2)
            edit_desc = c1.text_input("说明", value=str(current.get("description") or ""), key=f"desc_{pool_id}")
            edit_tags = c2.text_input("标签", value=str(current.get("tags") or ""), key=f"tags_{pool_id}")
            if st.button("保存说明与标签", key=f"save_{pool_id}"):
                sp.update_diy_pool(pool_id, edit_desc, edit_tags); st.success("已保存。")
            members = sp.get_diy_pool_members(pool_id)
            st.caption("成分股预览：可多选后移除；完整清单可直接导出 CSV。")
            show_df(members, 360)
            st.download_button("导出当前池 CSV", members.to_csv(index=False).encode("utf-8-sig"),
                               file_name=f"diy_pool_{pool_id}.csv", mime="text/csv")
            with st.expander("添加/移除成分", expanded=False):
                manual = st.text_area("手动添加代码（逗号/空格/换行分隔）", key=f"manual_{pool_id}")
                if st.button("添加手动代码", key=f"add_manual_{pool_id}"):
                    count = sp.add_stocks_to_diy_pool(pool_id, manual, source="manual")
                    st.success(f"已写入 {count} 只。")
                    st.rerun()
                options = members["code"].astype(str).tolist() if not members.empty else []
                remove = st.multiselect("移除代码", options, key=f"remove_{pool_id}")
                if st.button("移除选中", key=f"remove_btn_{pool_id}", disabled=not remove):
                    sp.remove_stocks_from_diy_pool(pool_id, remove); st.rerun()
            c1, c2, c3, c4 = st.columns(4)
            if c1.button("送入实时扫描", key=f"to_scan_{pool_id}"):
                st.session_state.update(page="实时扫描", selected_diy_pool_id=pool_id); st.rerun()
            if c2.button("送入回测", key=f"to_bt_{pool_id}"):
                st.session_state.update(page="数据库回测", selected_diy_pool_id=pool_id); st.rerun()
            if c3.button("送入公司研究", key=f"to_research_{pool_id}"):
                st.session_state.update(page="公司研究", selected_diy_pool_id=pool_id); st.rerun()
            if c4.button("删除当前池", key=f"delete_{pool_id}"):
                sp.delete_diy_pool(pool_id); st.rerun()
    with tabs[1]:
        pools = sp.list_diy_pools()
        sector_names = st.text_area("板块名称（每行一个）", key="sector_combo_names", placeholder="半导体\n消费电子")
        new_name = st.text_input("新组合池名称", key="sector_combo_pool_name")
        if st.button("由板块并集生成 DIY 池", type="primary", key="build_sector_pool"):
            mark_heavy_action()
            names = [x.strip() for x in sector_names.replace(",", "\n").splitlines() if x.strip()]
            if not names or not new_name.strip(): st.warning("请填写池名称和至少一个板块。")
            else:
                pid = sp.build_pool_from_sectors(new_name, names)
                st.success(f"组合已创建：{pid}")
        if not pools.empty:
            labels = {str(r.pool_name): r.pool_id for r in pools.itertuples()}
            merge_selected = st.multiselect("合并现有 DIY 池", list(labels), key="merge_pools")
            merge_name = st.text_input("合并后名称", key="merge_name")
            if st.button("合并选中股票池", disabled=len(merge_selected) < 2 or not merge_name.strip()):
                sp.merge_pools(merge_name, [labels[x] for x in merge_selected]); st.success("合并完成。")
        st.subheader("从其他研究结果构建")
        source = st.selectbox("来源", ["候选池", "资金流Top", "最新回测结果"], key="build_other_source")
        top_n = st.number_input("Top N", 1, 500, 20, key="build_other_top")
        source_name = st.text_input("生成池名称", key="build_other_name")
        if st.button("生成 DIY 池", key="build_other_btn"):
            if not source_name.strip(): st.warning("请输入名称。")
            elif source == "候选池": sp.build_pool_from_candidate_result(source_name, int(top_n)); st.success("已生成。")
            elif source == "资金流Top": sp.build_pool_from_fund_flow_top(source_name, int(top_n)); st.success("已生成。")
            else: sp.build_pool_from_backtest_result(source_name, {"top_n": int(top_n)}); st.success("已生成。")
    with tabs[2]:
        render_warning_box("板块统计可能读取外部映射与本地日K，仅在点击按钮后计算。")
        if st.button("加载板块目录与覆盖统计", key="load_sector_catalog"):
            mark_heavy_action()
            try: st.session_state["sector_catalog"] = sp.get_sector_catalog()
            except Exception as exc: st.error(f"板块统计失败：{exc}")
        catalog = st.session_state.get("sector_catalog", pd.DataFrame())
        show_df(catalog, 460)
        if isinstance(catalog, pd.DataFrame) and not catalog.empty:
            selected = st.multiselect("选择板块预览成分", catalog["sector_name"].astype(str).tolist(), key="sector_preview")
            if st.button("预览板块成分", disabled=not selected):
                st.session_state["sector_members_preview"] = sp.get_stocks_by_sectors(selected)
            show_df(st.session_state.get("sector_members_preview", pd.DataFrame()), 350)
    with tabs[3]:
        st.info("完成数据库回测后，在“策略拟合分析”页查看策略 × 板块 / DIY 池矩阵。")
