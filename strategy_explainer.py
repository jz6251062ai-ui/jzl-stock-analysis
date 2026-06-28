# -*- coding: utf-8 -*-
"""Human readable strategy explanation helpers."""
from __future__ import annotations

from typing import Any
import pandas as pd


CONDITION_TEXT = {
    "trend_not_broken": "趋势未破坏",
    "ma5_above_ma10": "5日线在10日线上方",
    "ma10_above_ma20": "10日线在20日线上方",
    "ma20_above_ma60": "20日线在60日线上方",
    "price_above_ma20": "价格站在20日线上方",
    "price_below_ma10": "价格跌破10日线",
    "price_below_ma20": "价格跌破20日线",
    "price_below_ma20_and_trend_broken": "跌破20日线且趋势破坏",
    "price_near_ma5_or_ma10_or_ma20": "价格接近5/10/20日均线",
    "price_near_ma20": "价格接近20日线",
    "price_pullback_to_ma5_or_ma10": "回踩5日线或10日线",
    "pullback_volume_shrink": "回踩时缩量",
    "volume_healthy": "量能处于健康区间",
    "volume_big_drop": "放量下跌",
    "volume_up_price_stagnant": "放量但价格滞涨",
    "no_big_bearish_breakdown": "没有放量大阴破位",
    "high_volume_big_bearish_breakdown": "放量大阴破位",
    "high_volume_upper_shadow_failed": "放量长上影失败",
    "intraday_recover_vwap": "分时重新站上均价线",
    "intraday_support_strong": "分时承接较强",
    "intraday_failed_breakout": "分时突破失败",
    "weak_intraday_rebound_after_rise": "上涨后分时反弹转弱",
    "breakout_20d_high": "突破20日高点",
    "volume_mild_expand": "温和放量",
    "pullback_then_recover": "回踩后重新走强",
    "failed_rebound_after_breakdown": "破位后反弹失败",
    "already_holding": "当前已有持仓",
    "profit_position": "持仓已有浮盈",
    "position_allowed": "仓位仍允许",
    "max_positions_reached": "持仓数量已满",
    "add_times_not_exceeded": "加仓次数未超限",
    "distance_ma5_too_high": "距离5日线过远",
    "distance_ma5_too_high_for_add": "加仓时距离5日线过远",
    "near_major_resistance_without_breakout": "接近压力位但未突破",
    "price_far_above_ma5": "价格明显高于5日线",
    "sector_turns_weak": "板块转弱",
    "insufficient_daily_data": "日线数据不足",
    "insufficient_intraday_data": "分时数据不足",
    "insufficient_volume_data": "量能数据不足",
}


def _items(obj: Any) -> list[str]:
    if isinstance(obj, list):
        return [str(x) for x in obj]
    if isinstance(obj, dict):
        for key in ("required", "required_any", "conditions", "forbidden"):
            if isinstance(obj.get(key), list):
                return [str(x) for x in obj.get(key) or []]
    return []


def _human_conditions(values: list[str]) -> str:
    if not values:
        return "未设置"
    return "；".join(CONDITION_TEXT.get(v, v) for v in values)


def _param(strategy: dict[str, Any], key: str, default: Any = None) -> Any:
    return (strategy.get("parameters") or {}).get(key, default)


def infer_strategy_type(strategy: dict[str, Any]) -> str:
    text = " ".join([
        str(strategy.get("strategy_id") or ""),
        str(strategy.get("strategy_name") or ""),
        str(strategy.get("strategy_type") or ""),
        _human_conditions(_items((strategy.get("buy_rules") or {}).get("conditions") or [])),
    ]).lower()
    if "short" in text or "短线" in text or "momentum" in text:
        return "短线动量"
    if "defensive" in text or "防守" in text:
        return "防守趋势"
    if "breakout" in text or "突破" in text:
        return "突破"
    if "balanced" in text or "均衡" in text:
        return "均衡波段"
    if "pullback" in text or "回踩" in text:
        return "回踩"
    return "均衡波段"


