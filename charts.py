# -*- coding: utf-8 -*-
"""专业交互图表模块：黑底K线 + 分时图 + B/S买卖点。"""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots


PLOTLY_2K_CONFIG = {
    "scrollZoom": False,
    "displaylogo": False,
    "modeBarButtonsToAdd": ["drawline", "eraseshape"],
    "toImageButtonOptions": {
        "format": "png",
        "filename": "kline_2k_export",
        "height": 1440,
        "width": 2560,
        "scale": 2,
    },
}


def get_chart_theme(mode: str = "dark") -> dict:
    """K线/分时图主题。白天模式使用白底黑字，日K上涨为空心红、下跌为深绿。"""
    if mode == "light":
        return {
            "template": "plotly_white",
            "paper": "#ffffff",
            "plot": "#ffffff",
            "text": "#111827",
            "muted": "#64748b",
            "grid": "rgba(15, 23, 42, 0.13)",
            "cross": "rgba(15, 23, 42, 0.38)",
            "up": "#ef4444",
            "up_fill": "rgba(255,255,255,0.0)",
            "down": "#15803d",
            "down_fill": "#15803d",
            "vol_up": "rgba(239, 68, 68, 0.50)",
            "vol_down": "rgba(21, 128, 61, 0.55)",
            "ma5": "#e58f00",
            "ma10": "#7c3aed",
            "ma20": "#0284c7",
            "ma60": "#2563eb",
            "minute": "#0ea5e9",
            "avg": "#f59e0b",
        }
    return {
        "template": "plotly_dark",
        "paper": "#05070b",
        "plot": "#05070b",
        "text": "#e5e7eb",
        "muted": "#94a3b8",
        "grid": "rgba(148, 163, 184, 0.14)",
        "cross": "rgba(226, 232, 240, 0.32)",
        "up": "#ff4d4f",
        "up_fill": "#ff4d4f",
        "down": "#16a34a",
        "down_fill": "#16a34a",
        "vol_up": "rgba(255, 77, 79, 0.62)",
        "vol_down": "rgba(22, 163, 74, 0.58)",
        "ma5": "#facc15",
        "ma10": "#a855f7",
        "ma20": "#0ea5e9",
        "ma60": "#2563eb",
        "minute": "#38bdf8",
        "avg": "#facc15",
    }


