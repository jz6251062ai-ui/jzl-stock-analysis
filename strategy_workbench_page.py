# -*- coding: utf-8 -*-
"""Strategy workbench page for explaining and safely editing YAML strategies."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from strategy_explainer import explain_strategy, preview_text
from strategy_loader import STRATEGY_DIR, list_strategy_records, load_strategy, save_strategy
from strategy_validator import validate_strategy_edit
from ui_components import show_df


EDIT_NUMBERS = [
    ("required_min_count", "buy_rules.required_min_count", 1, 20, 1, "买入条件至少命中几条才进入候选；越高越保守。"),
    ("buy position_pct", "buy_rules.order.position_pct", 0.0, 1.0, 0.01, "首次建仓占可用资金比例，例如0.18代表18%。"),
    ("add position_pct", "add_rules.order.position_pct", 0.0, 1.0, 0.01, "加仓时使用的资金比例，通常小于首次建仓。"),
    ("reduce position_pct", "sell_rules.reduce.order.position_pct", 0.0, 1.0, 0.01, "触发减仓时卖出当前持仓的比例。"),
    ("near_ma5_pct", "parameters.near_ma5_pct", 0.0, 15.0, 0.1, "距离5日线多少以内算接近。"),
    ("near_ma10_pct", "parameters.near_ma10_pct", 0.0, 20.0, 0.1, "距离10日线多少以内算接近。"),
    ("near_ma20_pct", "parameters.near_ma20_pct", 0.0, 25.0, 0.1, "距离20日线多少以内算接近。"),
    ("max_distance_ma5_buy_pct", "parameters.max_distance_ma5_buy_pct", 0.0, 30.0, 0.1, "首次买入时允许高于5日线的最大幅度。"),
    ("max_distance_ma5_add_pct", "parameters.max_distance_ma5_add_pct", 0.0, 30.0, 0.1, "加仓时允许高于5日线的最大幅度，应比买入限制更严。"),
    ("far_above_ma5_reduce_pct", "parameters.far_above_ma5_reduce_pct", 0.0, 40.0, 0.1, "高于5日线多少开始视为冲高减仓风险。"),
    ("volume_healthy_min_ratio", "parameters.volume_healthy_min_ratio", 0.0, 5.0, 0.05, "健康量能下限，低于它可能是无量反弹。"),
    ("volume_healthy_max_ratio", "parameters.volume_healthy_max_ratio", 0.0, 8.0, 0.05, "健康量能上限，高于它可能过热。"),
    ("volume_big_expand_ratio", "parameters.volume_big_expand_ratio", 0.0, 10.0, 0.05, "超过该量比视为明显放量。"),
    ("upper_shadow_pct", "parameters.upper_shadow_pct", 0.0, 20.0, 0.1, "上影线超过多少视为冲高回落风险。"),
    ("big_drop_pct", "parameters.big_drop_pct", -20.0, -0.1, 0.1, "单日跌幅低于该值并放量时视为风险，必须为负数。"),
]


def _records(execution_only: bool = True) -> list[dict[str, Any]]:
    rows = [r for r in list_strategy_records() if r.get("enabled", True)]
    if execution_only:
        rows = [r for r in rows if r.get("is_execution_strategy")]
    return rows


def _label(record: dict[str, Any]) -> str:
    return f"{record.get('strategy_name')}｜{record.get('strategy_id')}"


def _strategy_select(label: str, key: str, execution_only: bool = True) -> tuple[str, dict[str, Any]]:
    rows = _records(execution_only=execution_only)
    if not rows:
        st.error("未找到可用策略文件。")
        return "", {}
    options = {_label(r): r["strategy_id"] for r in rows}
    chosen = st.selectbox(label, list(options.keys()), key=key)
    sid = options[chosen]
    return sid, load_strategy(sid)


def _get(data: dict[str, Any], dotted: str, default: Any = None) -> Any:
    cur: Any = data
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def _set(data: dict[str, Any], dotted: str, value: Any) -> None:
    cur = data
    parts = dotted.split(".")
    for part in parts[:-1]:
        cur = cur.setdefault(part, {})
    cur[parts[-1]] = value


def _comparison_rows(left: dict[str, Any], right: dict[str, Any]) -> pd.DataFrame:
    keys = [
        ("策略名称", "strategy_name"),
        ("策略类型", "strategy_type"),
        ("买入最少命中数", "buy_rules.required_min_count"),
        ("买入仓位", "buy_rules.order.position_pct"),
        ("加仓仓位", "add_rules.order.position_pct"),
        ("减仓比例", "sell_rules.reduce.order.position_pct"),
        ("买入距MA5上限", "parameters.max_distance_ma5_buy_pct"),
        ("加仓距MA5上限", "parameters.max_distance_ma5_add_pct"),
        ("健康量能下限", "parameters.volume_healthy_min_ratio"),
        ("健康量能上限", "parameters.volume_healthy_max_ratio"),
        ("明显放量阈值", "parameters.volume_big_expand_ratio"),
        ("大跌阈值", "parameters.big_drop_pct"),
    ]
    return pd.DataFrame([
        {"项目": title, "策略A": _get(left, path, ""), "策略B": _get(right, path, "")}
        for title, path in keys
    ])


def _make_custom_strategy(base: dict[str, Any], new_name: str) -> tuple[dict[str, Any], Path]:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    strategy = deepcopy(base)
    strategy.pop("_file", None)
    strategy["strategy_id"] = f"jzl_custom_{ts}"
    strategy["strategy_name"] = new_name.strip() or f"JZL自定义策略 {ts}"
    strategy["strategy_type"] = strategy.get("strategy_type") or "自定义执行策略"
    strategy["mode"] = "execution"
    strategy["is_execution_strategy"] = True
    strategy["is_scoring_strategy"] = False
    strategy["enabled"] = True
    strategy["version"] = str(strategy.get("version", "1.0")) + "-custom"
    return strategy, STRATEGY_DIR / f"jzl_custom_{ts}.yaml"


def page_strategy_workbench() -> None:
    st.subheader("策略工坊")
    tabs = st.tabs(["策略解释", "策略编辑", "策略对比", "策略复制"])
    with tabs[0]:
        _page_explain()
    with tabs[1]:
        _page_edit()
    with tabs[2]:
        _page_compare()
    with tabs[3]:
        _page_copy()


def _page_explain() -> None:
    sid, strategy = _strategy_select("选择要解释的策略", "sw_explain_strategy")
    if not sid:
        return
    show_df(explain_strategy(strategy), height=520)
    with st.expander("查看原始策略结构", expanded=False):
        st.json({k: v for k, v in strategy.items() if k != "_file"})


def _page_edit() -> None:
    sid, base = _strategy_select("选择模板策略", "sw_edit_strategy")
    if not sid:
        return
    edited = deepcopy(base)
    st.markdown("### 基本信息")
    n1, n2 = st.columns([1.05, 1.95])
    new_name = n1.text_input("strategy_name", value=str(base.get("strategy_name") or sid), key="sw_edit_name")
    with n2:
        st.caption("策略显示名称；保存时会生成新文件，不会覆盖原策略。")
    edited["strategy_name"] = new_name

    st.markdown("### 可调参数")
    for idx, (label, path, min_v, max_v, step, help_text) in enumerate(EDIT_NUMBERS):
        c1, c2 = st.columns([1.05, 1.95])
        current = _get(base, path, min_v)
        if isinstance(min_v, int) and isinstance(max_v, int):
            value = c1.number_input(label, min_value=int(min_v), max_value=int(max_v), value=int(current or min_v), step=int(step), key=f"sw_num_{idx}")
        else:
            value = c1.slider(label, min_value=float(min_v), max_value=float(max_v), value=float(current if current is not None else min_v), step=float(step), key=f"sw_num_{idx}")
        with c2:
            st.caption(help_text)
        _set(edited, path, int(value) if isinstance(min_v, int) and isinstance(max_v, int) else float(value))

    st.markdown("### 策略逻辑预览")
    st.info(preview_text(edited))

    errors = validate_strategy_edit(edited)
    if errors:
        for err in errors:
            st.error(err)
    else:
        st.success("校验通过，可以保存为新策略。")

    if st.button("保存为新的自定义策略", type="primary", width="stretch", disabled=bool(errors)):
        custom, path = _make_custom_strategy(edited, new_name)
        save_strategy(custom, path)
        st.success(f"已生成新策略：{path}")
        st.caption("新策略会自动出现在 AI交易员、回测和候选池的执行策略选择框中。")


def _page_compare() -> None:
    left_sid, left = _strategy_select("策略A", "sw_compare_left")
    right_sid, right = _strategy_select("策略B", "sw_compare_right")
    if not left_sid or not right_sid:
        return
    show_df(_comparison_rows(left, right), height=430)
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("### 策略A逻辑")
        st.info(preview_text(left))
    with c2:
        st.markdown("### 策略B逻辑")
        st.info(preview_text(right))


def _page_copy() -> None:
    sid, base = _strategy_select("选择要复制的策略", "sw_copy_strategy")
    if not sid:
        return
    default_name = f"{base.get('strategy_name') or sid} 复制版"
    new_name = st.text_input("新策略名称", value=default_name, key="sw_copy_name")
    st.info(preview_text(base))
    if st.button("复制为新策略文件", type="primary", width="stretch"):
        custom, path = _make_custom_strategy(base, new_name)
        save_strategy(custom, path)
        st.success(f"已复制生成：{path}")
