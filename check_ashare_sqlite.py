# -*- coding: utf-8 -*-
"""Validate the external A-share SQLite database."""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parent / "data" / "external" / "ashare.sqlite"
REQUIRED = {"stocks", "daily_bars", "stock_sectors"}


def check_database(path: Path | str) -> tuple[int, dict]:
    path = Path(path)
    if not path.exists():
        print(f"[ERROR] 外部全市场库不存在：{path}")
        return 1, {"exists": False, "path": str(path)}
    try:
        uri = path.resolve().as_uri() + "?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=30) as conn:
            quick = conn.execute("PRAGMA quick_check").fetchone()[0]
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            missing = REQUIRED - tables
            if missing:
                print(f"[ERROR] 缺少表：{', '.join(sorted(missing))}")
                return 1, {"exists": True, "missing_tables": sorted(missing)}
            stocks = conn.execute("SELECT COUNT(*) FROM stocks").fetchone()[0]
            bars, min_date, max_date, covered = conn.execute(
                "SELECT COUNT(*),MIN(date),MAX(date),COUNT(DISTINCT code) FROM daily_bars"
            ).fetchone()
            sectors = conn.execute("SELECT COUNT(*) FROM stock_sectors").fetchone()[0]
            sector_names = conn.execute("SELECT COUNT(DISTINCT sector_type || ':' || sector_name) FROM stock_sectors").fetchone()[0]
            errors = conn.execute("SELECT COUNT(*) FROM build_errors").fetchone()[0] if "build_errors" in tables else 0
            summary = {"path": str(path.resolve()), "integrity": quick, "stocks": stocks,
                       "daily_bars": bars, "stock_sectors": sectors, "min_date": min_date,
                       "max_date": max_date, "covered_stocks": covered, "sector_count": sector_names,
                       "build_errors": errors}
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            if quick != "ok":
                print(f"[ERROR] SQLite quick_check={quick}")
                return 1, summary
            if stocks <= 0 or bars <= 0:
                print("[ERROR] stocks 或 daily_bars 为空")
                return 1, summary
            if sectors <= 0:
                print("[WARNING] stock_sectors 为空；日K库仍可使用。")
            print("ASHARE_SQLITE_OK")
            return 0, summary
    except Exception as exc:
        print(f"[ERROR] 校验失败：{exc}")
        return 1, {"exists": True, "error": str(exc)}


if __name__ == "__main__":
    code, _ = check_database(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DB)
    raise SystemExit(code)

