# -*- coding: utf-8 -*-
"""Build a resumable, external read-only A-share research database with AkShare."""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import logging
import re
import sqlite3
import sys
import time
import traceback as traceback_module
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

import pandas as pd

ROOT = Path(__file__).resolve().parent
DEFAULT_DB = ROOT / "data" / "external" / "ashare.sqlite"
LOG_PATH = ROOT / "logs" / "ashare_build.log"
TASK_DIR = ROOT / "exports" / "tasks"
SOURCE = "akshare"


def normalize_code(value) -> str | None:
    """Normalise 000001.SZ/SH600000/sz000001 to a six-digit code."""
    text = str(value or "").strip()
    matches = re.findall(r"(?<!\d)(\d{6})(?!\d)", text)
    if not matches:
        compact = re.sub(r"\D", "", text)
        if len(compact) >= 6:
            matches = [compact[-6:]]
    return matches[0] if matches else None


def market_of(code: str) -> str:
    if code.startswith("6"):
        return "SH"
    if code.startswith(("0", "3")):
        return "SZ"
    if code.startswith(("8", "4", "9")):
        return "BJ"
    return "UNKNOWN"


def setup_logging() -> logging.Logger:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("ashare_builder")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    file_handler = logging.FileHandler(LOG_PATH, encoding="utf-8")
    file_handler.setFormatter(formatter)
    logger.addHandler(console)
    logger.addHandler(file_handler)
    return logger


def install_default_request_timeout(seconds: float) -> None:
    """AkShare endpoints do not all specify timeouts; prevent one request hanging the whole build."""
    import requests
    original = requests.sessions.Session.request
    if getattr(original, "_jzl_timeout_wrapped", False):
        return

    def request_with_timeout(self, method, url, **kwargs):
        kwargs.setdefault("timeout", float(seconds))
        return original(self, method, url, **kwargs)

    request_with_timeout._jzl_timeout_wrapped = True
    requests.sessions.Session.request = request_with_timeout


def install_fast_akshare_pagination(ak, logger: logging.Logger, workers: int = 6) -> None:
    """Keep calling AkShare's public spot function, but fetch its independent pages concurrently."""
    targets = [ak.stock_zh_a_spot_em, ak.stock_board_industry_name_em,
               ak.stock_board_concept_name_em, ak.stock_board_industry_cons_em,
               ak.stock_board_concept_cons_em]
    originals = [f.__globals__.get("fetch_paginated_data") for f in targets]
    if any(getattr(x, "_jzl_concurrent", False) for x in originals if x):
        return

    def concurrent_fetch(url: str, base_params: dict, timeout: int = 15):
        import math
        import requests

        def one(page: int):
            params = dict(base_params, pn=str(page))
            last = None
            nodes = ["17", "29", "79", "82", "88", "92"]
            for attempt in range(12):
                try:
                    candidate_url = re.sub(r"//\d+\.push2", f"//{nodes[attempt % len(nodes)]}.push2", url)
                    response = requests.get(candidate_url, params=params, timeout=min(float(timeout), 12.0))
                    response.raise_for_status()
                    payload = response.json()
                    data = payload.get("data") or {}
                    diff = data.get("diff") or []
                    if not diff:
                        raise RuntimeError(f"第{page}页为空")
                    return page, diff, int(data.get("total") or 0)
                except Exception as exc:
                    last = exc
                    time.sleep(min(3.0, 0.5 + attempt * 0.25))
            raise last or RuntimeError(f"第{page}页失败")

        _, first, total = one(1)
        per_page = max(1, len(first))
        pages = max(1, math.ceil(total / per_page))
        results: dict[int, list] = {1: first}
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
            futures = {pool.submit(one, page): page for page in range(2, pages + 1)}
            for completed, future in enumerate(concurrent.futures.as_completed(futures), start=1):
                page, rows, _ = future.result()
                results[page] = rows
                if completed % 10 == 0 or completed == pages - 1:
                    logger.info("全市场名录分页 %s/%s", completed + 1, pages)
        frames = [pd.DataFrame(results[p]) for p in sorted(results)]
        out = pd.concat(frames, ignore_index=True)
        out["f3"] = pd.to_numeric(out.get("f3"), errors="coerce")
        out.sort_values(by="f3", ascending=False, inplace=True, ignore_index=True)
        out.reset_index(inplace=True)
        out["index"] = out["index"].astype(int) + 1
        return out

    concurrent_fetch._jzl_concurrent = True
    for function in targets:
        if "fetch_paginated_data" in function.__globals__:
            function.__globals__["fetch_paginated_data"] = concurrent_fetch