def _safe_df(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy()
    for col in ["date", "datetime"]:
        if col in out.columns:
            out[col] = pd.to_datetime(out[col], errors="coerce")
    for col in ["open", "close", "high", "low", "volume", "amount", "MA5", "MA10", "MA20", "MA60", "price"]:
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce")
    return out


def _trade_df(trades: pd.DataFrame | None) -> pd.DataFrame:
    if trades is None or trades.empty:
        return pd.DataFrame()
    t = trades.copy()
    if "date" in t.columns:
        t["date"] = pd.to_datetime(t["date"], errors="coerce")
    if "price" in t.columns:
        t["price"] = pd.to_numeric(t["price"], errors="coerce")
    if "volume" in t.columns:
        t["volume"] = pd.to_numeric(t["volume"], errors="coerce").fillna(0).astype(int)
    t = t.dropna(subset=["date", "price"])
    return t


def _text(value: object) -> str:
    return "" if pd.isna(value) else str(value)


def _is_buy_action(row: pd.Series) -> bool:
    raw = " ".join(_text(row.get(c)).upper() for c in ["side", "action", "action_type"])
    return any(x in raw for x in ["BUY", "ADD", "买", "加", "建仓", "接回", "涔", "鍔", "寤"])


def _is_sell_action(row: pd.Series) -> bool:
    raw = " ".join(_text(row.get(c)).upper() for c in ["side", "action", "action_type"])
    return any(x in raw for x in ["SELL", "CLEAR", "卖", "减", "清仓", "止损", "止盈", "鍗", "鍑", "娓"])


def _avg_cost_from_trades(trades: pd.DataFrame | None) -> float | None:
    t = _trade_df(trades)
    if t.empty:
        return None
    volume = 0
    cost = 0.0
    for _, row in t.sort_values("date").iterrows():
        price = float(row.get("price") or 0)
        qty = int(row.get("volume") or 0)
        if price <= 0 or qty <= 0:
            continue
        if _is_buy_action(row):
            cost += price * qty
            volume += qty
        elif _is_sell_action(row) and volume > 0:
            sell_qty = min(qty, volume)
            avg = cost / volume if volume else 0.0
            cost -= avg * sell_qty
            volume -= sell_qty
    return round(cost / volume, 4) if volume > 0 else None


def _signal_df(signals: pd.DataFrame | None) -> pd.DataFrame:
    if signals is None or signals.empty:
        return pd.DataFrame()
    s = signals.copy()
    if "date" not in s.columns:
        return pd.DataFrame()
    s["date"] = pd.to_datetime(s["date"], errors="coerce")
    if "price" in s.columns:
        s["price"] = pd.to_numeric(s["price"], errors="coerce")
    else:
        s["price"] = pd.NA
    if "signal" not in s.columns:
        if "action" in s.columns:
            s["signal"] = s["action"]
        elif "setup_type" in s.columns:
            s["signal"] = s["setup_type"]
        else:
            s["signal"] = ""
    return s.dropna(subset=["date"])


def _derive_status_tags(df: pd.DataFrame) -> list[tuple[str, str]]:
    if df.empty:
        return []
    last = df.iloc[-1]
    close = float(last.get("close") or 0)
    ma5 = float(last.get("MA5") or 0)
    ma10 = float(last.get("MA10") or 0)
    ma20 = float(last.get("MA20") or 0)
    high20 = float(df["high"].tail(20).max()) if "high" in df.columns and df["high"].notna().any() else 0
    tags: list[tuple[str, str]] = []
    if close > 0 and ma20 > 0 and close >= ma20 and (ma5 <= 0 or ma10 <= 0 or ma5 >= ma10):
        tags.append(("趋势未坏", "#16a34a"))
    if close > 0 and ma20 > 0 and abs(close / ma20 - 1) <= 0.035:
        tags.append(("回踩观察", "#f59e0b"))
    if close > 0 and high20 > 0 and close >= high20 * 0.985:
        tags.append(("突破候选", "#0ea5e9"))
    if close > 0 and ma20 > 0 and close < ma20:
        tags.append(("风险警告", "#ef4444"))
    return tags[:4]


def make_empty_chart(title: str = "暂无数据", mode: str = "dark") -> go.Figure:
    th = get_chart_theme(mode)
    fig = go.Figure()
    fig.add_annotation(
        text="暂无可展示数据",
        x=0.5,
        y=0.5,
        showarrow=False,
        xref="paper",
        yref="paper",
        font=dict(size=22, color=th["muted"]),
    )
    fig.update_layout(
        title=title,
        template=th["template"],
        height=640,
        paper_bgcolor=th["paper"],
        plot_bgcolor=th["plot"],
        font=dict(color=th["text"], family="Microsoft YaHei, Arial"),
        margin=dict(l=18, r=54, t=54, b=24),
    )
    return fig


def _apply_common_layout(fig: go.Figure, title: str, th: dict, height: int, show_rangeslider: bool = False) -> go.Figure:
    fig.update_layout(
        title=dict(text=title, x=0.015, xanchor="left", font=dict(size=18, color=th["text"])),
        template=th["template"],
        height=height,
        paper_bgcolor=th["paper"],
        plot_bgcolor=th["plot"],
        font=dict(color=th["text"], family="Microsoft YaHei, Arial", size=12),
        margin=dict(l=18, r=58, t=56, b=24),
        hovermode="x unified",
        dragmode="pan",
        legend=dict(orientation="h", y=1.035, x=1, xanchor="right", bgcolor="rgba(0,0,0,0)"),
        xaxis_rangeslider_visible=show_rangeslider,
        uirevision=title,
        transition=dict(duration=180, easing="cubic-in-out"),
    )
    fig.update_xaxes(
        showgrid=True,
        gridcolor=th["grid"],
        zeroline=False,
        showspikes=True,
        spikemode="across",
        spikesnap="cursor",
        spikecolor=th["cross"],
        spikethickness=1,
        rangeslider_visible=show_rangeslider,
    )
    fig.update_yaxes(
        showgrid=True,
        gridcolor=th["grid"],
        zeroline=False,
        side="right",
        showspikes=True,
        spikemode="across",
        spikecolor=th["cross"],
        spikethickness=1,
    )
    return fig


def make_equity_curve_chart(
    equity_df: pd.DataFrame,
    trades_df: pd.DataFrame | None = None,
    benchmark: pd.DataFrame | pd.Series | None = None,
    *,
    curve_mode: str = "原始曲线",
    smooth_method: str = "rolling",
    smooth_window: int = 5,
    mode: str = "dark",
    height: int = 640,
    title: str = "回测资金曲线",
) -> go.Figure:
    """Render raw equity truth plus optional visual-only smoothing and diagnostics."""
    x = _safe_df(equity_df)
    th = get_chart_theme(mode)
    value_col = "total_equity" if "total_equity" in x else "equity" if "equity" in x else None
    if x.empty or value_col is None or "date" not in x:
        return make_empty_chart(title, mode)
    x = x.copy()
    x["date"] = pd.to_datetime(x["date"], errors="coerce")
    x["total_equity"] = pd.to_numeric(x[value_col], errors="coerce")
    x = x.dropna(subset=["date", "total_equity"]).sort_values("date").reset_index(drop=True)
    if x.empty:
        return make_empty_chart(title, mode)
    defaults = {"cash": 0.0, "position_value": 0.0, "holding_count": 0, "trade_count": 0,
                "signal_count": 0, "used_ffill_count": 0, "missing_price_count": 0}
    for col, default in defaults.items():
        if col not in x: x[col] = default
        x[col] = pd.to_numeric(x[col], errors="coerce").fillna(default)
    x["daily_return"] = pd.to_numeric(x.get("daily_return"), errors="coerce") if "daily_return" in x else x["total_equity"].pct_change()
    x["daily_return"] = x["daily_return"].fillna(0)
    peak = x["total_equity"].cummax().replace(0, pd.NA)
    x["drawdown"] = pd.to_numeric(x.get("drawdown"), errors="coerce") if "drawdown" in x else x["total_equity"] / peak - 1
    x["drawdown"] = x["drawdown"].fillna(0)
    x["cum_return"] = x["total_equity"] / float(x["total_equity"].iloc[0]) - 1
    window = int(smooth_window) if int(smooth_window) in {3, 5, 10, 20} else 5
    x["smooth_equity"] = (x["total_equity"].ewm(span=window, adjust=False).mean()
                            if str(smooth_method).lower() == "ewm" else x["total_equity"].rolling(window, min_periods=1).mean())

    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=.055, row_heights=[.72, .28])
    custom = list(zip(x["date"].dt.strftime("%Y-%m-%d"), x["daily_return"], x["cum_return"], x["drawdown"],
                      x["cash"], x["position_value"], x["holding_count"], x["used_ffill_count"],
                      x["trade_count"], x["signal_count"], x["missing_price_count"]))
    raw_visible = curve_mode in {"原始曲线", "原始 + 平滑", "raw", "both"}
    smooth_visible = curve_mode in {"视觉平滑曲线", "原始 + 平滑", "smooth", "both"}
    if raw_visible:
        fig.add_trace(go.Scatter(x=x["date"], y=x["total_equity"], mode="lines", name="原始权益",
            line=dict(color="#3b82f6", width=2.4), customdata=custom,
            hovertemplate="日期 %{customdata[0]}<br>总权益 %{y:,.2f}<br>当日收益 %{customdata[1]:.2%}<br>累计收益 %{customdata[2]:.2%}<br>回撤 %{customdata[3]:.2%}<br>现金 %{customdata[4]:,.2f}<br>持仓市值 %{customdata[5]:,.2f}<br>持仓数 %{customdata[6]:.0f}<br>ffill估值数 %{customdata[7]:.0f}<br>当日交易/信号 %{customdata[8]:.0f}/%{customdata[9]:.0f}<br>缺失价格 %{customdata[10]:.0f}<extra></extra>"), row=1, col=1)
    if smooth_visible:
        fig.add_trace(go.Scatter(x=x["date"], y=x["smooth_equity"], mode="lines",
            name=f"平滑辅助（{smooth_method} {window}日）", line=dict(color="#f59e0b", width=2, dash="dot"),
            hovertemplate="日期 %{x|%Y-%m-%d}<br>视觉平滑值 %{y:,.2f}<extra>不替代原始数据</extra>"), row=1, col=1)
    fig.add_trace(go.Scatter(x=x["date"], y=x["cash"], mode="lines", name="现金",
                             line=dict(color="#94a3b8", width=1.2), visible="legendonly"), row=1, col=1)
    fig.add_trace(go.Scatter(x=x["date"], y=x["position_value"], mode="lines", name="持仓",
                             line=dict(color="#10b981", width=1.3), visible="legendonly"), row=1, col=1)

    if benchmark is not None:
        b = benchmark.copy() if isinstance(benchmark, pd.DataFrame) else pd.DataFrame({"value": benchmark})
        if not b.empty:
            bval = next((c for c in ["buy_hold_equity", "benchmark_equity", "equity", "value"] if c in b), None)
            if bval:
                bdate = pd.to_datetime(b["date"], errors="coerce") if "date" in b else x["date"].iloc[:len(b)]
                fig.add_trace(go.Scatter(x=bdate, y=b[bval], mode="lines", name="买入持有基准",
                    line=dict(color="#a855f7", width=1.5, dash="dash")), row=1, col=1)

    fig.add_trace(go.Scatter(x=x["date"], y=x["drawdown"], mode="lines", name="回撤",
                             fill="tozeroy", line=dict(color="#ef4444", width=1.5),
                             hovertemplate="日期 %{x|%Y-%m-%d}<br>回撤 %{y:.2%}<extra></extra>"), row=2, col=1)

    if trades_df is not None and not trades_df.empty:
        t = trades_df.copy()
        dcol = next((c for c in ["trade_date", "datetime", "date"] if c in t), None)
        if dcol:
            t["_date"] = pd.to_datetime(t[dcol], errors="coerce")
            t = pd.merge_asof(t.dropna(subset=["_date"]).sort_values("_date"), x[["date", "total_equity"]], left_on="_date", right_on="date", direction="nearest")
            t["_equity"] = t["total_equity"]
            action_col = "action" if "action" in t else "side" if "side" in t else None
            if action_col:
                for actions, label, symbol, color in [(["BUY", "ADD", "买"], "买入/加仓", "triangle-up", "#22c55e"),
                                                       (["SELL", "REDUCE", "CLEAR", "卖", "减", "清"], "减仓/清仓", "triangle-down", "#ef4444")]:
                    mask = t[action_col].astype(str).apply(lambda s: any(a in s.upper() for a in actions))
                    part = t[mask & t["_date"].notna()]
                    if not part.empty:
                        fig.add_trace(go.Scatter(x=part["_date"], y=part["_equity"], mode="markers", name=label,
                            marker=dict(symbol=symbol, size=10, color=color),
                            showlegend=False,
                            text=part.get("reason", pd.Series("", index=part.index)),
                            hovertemplate="日期 %{x|%Y-%m-%d}<br>权益 %{y:,.2f}<br>原因 %{text}<extra></extra>"), row=1, col=1)

    # Shade no-trade flat intervals and the maximum drawdown span without hiding the curve.
    try:
        from equity_explainer import detect_flat_periods
        for p in detect_flat_periods(x)[:6]:
            fig.add_vrect(x0=p["start_date"], x1=p["end_date"], fillcolor="#64748b", opacity=.08,
                          line_width=0, row=1, col=1)
    except Exception:
        pass
    trough = int(x["drawdown"].idxmin())
    if trough >= 0 and float(x.loc[trough, "drawdown"]) < 0:
        peak_idx = int(x.loc[:trough, "total_equity"].idxmax())
        fig.add_vrect(x0=x.loc[peak_idx, "date"], x1=x.loc[trough, "date"], fillcolor="#ef4444", opacity=.07,
                      line_width=0, row=1, col=1)
    missing_mask = (x["used_ffill_count"] > 0) | (x["missing_price_count"] > 0)
    for _, row in x.loc[missing_mask].head(12).iterrows():
        fig.add_vline(x=row["date"], line_width=.7, line_dash="dot", line_color="#f97316", row=1, col=1)

    fig = _apply_common_layout(fig, title, th, height=max(520, min(700, int(height))), show_rangeslider=False)
    fig.update_layout(
        margin=dict(l=18, r=58, t=96, b=24),
        legend=dict(
            orientation="h", y=1.025, yanchor="bottom", x=.5, xanchor="center",
            bgcolor="rgba(0,0,0,0)", font=dict(color=th["text"], size=11),
        ),
    )
    fig.update_yaxes(title_text="账户权益", tickformat=",.0f", row=1, col=1)
    fig.update_yaxes(title_text="回撤", tickformat=".1%", row=2, col=1)
    return fig


