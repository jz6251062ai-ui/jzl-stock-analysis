# -*- coding: utf-8 -*-
"""全市场候选池生成器。"""
from __future__ import annotations
from datetime import datetime
from pathlib import Path
from typing import Iterable, Callable, Any
import pandas as pd
from market_db import DB_PATH, get_daily_bars, get_universe_from_db, get_conn, init_db
from scoring_engine import score_stock_daily
from strategy_loader import load_strategy

SCORING_STRATEGY_ID = "jzl_stock_scoring_v1"
TRADE_STRATEGY_ID = "jzl_wave_core_v1"

def init_candidate_table(db_path: Path | str = DB_PATH) -> None:
    init_db(db_path)
    with get_conn(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS candidate_scores (
                snapshot_id TEXT, created_at TEXT, code TEXT, name TEXT, date TEXT,
                score REAL, candidate_level TEXT, setup_type TEXT, close REAL, amount_yi REAL,
                amount_source TEXT, stale INTEGER, stale_days INTEGER, latest_bar_date TEXT,
                ret20_pct REAL, ret60_pct REAL, distance_ma5_pct REAL, volume_ratio REAL,
                matched_conditions TEXT, failed_filters TEXT, risk_flags TEXT, reason TEXT,
                PRIMARY KEY(snapshot_id, code)
            )
        """)
        existing = {r[1] for r in conn.execute("PRAGMA table_info(candidate_scores)").fetchall()}
        for col, ddl in {
            "amount_source": "TEXT",
            "stale": "INTEGER",
            "stale_days": "INTEGER",
            "latest_bar_date": "TEXT",
        }.items():
            if col not in existing:
                conn.execute(f"ALTER TABLE candidate_scores ADD COLUMN {col} {ddl}")
        conn.commit()

def save_candidate_scores(df: pd.DataFrame, db_path: Path | str = DB_PATH) -> str:
    init_candidate_table(db_path)
    if df is None or df.empty: return ""
    snapshot_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rows = []
    for r in df.itertuples(index=False):
        rows.append((snapshot_id, created_at, str(r.code).zfill(6), str(r.name), str(getattr(r, 'date', '')), float(getattr(r, 'score', 0) or 0), str(getattr(r, 'candidate_level', '')), str(getattr(r, 'setup_type', '')), float(getattr(r, 'close', 0) or 0), float(getattr(r, 'amount_yi', 0) or 0), str(getattr(r, 'amount_source', 'missing') or 'missing'), int(bool(getattr(r, 'stale', False))), int(getattr(r, 'stale_days', 0) or 0), str(getattr(r, 'latest_bar_date', '') or getattr(r, 'date', '') or ''), float(getattr(r, 'ret20_pct', 0) or 0), float(getattr(r, 'ret60_pct', 0) or 0), float(getattr(r, 'distance_ma5_pct', 0) or 0), float(getattr(r, 'volume_ratio', 0) or 0), str(getattr(r, 'matched_conditions', '')), str(getattr(r, 'failed_filters', '')), str(getattr(r, 'risk_flags', '')), str(getattr(r, 'reason', ''))))
    with get_conn(db_path) as conn:
        conn.executemany("""
            INSERT OR REPLACE INTO candidate_scores(snapshot_id, created_at, code, name, date, score, candidate_level, setup_type, close, amount_yi, amount_source, stale, stale_days, latest_bar_date, ret20_pct, ret60_pct, distance_ma5_pct, volume_ratio, matched_conditions, failed_filters, risk_flags, reason)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, rows)
        conn.commit()
    return snapshot_id

def load_latest_candidate_scores(db_path: Path | str = DB_PATH) -> pd.DataFrame:
    init_candidate_table(db_path)
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT MAX(snapshot_id) FROM candidate_scores").fetchone()
        if not row or not row[0]: return pd.DataFrame()
        return pd.read_sql_query("SELECT * FROM candidate_scores WHERE snapshot_id=? ORDER BY score DESC", conn, params=[row[0]])

def run_stock_scoring(codes: Iterable[str] | None = None, scoring_strategy_id: str = SCORING_STRATEGY_ID, trade_strategy_id: str = TRADE_STRATEGY_ID, start_date: str = "2021-01-01", end_date: str | None = None, progress_callback: Callable[[int, int, str], None] | None = None, db_path: Path | str = DB_PATH) -> pd.DataFrame:
    universe = get_universe_from_db(db_path)
    if universe.empty: return pd.DataFrame()
    mapping = {str(r.code).zfill(6): str(r.name) for r in universe.itertuples(index=False)}
    code_list = list(mapping.keys()) if codes is None else [str(c).zfill(6)[-6:] for c in codes]
    scoring = load_strategy(scoring_strategy_id)
    trade_strategy = load_strategy(trade_strategy_id)
    rows: list[dict[str, Any]] = []
    daily_items: list[tuple[str, pd.DataFrame | None, Exception | None]] = []
    latest_dates = []
    for code in code_list:
        try:
            df = get_daily_bars(code, start_date, end_date, db_path=db_path)
            daily_items.append((code, df, None))
            if df is not None and not df.empty and "date" in df.columns:
                latest_dates.append(pd.to_datetime(df["date"], errors="coerce").max())
        except Exception as exc:
            daily_items.append((code, None, exc))
    latest_dates = [d for d in latest_dates if pd.notna(d)]
    benchmark_date = max(latest_dates) if latest_dates else None
    for i, (code, df, error) in enumerate(daily_items, start=1):
        if progress_callback: progress_callback(i, len(code_list), code)
        try:
            if error is not None:
                raise error
            rows.append(score_stock_daily(code, mapping.get(code, code), df, scoring, trade_strategy, benchmark_date=benchmark_date))
        except Exception as exc:
            rows.append({"code": code, "name": mapping.get(code, code), "date": "", "score": 0, "candidate_level": "reject", "setup_type": "error", "close": 0, "amount_yi": 0, "amount_source": "missing", "stale": False, "stale_days": 0, "latest_bar_date": "", "reason": str(exc)})
    out = pd.DataFrame(rows)
    if not out.empty:
        if "amount_yi" not in out.columns: out["amount_yi"] = 0
        if "amount_source" not in out.columns: out["amount_source"] = "missing"
        if "stale" not in out.columns: out["stale"] = False
        if "stale_days" not in out.columns: out["stale_days"] = 0
        if "latest_bar_date" not in out.columns: out["latest_bar_date"] = out.get("date", "")
        out = out.sort_values(["score", "amount_yi"], ascending=[False, False]).reset_index(drop=True)
    return out