def infer_aggression(strategy: dict[str, Any]) -> str:
    buy = strategy.get("buy_rules") or {}
    conditions = _items(buy.get("conditions") or [])
    required = int(buy.get("required_min_count") or len(conditions) or 0)
    buy_pct = float(((buy.get("order") or {}).get("position_pct") or 0))
    max_buy_dist = float(_param(strategy, "max_distance_ma5_buy_pct", 6.0) or 6.0)
    if buy_pct <= 0.12 or required >= max(1, len(conditions) - 2) or max_buy_dist <= 4:
        return "保守"
    if buy_pct >= 0.22 or required <= max(1, len(conditions) // 2) or max_buy_dist >= 7:
        return "进攻"
    return "均衡"


def market_fit(strategy: dict[str, Any]) -> tuple[str, str]:
    style = infer_strategy_type(strategy)
    aggression = infer_aggression(strategy)
    good = {
        "回踩": "中短期趋势仍在、价格回踩均线且量能收敛的行情",
        "突破": "指数和板块有增量资金、强势股突破平台的行情",
        "均衡波段": "MA20上方震荡上行、回踩和突破都需要确认的行情",
        "防守趋势": "趋势仍在但波动偏大、需要控制回撤的行情",
        "短线动量": "热点持续、量能活跃、强势股轮动较快的行情",
    }.get(style, "趋势仍在且量价结构较健康的行情")
    bad = {
        "回踩": "单边急跌、MA20失守或回踩没有承接的行情",
        "突破": "缩量震荡、假突破频繁或上影线很多的行情",
        "均衡波段": "极端单边下跌或无量阴跌的行情",
        "防守趋势": "持续逼空的强进攻行情，可能偏慢",
        "短线动量": "成交低迷、热点快速退潮或高位补跌的行情",
    }.get(style, "趋势破坏、量能失真或数据不足的行情")
    if aggression == "进攻":
        bad += "；高波动时容易追高"
    elif aggression == "保守":
        good += "；更适合降低交易频率"
    return good, bad


def explain_strategy(strategy: dict[str, Any]) -> pd.DataFrame:
    buy = strategy.get("buy_rules") or {}
    add = strategy.get("add_rules") or {}
    sell = ((strategy.get("sell_rules") or {}).get("reduce") or {})
    clear = strategy.get("clear_rules") or {}
    hard = strategy.get("hard_risk_rules") or {}
    forbid = (hard.get("forbid_buy") or {}).get("required_any") or buy.get("forbidden") or []
    good, bad = market_fit(strategy)
    rows = [
        ("策略名称", strategy.get("strategy_name") or strategy.get("strategy_id") or ""),
        ("策略类型", infer_strategy_type(strategy)),
        ("激进程度", infer_aggression(strategy)),
        ("首次买入条件", f"{len(_items(buy.get('conditions') or []))}项中至少满足{buy.get('required_min_count', len(_items(buy.get('conditions') or [])))}项：{_human_conditions(_items(buy.get('conditions') or []))}"),
        ("加仓条件", _human_conditions(_items(add.get("required") or []))),
        ("减仓条件", _human_conditions(_items(sell))),
        ("清仓条件", _human_conditions(_items(clear))),
        ("禁止买入条件", _human_conditions(_items(forbid))),
        ("单次建仓比例", f"{float(((buy.get('order') or {}).get('position_pct') or 0)):.0%}"),
        ("单次加仓比例", f"{float(((add.get('order') or {}).get('position_pct') or 0)):.0%}"),
        ("单次减仓比例", f"{float(((sell.get('order') or {}).get('position_pct') or 0)):.0%}"),
        ("最大偏离5日线限制", f"买入不超过{_param(strategy, 'max_distance_ma5_buy_pct', '--')}%，加仓不超过{_param(strategy, 'max_distance_ma5_add_pct', '--')}%"),
        ("适合的行情", good),
        ("不适合的行情", bad),
    ]
    return pd.DataFrame(rows, columns=["项目", "解释"])


def preview_text(strategy: dict[str, Any]) -> str:
    buy = strategy.get("buy_rules") or {}
    conditions = _items(buy.get("conditions") or [])
    required = int(buy.get("required_min_count") or len(conditions) or 0)
    buy_pct = float(((buy.get("order") or {}).get("position_pct") or 0))
    add_pct = float((((strategy.get("add_rules") or {}).get("order") or {}).get("position_pct") or 0))
    reduce_pct = float(((((strategy.get("sell_rules") or {}).get("reduce") or {}).get("order") or {}).get("position_pct") or 0))
    vmin = _param(strategy, "volume_healthy_min_ratio", "--")
    vmax = _param(strategy, "volume_healthy_max_ratio", "--")
    max_dist = _param(strategy, "max_distance_ma5_buy_pct", "--")
    return (
        f"这个策略要求{len(conditions)}个买入条件中至少满足{required}个，"
        f"单次建仓{buy_pct:.0%}，单次加仓{add_pct:.0%}，触发减仓时减掉{reduce_pct:.0%}。"
        f"它要求价格尽量在MA20上方、趋势未坏、量能处于{vmin}-{vmax}之间，"
        f"且买入时距离MA5不超过{max_dist}%。如果出现跌破MA20、趋势破坏、放量大阴或长上影失败，会禁止进入或触发风控。"
    )