def make_kline_chart(
    df: pd.DataFrame,
    title: str = "日K图",
    trades: pd.DataFrame | None = None,
    signals: pd.DataFrame | None = None,
    mode: str = "dark",
    height: int = 900,
    show_rangeslider: bool = False,
    ma_visible: dict[str, bool] | None = None,
    show_support_lines: bool = True,
    show_volume: bool = True,
    show_trades: bool = True,
    show_signals: bool = True,
    show_cost_line: bool = True,
    cost_price: float | None = None,
    status_tags: list[str] | list[tuple[str, str]] | None = None,
) -> go.Figure:
    df = _safe_df(df)
    th = get_chart_theme(mode)
    if df.empty or not {"date", "open", "high", "low", "close"}.issubset(df.columns):
        return make_empty_chart(title, mode)
    df = df.dropna(subset=["date", "open", "high", "low", "close"]).sort_values("date").reset_index(drop=True)
    if df.empty:
        return make_empty_chart(title, mode)

    # 使用交易日序号作为X轴，压缩周末和节假日空白。
    df["_x"] = list(range(len(df)))
    tick_step = max(1, len(df) // 8)
    tick_idx = list(range(0, len(df), tick_step))
    if len(df) - 1 not in tick_idx:
        tick_idx.append(len(df) - 1)
    tick_text = [pd.to_datetime(df.loc[i, "date"]).strftime("%Y-%m-%d") for i in tick_idx]

    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.035,
        row_heights=[0.74, 0.26],
    )
    fig.add_trace(
        go.Candlestick(
            x=df["_x"],
            open=df["open"],
            high=df["high"],
            low=df["low"],
            close=df["close"],
            name="日K",
            increasing_line_color=th["up"],
            increasing_fillcolor=th.get("up_fill", th["up"]),
            decreasing_line_color=th["down"],
            decreasing_fillcolor=th.get("down_fill", th["down"]),
            whiskerwidth=0.45,
        ),
        row=1,
        col=1,
    )

    ma_config = {
        "MA5": ("MA5", th["ma5"], 2.2),
        "MA10": ("MA10", th["ma10"], 1.8),
        "MA20": ("MA20", th["ma20"], 1.8),
        "MA60": ("MA60", th["ma60"], 1.6),
    }
    ma_visible = ma_visible or {"MA5": True, "MA10": True, "MA20": True, "MA60": True}
    for ma_col, (label, color, width) in ma_config.items():
        if ma_visible.get(ma_col, True) and ma_col in df.columns and df[ma_col].notna().any():
            fig.add_trace(
                go.Scatter(
                    x=df["_x"],
                    y=df[ma_col],
                    mode="lines",
                    name=label,
                    line=dict(width=width, color=color, shape="spline", smoothing=0.35),
                    hovertemplate=f"{label}: %{{y:.2f}}<extra></extra>",
                ),
                row=1,
                col=1,
            )

    if show_volume and "volume" in df.columns:
        colors = [th["vol_up"] if c >= o else th["vol_down"] for o, c in zip(df["open"], df["close"])]
        fig.add_trace(
            go.Bar(
                x=df["_x"],
                y=df["volume"],
                name="成交量",
                marker_color=colors,
                opacity=0.9,
                hovertemplate="成交量: %{y:.0f}<extra></extra>",
            ),
            row=2,
            col=1,
        )

    if show_support_lines:
        aux_lines: list[tuple[str, float, str, str]] = []
        try:
            high20 = float(df["high"].tail(20).max())
            low20 = float(df["low"].tail(20).min())
            aux_lines.extend([("20日高点", high20, "#ef4444", "dash"), ("20日低点", low20, "#22c55e", "dash")])
        except Exception:
            pass
        if "MA20" in df.columns and df["MA20"].notna().any():
            aux_lines.append(("MA20", float(df["MA20"].dropna().iloc[-1]), th["ma20"], "dot"))
        cost_line = cost_price if cost_price is not None else _avg_cost_from_trades(trades)
        if show_cost_line and cost_line:
            aux_lines.append(("成本线", float(cost_line), "#f97316", "longdash"))
        for label, y, color, dash in aux_lines:
            if y and pd.notna(y):
                fig.add_hline(
                    y=y,
                    line=dict(color=color, width=1.2, dash=dash),
                    annotation_text=f"{label} {y:.2f}",
                    annotation_position="right",
                    annotation_font=dict(size=11, color=color),
                    row=1,
                    col=1,
                )

    tdf = _trade_df(trades) if show_trades else pd.DataFrame()
    if not tdf.empty:
        date_to_x = {pd.to_datetime(d).strftime("%Y-%m-%d"): int(x) for d, x in zip(df["date"], df["_x"])}
        tdf["_date_key"] = pd.to_datetime(tdf["date"], errors="coerce").dt.strftime("%Y-%m-%d")
        tdf["_x"] = tdf["_date_key"].map(date_to_x)
        tdf = tdf.dropna(subset=["_x"]).copy()
        tdf["_x"] = tdf["_x"].astype(int)
        buy = tdf[tdf["side"].astype(str).str.contains("买", na=False)].copy()
        sell = tdf[tdf["side"].astype(str).str.contains("卖", na=False)].copy()
        for label, part, color, symbol, yshift in [
            ("买入点", buy, th["up"], "triangle-up", 12),
            ("卖出点", sell, th["down"], "triangle-down", -12),
        ]:
            if part.empty:
                continue
            texts = []
            hover = []
            for i, r in part.reset_index(drop=True).iterrows():
                prefix = "B" if "买" in str(r.get("side")) else "S"
                texts.append(f"{prefix}{i+1}<br>{r.get('price', ''):.2f}")
                hover.append(
                    f"日期：{pd.to_datetime(r.get('date')).strftime('%Y-%m-%d')}<br>"
                    f"方向：{r.get('side','')}｜{r.get('action_type','')}<br>"
                    f"价格：{float(r.get('price',0)):.2f}<br>"
                    f"数量：{int(r.get('volume',0))}股<br>"
                    f"理由：{r.get('reason','')}<br>"
                    f"本子：{r.get('note','')}"
                )
            fig.add_trace(
                go.Scatter(
                    x=part["_x"],
                    y=part["price"],
                    mode="markers+text",
                    name=label,
                    marker=dict(symbol=symbol, size=15, color=color, line=dict(color="#ffffff", width=1.2)),
                    text=texts,
                    textposition="top center" if yshift > 0 else "bottom center",
                    textfont=dict(size=11, color=color),
                    hovertext=hover,
                    hoverinfo="text",
                ),
                row=1,
                col=1,
            )

        trade_parts = [
            ("BUY/ADD", tdf[tdf.apply(_is_buy_action, axis=1)].copy(), th["up"], "triangle-up", "B"),
            ("SELL/CLEAR", tdf[tdf.apply(_is_sell_action, axis=1)].copy(), th["down"], "triangle-down", "S"),
        ]
        for label, part, color, symbol, prefix in trade_parts:
            if part.empty:
                continue
            hover = [
                f"日期：{pd.to_datetime(r.get('date')).strftime('%Y-%m-%d')}<br>"
                f"动作：{r.get('side','')} {r.get('action','')} {r.get('action_type','')}<br>"
                f"价格：{float(r.get('price',0)):.2f}<br>"
                f"股数：{int(r.get('volume',0))}<br>"
                f"理由：{r.get('reason','')}<br>"
                f"备注：{r.get('note','')}"
                for _, r in part.iterrows()
            ]
            fig.add_trace(
                go.Scatter(
                    x=part["_x"],
                    y=part["price"],
                    mode="markers",
                    name=label,
                    marker=dict(symbol=symbol, size=18, color=color, line=dict(color="#ffffff", width=1.5)),
                    text=[prefix] * len(part),
                    hovertext=hover,
                    hoverinfo="text",
                ),
                row=1,
                col=1,
            )

    sdf = _signal_df(signals) if show_signals else pd.DataFrame()
    if not sdf.empty:
        date_to_x = {pd.to_datetime(d).strftime("%Y-%m-%d"): int(x) for d, x in zip(df["date"], df["_x"])}
        close_by_x = dict(zip(df["_x"], df["close"]))
        sdf["_date_key"] = pd.to_datetime(sdf["date"], errors="coerce").dt.strftime("%Y-%m-%d")
        sdf["_x"] = sdf["_date_key"].map(date_to_x)
        sdf = sdf.dropna(subset=["_x"]).copy()
        sdf["_x"] = sdf["_x"].astype(int)
        sdf["price"] = sdf.apply(lambda r: r["price"] if pd.notna(r.get("price")) else close_by_x.get(r["_x"]), axis=1)
        signal_styles = {
            "buy_candidate": ("买入候选", "triangle-up", "#22c55e"),
            "add": ("加仓信号", "triangle-up", "#0ea5e9"),
            "reduce": ("减仓信号", "triangle-down", "#f59e0b"),
            "clear": ("清仓信号", "triangle-down", "#ef4444"),
        }
        for key, (label, symbol, color) in signal_styles.items():
            part = sdf[sdf["signal"].astype(str).str.lower().str.contains(key, na=False)].copy()
            if part.empty:
                continue
            hover = [
                f"日期：{pd.to_datetime(r.get('date')).strftime('%Y-%m-%d')}<br>信号：{r.get('signal','')}<br>价格：{float(r.get('price') or 0):.2f}<br>理由：{r.get('reason','')}"
                for _, r in part.iterrows()
            ]
            fig.add_trace(
                go.Scatter(
                    x=part["_x"],
                    y=part["price"],
                    mode="markers",
                    name=label,
                    marker=dict(symbol=symbol, size=11, color=color, line=dict(color="#ffffff", width=0.8)),
                    hovertext=hover,
                    hoverinfo="text",
                ),
                row=1,
                col=1,
            )

    fig = _apply_common_layout(fig, title, th, height=height, show_rangeslider=show_rangeslider)
    tags_raw = status_tags if status_tags is not None else _derive_status_tags(df)
    tags: list[tuple[str, str]] = []
    for item in tags_raw or []:
        if isinstance(item, tuple):
            tags.append((str(item[0]), str(item[1])))
        else:
            color_map = {"趋势未坏": "#16a34a", "回踩观察": "#f59e0b", "突破候选": "#0ea5e9", "风险警告": "#ef4444"}
            tags.append((str(item), color_map.get(str(item), th["muted"])))
    for idx, (label, color) in enumerate(tags[:4]):
        fig.add_annotation(
            x=0.99 - idx * 0.115,
            y=1.08,
            xref="paper",
            yref="paper",
            text=label,
            showarrow=False,
            align="center",
            font=dict(size=11, color="#ffffff"),
            bgcolor=color,
            bordercolor=color,
            borderpad=4,
        )
    fig.update_xaxes(type="linear", tickmode="array", tickvals=tick_idx, ticktext=tick_text, range=[max(-3, len(df)-180), len(df)+3], row=1, col=1)
    fig.update_xaxes(type="linear", tickmode="array", tickvals=tick_idx, ticktext=tick_text, range=[max(-3, len(df)-180), len(df)+3], row=2, col=1)
    # 自动设置价格区间上下边界，避免K线被压缩到难以观察；仍允许工具栏局部缩放。
    try:
        y_low = float(df["low"].tail(180).min())
        y_high = float(df["high"].tail(180).max())
        pad = max((y_high - y_low) * 0.08, y_high * 0.01)
        fig.update_yaxes(title_text="价格", range=[y_low - pad, y_high + pad], row=1, col=1, fixedrange=False)
    except Exception:
        fig.update_yaxes(title_text="价格", row=1, col=1)
    fig.update_yaxes(title_text="成交量", row=2, col=1, fixedrange=False)
    return fig



