"""Read-only system diagnostics page."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd
import streamlit as st

from market_db import DB_PATH, init_db
from provider_config import load_provider_config
from stock_pool import read_external_stock_pool
from ui_components import render_page_header, show_df


def render_system_diagnostics_page() -> None:
    render_page_header("系统诊断", "只读检查核心库、外部全市场库、目录和接口配置；不会自动更新数据。")
    init_db()
    with sqlite3.connect(DB_PATH) as conn:
        core_count = conn.execute("SELECT COUNT(*) FROM stock_universe WHERE pool_name='core_500'").fetchone()[0]
        tables = pd.read_sql_query("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name", conn)
    config = load_provider_config()
    ext = read_external_stock_pool(limit=5)
    c1, c2, c3 = st.columns(3)
    c1.metric("核心500记录", core_count)
    c2.metric("主库", "正常" if Path(DB_PATH).exists() else "缺失")
    c3.metric("外部全市场库", "可读" if not ext.empty else "未配置/无数据")
    st.json({"主库路径": str(DB_PATH), "外部库路径": config.get("external_ashare_path")}, expanded=False)
    show_df(tables, 320)
