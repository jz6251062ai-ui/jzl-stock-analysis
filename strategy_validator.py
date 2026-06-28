# -*- coding: utf-8 -*-
"""Validation helpers for custom strategy editing."""
from __future__ import annotations

from typing import Any


def validate_strategy_edit(strategy: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    buy = strategy.get("buy_rules") or {}
    add = strategy.get("add_rules") or {}
    sell = ((strategy.get("sell_rules") or {}).get("reduce") or {})
    params = strategy.get("parameters") or {}

    for label, value in {
        "buy position_pct": ((buy.get("order") or {}).get("position_pct")),
        "add position_pct": ((add.get("order") or {}).get("position_pct")),
        "reduce position_pct": ((sell.get("order") or {}).get("position_pct")),
    }.items():
        try:
            v = float(value)
        except Exception:
            errors.append(f"{label} 必须是数字")
            continue
        if not 0 <= v <= 1:
            errors.append(f"{label} 必须在 0 到 1 之间")

    conditions = buy.get("conditions") or []
    required = int(buy.get("required_min_count") or 0)
    if required > len(conditions):
        errors.append(f"required_min_count 不能大于买入条件数量 {len(conditions)}")

    vmin = float(params.get("volume_healthy_min_ratio", 0))
    vmax = float(params.get("volume_healthy_max_ratio", 0))
    if vmin > vmax:
        errors.append("volume_healthy_min_ratio 不能大于 volume_healthy_max_ratio")

    if float(params.get("big_drop_pct", 0)) >= 0:
        errors.append("big_drop_pct 应该小于 0")

    add_dist = float(params.get("max_distance_ma5_add_pct", 0))
    buy_dist = float(params.get("max_distance_ma5_buy_pct", 0))
    if add_dist > buy_dist:
        errors.append("max_distance_ma5_add_pct 不应大于 max_distance_ma5_buy_pct")

    return errors