def connect_db(path: Path | str) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=60)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=60000")
    create_schema(conn)
    return conn


def create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS stocks (
            code TEXT PRIMARY KEY, name TEXT, market TEXT, list_status TEXT,
            source TEXT, updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS daily_bars (
            code TEXT NOT NULL, date TEXT NOT NULL, open REAL, high REAL, low REAL, close REAL,
            volume REAL, amount REAL, amplitude REAL, pct_chg REAL, change REAL, turnover_rate REAL,
            adjust TEXT NOT NULL, source TEXT, updated_at TEXT,
            PRIMARY KEY(code, date, adjust)
        );
        CREATE INDEX IF NOT EXISTS idx_daily_bars_code_date ON daily_bars(code, date);
        CREATE INDEX IF NOT EXISTS idx_daily_bars_date ON daily_bars(date);
        CREATE TABLE IF NOT EXISTS stock_sectors (
            code TEXT NOT NULL, name TEXT, sector_type TEXT NOT NULL, sector_name TEXT NOT NULL,
            source TEXT, updated_at TEXT,
            PRIMARY KEY(code, sector_type, sector_name)
        );
        CREATE INDEX IF NOT EXISTS idx_stock_sectors_code ON stock_sectors(code);
        CREATE INDEX IF NOT EXISTS idx_stock_sectors_name ON stock_sectors(sector_name);
        CREATE TABLE IF NOT EXISTS build_meta (
            key TEXT PRIMARY KEY, value TEXT, updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS build_errors (
            id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, stage TEXT, error TEXT,
            traceback TEXT, created_at TEXT
        );
        """
    )
    conn.commit()


def set_meta(conn: sqlite3.Connection, key: str, value) -> None:
    conn.execute(
        "INSERT INTO build_meta(key,value,updated_at) VALUES(?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
        (str(key), json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value,
         datetime.now().isoformat(timespec="seconds")),
    )


def record_error(conn: sqlite3.Connection, code: str, stage: str, exc: BaseException) -> None:
    conn.execute(
        "INSERT INTO build_errors(code,stage,error,traceback,created_at) VALUES(?,?,?,?,?)",
        (str(code), str(stage), str(exc)[:2000], traceback_module.format_exc()[-8000:],
         datetime.now().isoformat(timespec="seconds")),
    )


def retry_call(func: Callable, logger: logging.Logger, label: str, attempts: int = 3):
    last = None
    for attempt in range(1, attempts + 1):
        try:
            return func()
        except Exception as exc:  # network APIs vary by day; retry only at this boundary
            last = exc
            logger.warning("%s 失败（%s/%s）：%s", label, attempt, attempts, exc)
            if attempt < attempts:
                time.sleep(min(8.0, 1.5 * attempt))
    raise last or RuntimeError(f"{label} 失败")


def fetch_stock_list(ak, logger: logging.Logger) -> pd.DataFrame:
    try:
        raw = retry_call(ak.stock_zh_a_spot_em, logger, "全市场股票列表")
    except Exception:
        logger.warning("stock_zh_a_spot_em 不可用，改用 stock_info_a_code_name")
        raw = retry_call(ak.stock_info_a_code_name, logger, "A股代码名称列表")
    if raw is None or raw.empty:
        raise RuntimeError("AkShare 未返回股票列表")
    code_col = next((c for c in ["代码", "code", "证券代码"] if c in raw.columns), None)
    name_col = next((c for c in ["名称", "name", "证券简称"] if c in raw.columns), None)
    if not code_col:
        raise RuntimeError(f"股票列表缺少代码列：{list(raw.columns)}")
    out = pd.DataFrame({"code": raw[code_col].map(normalize_code)})
    out["name"] = raw[name_col].astype(str).str.strip() if name_col else out["code"]
    out = out.dropna(subset=["code"]).drop_duplicates("code").sort_values("code").reset_index(drop=True)
    out["market"] = out["code"].map(market_of)
    out["list_status"] = "listed"
    return out


def upsert_stocks(conn: sqlite3.Connection, stocks: pd.DataFrame) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    rows = [(r.code, r.name, r.market, r.list_status, SOURCE, now) for r in stocks.itertuples(index=False)]
    conn.executemany(
        "INSERT INTO stocks(code,name,market,list_status,source,updated_at) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT(code) DO UPDATE SET name=excluded.name,market=excluded.market,"
        "list_status=excluded.list_status,source=excluded.source,updated_at=excluded.updated_at",
        rows,
    )
    conn.commit()


DAILY_ALIASES = {
    "日期": "date", "开盘": "open", "最高": "high", "最低": "low", "收盘": "close",
    "成交量": "volume", "成交额": "amount", "振幅": "amplitude", "涨跌幅": "pct_chg",
    "涨跌额": "change", "换手率": "turnover_rate",
}
DAILY_NUMERIC = ["open", "high", "low", "close", "volume", "amount", "amplitude", "pct_chg", "change", "turnover_rate"]


def normalise_daily(df: pd.DataFrame, code: str, adjust: str) -> list[tuple]:
    if df is None or df.empty:
        return []
    x = df.rename(columns={k: v for k, v in DAILY_ALIASES.items() if k in df.columns}).copy()
    required = {"date", "open", "high", "low", "close"}
    if not required.issubset(x.columns):
        raise RuntimeError(f"{code} 日K字段不完整：{list(x.columns)}")
    x["date"] = pd.to_datetime(x["date"], errors="coerce").dt.strftime("%Y-%m-%d")
    for col in DAILY_NUMERIC:
        if col not in x:
            x[col] = None
        x[col] = pd.to_numeric(x[col], errors="coerce")
    x = x.dropna(subset=["date", "open", "high", "low", "close"]).drop_duplicates("date")
    now = datetime.now().isoformat(timespec="seconds")
    return [
        (code, r.date, r.open, r.high, r.low, r.close, r.volume, r.amount, r.amplitude,
         r.pct_chg, r.change, r.turnover_rate, adjust, SOURCE, now)
        for r in x.itertuples(index=False)
    ]


def fetch_daily_for_code(ak, code: str, start: str, end: str, adjust: str,
                         logger: logging.Logger, request_timeout: float = 20.0) -> list[tuple]:
    df = retry_call(
        lambda: ak.stock_zh_a_hist(symbol=code, period="daily", start_date=start,
                                   end_date=end, adjust=adjust, timeout=request_timeout),
        logger, f"{code} 日K",
    )
    return normalise_daily(df, code, adjust)


def resume_start(conn: sqlite3.Connection, code: str, default_start: str, adjust: str) -> str:
    row = conn.execute("SELECT MIN(date),MAX(date) FROM daily_bars WHERE code=? AND adjust=?", (code, adjust)).fetchone()
    if not row or not row[1]:
        return default_start
    requested = datetime.strptime(default_start, "%Y%m%d").date()
    existing_min = datetime.strptime(str(row[0]), "%Y-%m-%d").date()
    if existing_min > requested + timedelta(days=10):
        # Backfill the earlier gap; UPSERT safely keeps the already present later rows.
        return default_start
    return (datetime.strptime(str(row[1]), "%Y-%m-%d") + timedelta(days=1)).strftime("%Y%m%d")


def upsert_daily_rows(conn: sqlite3.Connection, rows: list[tuple]) -> None:
    if not rows:
        return
    conn.executemany(
        "INSERT INTO daily_bars(code,date,open,high,low,close,volume,amount,amplitude,pct_chg,change,"
        "turnover_rate,adjust,source,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(code,date,adjust) DO UPDATE SET open=excluded.open,high=excluded.high,low=excluded.low,"
        "close=excluded.close,volume=excluded.volume,amount=excluded.amount,amplitude=excluded.amplitude,"
        "pct_chg=excluded.pct_chg,change=excluded.change,turnover_rate=excluded.turnover_rate,"
        "source=excluded.source,updated_at=excluded.updated_at",
        rows,
    )


def _sector_entries(df: pd.DataFrame) -> list[tuple[str, str]]:
    if df is None or df.empty:
        return []
    name_col = next((c for c in ["板块名称", "名称", "name"] if c in df.columns), None)
    code_col = next((c for c in ["板块代码", "代码", "code"] if c in df.columns), None)
    if not name_col:
        return []
    x = df.dropna(subset=[name_col]).drop_duplicates(name_col)
    return [(str(r.get(name_col)).strip(), str(r.get(code_col)).strip() if code_col else "") for _, r in x.iterrows()]


def build_sector_type(ak, conn: sqlite3.Connection, stocks: pd.DataFrame, sector_type: str,
                      name_func: Callable, cons_func: Callable, logger: logging.Logger,
                      sleep_seconds: float, board_limit: int | None = None,
                      workers: int = 3) -> tuple[int, int]:
    entries = _sector_entries(retry_call(name_func, logger, f"{sector_type}列表"))
    if board_limit:
        entries = entries[:board_limit]
    allowed = set(stocks["code"].astype(str))
    name_map = dict(zip(stocks["code"].astype(str), stocks["name"].astype(str)))
    written = failures = 0

    def fetch_one(entry: tuple[str, str]):
        sector_name, sector_code = entry
        symbol = sector_code or sector_name
        try:
            cons = retry_call(lambda n=symbol: cons_func(symbol=n), logger, f"{sector_type}:{sector_name}")
            return sector_name, cons, None
        except Exception as exc:
            return sector_name, None, exc
        finally:
            if sleep_seconds:
                time.sleep(sleep_seconds)

    # Network work is concurrent, while all SQLite writes stay on the main thread.
    # Three workers are deliberately conservative for Eastmoney's public endpoint.
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
        futures = [pool.submit(fetch_one, entry) for entry in entries]
        for index, future in enumerate(concurrent.futures.as_completed(futures), start=1):
            sector_name, cons, fetch_error = future.result()
            if fetch_error is not None:
                failures += 1
                record_error(conn, sector_name, f"sector:{sector_type}", fetch_error)
                continue
            if cons is None or cons.empty:
                continue
            try:
                code_col = next((c for c in ["代码", "code", "证券代码"] if c in cons.columns), None)
                name_col = next((c for c in ["名称", "name", "证券简称"] if c in cons.columns), None)
                if not code_col:
                    raise RuntimeError(f"板块成分缺少代码列：{list(cons.columns)}")
                now = datetime.now().isoformat(timespec="seconds")
                rows = []
                for _, row in cons.iterrows():
                    code = normalize_code(row.get(code_col))
                    if code and code in allowed:
                        name = str(row.get(name_col) or name_map.get(code, code)) if name_col else name_map.get(code, code)
                        rows.append((code, name, sector_type, sector_name, SOURCE, now))
                conn.executemany(
                    "INSERT INTO stock_sectors(code,name,sector_type,sector_name,source,updated_at) VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(code,sector_type,sector_name) DO UPDATE SET name=excluded.name,"
                    "source=excluded.source,updated_at=excluded.updated_at",
                    rows,
                )
                written += len(rows)
            except Exception as exc:
                failures += 1
                record_error(conn, sector_name, f"sector:{sector_type}", exc)
            if index % 10 == 0 or index == len(entries):
                conn.commit()
                logger.info("%s进度 %s/%s，累计映射 %s，失败 %s", sector_type, index, len(entries), written, failures)
    return written, failures


def database_summary(conn: sqlite3.Connection) -> dict:
    stocks = conn.execute("SELECT COUNT(*) FROM stocks").fetchone()[0]
    bars, min_date, max_date, covered = conn.execute(
        "SELECT COUNT(*),MIN(date),MAX(date),COUNT(DISTINCT code) FROM daily_bars"
    ).fetchone()
    sectors = conn.execute("SELECT COUNT(*) FROM stock_sectors").fetchone()[0]
    failures = conn.execute("SELECT COUNT(*) FROM build_errors").fetchone()[0]
    return {"stocks": stocks, "daily_bars": bars, "stock_sectors": sectors,
            "min_date": min_date, "max_date": max_date, "covered_stocks": covered,
            "failures": failures}


def write_progress(task_path: Path, payload: dict) -> None:
    task_path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(payload, ensure_ascii=False, indent=2)
    tmp = task_path.with_name(f"{task_path.stem}.{time.time_ns()}.tmp")
    tmp.write_text(content, encoding="utf-8")
    for attempt in range(5):
        try:
            tmp.replace(task_path)
            return
        except PermissionError:
            time.sleep(0.2 * (attempt + 1))
    # Windows indexers/file watchers may briefly lock the destination. Progress is advisory,
    # so fall back to a direct write and never abort the database build for this reason.
    task_path.write_text(content, encoding="utf-8")
    try:
        tmp.unlink(missing_ok=True)
    except OSError:
        pass


def no_business_day_after_latest(conn: sqlite3.Connection, code: str, end: str, adjust: str) -> bool:
    row = conn.execute("SELECT MAX(date) FROM daily_bars WHERE code=? AND adjust=?", (code, adjust)).fetchone()
    if not row or not row[0]:
        return False
    next_day = pd.to_datetime(row[0]) + pd.Timedelta(days=1)
    return len(pd.bdate_range(next_day, pd.to_datetime(end))) == 0


def build(args: argparse.Namespace) -> dict:
    import akshare as ak

    logger = setup_logging()
    install_default_request_timeout(args.request_timeout)
    install_fast_akshare_pagination(ak, logger, args.list_workers)
    db_path = Path(args.db).resolve()
    TASK_DIR.mkdir(parents=True, exist_ok=True)
    task_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    task_path = TASK_DIR / f"ashare_build_{task_id}.json"
    logger.info("开始构建外部A股库：%s", db_path)
    logger.info("参数 start=%s end=%s adjust=%s resume=%s limit=%s no_sector=%s",
                args.start, args.end, args.adjust, args.resume, args.limit, args.no_sector)
    conn = connect_db(db_path)
    started = time.monotonic()
    try:
        existing_stocks = pd.read_sql_query(
            "SELECT code,name,market,list_status FROM stocks ORDER BY code", conn
        ) if args.resume else pd.DataFrame()
        if args.resume and len(existing_stocks) >= 1000:
            stocks = existing_stocks
            logger.info("断点续跑复用库内股票名录：%s 只", len(stocks))
        else:
            stocks = fetch_stock_list(ak, logger)
        if args.limit:
            stocks = stocks.head(int(args.limit)).copy()
        upsert_stocks(conn, stocks)
        set_meta(conn, "build_parameters", vars(args))
        set_meta(conn, "total_stocks", int(len(stocks)))
        conn.commit()
        success = failed = skipped = new_rows = processed = 0
        total = len(stocks)
        stock_rows = list(stocks.itertuples(index=False))
        for offset in range(0, total, 50):
            batch = stock_rows[offset:offset + 50]
            jobs: list[tuple[str, str, bool]] = []
            for row in batch:
                code = str(row.code)
                has_existing = bool(conn.execute(
                    "SELECT 1 FROM daily_bars WHERE code=? AND adjust=? LIMIT 1", (code, args.adjust)
                ).fetchone())
                if args.resume and has_existing and no_business_day_after_latest(conn, code, args.end, args.adjust):
                    skipped += 1
                    processed += 1
                    continue
                fetch_start = resume_start(conn, code, args.start, args.adjust) if args.resume else args.start
                if fetch_start > args.end:
                    skipped += 1
                    processed += 1
                else:
                    jobs.append((code, fetch_start, has_existing))
            with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, int(args.workers))) as pool:
                futures = {}
                for code, fetch_start, has_existing in jobs:
                    futures[pool.submit(fetch_daily_for_code, ak, code, fetch_start, args.end,
                                        args.adjust, logger, args.request_timeout)] = (code, has_existing)
                    if args.sleep:
                        time.sleep(float(args.sleep))
                for future in concurrent.futures.as_completed(futures):
                    code, has_existing = futures[future]
                    processed += 1
                    try:
                        rows = future.result()
                        if not rows and args.resume and has_existing:
                            skipped += 1
                            continue
                        if not rows:
                            raise RuntimeError("未返回日K")
                        upsert_daily_rows(conn, rows)
                        new_rows += len(rows)
                        success += 1
                    except Exception as exc:
                        failed += 1
                        record_error(conn, code, "daily_bars", exc)
                        logger.error("%s 日K失败，继续下一只：%s", code, exc)
            current_code = str(batch[-1].code)
            elapsed = max(0.001, time.monotonic() - started)
            remain = elapsed / max(1, processed) * (total - processed)
            progress = {"task_id": task_id, "status": "running", "total": total, "processed": processed,
                        "success": success, "failed": failed, "skipped": skipped, "new_rows": new_rows,
                        "current_code": current_code, "elapsed_seconds": round(elapsed, 1),
                        "estimated_remaining_seconds": round(remain, 1), "db": str(db_path)}
            set_meta(conn, "last_processed_code", current_code)
            set_meta(conn, "daily_progress", progress)
            conn.commit()
            write_progress(task_path, progress)
            logger.info("日K进度 %s/%s | 成功 %s 失败 %s 已最新 %s | 新写入 %s | 预计剩余 %.1f 分钟",
                        processed, total, success, failed, skipped, new_rows, remain / 60)

        if not args.no_sector:
            # A small test proves both APIs without turning --limit 20 into hundreds of requests.
            board_limit = 8 if args.limit else args.sector_limit
            for sector_type, name_func, cons_func in [
                ("行业板块", ak.stock_board_industry_name_em, ak.stock_board_industry_cons_em),
                ("概念板块", ak.stock_board_concept_name_em, ak.stock_board_concept_cons_em),
            ]:
                try:
                    build_sector_type(ak, conn, stocks, sector_type, name_func, cons_func, logger,
                                      float(args.sleep), board_limit, args.sector_workers)
                except Exception as exc:
                    record_error(conn, "ALL", f"sector:{sector_type}", exc)
                    conn.commit()
                    logger.warning("%s整体失败，不影响日K库：%s", sector_type, exc)
        summary = database_summary(conn)
        set_meta(conn, "last_completed_at", datetime.now().isoformat(timespec="seconds"))
        set_meta(conn, "last_summary", summary)
        conn.commit()
        write_progress(task_path, dict(summary, task_id=task_id, status="completed", db=str(db_path)))
        logger.info("构建完成：%s", json.dumps(summary, ensure_ascii=False))
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return summary
    except KeyboardInterrupt:
        conn.commit()
        set_meta(conn, "interrupted_at", datetime.now().isoformat(timespec="seconds"))
        conn.commit()
        logger.warning("任务被中断，已提交当前批次；使用同一命令 --resume 可继续。")
        raise
    finally:
        conn.close()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="生成独立A股全市场 SQLite（不会写入主库）")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--start", default="20210101")
    parser.add_argument("--end", default=datetime.now().strftime("%Y%m%d"))
    parser.add_argument("--adjust", default="qfq", choices=["qfq", "hfq", ""])
    parser.add_argument("--sleep", type=float, default=0.35)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--no-sector", action="store_true")
    parser.add_argument("--sector-limit", type=int, default=None, help="仅调试时限制每类板块数")
    parser.add_argument("--sector-workers", type=int, default=3, help="板块成分低并发数，默认 3")
    parser.add_argument("--request-timeout", type=float, default=10.0, help="单次网络请求超时秒数")
    parser.add_argument("--list-workers", type=int, default=6, help="股票名录分页并发数")
    parser.add_argument("--workers", type=int, default=8, help="日K有限并发数")
    args = parser.parse_args()
    for field in ["start", "end"]:
        value = str(getattr(args, field)).replace("-", "")
        if not re.fullmatch(r"\d{8}", value):
            parser.error(f"--{field} 必须为 YYYYMMDD")
        setattr(args, field, value)
    if args.limit is not None and args.limit <= 0:
        parser.error("--limit 必须大于0")
    return args


if __name__ == "__main__":
    build(parse_args())
