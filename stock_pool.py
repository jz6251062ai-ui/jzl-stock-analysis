# -*- coding: utf-8 -*-
"""股票池与外部全市场 SQLite 的非破坏式管理。"""
from __future__ import annotations

import re
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Iterable

import pandas as pd

from market_db import DB_PATH, get_conn, init_db
from provider_config import EXTERNAL_DB_PATH, get_external_ashare_path, load_provider_config

POOL_LABELS = {
    "watchlist": "自选股", "core_500": "核心池约500只", "all_market": "全市场5000+只",
    "sector_pool": "指定板块", "fund_flow_top": "资金流Top板块", "manual_input": "手动输入",
    "virtual_position": "虚拟盘持仓", "candidate_previous": "候选池上一轮结果",
    "diy_pool": "DIY股票池",
}
SCAN_SCOPE_OPTIONS = ["watchlist", "core_500", "all_market", "sector_pool", "fund_flow_top", "diy_pool", "manual_input"]


def ensure_stock_pools(db_path: Path | str = DB_PATH) -> int:
    """建表并只在 core_500 为空时复制原 stock_universe，绝不覆盖原核心池。"""
    init_db(db_path)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_conn(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS stock_pools (
                pool_name TEXT NOT NULL, code TEXT NOT NULL, name TEXT, source TEXT,
                created_at TEXT, updated_at TEXT, PRIMARY KEY(pool_name, code)
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_stock_pools_name ON stock_pools(pool_name, code)")
        count = conn.execute("SELECT COUNT(*) FROM stock_pools WHERE pool_name='core_500'").fetchone()[0]
        if count == 0:
            conn.execute("""
                INSERT OR IGNORE INTO stock_pools(pool_name, code, name, source, created_at, updated_at)
                SELECT 'core_500', code, name, 'legacy_stock_universe', ?, ? FROM stock_universe
            """, (now, now))
        conn.commit()
        return conn.execute("SELECT COUNT(*) FROM stock_pools WHERE pool_name='core_500'").fetchone()[0]


def upsert_stock_pool(pool_name: str, stocks: pd.DataFrame | Iterable, source: str, db_path: Path | str = DB_PATH) -> int:
    ensure_stock_pools(db_path)
    if isinstance(stocks, pd.DataFrame):
        records = [(str(r.get("code", "")).zfill(6)[-6:], str(r.get("name", ""))) for _, r in stocks.iterrows()]
    else:
        records = []
        for item in stocks:
            records.append((str(item[0] if isinstance(item, (tuple, list)) else item).zfill(6)[-6:], str(item[1]) if isinstance(item, (tuple, list)) and len(item) > 1 else ""))
    records = [(c, n or c) for c, n in records if re.fullmatch(r"\d{6}", c)]
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_conn(db_path) as conn:
        conn.executemany("""
            INSERT INTO stock_pools(pool_name, code, name, source, created_at, updated_at)
            VALUES(?,?,?,?,?,?) ON CONFLICT(pool_name, code) DO UPDATE SET
            name=excluded.name, source=excluded.source, updated_at=excluded.updated_at
        """, [(pool_name, c, n, source, now, now) for c, n in records])
        conn.commit()
    return len(records)


def get_stock_pool(pool_name: str, manual_codes: str | Iterable[str] | None = None, db_path: Path | str = DB_PATH,
                   sector_name: str = "", fund_flow_top_n: int = 5, diy_pool_id: str = "") -> pd.DataFrame:
    ensure_stock_pools(db_path)
    if pool_name == "manual_input":
        raw = manual_codes if isinstance(manual_codes, str) else " ".join(manual_codes or [])
        codes = list(dict.fromkeys(re.findall(r"(?<!\d)\d{6}(?!\d)", raw)))
        return pd.DataFrame({"code": codes, "name": codes, "source": "manual_input"})
    if pool_name == "all_market":
        external = read_external_stock_pool()
        if not external.empty:
            return external
    if pool_name == "diy_pool":
        pool_id = diy_pool_id or (str(manual_codes).strip() if isinstance(manual_codes, str) else "")
        return get_diy_pool_members(pool_id, db_path=db_path) if pool_id else pd.DataFrame(columns=["code", "name", "source"])
    if pool_name == "watchlist":
        try:
            from watchlist_manager import load_watchlist
            df = load_watchlist()[["code", "name"]].copy()
            if not df.empty:
                upsert_stock_pool("watchlist", df, "watchlist_csv", db_path)
        except Exception:
            pass
    elif pool_name == "virtual_position":
        try:
            from paper_trader import load_positions
            return load_positions()[["code", "name"]].assign(source="paper_positions")
        except Exception:
            return pd.DataFrame(columns=["code", "name", "source"])
    elif pool_name == "sector_pool" and sector_name:
        sectors = [x.strip() for x in re.split(r"[,，;；\n]", sector_name) if x.strip()]
        include_external = Path(db_path).resolve() == Path(DB_PATH).resolve()
        return get_stocks_by_sectors(sectors, db_path=db_path, include_external=include_external)
    elif pool_name == "fund_flow_top":
        with get_conn(db_path) as conn:
            sector_exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='stock_sectors'").fetchone()
            flow_exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sector_fund_flow_daily'").fetchone()
            if sector_exists and flow_exists:
                columns = {r[1] for r in conn.execute("PRAGMA table_info(stock_sectors)")}
                sector_col = next((c for c in ["sector_name", "sector", "industry", "concept"] if c in columns), None)
                if sector_col and "code" in columns:
                    name_expr = "COALESCE(NULLIF(s.name,''), p.name, s.code)" if "name" in columns else "COALESCE(p.name, s.code)"
                    return pd.read_sql_query(
                        f'''WITH latest AS (SELECT MAX(trade_date) AS d FROM sector_fund_flow_daily),
                        top_sector AS (SELECT sector_name FROM sector_fund_flow_daily, latest
                                      WHERE trade_date=latest.d ORDER BY net_inflow DESC LIMIT ?)
                        SELECT DISTINCT s.code, {name_expr} AS name, 'fund_flow_top' AS source
                        FROM stock_sectors s JOIN top_sector f ON s."{sector_col}"=f.sector_name
                        LEFT JOIN stock_pools p ON p.code=s.code AND p.pool_name='core_500'
                        ORDER BY s.code''', conn, params=[int(fund_flow_top_n)]
                    )
    elif pool_name == "candidate_previous":
        try:
            from stock_selector import load_latest_candidate_scores
            df = load_latest_candidate_scores()
            return df[["code", "name"]].drop_duplicates("code").assign(source="candidate_scores")
        except Exception:
            return pd.DataFrame(columns=["code", "name", "source"])
    with get_conn(db_path) as conn:
        return pd.read_sql_query(
            "SELECT code, COALESCE(NULLIF(name,''), code) AS name, source FROM stock_pools WHERE pool_name=? ORDER BY code",
            conn, params=[pool_name],
        )


def resolve_scan_scope(scan_scope: str, manual_codes: str = "", max_count: int | None = None,
                       exclude_st: bool = True, exclude_bj: bool = True,
                       sector_name: str = "", fund_flow_top_n: int = 5,
                       diy_pool_id: str = "") -> pd.DataFrame:
    df = get_stock_pool(scan_scope, manual_codes, sector_name=sector_name, fund_flow_top_n=fund_flow_top_n, diy_pool_id=diy_pool_id)
    if exclude_st and "name" in df:
        df = df[~df["name"].astype(str).str.contains("ST|退", case=False, na=False)]
    if exclude_bj and "code" in df:
        df = df[~df["code"].astype(str).str.startswith(("4", "8"))]
    if max_count and max_count > 0:
        df = df.head(int(max_count))
    return df.reset_index(drop=True)


def external_db_path() -> Path:
    return get_external_ashare_path()


def _external_schema(path: Path) -> tuple[sqlite3.Connection, dict[str, list[str]]]:
    uri = f"file:{path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    schema: dict[str, list[str]] = {}
    for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        schema[table] = [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]
    return conn, schema


def _external_tables(schema: dict[str, list[str]]) -> tuple[str | None, str | None, str | None]:
    stock_names = {"stock_universe", "stocks", "stock_list", "stock_basic", "symbols"}
    bar_names = {"daily_bars", "daily", "stock_daily", "bars", "stock_history", "kline_daily"}
    stock_table = next((t for t, cols in schema.items() if "code" in cols and t.lower() in stock_names), None)
    bar_table = next((t for t, cols in schema.items() if "code" in cols and any(x in cols for x in ("date", "trade_date")) and t.lower() in bar_names), None)
    if not stock_table:
        stock_table = next((t for t, cols in schema.items() if "code" in cols and not any(x in cols for x in ("date", "trade_date")) and any(x in cols for x in ("name", "名称"))), None)
    if not bar_table:
        bar_table = next((t for t, cols in schema.items() if "code" in cols and any(x in cols for x in ("date", "trade_date")) and any(x in cols for x in ("close", "收盘"))), None)
    sector_table = next((t for t, cols in schema.items() if "code" in cols and any(x in cols for x in ("sector_name", "sector", "industry", "concept", "板块", "行业", "概念"))), None)
    return stock_table, bar_table, sector_table


def read_external_stock_pool(path: Path | str | None = None, limit: int | None = None) -> pd.DataFrame:
    """只读外部全市场股票名录，不写入主库。"""
    path = Path(path) if path else external_db_path()
    if not path.exists():
        return pd.DataFrame(columns=["code", "name", "source"])
    conn, schema = _external_schema(path)
    try:
        stock_table, bar_table, _ = _external_tables(schema)
        table = stock_table or bar_table
        if not table:
            return pd.DataFrame(columns=["code", "name", "source"])
        cols = schema[table]
        name_col = next((c for c in ["name", "名称", "stock_name"] if c in cols), None)
        name_expr = f'"{name_col}"' if name_col else "code"
        sql = f'SELECT DISTINCT code, {name_expr} AS name FROM "{table}" ORDER BY code'
        params: list = []
        if limit and int(limit) > 0:
            sql += " LIMIT ?"; params.append(int(limit))
        df = pd.read_sql_query(sql, conn, params=params)
        df["code"] = df["code"].astype(str).str.extract(r"(\d{6})", expand=False).str.zfill(6)
        df = df.dropna(subset=["code"]).drop_duplicates("code")
        df["name"] = df["name"].fillna(df["code"]).astype(str)
        df["source"] = f"external_readonly:{path.name}"
        return df.reset_index(drop=True)
    finally:
        conn.close()


def read_external_sectors(path: Path | str | None = None) -> pd.DataFrame:
    path = Path(path) if path else external_db_path()
    if not path.exists():
        return pd.DataFrame(columns=["code", "name", "sector_type", "sector_name", "source"])
    conn, schema = _external_schema(path)
    try:
        _, _, table = _external_tables(schema)
        if not table:
            return pd.DataFrame(columns=["code", "name", "sector_type", "sector_name", "source"])
        cols = schema[table]
        sector_col = next((c for c in ["sector_name", "sector", "industry", "concept", "板块", "行业", "概念"] if c in cols), None)
        type_col = next((c for c in ["sector_type", "type", "板块类型"] if c in cols), None)
        name_col = next((c for c in ["name", "名称", "stock_name"] if c in cols), None)
        if not sector_col:
            return pd.DataFrame(columns=["code", "name", "sector_type", "sector_name", "source"])
        select = ["code", f'"{sector_col}" AS sector_name']
        select.append(f'"{name_col}" AS name' if name_col else "code AS name")
        select.append(f'"{type_col}" AS sector_type' if type_col else "'行业板块' AS sector_type")
        df = pd.read_sql_query(f'SELECT DISTINCT {", ".join(select)} FROM "{table}"', conn)
        df["code"] = df["code"].astype(str).str.extract(r"(\d{6})", expand=False).str.zfill(6)
        df["source"] = f"external_readonly:{path.name}"
        return df.dropna(subset=["code", "sector_name"]).reset_index(drop=True)
    finally:
        conn.close()


def preview_external_database(path: Path | str | None = None) -> dict:
    path = Path(path) if path else external_db_path()
    empty = {"path": str(path), "exists": False, "stock_count": 0, "bar_count": 0, "min_date": None, "max_date": None, "sector_count": 0}
    if not path.exists():
        return empty
    conn = None
    try:
        conn, schema = _external_schema(path)
        stock_table, bar_table, sector_table = _external_tables(schema)
        out = dict(empty, exists=True)
        if stock_table:
            out["stock_count"] = conn.execute(f'SELECT COUNT(DISTINCT code) FROM "{stock_table}"').fetchone()[0]
        if bar_table:
            date_col = "date" if "date" in schema[bar_table] else "trade_date"
            out["bar_count"], out["min_date"], out["max_date"] = conn.execute(f'SELECT COUNT(*), MIN("{date_col}"), MAX("{date_col}") FROM "{bar_table}"').fetchone()
        if sector_table:
            out["sector_count"] = conn.execute(f'SELECT COUNT(*) FROM "{sector_table}"').fetchone()[0]
        return out
    except Exception as exc:
        return dict(empty, exists=True, error=str(exc))
    finally:
        if conn:
            conn.close()


def import_external_stock_pool(path: Path | str | None = None) -> int:
    path = Path(path) if path else external_db_path()
    if not path.exists():
        return 0
    conn, schema = _external_schema(path)
    try:
        table, bar_table, _ = _external_tables(schema)
        table = table or bar_table
        if not table:
            return 0
        name_col = next((c for c in ["name", "名称", "stock_name"] if c in schema[table]), None)
        name_expr = f'"{name_col}"' if name_col else 'code'
        df = pd.read_sql_query(f'SELECT DISTINCT code, {name_expr} AS name FROM "{table}"', conn)
        return upsert_stock_pool("all_market", df, f"external:{path.name}")
    finally:
        conn.close()


def import_external_daily_bars(codes: Iterable[str], path: Path | str | None = None, *,
                               latest_n: int | None = None, start_date: str | None = None,
                               end_date: str | None = None, progress_callback=None,
                               db_path: Path | str = DB_PATH) -> dict:
    """按代码分批从外部库复制日K；硬限制 200 只，不会改写 core_500。"""
    codes = list(dict.fromkeys(str(c).zfill(6)[-6:] for c in codes))
    if len(codes) > 200:
        raise ValueError("主库主动导入硬上限为 200 只；全市场回测请使用外部只读库")
    from market_db import get_daily_bars, upsert_daily_bars

    path = Path(path) if path else external_db_path()
    result = {"codes": 0, "ok": 0, "fail": 0, "new_stocks": 0, "updated_stocks": 0,
              "new_bars": 0, "updated_bars": 0, "errors": []}
    if not path.exists():
        result["errors"].append("外部数据库不存在")
        return result
    codes = list(dict.fromkeys(str(c).strip().zfill(6)[-6:] for c in codes if str(c).strip()))
    result["codes"] = len(codes)
    conn, schema = _external_schema(path)
    try:
        table = next((t for t, cols in schema.items() if "code" in cols and any(x in cols for x in ("date", "trade_date")) and any(x in cols for x in ("close", "收盘"))), None)
        if not table:
            result["errors"].append("外部库未识别到日K表")
            return result
        cols = schema[table]
        date_col = "date" if "date" in cols else "trade_date"
        for index, code in enumerate(codes, start=1):
            try:
                sql, params = f'SELECT * FROM "{table}" WHERE code=?', [code]
                if start_date:
                    sql += f' AND "{date_col}">=?'; params.append(str(start_date))
                if end_date:
                    sql += f' AND "{date_col}"<=?'; params.append(str(end_date))
                sql += f' ORDER BY "{date_col}"'
                if latest_n and not start_date:
                    sql = f'SELECT * FROM ({sql} DESC LIMIT ?) ORDER BY "{date_col}"'; params.append(int(latest_n))
                df = pd.read_sql_query(sql, conn, params=params)
                if df.empty:
                    raise ValueError("无日K数据")
                aliases = {"trade_date": "date", "开盘": "open", "收盘": "close", "最高": "high", "最低": "low",
                           "成交量": "volume", "成交额": "amount", "涨跌幅": "pct_chg", "换手率": "turnover"}
                df = df.rename(columns={k: v for k, v in aliases.items() if k in df.columns})
                existing = get_daily_bars(code, db_path=db_path)
                existing_dates = set(pd.to_datetime(existing.get("date", pd.Series(dtype=str)), errors="coerce").dt.strftime("%Y-%m-%d"))
                incoming_dates = set(pd.to_datetime(df["date"], errors="coerce").dt.strftime("%Y-%m-%d"))
                new_count = len(incoming_dates - existing_dates)
                updated_count = len(incoming_dates & existing_dates)
                upsert_daily_bars(code, df, db_path=db_path, source="external_ashare")
                result["ok"] += 1
                result["new_stocks"] += int(existing.empty)
                result["updated_stocks"] += int(not existing.empty)
                result["new_bars"] += new_count
                result["updated_bars"] += updated_count
            except Exception as exc:
                result["fail"] += 1
                result["errors"].append(f"{code}: {exc}")
            if progress_callback:
                progress_callback(index, len(codes), code, result)
    finally:
        conn.close()
    result["errors"] = result["errors"][:30]
    return result


def upsert_stock_sectors(df: pd.DataFrame, source: str = "local", db_path: Path | str = DB_PATH) -> int:
    init_db(db_path)
    if df is None or df.empty or "code" not in df or "sector_name" not in df:
        return 0
    x = df.copy()
    x["code"] = x["code"].astype(str).str.extract(r"(\d{6})", expand=False).str.zfill(6)
    if "name" not in x.columns:
        x["name"] = x["code"]
    else:
        x["name"] = x["name"].fillna(x["code"])
    if "sector_type" not in x.columns:
        x["sector_type"] = "行业板块"
    else:
        x["sector_type"] = x["sector_type"].fillna("行业板块")
    x["name"] = x["name"].astype(str)
    x["sector_type"] = x["sector_type"].astype(str)
    x["sector_name"] = x["sector_name"].astype(str).str.strip()
    x = x.dropna(subset=["code"]).query("sector_name != ''").drop_duplicates(["code", "sector_type", "sector_name"])
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rows = [(r.code, r.name, r.sector_type, r.sector_name, source, now) for r in x.itertuples(index=False)]
    with get_conn(db_path) as conn:
        conn.executemany(
            """INSERT INTO stock_sectors(code,name,sector_type,sector_name,source,updated_at)
               VALUES(?,?,?,?,?,?) ON CONFLICT(code,sector_type,sector_name) DO UPDATE SET
               name=excluded.name, source=excluded.source, updated_at=excluded.updated_at""", rows
        )
        conn.commit()
    return len(rows)


def get_sector_catalog(db_path: Path | str = DB_PATH, include_external: bool = True) -> pd.DataFrame:
    """返回板块目录与本地主库数据覆盖概览；外部板块保持只读。"""
    init_db(db_path)
    with get_conn(db_path) as conn:
        local = pd.read_sql_query("SELECT code,name,sector_type,sector_name,'local_db' AS source FROM stock_sectors", conn)
        bars = pd.read_sql_query("SELECT code,date,close,amount FROM daily_bars", conn)
    frames = [local]
    if include_external:
        external = read_external_sectors()
        if not external.empty:
            frames.append(external)
    members = pd.concat(frames, ignore_index=True).drop_duplicates(["code", "sector_type", "sector_name"]) if frames else pd.DataFrame()
    if members.empty:
        return pd.DataFrame(columns=["sector_type", "sector_name", "stock_count", "daily_covered", "latest_coverage_pct", "ret20_median", "amount_median", "source"])
    stats_rows: list[dict] = []
    bars["date"] = pd.to_datetime(bars.get("date"), errors="coerce") if not bars.empty else pd.Series(dtype="datetime64[ns]")
    for (sector_type, sector_name), group in members.groupby(["sector_type", "sector_name"], dropna=False):
        codes = set(group["code"].astype(str))
        b = bars[bars["code"].astype(str).isin(codes)].sort_values(["code", "date"]) if not bars.empty else pd.DataFrame()
        covered = int(b["code"].nunique()) if not b.empty else 0
        latest_date = b["date"].max() if not b.empty else pd.NaT
        latest_count = int(b.loc[b["date"] == latest_date, "code"].nunique()) if pd.notna(latest_date) else 0
        returns, amounts = [], []
        if not b.empty:
            for _, one in b.groupby("code"):
                one = one.dropna(subset=["close"]).tail(20)
                if len(one) >= 2 and float(one.iloc[0]["close"] or 0) > 0:
                    returns.append(float(one.iloc[-1]["close"]) / float(one.iloc[0]["close"]) - 1)
                if "amount" in one:
                    amounts.extend(pd.to_numeric(one["amount"], errors="coerce").dropna().tolist())
        stats_rows.append({
            "sector_type": str(sector_type), "sector_name": str(sector_name), "stock_count": len(codes),
            "daily_covered": covered, "latest_coverage_pct": round(latest_count / max(1, len(codes)) * 100, 2),
            "latest_date": latest_date.strftime("%Y-%m-%d") if pd.notna(latest_date) else None,
            "ret20_median": round(float(pd.Series(returns).median()), 4) if returns else None,
            "amount_median": float(pd.Series(amounts).median()) if amounts else None,
            "source": ",".join(sorted(set(group["source"].astype(str)))),
        })
    return pd.DataFrame(stats_rows).sort_values(["sector_type", "sector_name"]).reset_index(drop=True)


def list_sector_names(db_path: Path | str = DB_PATH, include_external: bool = True) -> pd.DataFrame:
    init_db(db_path)
    with get_conn(db_path) as conn:
        local = pd.read_sql_query("SELECT DISTINCT sector_type,sector_name,'local_db' AS source FROM stock_sectors ORDER BY sector_type,sector_name", conn)
    if include_external:
        ext = read_external_sectors()
        if not ext.empty:
            ext = ext[["sector_type", "sector_name", "source"]].drop_duplicates()
            local = pd.concat([local, ext], ignore_index=True)
    return local.drop_duplicates(["sector_type", "sector_name"]).sort_values(["sector_type", "sector_name"]).reset_index(drop=True)


def get_stocks_by_sectors(sector_names: Iterable[str], sector_type: str | None = None,
                           db_path: Path | str = DB_PATH, include_external: bool = True) -> pd.DataFrame:
    names = [str(x).strip() for x in sector_names if str(x).strip()]
    if not names:
        return pd.DataFrame(columns=["code", "name", "sector_name", "sector_type", "source"])
    init_db(db_path)
    placeholders = ",".join("?" for _ in names)
    sql = f"SELECT code,COALESCE(NULLIF(name,''),code) AS name,sector_name,sector_type,'local_db' AS source FROM stock_sectors WHERE sector_name IN ({placeholders})"
    params: list = list(names)
    if sector_type:
        sql += " AND sector_type=?"; params.append(str(sector_type))
    with get_conn(db_path) as conn:
        local = pd.read_sql_query(sql, conn, params=params)
    frames = [local]
    if include_external:
        ext = read_external_sectors()
        if not ext.empty:
            ext = ext[ext["sector_name"].astype(str).isin(names)]
            if sector_type:
                ext = ext[ext["sector_type"].astype(str) == str(sector_type)]
            frames.append(ext)
    out = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    return out.drop_duplicates("code").sort_values("code").reset_index(drop=True) if not out.empty else pd.DataFrame(columns=["code", "name", "sector_name", "sector_type", "source"])


def create_diy_pool(pool_name: str, description: str | None = None, tags: str | None = None,
                    db_path: Path | str = DB_PATH) -> str:
    init_db(db_path)
    name = str(pool_name or "").strip()
    if not name:
        raise ValueError("DIY池名称不能为空")
    pool_id = f"diy_{uuid.uuid4().hex[:12]}"
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_conn(db_path) as conn:
        conn.execute("INSERT INTO diy_pools(pool_id,pool_name,description,tags,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                     (pool_id, name, description or "", tags or "", now, now))
        conn.commit()
    return pool_id


def delete_diy_pool(pool_id: str, db_path: Path | str = DB_PATH) -> int:
    init_db(db_path)
    with get_conn(db_path) as conn:
        conn.execute("DELETE FROM diy_pool_members WHERE pool_id=?", (str(pool_id),))
        cur = conn.execute("DELETE FROM diy_pools WHERE pool_id=?", (str(pool_id),))
        conn.commit()
        return int(cur.rowcount or 0)


def rename_diy_pool(pool_id: str, new_name: str, db_path: Path | str = DB_PATH) -> int:
    name = str(new_name or "").strip()
    if not name:
        raise ValueError("新名称不能为空")
    with get_conn(db_path) as conn:
        cur = conn.execute("UPDATE diy_pools SET pool_name=?,updated_at=? WHERE pool_id=?",
                           (name, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), str(pool_id)))
        conn.commit(); return int(cur.rowcount or 0)


def update_diy_pool(pool_id: str, description: str | None = None, tags: str | None = None,
                    db_path: Path | str = DB_PATH) -> int:
    with get_conn(db_path) as conn:
        cur = conn.execute("UPDATE diy_pools SET description=?,tags=?,updated_at=? WHERE pool_id=?",
                           (description or "", tags or "", datetime.now().strftime("%Y-%m-%d %H:%M:%S"), str(pool_id)))
        conn.commit(); return int(cur.rowcount or 0)


def list_diy_pools(db_path: Path | str = DB_PATH) -> pd.DataFrame:
    init_db(db_path)
    with get_conn(db_path) as conn:
        return pd.read_sql_query(
            """SELECT p.*,COUNT(m.code) AS member_count FROM diy_pools p
               LEFT JOIN diy_pool_members m ON p.pool_id=m.pool_id
               GROUP BY p.pool_id ORDER BY p.updated_at DESC""", conn
        )


def get_diy_pool_members(pool_id: str, db_path: Path | str = DB_PATH) -> pd.DataFrame:
    init_db(db_path)
    with get_conn(db_path) as conn:
        return pd.read_sql_query(
            "SELECT code,COALESCE(NULLIF(name,''),code) AS name,sector_name,source,note,added_at FROM diy_pool_members WHERE pool_id=? ORDER BY code",
            conn, params=[str(pool_id)],
        )


def add_stocks_to_diy_pool(pool_id: str, codes: Iterable, source: str | None = None,
                           db_path: Path | str = DB_PATH) -> int:
    init_db(db_path)
    pools = list_diy_pools(db_path)
    if pools.empty or str(pool_id) not in set(pools["pool_id"].astype(str)):
        raise ValueError("DIY池不存在")
    records: list[tuple[str, str, str, str]] = []
    if isinstance(codes, pd.DataFrame):
        for _, row in codes.iterrows():
            records.append((str(row.get("code", "")), str(row.get("name", "")), str(row.get("sector_name", "")), str(row.get("note", ""))))
    elif isinstance(codes, str):
        records.extend((code, "", "", "") for code in re.findall(r"(?<!\d)\d{6}(?!\d)", codes))
    else:
        for item in codes:
            if isinstance(item, dict):
                records.append((str(item.get("code", "")), str(item.get("name", "")), str(item.get("sector_name", "")), str(item.get("note", ""))))
            elif isinstance(item, (tuple, list)):
                records.append((str(item[0] if item else ""), str(item[1] if len(item) > 1 else ""), str(item[2] if len(item) > 2 else ""), ""))
            else:
                records.append((str(item), "", "", ""))
    normalized = []
    universe = pd.concat([get_stock_pool("core_500", db_path=db_path), read_external_stock_pool()], ignore_index=True).drop_duplicates("code")
    name_map = dict(zip(universe.get("code", pd.Series(dtype=str)).astype(str), universe.get("name", pd.Series(dtype=str)).astype(str)))
    for raw, name, sector, note in records:
        match = re.search(r"(?<!\d)(\d{6})(?!\d)", raw)
        if match:
            code = match.group(1)
            normalized.append((str(pool_id), code, name or name_map.get(code, code), sector, source or "manual", note, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    with get_conn(db_path) as conn:
        conn.executemany(
            """INSERT INTO diy_pool_members(pool_id,code,name,sector_name,source,note,added_at)
               VALUES(?,?,?,?,?,?,?) ON CONFLICT(pool_id,code) DO UPDATE SET
               name=excluded.name,sector_name=excluded.sector_name,source=excluded.source,note=excluded.note""", normalized
        )
        conn.execute("UPDATE diy_pools SET updated_at=? WHERE pool_id=?", (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), str(pool_id)))
        conn.commit()
    return len(normalized)


def remove_stocks_from_diy_pool(pool_id: str, codes: Iterable[str], db_path: Path | str = DB_PATH) -> int:
    normalized = [str(c).zfill(6)[-6:] for c in codes]
    if not normalized:
        return 0
    with get_conn(db_path) as conn:
        cur = conn.executemany("DELETE FROM diy_pool_members WHERE pool_id=? AND code=?", [(str(pool_id), c) for c in normalized])
        conn.commit(); return int(cur.rowcount or 0)


def merge_pools(new_pool_name: str, pool_ids: Iterable[str], db_path: Path | str = DB_PATH) -> str:
    new_id = create_diy_pool(new_pool_name, description="由多个DIY池合并", tags="合并池", db_path=db_path)
    frames = [get_diy_pool_members(pid, db_path) for pid in pool_ids]
    merged = pd.concat([x for x in frames if x is not None and not x.empty], ignore_index=True) if any(not x.empty for x in frames) else pd.DataFrame()
    if not merged.empty:
        add_stocks_to_diy_pool(new_id, merged.drop_duplicates("code"), source="merged_pool", db_path=db_path)
    return new_id


def build_pool_from_sectors(pool_name: str, sector_names: Iterable[str], db_path: Path | str = DB_PATH) -> str:
    # A custom/test database must remain isolated from the configured production
    # external library; the normal project database still combines both sources.
    include_external = Path(db_path).resolve() == Path(DB_PATH).resolve()
    stocks = get_stocks_by_sectors(sector_names, db_path=db_path, include_external=include_external)
    pool_id = create_diy_pool(pool_name, description="板块组合：" + " + ".join(map(str, sector_names)), tags="板块组合", db_path=db_path)
    if not stocks.empty:
        add_stocks_to_diy_pool(pool_id, stocks, source="sector_pool", db_path=db_path)
    return pool_id


def build_pool_from_candidate_result(pool_name: str, top_n: int | None = None,
                                     candidate_level: str | None = None, db_path: Path | str = DB_PATH) -> str:
    try:
        from stock_selector import load_latest_candidate_scores
        df = load_latest_candidate_scores()
    except Exception:
        df = pd.DataFrame()
    if candidate_level and not df.empty and "candidate_level" in df:
        df = df[df["candidate_level"].astype(str) == str(candidate_level)]
    if not df.empty and "score" in df:
        df = df.sort_values("score", ascending=False)
    if top_n:
        df = df.head(int(top_n))
    pool_id = create_diy_pool(pool_name, description="由最近候选池生成", tags="候选池", db_path=db_path)
    if not df.empty:
        add_stocks_to_diy_pool(pool_id, df, source="candidate_result", db_path=db_path)
    return pool_id


def build_pool_from_fund_flow_top(pool_name: str, top_n: int = 20, db_path: Path | str = DB_PATH) -> str:
    init_db(db_path)
    with get_conn(db_path) as conn:
        df = pd.read_sql_query(
            """SELECT code,name,rank,'' AS sector_name FROM stock_fund_flow_daily
               WHERE trade_date=(SELECT MAX(trade_date) FROM stock_fund_flow_daily)
               ORDER BY rank ASC LIMIT ?""", conn, params=[int(top_n)]
        )
    pool_id = create_diy_pool(pool_name, description=f"资金流Top {top_n}", tags="资金流", db_path=db_path)
    if not df.empty:
        add_stocks_to_diy_pool(pool_id, df, source="fund_flow_top", db_path=db_path)
    return pool_id


def build_pool_from_backtest_result(pool_name: str, filter_rule: dict | None,
                                    db_path: Path | str = DB_PATH) -> str:
    rule = filter_rule or {}
    metrics = rule.get("metrics_df") if isinstance(rule, dict) else None
    if not isinstance(metrics, pd.DataFrame):
        task_dir = Path(__file__).resolve().parent / "exports" / "tasks"
        files = sorted(task_dir.glob("backtest_metrics_*.csv"), key=lambda p: p.stat().st_mtime, reverse=True)
        metrics = pd.read_csv(files[0], dtype={"code": str}, encoding="utf-8-sig") if files else pd.DataFrame()
    if not metrics.empty:
        for field, op in [("excess_return", "min_excess_return"), ("total_return", "min_total_return"), ("max_drawdown", "min_max_drawdown")]:
            if op in rule and field in metrics:
                metrics = metrics[pd.to_numeric(metrics[field], errors="coerce") >= float(rule[op])]
        if "top_n" in rule and "total_return" in metrics:
            metrics = metrics.sort_values("total_return", ascending=False).head(int(rule["top_n"]))
    pool_id = create_diy_pool(pool_name, description="由回测结果筛选生成", tags="回测结果", db_path=db_path)
    if not metrics.empty and "code" in metrics:
        add_stocks_to_diy_pool(pool_id, metrics.drop_duplicates("code"), source="backtest_result", db_path=db_path)
    return pool_id