def _make_intraday_axis(df: pd.DataFrame, x_col: str):
    """把A股分时的午休时间压缩掉。

    交易时间轴：
    - 09:30 -> 0
    - 11:30 -> 120
    - 13:00 -> 120
    - 15:00 -> 240

    这样 11:30 到 13:00 不会在图上留出一大段空白，
    视觉效果更接近同花顺/东方财富这类交易软件的分时图。
    """
    dt = pd.to_datetime(df[x_col], errors="coerce")
    minutes = dt.dt.hour * 60 + dt.dt.minute

    morning_start = 9 * 60 + 30
    morning_end = 11 * 60 + 30
    afternoon_start = 13 * 60
    afternoon_end = 15 * 60

    # 只保留正常交易时段；午休时间和异常时间不画线。
    valid = ((minutes >= morning_start) & (minutes <= morning_end)) | ((minutes >= afternoon_start) & (minutes <= afternoon_end))
    out = df.loc[valid].copy()
    dt = dt.loc[valid]
    minutes = minutes.loc[valid]

    session_x = []
    for m in minutes:
        if m <= morning_end:
            session_x.append(int(m - morning_start))
        else:
            # 13:00 与 11:30 压缩到同一位置120。
            session_x.append(int((morning_end - morning_start) + (m - afternoon_start)))

    out["_session_x"] = session_x
    out["_time_label"] = dt.dt.strftime("%Y-%m-%d %H:%M")
    return out


