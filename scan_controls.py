# -*- coding: utf-8 -*-
"""扫描范围中文控件；全市场必须显式确认。"""
from __future__ import annotations

import streamlit as st

from stock_pool import POOL_LABELS, SCAN_SCOPE_OPTIONS, list_diy_pools, list_sector_names, resolve_scan_scope


def render_scan_scope_controls(key: str, default: str = "core_500", show_filters: bool = True,
                               scope_options: list[str] | None = None, all_market_default: int = 300) -> dict:
    options = [x for x in (scope_options or SCAN_SCOPE_OPTIONS) if x in SCAN_SCOPE_OPTIONS]
    options = options or ["core_500"]
    default = default if default in options else options[0]
    scope = st.selectbox("扫描范围", options, index=options.index(default),
                         format_func=lambda x: POOL_LABELS.get(x, x), key=f"{key}_scope")
    manual_codes = ""
    sector_name = ""
    sector_names: list[str] = []
    diy_pool_id = ""
    fund_flow_top_n = 5
    if scope == "manual_input":
        manual_codes = st.text_area("手动输入代码", placeholder="每行一个或用逗号分隔，例如：000001, 600519", key=f"{key}_manual")
    elif scope == "sector_pool":
        catalog = list_sector_names()
        choices = catalog["sector_name"].dropna().astype(str).drop_duplicates().tolist() if not catalog.empty else []
        if choices:
            sector_names = st.multiselect("选择一个或多个板块", choices, key=f"{key}_sector_names")
            sector_name = ",".join(sector_names)
        else:
            sector_name = st.text_input("指定板块名称", placeholder="当前暂无板块映射，可输入名称或先在股票池管理页导入", key=f"{key}_sector_name").strip()
    elif scope == "fund_flow_top":
        fund_flow_top_n = int(st.number_input("资金流Top板块数", min_value=1, max_value=50, value=5, step=1, key=f"{key}_flow_top_n"))
    elif scope == "diy_pool":
        pools = list_diy_pools()
        if not pools.empty:
            label_map = {f"{r.pool_name}｜{int(r.member_count)}只｜{r.pool_id}": str(r.pool_id) for r in pools.itertuples(index=False)}
            diy_pool_id = label_map[st.selectbox("选择DIY股票池", list(label_map), key=f"{key}_diy_pool")]
        else:
            st.info("尚未创建DIY股票池，请先到股票池管理页创建。")
    max_count = None
    exclude_st, exclude_bj = True, True
    confirmed = scope != "all_market"
    if show_filters:
        c1, c2, c3 = st.columns(3)
        with c1:
            if scope == "all_market":
                max_choice = st.selectbox("最大股票数量", [300, 500, 1000, 3000, 5000],
                                          index=[300, 500, 1000, 3000, 5000].index(all_market_default) if all_market_default in [300, 500, 1000, 3000, 5000] else 0,
                                          format_func=lambda n: "5000+" if n == 5000 else str(n), key=f"{key}_max_choice")
                max_count = int(max_choice)
            else:
                max_count = int(st.number_input("最大股票数量", min_value=1, max_value=10000, value=500, step=100, key=f"{key}_max"))
        with c2:
            exclude_st = st.checkbox("排除 ST/退市", value=True, key=f"{key}_st")
        with c3:
            exclude_bj = st.checkbox("排除北交所", value=True, key=f"{key}_bj")
    if scope == "all_market":
        st.warning("全市场扫描耗时较长，请先使用核心池测试。页面刷新不会自动触发扫描。")
        confirmed = st.checkbox("我确认主动运行全市场扫描", value=False, key=f"{key}_confirm_all")

        if max_count and max_count > 1000:
            confirm_text = "确认"

            st.caption(
                f"超过1000只股票属于长任务扫描。为避免误触发，请在下方输入：{confirm_text}"
            )

            confirmation = st.text_input(
                "请输入确认文本",
                key=f"{key}_typed_confirm",
                placeholder=confirm_text,
                help=f"请输入“{confirm_text}”两个字后，才允许运行全市场长任务。"
            )

            confirmed = confirmed and confirmation.strip() == confirm_text
    pool = resolve_scan_scope(scope, manual_codes, max_count, exclude_st, exclude_bj, sector_name, fund_flow_top_n, diy_pool_id)
    if scope == "all_market" and pool.empty:
        st.info("全市场股票池为空，请先在设置页导入外部 ashare 股票池。")
    elif scope == "sector_pool" and not sector_name:
        st.info("请输入板块名称后再运行。")
    st.caption(f"当前范围可用股票：{len(pool)} 只")
    return {"scan_scope": scope, "pool": pool, "confirmed": confirmed, "max_count": max_count,
            "exclude_st": exclude_st, "exclude_bj": exclude_bj, "manual_codes": manual_codes,
            "sector_name": sector_name, "sector_names": sector_names, "fund_flow_top_n": fund_flow_top_n,
            "diy_pool_id": diy_pool_id}
