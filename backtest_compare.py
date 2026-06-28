# -*- coding: utf-8 -*-
"""Strategy comparison and portfolio-level backtest helpers."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from backtester import (
    BacktestConfig,
    _conditions,
    _conditions_list,
    _hit_any,
    _lot_shares,
    _missing,
    calc_metrics,
    prepare_daily_indicators,
    run_single_stock_backtest,
)
from market_db import DB_PATH, get_daily_bars
from backtest_metrics import calc_trade_stats


COMPARE_METRICS = ["total_return", "excess_return", "max_drawdown", "win_rate", "trade_count"]
COMPARE_METRIC_LABELS = {
    "策略总收益率": "total_return",
    "超额收益率": "excess_return",
    "最大回撤": "max_drawdown",
    "胜率": "win_rate",
    "交易次数": "trade_count",
}
WARMUP_BARS = 60


def _load_daily(code: str, start_date, end_date, db_path: Path | str, data_source: str) -> pd.DataFrame:
    if data_source in {"external_ashare", "auto"} and Path(db_path) == Path(DB_PATH):
        from data_provider import get_daily_bars as provider_daily_bars
        return provider_daily_bars(code, start_date, end_date, provider=data_source, module_name="database_backtest")
    return get_daily_bars(code, start_date, end_date, db_path=db_path)


def _date_text(value: Any) -> str | None:
    if value is None or pd.isna(value):
        return None
    return pd.to_datetime(value).strftime("%Y-%m-%d")


def _period_metadata(
    cfg: BacktestConfig,
    database_df: pd.DataFrame | None,
    equity_df: pd.DataFrame | None,
    trades_df: pd.DataFrame | None,
) -> dict[str, Any]:
    database_start = None
    if database_df is not None and not database_df.empty and "date" in database_df.columns:
        database_start = _date_text(pd.to_datetime(database_df["date"], errors="coerce").min())
    effective_start = None
    if equity_df is not None and not equity_df.empty and "date" in equity_df.columns:
        effective_start = _date_text(pd.to_datetime(equity_df["date"], errors="coerce").min())
    first_trade = last_trade = None
    if trades_df is not None and not trades_df.empty and "datetime" in trades_df.columns:
        trade_dates = pd.to_datetime(trades_df["datetime"], errors="coerce").dropna()
        if not trade_dates.empty:
            first_trade = _date_text(trade_dates.min())
            last_trade = _date_text(trade_dates.max())
    requested_start = _date_text(cfg.start_date)
    requested_end = _date_text(cfg.end_date)
    return {
        "requested_start_date": requested_start,
        "requested_end_date": requested_end,
        "database_start_date": database_start,
        "effective_start_date": effective_start,
        "first_trade_date": first_trade,
        "last_trade_date": last_trade,
        "warmup_bars": WARMUP_BARS,
        "history_warning": bool(requested_start and database_start and requested_start < database_start),
    }


def run_backtest_grid(
    codes: list[str],
    names: dict[str, str],
    strategies: dict[str, dict[str, Any]],
    cfg: BacktestConfig,
    db_path: Path | str = DB_PATH,
    data_source: str = "local_db",
    progress_callback=None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    metrics_rows: list[dict[str, Any]] = []
    trade_rows: list[pd.DataFrame] = []
    database_frames: dict[str, pd.DataFrame] = {}
    total_jobs = max(1, len(strategies) * len(codes))
    completed = 0
    for sid, strategy in strategies.items():
        sname = str(strategy.get("strategy_name") or sid)
        for code in codes:
            if code not in database_frames:
                database_frames[code] = _load_daily(code, None, cfg.end_date, db_path, data_source)
            try:
                res = run_single_stock_backtest(code, names.get(code, code), strategy, cfg, db_path=db_path, data_source=data_source)
            except Exception as exc:
                res = {"error": str(exc)}
            if res.get("error"):
                metrics_rows.append({"strategy_id": sid, "strategy_name": sname, "code": code, "name": names.get(code, code), "error": res.get("error")})
                completed += 1
                if progress_callback:
                    progress_callback(completed, total_jobs, code, res)
                continue
            row = dict(res.get("metrics") or {})
            row.update(_period_metadata(cfg, database_frames.get(code), res.get("equity"), res.get("trades")))
            row.update({"strategy_id": sid, "strategy_name": sname, "code": code, "name": names.get(code, code)})
            metrics_rows.append(row)
            trades = res.get("trades")
            if trades is not None and not trades.empty:
                t = trades.copy()
                t["strategy_id"] = sid
                t["strategy_name"] = sname
                trade_rows.append(t)
            completed += 1
            if progress_callback:
                progress_callback(completed, total_jobs, code, res)
    metrics_df = pd.DataFrame(metrics_rows)
    trades_df = pd.concat(trade_rows, ignore_index=True) if trade_rows else pd.DataFrame()
    return metrics_df, trades_df


def comparison_matrix(metrics_df: pd.DataFrame, metric: str) -> pd.DataFrame:
    if metrics_df is None or metrics_df.empty or metric not in metrics_df.columns:
        return pd.DataFrame()
    x = metrics_df.copy()
    x["stock"] = x["code"].astype(str).str.zfill(6) + " " + x.get("name", "").astype(str)
    x["strategy"] = x["strategy_name"].fillna(x["strategy_id"]).astype(str)
    mat = x.pivot_table(index="stock", columns="strategy", values=metric, aggfunc="mean")
    return mat.reset_index()


def run_batched_backtest_grid(
    codes: list[str], names: dict[str, str], strategies: dict[str, dict[str, Any]], cfg: BacktestConfig,
    *, batch_size: int = 50, data_source: str = "local_db", db_path: Path | str = DB_PATH,
    progress_callback=None,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    """Run independent batches, persist each partial result, and continue after per-stock failures."""
    from task_manager import complete_task, create_task, save_backtest_exports, update_task
    batch_size = max(1, int(batch_size))
    task = create_task("backtest", len(codes) * max(1, len(strategies)), f"股票池回测（{len(codes)}只）",
                       {"batch_size": batch_size, "data_source": data_source})
    metrics_parts: list[pd.DataFrame] = []
    trade_parts: list[pd.DataFrame] = []
    processed_jobs = success = failed = 0
    for offset in range(0, len(codes), batch_size):
        batch = codes[offset:offset + batch_size]
        try:
            m, t = run_backtest_grid(batch, names, strategies, cfg, db_path=db_path, data_source=data_source)
            metrics_parts.append(m)
            if not t.empty: trade_parts.append(t)
            batch_failed = int(m.get("error", pd.Series(dtype=object)).notna().sum()) if not m.empty and "error" in m else 0
            jobs = len(batch) * max(1, len(strategies))
            processed_jobs += jobs
            failed += batch_failed
            success += max(0, jobs - batch_failed)
        except Exception as exc:
            jobs = len(batch) * max(1, len(strategies))
            processed_jobs += jobs
            failed += jobs
            task.setdefault("failures", []).append({"batch": f"{offset + 1}-{offset + len(batch)}", "error": str(exc)})
        metrics = pd.concat(metrics_parts, ignore_index=True) if metrics_parts else pd.DataFrame()
        trades = pd.concat(trade_parts, ignore_index=True) if trade_parts else pd.DataFrame()
        matrix = comparison_matrix(metrics, "total_return")
        save_backtest_exports(task["task_id"], metrics, matrix, trades, pd.DataFrame())
        task = update_task(task, processed=processed_jobs, success=success, failed=failed,
                           current_batch=f"{offset + 1}-{min(offset + batch_size, len(codes))} / {len(codes)}")
        if progress_callback: progress_callback(task)
    task = complete_task(task)
    if progress_callback: progress_callback(task)
    return (pd.concat(metrics_parts, ignore_index=True) if metrics_parts else pd.DataFrame(),
            pd.concat(trade_parts, ignore_index=True) if trade_parts else pd.DataFrame(), task)


def _signal_for_row(row: pd.Series, prev: pd.Series | None, position: dict[str, Any] | None, cfg: BacktestConfig, strategy: dict[str, Any]) -> dict[str, Any] | None:
    shares = int((position or {}).get("shares", 0) or 0)
    add_times = int((position or {}).get("add_times", 0) or 0)
    conds = _conditions(row, prev, shares, add_times, cfg, strategy)
    close = float(row.get("close") or 0)
    cost = float((position or {}).get("cost", 0) or 0)
    if shares > 0 and cost > 0:
        conds["profit_position"] = close > cost

    force_clear = _hit_any(_conditions_list(((strategy.get("hard_risk_rules") or {}).get("force_clear") or {})), conds)
    clear_hit = _hit_any(_conditions_list(strategy.get("clear_rules") or {}), conds)
    if shares > 0 and (force_clear or clear_hit):
        return {"action": "CLEAR", "priority": 100, "score": 100, "reason": ";".join(force_clear or clear_hit)}

    reduce_hit = _hit_any(_conditions_list(((strategy.get("sell_rules") or {}).get("reduce") or {})), conds)
    if shares > 0 and reduce_hit:
        return {"action": "SELL", "priority": 80, "score": 80, "reason": ";".join(reduce_hit)}

    add_required = _conditions_list((strategy.get("add_rules") or {}).get("required") or [])
    add_forbidden = _conditions_list({"required_any": (strategy.get("add_rules") or {}).get("forbidden") or []})
    if shares > 0 and add_required and not _missing(add_required, conds) and not _hit_any(add_forbidden, conds):
        return {"action": "ADD", "priority": 60, "score": len(add_required), "reason": ";".join(add_required)}

    buy_cfg = strategy.get("buy_rules") or {}
    buy_conditions = list(buy_cfg.get("conditions") or [])
    forbidden = list(buy_cfg.get("forbidden") or []) + _conditions_list(((strategy.get("hard_risk_rules") or {}).get("forbid_buy") or {}))
    hit = _hit_any(buy_conditions, conds)
    forbid_hit = _hit_any(forbidden, conds)
    min_count = int(buy_cfg.get("required_min_count", 5))
    if shares <= 0 and len(hit) >= min_count and not forbid_hit:
        return {"action": "BUY", "priority": 40, "score": len(hit), "reason": ";".join(hit)}
    return None


def run_portfolio_backtest(
    codes: list[str],
    names: dict[str, str],
    strategy: dict[str, Any],
    cfg: BacktestConfig,
    max_positions: int = 5,
    max_single_stock_pct: float = 0.20,
    db_path: Path | str = DB_PATH,
    data_source: str = "local_db",
) -> dict[str, Any]:
    frames: dict[str, pd.DataFrame] = {}
    database_frames: dict[str, pd.DataFrame] = {}
    requested_start = pd.to_datetime(cfg.start_date)
    for code in codes:
        full_df = _load_daily(code, None, cfg.end_date, db_path, data_source)
        database_frames[code] = full_df
        if full_df is None or full_df.empty:
            continue
        bar_dates = pd.to_datetime(full_df["date"], errors="coerce")
        df = full_df.loc[bar_dates >= requested_start].copy()
        if df is None or df.empty or len(df) < 80:
            continue
        x = prepare_daily_indicators(df, strategy).reset_index(drop=True)
        x = x.iloc[WARMUP_BARS:].copy()
        if not x.empty:
            x["date_key"] = pd.to_datetime(x["date"]).dt.strftime("%Y-%m-%d")
            frames[code] = x
    if not frames:
        return {"error": "没有足够数据用于组合回测"}

    cash = float(cfg.initial_cash)
    positions: dict[str, dict[str, Any]] = {}
    pending: list[dict[str, Any]] = []
    trades: list[dict[str, Any]] = []
    equity_rows: list[dict[str, Any]] = []
    last_close_by_code: dict[str, float] = {}
    buy_pct = float(((strategy.get("buy_rules") or {}).get("order") or {}).get("position_pct", cfg.buy_position_pct))
    add_pct = float(((strategy.get("add_rules") or {}).get("order") or {}).get("position_pct", cfg.add_position_pct))
    reduce_pct = float((((strategy.get("sell_rules") or {}).get("reduce") or {}).get("order") or {}).get("position_pct", cfg.reduce_position_pct))
    max_single_stock_pct = max(0.01, min(1.0, float(max_single_stock_pct)))

    all_dates = sorted(set().union(*[set(f["date_key"]) for f in frames.values()]))
    for date_key in all_dates:
        # Execute yesterday signals at today's open. Risk exits first, then adds/buys by score.
        today_orders = sorted(pending, key=lambda o: (o.get("priority", 0), o.get("score", 0)), reverse=True)
        pending = []
        for order in today_orders:
            code = order["code"]
            frame = frames.get(code)
            if frame is None:
                continue
            row_match = frame[frame["date_key"] == date_key]
            if row_match.empty:
                pending.append(order)
                continue
            row = row_match.iloc[0]
            exec_price = float(row.get("open") or 0)
            if exec_price <= 0:
                continue
            action = order["action"]
            pos = positions.get(code)
            if action == "BUY":
                if pos or len(positions) >= max_positions:
                    continue
                amount = min(cfg.initial_cash * buy_pct, cfg.initial_cash * max_single_stock_pct, cash)
                qty = _lot_shares(amount, exec_price * (1 + cfg.slippage_pct), cfg.lot_size)
                if qty <= 0:
                    continue
                price = exec_price * (1 + cfg.slippage_pct)
                fee = qty * price * cfg.fee_rate
                if qty * price + fee > cash:
                    continue
                cash -= qty * price + fee
                positions[code] = {"shares": qty, "cost": price, "add_times": 0, "last_valuation_price": price}
                trades.append({"datetime": date_key, "signal_date": order.get("signal_date"), "trade_date": date_key, "code": code, "name": names.get(code, code), "action": "BUY", "price": price, "shares": qty, "cash_after": cash, "position_after": qty, "reason": order.get("reason", "")})
            elif action == "ADD" and pos:
                current_value = int(pos["shares"]) * exec_price
                allowed = max(0.0, cfg.initial_cash * max_single_stock_pct - current_value)
                amount = min(cfg.initial_cash * add_pct, allowed, cash)
                qty = _lot_shares(amount, exec_price * (1 + cfg.slippage_pct), cfg.lot_size)
                if qty <= 0:
                    continue
                price = exec_price * (1 + cfg.slippage_pct)
                fee = qty * price * cfg.fee_rate
                if qty * price + fee > cash:
                    continue
                old_value = int(pos["shares"]) * float(pos["cost"])
                cash -= qty * price + fee
                pos["shares"] = int(pos["shares"]) + qty
                pos["cost"] = (old_value + qty * price) / int(pos["shares"])
                pos["add_times"] = int(pos.get("add_times", 0)) + 1
                trades.append({"datetime": date_key, "signal_date": order.get("signal_date"), "trade_date": date_key, "code": code, "name": names.get(code, code), "action": "ADD", "price": price, "shares": qty, "cash_after": cash, "position_after": int(pos["shares"]), "reason": order.get("reason", "")})
            elif action in {"SELL", "CLEAR"} and pos:
                if action == "CLEAR":
                    qty = int(pos["shares"])
                else:
                    qty = int(int(pos["shares"]) * reduce_pct // cfg.lot_size * cfg.lot_size)
                    qty = max(cfg.lot_size, qty) if int(pos["shares"]) >= cfg.lot_size else int(pos["shares"])
                    qty = min(qty, int(pos["shares"]))
                if qty <= 0:
                    continue
                price = exec_price * (1 - cfg.slippage_pct)
                fee = qty * price * cfg.fee_rate
                cash += qty * price - fee
                pos["shares"] = int(pos["shares"]) - qty
                if int(pos["shares"]) <= 0:
                    positions.pop(code, None)
                    after = 0
                else:
                    after = int(pos["shares"])
                trades.append({"datetime": date_key, "signal_date": order.get("signal_date"), "trade_date": date_key, "code": code, "name": names.get(code, code), "action": action, "price": price, "shares": qty, "cash_after": cash, "position_after": after, "reason": order.get("reason", "")})

        # 只用当天真实 K 线更新收盘价缓存；缓存仅用于估值，不参与信号生成和成交。
        for code, frame in frames.items():
            row_match = frame[frame["date_key"] == date_key]
            if not row_match.empty:
                close = pd.to_numeric(pd.Series([row_match.iloc[0].get("close")]), errors="coerce").iloc[0]
                if pd.notna(close) and float(close) > 0:
                    last_close_by_code[code] = float(close)

        market_value = 0.0
        used_ffill_count = 0
        missing_price_count = 0
        valuation_sources: list[str] = []
        valuation_warnings: list[str] = []
        for code, pos in positions.items():
            frame = frames.get(code)
            row_match = frame[frame["date_key"] == date_key] if frame is not None else pd.DataFrame()
            close = None
            if not row_match.empty:
                close_value = pd.to_numeric(pd.Series([row_match.iloc[0].get("close")]), errors="coerce").iloc[0]
                if pd.notna(close_value) and float(close_value) > 0:
                    close = float(close_value)
            if close is not None:
                valuation_price = close
                source = "close"
            elif code in last_close_by_code:
                valuation_price = last_close_by_code[code]
                source = "ffill_close"
                used_ffill_count += 1
            else:
                # 极端脏数据场景下保留上次估值/成交成本，绝不把持仓市值归零。
                valuation_price = float(pos.get("last_valuation_price") or pos.get("cost") or 0)
                source = "missing"
                missing_price_count += 1
                valuation_warnings.append(f"{code} 无可用收盘价，沿用上一估值")
            pos["last_valuation_price"] = valuation_price
            market_value += int(pos["shares"]) * valuation_price
            valuation_sources.append(source)
        if "missing" in valuation_sources:
            price_source = "missing"
        elif "ffill_close" in valuation_sources:
            price_source = "ffill_close"
        else:
            price_source = "close"
        day_trade_count = sum(str(t.get("trade_date")) == date_key for t in trades)
        equity_rows.append({
            "date": pd.to_datetime(date_key),
            "equity": cash + market_value,
            "total_equity": cash + market_value,
            "cash": cash,
            "position_value": market_value,
            "shares": sum(int(p["shares"]) for p in positions.values()),
            "holding_count": len(positions),
            "trade_count": day_trade_count,
            "signal_count": 0,
            "used_ffill_count": used_ffill_count,
            "missing_price_count": missing_price_count,
            "price_source": price_source,
            "valuation_warning": "; ".join(valuation_warnings),
        })

        # Generate next-day signals from today's close.
        for code, frame in frames.items():
            idx_list = frame.index[frame["date_key"] == date_key].tolist()
            if not idx_list:
                continue
            idx = idx_list[0]
            loc = frame.index.get_loc(idx)
            prev = frame.iloc[loc - 1] if loc > 0 else None
            sig = _signal_for_row(frame.loc[idx], prev, positions.get(code), cfg, strategy)
            if sig:
                sig.update({"code": code, "signal_date": date_key})
                pending.append(sig)
                equity_rows[-1]["signal_count"] += 1

    equity_df = pd.DataFrame(equity_rows)
    if not equity_df.empty:
        equity_df["daily_return"] = equity_df["total_equity"].pct_change().fillna(0.0)
        equity_df["drawdown"] = equity_df["total_equity"] / equity_df["total_equity"].cummax() - 1.0
        equity_df["is_flat"] = equity_df["total_equity"].diff().abs().fillna(0) <= max(float(cfg.initial_cash) * 1e-7, 0.01)
        equity_df["flat_reason"] = ""
        equity_df.loc[equity_df["is_flat"] & (equity_df["holding_count"] == 0) & (equity_df["signal_count"] == 0), "flat_reason"] = "空仓且无交易信号"
        equity_df.loc[equity_df["is_flat"] & (equity_df["holding_count"] > 0), "flat_reason"] = "持仓但价格无变化"
        equity_df.loc[equity_df["used_ffill_count"] > 0, "flat_reason"] = equity_df.loc[equity_df["used_ffill_count"] > 0, "flat_reason"].replace("", "数据缺失使用前收盘估值")
    trade_columns = ["datetime", "signal_date", "trade_date", "code", "name", "action", "price", "shares", "cash_after", "position_after", "reason"]
    trades_df = pd.DataFrame(trades, columns=trade_columns)
    final_value = float(equity_df["equity"].iloc[-1]) if not equity_df.empty else cfg.initial_cash
    benchmark_returns: list[float] = []
    for frame in frames.values():
        opens = pd.to_numeric(frame["open"], errors="coerce")
        closes = pd.to_numeric(frame["close"], errors="coerce")
        valid_opens = frame.loc[opens.notna() & (opens > 0)]
        valid_closes = frame.loc[closes.notna() & (closes > 0)]
        if valid_opens.empty or valid_closes.empty:
            continue
        first_open = float(valid_opens.iloc[0]["open"])
        last_close = float(valid_closes.iloc[-1]["close"])
        benchmark_returns.append(last_close / first_open - 1)
    portfolio_buy_hold_return = float(sum(benchmark_returns) / len(benchmark_returns)) if benchmark_returns else 0.0

    metrics = calc_metrics(
        equity_df,
        trades_df,
        cfg.initial_cash,
        final_value,
        buy_hold_return=portfolio_buy_hold_return,
    )
    trade_stats = calc_trade_stats(trades_df)
    for key in ["avg_trade_return", "profit_factor", "win_rate", "avg_holding_days"]:
        value = trade_stats.get(key)
        metrics[key] = None if value is None else round(float(value), 4 if key != "avg_holding_days" else 2)
    metrics["unmatched_trades_count"] = int(trade_stats.get("unmatched_trades_count", 0))
    metrics["portfolio_buy_hold_return"] = round(portfolio_buy_hold_return, 4)

    database_nonempty = [df for df in database_frames.values() if df is not None and not df.empty]
    combined_database = pd.concat(database_nonempty, ignore_index=True) if database_nonempty else pd.DataFrame()
    period = _period_metadata(cfg, combined_database, equity_df, trades_df)
    per_code_starts = [
        _date_text(pd.to_datetime(df["date"], errors="coerce").min())
        for df in database_nonempty
    ]
    period["history_warning"] = any(start and period["requested_start_date"] and period["requested_start_date"] < start for start in per_code_starts)
    metrics.update(period)
    return {
        "equity": equity_df,
        "trades": trades_df,
        "metrics": metrics,
        "portfolio_buy_hold_return": portfolio_buy_hold_return,
        "period": period,
    }