def _apply_intraday_xaxis(fig: go.Figure, has_volume: bool) -> go.Figure:
    """分时图专用X轴：压缩午休，显示真实交易时间刻度。"""
    tickvals = [0, 30, 60, 90, 120, 150, 180, 210, 240]
    ticktext = ["09:30", "10:00", "10:30", "11:00", "11:30/13:00", "13:30", "14:00", "14:30", "15:00"]
    fig.update_xaxes(
        type="linear",
        range=[-3, 243],
        tickmode="array",
        tickvals=tickvals,
        ticktext=ticktext,
        showspikes=True,
        spikemode="across",
        spikesnap="cursor",
        spikethickness=1,
        row=1,
        col=1,
    )
    if has_volume:
        fig.update_xaxes(
            type="linear",
            range=[-3, 243],
            tickmode="array",
            tickvals=tickvals,
            ticktext=ticktext,
            showspikes=True,
            spikemode="across",
            spikesnap="cursor",
            spikethickness=1,
            row=2,
            col=1,
        )
    return fig


def make_minute_chart(
    df: pd.DataFrame,
    title: str = "分时图",
    mode: str = "dark",
    height: int = 560,
    show_avg: bool = True,
) -> go.Figure:
    df = _safe_df(df)
    th = get_chart_theme(mode)
    if df.empty:
        return make_empty_chart(title, mode)

    x_col = "datetime" if "datetime" in df.columns else "date" if "date" in df.columns else "time" if "time" in df.columns else None
    if x_col is None or "close" not in df.columns:
        return make_empty_chart(title, mode)

    df = df.dropna(subset=[x_col, "close"]).sort_values(x_col)
    if df.empty:
        return make_empty_chart(title, mode)

    # 尽量只显示最近一个交易日/最新日期，避免多日分钟线压缩。
    if pd.api.types.is_datetime64_any_dtype(df[x_col]) and len(df) > 0:
        last_day = df[x_col].dt.date.max()
        today_df = df[df[x_col].dt.date == last_day]
        if len(today_df) >= 20:
            df = today_df

    # A股分时专用：压缩 11:30-13:00 午休时间。
    # 11:30 与 13:00 在X轴上共用同一个位置，避免中间出现空白断层。
    use_intraday_axis = pd.api.types.is_datetime64_any_dtype(df[x_col])
    if use_intraday_axis:
        df = _make_intraday_axis(df, x_col)
        if df.empty:
            return make_empty_chart(title, mode)
        plot_x = df["_session_x"]
        hover_time = df["_time_label"]
    else:
        plot_x = df[x_col]
        hover_time = df[x_col].astype(str)

    has_volume = "volume" in df.columns and df["volume"].notna().any()
    if has_volume:
        fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.035, row_heights=[0.72, 0.28])
    else:
        fig = make_subplots(rows=1, cols=1)

    custom_price = pd.DataFrame({"time": hover_time, "close": df["close"]})
    fig.add_trace(
        go.Scatter(
            x=plot_x,
            y=df["close"],
            mode="lines",
            name="分时价",
            line=dict(width=2.4, color=th["minute"], shape="spline", smoothing=0.45),
            customdata=custom_price[["time", "close"]].to_numpy(),
            hovertemplate="%{customdata[0]}<br>价格: %{customdata[1]:.2f}<extra></extra>",
        ),
        row=1,
        col=1,
    )

    if show_avg:
        # 用分钟收盘价做简化均价线；不是严格成交额加权均价，但适合观察走势。
        avg = df["close"].expanding().mean()
        custom_avg = pd.DataFrame({"time": hover_time, "avg": avg})
        fig.add_trace(
            go.Scatter(
                x=plot_x,
                y=avg,
                mode="lines",
                name="均价线",
                line=dict(width=1.7, color=th["avg"], shape="spline", smoothing=0.55),
                customdata=custom_avg[["time", "avg"]].to_numpy(),
                hovertemplate="%{customdata[0]}<br>均价: %{customdata[1]:.2f}<extra></extra>",
            ),
            row=1,
            col=1,
        )

    if has_volume:
        custom_vol = pd.DataFrame({"time": hover_time, "volume": df["volume"]})
        fig.add_trace(
            go.Bar(
                x=plot_x,
                y=df["volume"],
                name="分时量",
                marker_color="rgba(148, 163, 184, 0.45)",
                opacity=0.75,
                customdata=custom_vol[["time", "volume"]].to_numpy(),
                hovertemplate="%{customdata[0]}<br>分时量: %{customdata[1]:,.0f}<extra></extra>",
            ),
            row=2,
            col=1,
        )

    fig = _apply_common_layout(fig, title, th, height=height, show_rangeslider=False)
    try:
        y_low = float(df["close"].min())
        y_high = float(df["close"].max())
        pad = max((y_high - y_low) * 0.12, y_high * 0.003)
        fig.update_yaxes(title_text="价格", range=[y_low - pad, y_high + pad], row=1, col=1, fixedrange=False)
    except Exception:
        fig.update_yaxes(title_text="价格", row=1, col=1)
    if has_volume:
        fig.update_yaxes(title_text="分时量", row=2, col=1, fixedrange=False)

    if use_intraday_axis:
        fig = _apply_intraday_xaxis(fig, has_volume=has_volume)

    # 分时图更适合水平拖动/缩放，禁用日期range slider，减少视觉干扰。
    fig.update_layout(hovermode="x unified")
    return fig
