# -*- coding: utf-8 -*-
"""AI虚拟盘：只做纸面模拟，不连接券商，不真实下单。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import json
import uuid
from typing import Any

import pandas as pd

from config import BASE_DIR, OUTPUT_DIR

PAPER_POSITIONS_CSV = BASE_DIR / "paper_positions.csv"
PAPER_TRADES_CSV = BASE_DIR / "paper_trades.csv"
PAPER_ACCOUNT_LEDGER_CSV = BASE_DIR / "paper_account_ledger.csv"
AI_DECISION_LOG_CSV = BASE_DIR / "ai_decision_log.csv"

POSITION_COLUMNS = ["code", "name", "volume", "cost_price", "strategy_id", "last_ai_reason", "current_signal", "updated_at"]
TRADE_COLUMNS = ["id", "datetime", "date", "code", "name", "strategy_id", "action", "side", "action_type", "price", "volume", "amount", "reason", "risk", "note"]
LEDGER_COLUMNS = ["datetime", "event", "cash_before", "cash_change", "cash_after", "code", "action", "amount", "fee", "note"]
LOG_COLUMNS = ["id", "datetime", "code", "name", "strategy_id", "raw_action", "final_action", "audit_status", "rule_signal", "raw_ai_text", "final_decision", "market_state"]
PORTFOLIO_COLUMNS = [
    "code", "name", "volume", "cost_price", "current_price", "cost_value",
    "market_value", "position_pct", "unrealized_pnl", "unrealized_return_pct",
    "realized_pnl", "cost_return_pct", "strategy_source", "last_ai_reason",
    "current_signal", "price_source", "quote_time", "updated_at",
]


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _read_csv(path: Path, columns: list[str]) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=columns)
    try:
        df = pd.read_csv(path, dtype={"code": str}, encoding="utf-8-sig")
    except UnicodeDecodeError:
        df = pd.read_csv(path, dtype={"code": str}, encoding="gbk")
    except Exception:
        return pd.DataFrame(columns=columns)
    for c in columns:
        if c not in df.columns:
            df[c] = ""
    return df[columns].copy()


def load_positions() -> pd.DataFrame:
    df = _read_csv(PAPER_POSITIONS_CSV, POSITION_COLUMNS)
    if df.empty:
        return df
    df["code"] = df["code"].astype(str).str.extract(r"(\d{6})", expand=False).fillna("").str.zfill(6)
    df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0).astype(int)
    df["cost_price"] = pd.to_numeric(df["cost_price"], errors="coerce").fillna(0.0)
    df = df[df["volume"] > 0]
    return df.reset_index(drop=True)


def save_positions(df: pd.DataFrame) -> None:
    out = df.copy() if df is not None else pd.DataFrame(columns=POSITION_COLUMNS)
    for c in POSITION_COLUMNS:
        if c not in out.columns:
            out[c] = ""
    out = out[POSITION_COLUMNS]
    out.to_csv(PAPER_POSITIONS_CSV, index=False, encoding="utf-8-sig")


def load_paper_trades() -> pd.DataFrame:
    df = _read_csv(PAPER_TRADES_CSV, TRADE_COLUMNS)
    if df.empty:
        return df
    df["code"] = df["code"].astype(str).str.extract(r"(\d{6})", expand=False).fillna("").str.zfill(6)
    for c in ["price", "volume", "amount"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df.sort_values("datetime", ascending=False).reset_index(drop=True)


def load_account_ledger() -> pd.DataFrame:
    df = _read_csv(PAPER_ACCOUNT_LEDGER_CSV, LEDGER_COLUMNS)
    if df.empty:
        return df
    for c in ["cash_before", "cash_change", "cash_after", "amount", "fee"]:
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0)
    return df.sort_values("datetime", ascending=True).reset_index(drop=True)


def _trade_cash_sign(row: pd.Series) -> int:
    action = str(row.get("action") or "")
    side = str(row.get("side") or "")
    if action in {"PAPER_BUY", "PAPER_ADD"} or "买" in side or "涔" in side:
        return -1
    if action in {"PAPER_SELL", "PAPER_CLEAR"} or "卖" in side or "鍗" in side:
        return 1
    return 0


def current_cash_balance(virtual_cash: float = 100000.0) -> float:
    ledger = load_account_ledger()
    if ledger is not None and not ledger.empty:
        return float(ledger.iloc[-1].get("cash_after") or 0)
    cash = max(_number(virtual_cash), 0.0)
    trades = load_paper_trades()
    if trades is not None and not trades.empty:
        ordered = trades.copy()
        ordered["datetime"] = pd.to_datetime(ordered["datetime"], errors="coerce")
        ordered = ordered.sort_values(["datetime", "id"], ascending=True, na_position="last")
        for _, row in ordered.iterrows():
            cash += _trade_cash_sign(row) * _number(row.get("amount"))
    return float(cash)


def _today_trade_count(code: str | None = None) -> int:
    trades = load_paper_trades()
    if trades is None or trades.empty:
        return 0
    today = datetime.now().strftime("%Y-%m-%d")
    x = trades[trades["date"].astype(str) == today].copy()
    if code:
        c = str(code).zfill(6)[-6:]
        x = x[x["code"].astype(str).str.zfill(6) == c]
    return int(len(x))


def _recent_trade_seconds(code: str) -> float | None:
    trades = load_paper_trades()
    if trades is None or trades.empty:
        return None
    c = str(code).zfill(6)[-6:]
    x = trades[trades["code"].astype(str).str.zfill(6) == c].copy()
    if x.empty:
        return None
    times = pd.to_datetime(x["datetime"], errors="coerce").dropna()
    if times.empty:
        return None
    return float((datetime.now() - times.max().to_pydatetime()).total_seconds())


def _append_ledger(event: str, cash_before: float, cash_change: float, code: str = "", action: str = "", amount: float = 0.0, fee: float = 0.0, note: str = "") -> None:
    ledger = load_account_ledger()
    row = {
        "datetime": _now(),
        "event": event,
        "cash_before": round(float(cash_before), 2),
        "cash_change": round(float(cash_change), 2),
        "cash_after": round(float(cash_before) + float(cash_change), 2),
        "code": str(code or ""),
        "action": str(action or ""),
        "amount": round(float(amount or 0), 2),
        "fee": round(float(fee or 0), 2),
        "note": str(note or ""),
    }
    ledger = pd.concat([ledger, pd.DataFrame([row])], ignore_index=True)
    ledger.to_csv(PAPER_ACCOUNT_LEDGER_CSV, index=False, encoding="utf-8-sig")


def ensure_account_ledger(virtual_cash: float = 100000.0) -> None:
    if PAPER_ACCOUNT_LEDGER_CSV.exists() and not load_account_ledger().empty:
        return
    # If old trades exist, start ledger from reconstructed current cash to stay compatible.
    cash = current_cash_balance(virtual_cash)
    _append_ledger("INIT", 0.0, cash, note="初始化或兼容旧虚拟盘记录")


def load_ai_logs() -> pd.DataFrame:
    df = _read_csv(AI_DECISION_LOG_CSV, LOG_COLUMNS)
    if df.empty:
        return df
    return df.sort_values("datetime", ascending=False).reset_index(drop=True)


def _number(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or pd.isna(value):
            return default
        return float(value)
    except Exception:
        return default


def _realized_pnl_by_code(trades: pd.DataFrame) -> dict[str, float]:
    """按移动平均成本重放交易，计算每只股票已经实现的收益。"""
    if trades is None or trades.empty:
        return {}

    ordered = trades.copy()
    ordered["datetime"] = pd.to_datetime(ordered["datetime"], errors="coerce")
    ordered = ordered.sort_values(["datetime", "id"], ascending=True, na_position="last")
    books: dict[str, dict[str, float]] = {}
    realized: dict[str, float] = {}

    for _, row in ordered.iterrows():
        code = str(row.get("code") or "").zfill(6)[-6:]
        if not code:
            continue
        price = _number(row.get("price"))
        volume = max(int(_number(row.get("volume"))), 0)
        if price <= 0 or volume <= 0:
            continue

        book = books.setdefault(code, {"volume": 0.0, "cost_price": 0.0})
        side = str(row.get("side") or "")
        action = str(row.get("action") or "")
        is_buy = side == "买入" or action in {"PAPER_BUY", "PAPER_ADD"}
        is_sell = side == "卖出" or action in {"PAPER_SELL", "PAPER_CLEAR"}

        if is_buy:
            old_volume = book["volume"]
            new_volume = old_volume + volume
            book["cost_price"] = (
                (book["cost_price"] * old_volume + price * volume) / new_volume
                if new_volume > 0 else price
            )
            book["volume"] = new_volume
        elif is_sell and book["volume"] > 0:
            sold = min(float(volume), book["volume"])
            realized[code] = realized.get(code, 0.0) + (price - book["cost_price"]) * sold
            book["volume"] -= sold
            if book["volume"] <= 0:
                book["volume"] = 0.0
                book["cost_price"] = 0.0

    return realized


def build_portfolio_snapshot(virtual_cash: float = 100000.0, offline_mode: bool = False) -> dict[str, Any]:
    """用当前行情计算持仓市值、仓位占比、浮盈浮亏和组合总收益。

    组合收益 = 已实现收益 + 当前持仓浮动收益；无需等到完全清仓。
    """
    initial_capital = max(_number(virtual_cash), 0.0)
    positions = load_positions()
    trades = load_paper_trades()
    cash_balance_now = current_cash_balance(initial_capital)
    realized_by_code = _realized_pnl_by_code(trades)
    realized_pnl = float(sum(realized_by_code.values()))

    if positions is None or positions.empty:
        empty = pd.DataFrame(columns=PORTFOLIO_COLUMNS)
        total_equity = cash_balance_now
        total_profit = total_equity - initial_capital
        return {
            "positions": empty,
            "initial_capital": initial_capital,
            "holding_count": 0,
            "holding_cost": 0.0,
            "holding_market_value": 0.0,
            "position_pct": 0.0,
            "unrealized_pnl": 0.0,
            "unrealized_return_pct": 0.0,
            "realized_pnl": realized_pnl,
            "total_profit": total_profit,
            "total_return_pct": (total_profit / initial_capital * 100) if initial_capital else 0.0,
            "total_equity": total_equity,
            "cash_balance": cash_balance_now,
            "quote_time": "",
            "quote_source": "离线模式" if offline_mode else "无持仓",
            "used_cache": bool(offline_mode),
            "offline_mode": bool(offline_mode),
            "today_trade_count": _today_trade_count(),
        }

    codes = positions["code"].astype(str).str.zfill(6).tolist()
    quote_map: dict[str, dict[str, Any]] = {}
    try:
        from data_provider import get_realtime_quotes

        quotes = get_realtime_quotes(codes, provider="local_cache" if offline_mode else None, module_name="paper_trader")
        if quotes is not None and not quotes.empty:
            for _, row in quotes.iterrows():
                code = str(row.get("code") or "").zfill(6)[-6:]
                quote_map[code] = row.to_dict()
    except Exception:
        quote_map = {}

    latest_trade_price: dict[str, float] = {}
    if trades is not None and not trades.empty:
        for _, row in trades.iterrows():
            code = str(row.get("code") or "").zfill(6)[-6:]
            price = _number(row.get("price"))
            if code and price > 0 and code not in latest_trade_price:
                latest_trade_price[code] = price
    latest_close_price: dict[str, float] = {}
    if offline_mode:
        try:
            from market_db import get_daily_bars
            for code in codes:
                bars = get_daily_bars(code)
                if bars is not None and not bars.empty:
                    latest_close_price[code] = _number(bars.iloc[-1].get("close"))
        except Exception:
            latest_close_price = {}

    rows: list[dict[str, Any]] = []
    holding_cost = 0.0
    holding_market_value = 0.0
    unrealized_pnl = 0.0
    quote_times: list[str] = []

    for _, pos in positions.iterrows():
        code = str(pos.get("code") or "").zfill(6)[-6:]
        volume = max(int(_number(pos.get("volume"))), 0)
        cost_price = _number(pos.get("cost_price"))
        quote = quote_map.get(code, {})
        live_price = _number(quote.get("price"))
        if live_price > 0:
            current_price = live_price
            price_source = "本地行情缓存" if offline_mode else "统一实时行情"
            quote_time = str(quote.get("update_time") or "")
        elif latest_trade_price.get(code, 0) > 0:
            current_price = latest_trade_price[code]
            price_source = "最近成交价"
            quote_time = ""
        elif latest_close_price.get(code, 0) > 0:
            current_price = latest_close_price[code]
            price_source = "最近收盘价"
            quote_time = ""
        else:
            current_price = cost_price
            price_source = "持仓成本兜底"
            quote_time = ""

        cost_value = cost_price * volume
        market_value = current_price * volume
        pnl = market_value - cost_value
        pnl_pct = (pnl / cost_value * 100) if cost_value else 0.0
        holding_cost += cost_value
        holding_market_value += market_value
        unrealized_pnl += pnl
        if quote_time:
            quote_times.append(quote_time)

        rows.append({
            "code": code,
            "name": str(pos.get("name") or quote.get("name") or code),
            "volume": volume,
            "cost_price": round(cost_price, 4),
            "current_price": round(current_price, 4),
            "cost_value": round(cost_value, 2),
            "market_value": round(market_value, 2),
            "position_pct": 0.0,
            "unrealized_pnl": round(pnl, 2),
            "unrealized_return_pct": round(pnl_pct, 3),
            "realized_pnl": round(realized_by_code.get(code, 0.0), 2),
            "cost_return_pct": round(pnl_pct, 3),
            "strategy_source": str(pos.get("strategy_id") or ""),
            "last_ai_reason": str(pos.get("last_ai_reason") or ""),
            "current_signal": str(pos.get("current_signal") or ""),
            "price_source": price_source,
            "quote_time": quote_time,
            "updated_at": str(pos.get("updated_at") or ""),
        })

    cash_balance = cash_balance_now
    total_equity = cash_balance + holding_market_value
    total_profit = total_equity - initial_capital
    position_pct = (holding_market_value / total_equity * 100) if total_equity > 0 else 0.0
    unrealized_return_pct = (unrealized_pnl / holding_cost * 100) if holding_cost else 0.0
    total_return_pct = (total_profit / initial_capital * 100) if initial_capital else 0.0

    for row in rows:
        row["position_pct"] = round(
            (row["market_value"] / total_equity * 100) if total_equity > 0 else 0.0,
            3,
        )

    detail = pd.DataFrame(rows, columns=PORTFOLIO_COLUMNS)
    return {
        "positions": detail,
        "initial_capital": initial_capital,
        "holding_count": len(detail),
        "holding_cost": holding_cost,
        "holding_market_value": holding_market_value,
        "position_pct": position_pct,
        "unrealized_pnl": unrealized_pnl,
        "unrealized_return_pct": unrealized_return_pct,
        "realized_pnl": realized_pnl,
        "total_profit": total_profit,
        "total_return_pct": total_return_pct,
        "total_equity": total_equity,
        "cash_balance": cash_balance,
        "quote_time": max(quote_times) if quote_times else "",
        "quote_source": "本地缓存/最近成交/最近收盘" if offline_mode else "统一实时行情",
        "used_cache": bool(offline_mode),
        "offline_mode": bool(offline_mode),
        "today_trade_count": _today_trade_count(),
    }


def get_position(code: str) -> dict[str, Any]:
    code = str(code).zfill(6)[-6:]
    df = load_positions()
    if df.empty or code not in set(df["code"]):
        return {"code": code, "holding": False, "volume": 0, "cost_price": None}
    r = df[df["code"] == code].iloc[0].to_dict()
    return {"code": code, "holding": True, "volume": int(r.get("volume") or 0), "cost_price": float(r.get("cost_price") or 0)}


def _round_lot(shares: float) -> int:
    return max(int(shares // 100) * 100, 0)


def _add_count_for_code(code: str) -> int:
    trades = load_paper_trades()
    if trades is None or trades.empty:
        return 0
    c = str(code).zfill(6)[-6:]
    x = trades[(trades["code"].astype(str).str.zfill(6) == c) & (trades["action"].astype(str) == "PAPER_ADD")]
    return int(len(x))


def default_risk_config(max_positions: int = 3) -> dict[str, Any]:
    return {
        "max_total_position_pct": 0.80,
        "max_single_stock_pct": 0.30,
        "max_positions": int(max_positions or 3),
        "max_add_times_per_stock": 2,
        "min_cash_reserve_pct": 0.05,
        "trade_cooldown_seconds": 300,
        "margin_mode": False,
    }


def check_account_risk(decision: dict[str, Any], market_state: dict[str, Any], virtual_cash: float = 100000.0, risk_config: dict[str, Any] | None = None) -> tuple[bool, str]:
    action = str(decision.get("action") or "")
    if action not in {"PAPER_BUY", "PAPER_ADD", "PAPER_SELL", "PAPER_CLEAR"}:
        return True, ""
    if action in {"PAPER_SELL", "PAPER_CLEAR"}:
        return True, ""

    cfg = default_risk_config()
    cfg.update(risk_config or {})
    code = str(decision.get("code") or market_state.get("code")).zfill(6)[-6:]
    price = _number(market_state.get("price"))
    if price <= 0:
        return False, "账户风控：价格无效"

    snapshot = build_portfolio_snapshot(virtual_cash)
    total_equity = max(_number(snapshot.get("total_equity")), 0.01)
    holding_value = _number(snapshot.get("holding_market_value"))
    holding_count = int(snapshot.get("holding_count") or 0)
    cash_balance = current_cash_balance(virtual_cash)
    pos = get_position(code)
    current_volume = int(pos.get("volume") or 0)
    current_value = current_volume * price

    if action == "PAPER_BUY" and current_volume <= 0 and holding_count >= int(cfg["max_positions"]):
        return False, f"账户风控：持仓数量已达上限 {cfg['max_positions']}"
    if action == "PAPER_ADD" and _add_count_for_code(code) >= int(cfg["max_add_times_per_stock"]):
        return False, f"账户风控：{code} 加仓次数已达上限 {cfg['max_add_times_per_stock']}"
    if _today_trade_count(code) > 0:
        return False, f"账户风控：{code} 今日已经发生过虚拟交易"
    recent_seconds = _recent_trade_seconds(code)
    cooldown = int(cfg.get("trade_cooldown_seconds") or 0)
    if recent_seconds is not None and cooldown > 0 and recent_seconds < cooldown:
        return False, f"账户风控：{code} 仍处于冷却期，剩余约 {int(cooldown - recent_seconds)} 秒"

    order = decision.get("order") or {}
    position_pct = float(order.get("position_pct") or 0)
    target_amount = max(0.0, _number(virtual_cash) * position_pct)
    projected_single = current_value + target_amount
    if projected_single / total_equity > float(cfg["max_single_stock_pct"]) + 1e-9:
        return False, f"账户风控：单票仓位将超过 {float(cfg['max_single_stock_pct']):.0%}"
    if (holding_value + target_amount) / total_equity > float(cfg["max_total_position_pct"]) + 1e-9:
        return False, f"账户风控：总仓位将超过 {float(cfg['max_total_position_pct']):.0%}"
    reserve = total_equity * float(cfg["min_cash_reserve_pct"])
    if not bool(cfg.get("margin_mode")) and cash_balance - target_amount < reserve and cash_balance < reserve + price * 100:
        return False, f"账户风控：现金低于保留线 {float(cfg['min_cash_reserve_pct']):.0%}"
    return True, ""


def _legacy_execute_paper_order(decision: dict[str, Any], market_state: dict[str, Any], virtual_cash: float = 100000.0, sync_trade_records: bool = False, risk_config: dict[str, Any] | None = None, fee_rate: float = 0.0003, margin_mode: bool = False) -> dict[str, Any]:
    """按审计后的决策执行虚拟盘。"""
    action = decision.get("action")
    if action not in {"PAPER_BUY", "PAPER_ADD", "PAPER_SELL", "PAPER_CLEAR"}:
        return {"executed": False, "message": "非交易动作，无需执行"}

    code = str(decision.get("code") or market_state.get("code")).zfill(6)[-6:]
    name = str(decision.get("name") or market_state.get("name") or code)
    strategy_id = str(decision.get("strategy_id") or market_state.get("strategy_id") or "")
    price = float(market_state.get("price") or 0)
    if price <= 0:
        return {"executed": False, "message": "当前价格无效，无法执行虚拟单"}

    order = decision.get("order") or {}
    position_pct = float(order.get("position_pct") or 0)

    pos_df = load_positions()
    current = get_position(code)
    current_volume = int(current.get("volume") or 0)
    current_cost = float(current.get("cost_price") or 0) if current.get("cost_price") is not None else 0.0

    side = ""
    action_type = ""
    volume = 0

    if action in {"PAPER_BUY", "PAPER_ADD"}:
        target_amount = float(virtual_cash) * position_pct
        volume = _round_lot(target_amount / price)
        if volume <= 0:
            return {"executed": False, "message": "虚拟买入金额不足100股，未执行"}
        side = "买入"
        action_type = "建仓" if current_volume <= 0 else "加仓"
        new_volume = current_volume + volume
        new_cost = (current_cost * current_volume + price * volume) / new_volume if new_volume > 0 else price

        if pos_df.empty or code not in set(pos_df["code"].astype(str).str.zfill(6)):
            new_row = {"code": code, "name": name, "volume": new_volume, "cost_price": round(new_cost, 4), "updated_at": _now()}
            pos_df = pd.concat([pos_df, pd.DataFrame([new_row])], ignore_index=True)
        else:
            idx = pos_df[pos_df["code"].astype(str).str.zfill(6) == code].index[0]
            pos_df.loc[idx, ["name", "volume", "cost_price", "updated_at"]] = [name, new_volume, round(new_cost, 4), _now()]
        save_positions(pos_df)

    elif action in {"PAPER_SELL", "PAPER_CLEAR"}:
        if current_volume <= 0:
            return {"executed": False, "message": "没有虚拟持仓，无法卖出"}
        if action == "PAPER_CLEAR":
            volume = current_volume
            action_type = "清仓"
        else:
            volume = _round_lot(current_volume * position_pct)
            if volume <= 0:
                volume = min(current_volume, 100)
            volume = min(volume, current_volume)
            action_type = "减仓"
        side = "卖出"
        new_volume = current_volume - volume
        if not pos_df.empty and code in set(pos_df["code"].astype(str).str.zfill(6)):
            idx = pos_df[pos_df["code"].astype(str).str.zfill(6) == code].index[0]
            if new_volume <= 0:
                pos_df = pos_df.drop(index=idx)
            else:
                pos_df.loc[idx, ["volume", "updated_at"]] = [new_volume, _now()]
            save_positions(pos_df)

    amount = round(price * volume, 2)
    reason_text = "；".join(map(str, decision.get("reason") or []))
    risk_text = "；".join(map(str, decision.get("risk") or []))
    plan_text = "；".join(map(str, decision.get("execution_plan") or []))
    invalid_text = "；".join(map(str, decision.get("invalid_if") or []))
    review_note = str(decision.get("review_note") or "")
    note_text = (
        "AI虚拟盘自动记录，不是真实交易。"
        + "AI理由：" + reason_text
        + "｜风险：" + risk_text
        + ("｜后续计划：" + plan_text if plan_text else "")
        + ("｜失效条件：" + invalid_text if invalid_text else "")
        + ("｜复盘备注：" + review_note if review_note else "")
    )
    row = {
        "id": uuid.uuid4().hex[:12],
        "datetime": _now(),
        "date": datetime.now().strftime("%Y-%m-%d"),
        "code": code,
        "name": name,
        "strategy_id": strategy_id,
        "action": action,
        "side": side,
        "action_type": action_type,
        "price": round(price, 4),
        "volume": int(volume),
        "amount": amount,
        "reason": reason_text,
        "risk": risk_text,
        "note": note_text,
    }
    trades = load_paper_trades()
    trades = pd.concat([trades, pd.DataFrame([row])], ignore_index=True)
    trades.to_csv(PAPER_TRADES_CSV, index=False, encoding="utf-8-sig")

    if sync_trade_records:
        try:
            from trade_journal import add_trade_record
            add_trade_record(
                datetime.now().date(), code, name, side, action_type, price, int(volume),
                reason=f"AI虚拟盘｜{strategy_id}｜" + row["reason"],
                note=note_text,
                position_status="已清仓" if action_type == "清仓" else "持仓中",
            )
        except Exception:
            pass

    return {"executed": True, "message": f"已执行虚拟{side}{action_type}：{code} {name} {volume}股 @ {price}", "trade": row}


def execute_paper_order(decision: dict[str, Any], market_state: dict[str, Any], virtual_cash: float = 100000.0, sync_trade_records: bool = False, risk_config: dict[str, Any] | None = None, fee_rate: float = 0.0003, margin_mode: bool = False) -> dict[str, Any]:
    """Execute a paper order with account cash, ledger, and risk checks."""
    ensure_account_ledger(virtual_cash)
    action = decision.get("action")
    if action not in {"PAPER_BUY", "PAPER_ADD", "PAPER_SELL", "PAPER_CLEAR"}:
        return {"executed": False, "message": "非交易动作，无需执行"}

    cfg = default_risk_config()
    cfg.update(risk_config or {})
    risk_config = cfg
    risk_config["margin_mode"] = bool(risk_config.get("margin_mode", margin_mode))
    code = str(decision.get("code") or market_state.get("code")).zfill(6)[-6:]
    name = str(decision.get("name") or market_state.get("name") or code)
    strategy_id = str(decision.get("strategy_id") or market_state.get("strategy_id") or "")
    price = float(market_state.get("price") or 0)
    if price <= 0:
        return {"executed": False, "message": "当前价格无效，无法执行虚拟单"}
    risk_ok, risk_msg = check_account_risk(decision, market_state, virtual_cash, risk_config)
    if not risk_ok:
        return {"executed": False, "message": risk_msg}

    order = decision.get("order") or {}
    position_pct = float(order.get("position_pct") or 0)
    fee_rate = max(float(fee_rate or 0), 0.0)
    pos_df = load_positions()
    current = get_position(code)
    current_volume = int(current.get("volume") or 0)
    current_cost = float(current.get("cost_price") or 0) if current.get("cost_price") is not None else 0.0
    reason_text = "；".join(map(str, decision.get("reason") or []))
    risk_text = "；".join(map(str, decision.get("risk") or []))
    plan_text = "；".join(map(str, decision.get("execution_plan") or []))
    invalid_text = "；".join(map(str, decision.get("invalid_if") or []))
    review_note = str(decision.get("review_note") or "")

    side = ""
    action_type = ""
    volume = 0
    fee = 0.0
    cash_before = current_cash_balance(virtual_cash)

    if action in {"PAPER_BUY", "PAPER_ADD"}:
        snapshot = build_portfolio_snapshot(virtual_cash)
        total_equity = max(_number(snapshot.get("total_equity")), 0.01)
        reserve = 0.0 if risk_config.get("margin_mode") else total_equity * float(risk_config.get("min_cash_reserve_pct", 0.0) or 0.0)
        spendable_cash = cash_before if risk_config.get("margin_mode") else max(0.0, cash_before - reserve)
        target_amount = float(virtual_cash) * position_pct
        max_affordable = spendable_cash / (price * (1 + fee_rate)) if price > 0 else 0
        volume = _round_lot(min(target_amount / price, max_affordable))
        if volume < 100:
            return {"executed": False, "message": "可用现金不足买入100股，未执行"}
        amount = round(price * volume, 2)
        fee = round(amount * fee_rate, 2)
        cash_need = amount + fee
        if not risk_config.get("margin_mode") and cash_before - cash_need < -0.01:
            return {"executed": False, "message": "现金不足，未执行，避免虚拟现金为负"}
        side = "买入"
        action_type = "建仓" if current_volume <= 0 else "加仓"
        new_volume = current_volume + volume
        new_cost = (current_cost * current_volume + price * volume) / new_volume if new_volume > 0 else price
        signal = str(decision.get("setup_type") or action)
        if pos_df.empty or code not in set(pos_df["code"].astype(str).str.zfill(6)):
            new_row = {
                "code": code, "name": name, "volume": new_volume, "cost_price": round(new_cost, 4),
                "strategy_id": strategy_id, "last_ai_reason": reason_text, "current_signal": signal, "updated_at": _now(),
            }
            pos_df = pd.concat([pos_df, pd.DataFrame([new_row])], ignore_index=True)
        else:
            idx = pos_df[pos_df["code"].astype(str).str.zfill(6) == code].index[0]
            pos_df.loc[idx, ["name", "volume", "cost_price", "strategy_id", "last_ai_reason", "current_signal", "updated_at"]] = [
                name, new_volume, round(new_cost, 4), strategy_id, reason_text, signal, _now()
            ]
        save_positions(pos_df)
        _append_ledger("TRADE", cash_before, -cash_need, code=code, action=action, amount=amount, fee=fee, note=action_type)

    elif action in {"PAPER_SELL", "PAPER_CLEAR"}:
        if current_volume <= 0:
            return {"executed": False, "message": "没有虚拟持仓，无法卖出"}
        if action == "PAPER_CLEAR":
            volume = current_volume
            action_type = "清仓"
        else:
            volume = _round_lot(current_volume * position_pct)
            if volume <= 0:
                volume = min(current_volume, 100)
            volume = min(volume, current_volume)
            action_type = "减仓"
        side = "卖出"
        amount = round(price * volume, 2)
        fee = round(amount * fee_rate, 2)
        new_volume = current_volume - volume
        if not pos_df.empty and code in set(pos_df["code"].astype(str).str.zfill(6)):
            idx = pos_df[pos_df["code"].astype(str).str.zfill(6) == code].index[0]
            if new_volume <= 0:
                pos_df = pos_df.drop(index=idx)
            else:
                pos_df.loc[idx, ["volume", "current_signal", "updated_at"]] = [new_volume, str(decision.get("setup_type") or action), _now()]
            save_positions(pos_df)
        _append_ledger("TRADE", cash_before, amount - fee, code=code, action=action, amount=amount, fee=fee, note=action_type)

    amount = round(price * volume, 2)
    note_text = (
        "AI虚拟盘自动记录，不是真实交易。"
        + "AI理由：" + reason_text
        + "｜风险：" + risk_text
        + ("｜后续计划：" + plan_text if plan_text else "")
        + ("｜失效条件：" + invalid_text if invalid_text else "")
        + ("｜复盘备注：" + review_note if review_note else "")
    )
    row = {
        "id": uuid.uuid4().hex[:12],
        "datetime": _now(),
        "date": datetime.now().strftime("%Y-%m-%d"),
        "code": code,
        "name": name,
        "strategy_id": strategy_id,
        "action": action,
        "side": side,
        "action_type": action_type,
        "price": round(price, 4),
        "volume": int(volume),
        "amount": amount,
        "reason": reason_text,
        "risk": risk_text,
        "note": note_text,
    }
    trades = load_paper_trades()
    trades = pd.concat([trades, pd.DataFrame([row])], ignore_index=True)
    trades.to_csv(PAPER_TRADES_CSV, index=False, encoding="utf-8-sig")

    if sync_trade_records:
        try:
            from trade_journal import add_trade_record
            add_trade_record(
                datetime.now().date(), code, name, side, action_type, price, int(volume),
                reason=f"AI虚拟盘｜{strategy_id}｜" + row["reason"],
                note=note_text,
                position_status="已清仓" if action_type == "清仓" else "持仓中",
            )
        except Exception:
            pass

    return {"executed": True, "message": f"已执行虚拟{side}{action_type}：{code} {name} {volume}股 @ {price}，手续费 {fee:.2f}", "trade": row}


def save_ai_decision_log(market_state: dict[str, Any], rule_signal: dict[str, Any], raw_ai_text: str, ai_decision: dict[str, Any], final_decision: dict[str, Any]) -> None:
    logs = load_ai_logs()
    row = {
        "id": uuid.uuid4().hex[:12],
        "datetime": _now(),
        "code": str(market_state.get("code") or "").zfill(6)[-6:],
        "name": market_state.get("name", ""),
        "strategy_id": market_state.get("strategy_id", ""),
        "raw_action": ai_decision.get("action") if isinstance(ai_decision, dict) else "",
        "final_action": final_decision.get("action") if isinstance(final_decision, dict) else "",
        "audit_status": final_decision.get("audit_status", ""),
        "rule_signal": json.dumps(rule_signal, ensure_ascii=False),
        "raw_ai_text": raw_ai_text,
        "final_decision": json.dumps(final_decision, ensure_ascii=False),
        "market_state": json.dumps(market_state, ensure_ascii=False),
    }
    logs = pd.concat([logs, pd.DataFrame([row])], ignore_index=True)
    logs.to_csv(AI_DECISION_LOG_CSV, index=False, encoding="utf-8-sig")


def export_paper_data(virtual_cash: float = 100000.0) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUTPUT_DIR / f"paper_trader_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    snapshot = build_portfolio_snapshot(virtual_cash)
    summary = pd.DataFrame([{
        "虚拟本金": snapshot["initial_capital"],
        "账户总权益": snapshot["total_equity"],
        "可用资金估算": snapshot["cash_balance"],
        "持仓总成本": snapshot["holding_cost"],
        "持仓总市值": snapshot["holding_market_value"],
        "总仓位占比(%)": snapshot["position_pct"],
        "浮盈浮亏": snapshot["unrealized_pnl"],
        "持仓收益率(%)": snapshot["unrealized_return_pct"],
        "已实现收益": snapshot["realized_pnl"],
        "总收益": snapshot["total_profit"],
        "总收益率(%)": snapshot["total_return_pct"],
        "行情时间": snapshot["quote_time"],
    }])
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        summary.to_excel(writer, index=False, sheet_name="账户收益总览")
        snapshot["positions"].to_excel(writer, index=False, sheet_name="持仓收益明细")
        load_positions().to_excel(writer, index=False, sheet_name="虚拟持仓原始")
        load_paper_trades().to_excel(writer, index=False, sheet_name="虚拟交易")
        load_account_ledger().to_excel(writer, index=False, sheet_name="现金流水")
        load_ai_logs().to_excel(writer, index=False, sheet_name="AI决策日志")
    return path
