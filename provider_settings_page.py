# -*- coding: utf-8 -*-
"""现有设置中心内嵌的统一数据接口设置组件。"""
from __future__ import annotations

import copy
import re
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from provider_config import (
    DATA_TYPE_LABELS, DEFAULT_PROVIDER_CONFIG, PROVIDER_LABELS, PROVIDER_OPTIONS,
    get_config_notice, load_provider_config, provider_health_check, save_provider_config,
)
from stock_pool import get_stock_pool, import_external_daily_bars, import_external_stock_pool, preview_external_database
from ui_components import mark_heavy_action, show_df

MODULE_LABELS = {
    "dashboard": "工作台总览", "scanner": "股票实时扫描", "kline": "专业K线/分时",
    "candidate_pool": "策略选股/候选池", "backtest": "数据库回测", "fund_flow": "资金流向",
    "ai_trader": "AI交易员", "paper_trader": "虚拟盘", "watchlist": "自选股",
}


def _format_provider(key: str) -> str:
    return PROVIDER_LABELS.get(key, key)


def render_provider_settings() -> None:
    config = load_provider_config()
    notice = get_config_notice()
    if notice:
        st.warning(notice)
    st.markdown("### 统一数据接口设置")
    st.caption("模块未单独指定时继承全局默认；保存后新请求立即生效，无需重启。")

    with st.expander("全局默认接口", expanded=True):
        cols = st.columns(3)
        for index, (data_type, label) in enumerate(DATA_TYPE_LABELS.items()):
            options = PROVIDER_OPTIONS[data_type]
            current = config["global"].get(data_type, options[0])
            with cols[index % 3]:
                config["global"][data_type] = st.selectbox(
                    label, options, index=options.index(current) if current in options else 0,
                    format_func=_format_provider, key=f"provider_global_{data_type}",
                )

    with st.expander("模块单独接口", expanded=False):
        module_name = st.selectbox("功能模块", list(MODULE_LABELS), format_func=lambda x: MODULE_LABELS[x])
        module = config["modules"].setdefault(module_name, {})
        allowed_types = {
            "dashboard": ["realtime", "fund_flow"], "scanner": ["realtime", "daily"],
            "kline": ["daily", "minute"], "candidate_pool": ["daily", "fund_flow"],
            "backtest": ["daily"], "fund_flow": ["fund_flow"], "ai_trader": ["realtime"],
            "paper_trader": ["realtime"], "watchlist": ["realtime"],
        }.get(module_name, [])
        cols = st.columns(max(1, min(3, len(allowed_types))))
        for index, data_type in enumerate(allowed_types):
            choices = [""] + PROVIDER_OPTIONS[data_type]
            with cols[index % len(cols)]:
                selected = st.selectbox(
                    DATA_TYPE_LABELS[data_type], choices,
                    index=choices.index(module.get(data_type, "")) if module.get(data_type, "") in choices else 0,
                    format_func=lambda x: "继承全局默认" if x == "" else _format_provider(x),
                    key=f"provider_module_{module_name}_{data_type}",
                )
                if selected: module[data_type] = selected
                else: module.pop(data_type, None)
        if module_name in {"scanner", "candidate_pool", "backtest"}:
            scopes = ["core_500", "watchlist", "all_market", "sector_pool", "fund_flow_top", "manual_input"]
            labels = {"core_500": "核心池约500只", "watchlist": "自选股", "all_market": "全市场5000+只", "sector_pool": "指定板块", "fund_flow_top": "资金流Top板块", "manual_input": "手动输入"}
            current = module.get("scan_scope", "core_500")
            module["scan_scope"] = st.selectbox("默认扫描范围", scopes, index=scopes.index(current) if current in scopes else 0, format_func=lambda x: labels[x], key=f"module_scope_{module_name}")

    with st.expander("接口启用与外部库", expanded=False):
        toggles = st.columns(4)
        for index, key in enumerate(["tencent", "mootdx", "akshare", "iwencai", "local_cache", "local_db", "external_ashare"]):
            with toggles[index % 4]:
                config["providers"].setdefault(key, {})["enabled"] = st.checkbox(
                    _format_provider(key), value=config["providers"].get(key, {}).get("enabled", True), key=f"provider_enabled_{key}")
        config["external_ashare_path"] = st.text_input("外部 ashare.sqlite 路径", value=config.get("external_ashare_path", ""))
        config.setdefault("paths", {})["external_ashare_path"] = config["external_ashare_path"]
        external_path = Path(config["external_ashare_path"]).expanduser()
        external_signature = (
            str(external_path.resolve()),
            external_path.stat().st_mtime_ns if external_path.exists() else None,
        )
        refresh_external = st.button("重新检测外部全市场库", width="stretch")
        if refresh_external or st.session_state.get("external_db_preview_signature") != external_signature:
            st.session_state["external_db_preview"] = preview_external_database(config["external_ashare_path"])
            st.session_state["external_db_preview_signature"] = external_signature
        preview = st.session_state.get("external_db_preview", {})
        if preview.get("exists"):
            st.caption(f"外部库：股票 {preview.get('stock_count', 0)}｜日K {preview.get('bar_count', 0)}｜日期 {preview.get('min_date') or '--'} 至 {preview.get('max_date') or '--'}｜板块映射 {preview.get('sector_count', 0)}")
            if st.button("导入外部股票池到 all_market", type="primary", width="stretch"):
                mark_heavy_action()
                count = import_external_stock_pool(config["external_ashare_path"])
                st.success(f"已导入/更新 {count} 只股票到 all_market；core_500 未被覆盖。")
        else:
            st.info("外部全市场库未找到，请先运行 build_ashare_sqlite.py。core_500 与本地主库不受影响。")

        with st.expander("按需导入外部日K（不会默认导入整库）", expanded=False):
            manual = st.text_area("选中股票代码", placeholder="逗号、空格或换行分隔，例如：000001, 600519", key="external_daily_codes")
            use_all = st.checkbox("从 all_market 选择一小批股票（高级危险入口）", value=False, key="external_daily_all")
            import_limit = int(st.number_input("本次最多导入股票数", min_value=1, max_value=200, value=50, step=10,
                                               help="硬上限 200；更大范围请直接使用外部只读库回测。"))
            confirm_all = True
            if use_all:
                st.warning("这里只允许小批量主动导入，超过 200 只会阻止；全市场回测请使用外部库只读模式。")
                confirm_all = st.checkbox("我确认只导入选中的小批量日K", value=False, key="external_daily_confirm_all")
            codes = get_stock_pool("all_market")["code"].astype(str).head(import_limit).tolist() if use_all and confirm_all else list(dict.fromkeys(re.findall(r"(?<!\d)\d{6}(?!\d)", manual)))
            if len(codes) > 200:
                st.error("已阻止：主库单次主动导入最多 200 只。请改用外部全市场库只读回测。")
                codes = []
            d1, d2, d3 = st.columns(3)
            with d1:
                latest_n = int(st.number_input("最近 N 根日K", min_value=1, max_value=3000, value=260, step=20))
            with d2:
                start_date = st.date_input("起始日期", value=pd.to_datetime("2021-01-01").date(), key="external_daily_start")
            with d3:
                end_date = st.date_input("结束日期", value=datetime.now().date(), key="external_daily_end")

            def run_import(**kwargs):
                mark_heavy_action()
                progress = st.progress(0)
                status = st.empty()
                def cb(i, total, code, result):
                    progress.progress(i / max(1, total))
                    status.info(f"{i}/{total} 正在导入 {code}｜成功 {result['ok']}｜失败 {result['fail']}")
                result = import_external_daily_bars(codes, config["external_ashare_path"], progress_callback=cb, **kwargs)
                status.success(f"导入完成：新增股票 {result['new_stocks']}，更新股票 {result['updated_stocks']}，新增日K {result['new_bars']}，更新日K {result['updated_bars']}，失败 {result['fail']}。")
                if result.get("errors"):
                    st.warning("部分记录未导入；详情已收纳在下方。")
                    with st.expander("导入错误明细", expanded=False):
                        st.write(result["errors"])

            i1, i2 = st.columns(2)
            disabled = not codes or (use_all and not confirm_all) or not preview.get("exists")
            with i1:
                if st.button("导入选中股票最近 N 根日K到主库", width="stretch", disabled=disabled):
                    run_import(latest_n=latest_n)
            with i2:
                if st.button("导入指定日期范围日K到主库", width="stretch", disabled=disabled):
                    run_import(start_date=str(start_date), end_date=str(end_date))

    b1, b2, b3, b4 = st.columns(4)
    with b1:
        if st.button("保存接口配置", type="primary", width="stretch"):
            save_provider_config(config); st.success("接口配置已保存并立即生效。")
    with b2:
        if st.button("测试全部接口", width="stretch"):
            st.session_state["provider_health"] = provider_health_check(network_test=True)
    with b3:
        current_test = st.selectbox("测试当前接口", ["tencent", "mootdx", "akshare", "iwencai", "local_cache", "local_db", "external_ashare"], format_func=_format_provider, label_visibility="collapsed")
        if st.button("测试当前接口", width="stretch"):
            st.session_state["provider_health"] = provider_health_check(current_test, network_test=True)
    with b4:
        if st.button("恢复默认配置", width="stretch"):
            save_provider_config(copy.deepcopy(DEFAULT_PROVIDER_CONFIG)); st.success("已恢复默认配置。"); st.rerun()
    health = st.session_state.get("provider_health") or provider_health_check(network_test=False)
    st.markdown("#### 接口状态")
    show_df(pd.DataFrame(health).drop(columns=["provider"], errors="ignore"), height=300)
