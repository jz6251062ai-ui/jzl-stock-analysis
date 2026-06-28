# -*- coding: utf-8 -*-
"""Streamlit 页面：AI虚拟交易员，默认 DeepSeek，预留 OpenAI。

V3.5 关键逻辑：
1. 行情/策略粗筛可以每10秒持续运行。
2. 脚本规则引擎先判断是否触发策略条件；没有触发则不调用AI，节省API费用。
3. 触发后才调用 DeepSeek / OpenAI，输出结构化JSON交易语言。
4. AI动作必须经过审计器；审计通过后才写入虚拟盘和K线B/S标注。
5. 自动模式带交易冷却，防止同一只股票在同一个信号附近反复买卖。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import json
import os
import subprocess
import sys
import time

import pandas as pd
import streamlit as st

from ai_agent import (
    DEEPSEEK_MODEL_DEFAULT,
    OPENAI_MODEL_DEFAULT,
    PROVIDER_DEEPSEEK,
    PROVIDER_OPENAI,
    build_ai_prompt,
    call_ai_json,
    check_api_key,
    provider_label,
)
from ai_decision_audit import audit_ai_decision
from market_state_builder import build_market_state
from paper_trader import (
    build_portfolio_snapshot,
    check_account_risk,
    default_risk_config,
    execute_paper_order,
    export_paper_data,
    load_account_ledger,
    load_ai_logs,
    load_paper_trades,
    load_positions,
    save_ai_decision_log,
)
from strategy_engine import evaluate_strategy
from strategy_loader import list_execution_strategies, load_strategy
from watchlist_manager import load_watchlist
from ui_components import mark_heavy_action, metric_card, render_data_source_badge, render_page_header, show_df


AUTO_RUNNING_KEY = "jzl_ai_trader_auto_running"
AUTO_LAST_RUN_KEY = "jzl_ai_trader_auto_last_run"
AUTO_LAST_SUMMARY_KEY = "jzl_ai_trader_auto_last_summary"
AUTO_NOTICE_KEY = "jzl_ai_trader_notice"

# 自动运行状态持久化文件。
# 说明：Streamlit 页面刷新后 session_state 可能重建，
# 因此不能只把“持续运行中”存在内存里；否则 10 秒刷新一次页面后会自动停止。
# 这里把运行状态和参数写入本地 JSON，页面刷新后再恢复。
AUTO_STATE_PATH = Path("data") / "ai_auto_trader_state.json"
WORKER_HEARTBEAT_PATH = Path("data") / "ai_auto_worker_heartbeat.json"
WORKER_LOG_PATH = Path("data") / "ai_auto_worker_log.csv"

TRADE_ACTIONS = {"PAPER_BUY", "PAPER_ADD", "PAPER_SELL", "PAPER_CLEAR"}


def _load_auto_state_file() -> dict:
    """读取自动运行状态。读不到时返回空字典。"""
    try:
        if AUTO_STATE_PATH.exists():
            return json.loads(AUTO_STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _save_auto_state_file(state: dict) -> None:
    """保存自动运行状态。用于防止页面自动刷新后持续运行丢失。"""
    tmp = None
    try:
        AUTO_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        state = dict(state or {})
        state["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        payload = json.dumps(state, ensure_ascii=False, indent=2)
        for attempt in range(6):
            tmp = AUTO_STATE_PATH.with_name(
                f"{AUTO_STATE_PATH.name}.{os.getpid()}.{time.time_ns()}.{attempt}.tmp"
            )
            try:
                tmp.write_text(payload, encoding="utf-8")
                os.replace(tmp, AUTO_STATE_PATH)
                return
            except PermissionError:
                time.sleep(0.08 * (attempt + 1))
            finally:
                try:
                    if tmp.exists():
                        tmp.unlink()
                except Exception:
                    pass
    except Exception:
        # 自动运行状态保存失败不应导致交易页面崩溃。
        pass


def _set_auto_running(running: bool, config: dict | None = None, shutdown_requested: bool = False) -> None:
    """同时写入 session_state 和本地 JSON 文件。"""
    old = _load_auto_state_file()
    if config:
        old.update(config)
    old["running"] = bool(running)
    old["shutdown_requested"] = bool(shutdown_requested)
    _save_auto_state_file(old)
    st.session_state[AUTO_RUNNING_KEY] = bool(running)


def _restore_auto_running_from_file() -> dict:
    """页面加载时从本地文件恢复持续运行状态。"""
    state = _load_auto_state_file()
    if "running" in state:
        # 状态文件是页面、BAT 和后台进程之间的共同事实来源。
        # 即使当前浏览器 session 仍记着 True，也必须接受外部暂停/关闭请求。
        st.session_state[AUTO_RUNNING_KEY] = bool(state.get("running"))
    elif AUTO_RUNNING_KEY not in st.session_state:
        st.session_state[AUTO_RUNNING_KEY] = False
    return state




def _load_worker_heartbeat() -> dict:
    """读取后台守护进程心跳；读不到说明后台暂未启动或尚未写入。"""
    try:
        if WORKER_HEARTBEAT_PATH.exists():
            return json.loads(WORKER_HEARTBEAT_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _worker_recently_alive(max_age_seconds: int = 45) -> tuple[bool, dict]:
    """判断后台守护进程最近是否有心跳。"""
    hb = _load_worker_heartbeat()
    t = _parse_dt(hb.get("time")) if hb else None
    if not t:
        return False, hb
    age = (datetime.now() - t).total_seconds()
    return age <= max_age_seconds, hb


def _start_background_worker() -> tuple[bool, str]:
    """尝试从页面启动独立后台守护进程。

    注意：后台真正执行轮询，页面只负责写状态和显示心跳。
    这样浏览器页面刷新不会导致持续运行丢失，也避免页面刷新重复执行交易。
    """
    alive, hb = _worker_recently_alive(max_age_seconds=45)
    if alive:
        return True, f"后台已在运行，最近心跳：{hb.get('time')}，状态：{hb.get('status')}"

    py = Path("ai_auto_worker.py").resolve()
    try:
        if py.exists():
            creationflags = 0
            if os.name == "nt":
                creationflags = (
                    getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                    | getattr(subprocess, "CREATE_NO_WINDOW", 0)
                )
            subprocess.Popen(
                [sys.executable, "-u", str(py)],
                cwd=str(Path.cwd()),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
            # 给新进程短暂时间写入首次心跳，避免页面立刻重跑时误判未启动并重复拉起。
            for _ in range(20):
                time.sleep(0.1)
                started, started_hb = _worker_recently_alive(max_age_seconds=15)
                if started:
                    return True, f"后台守护进程已启动；首次心跳：{started_hb.get('time')}。"
            return True, "后台守护进程已提交启动；心跳可能稍后出现。"
        return False, "未找到 ai_auto_worker.py，无法启动后台。"
    except Exception as exc:
        return False, f"启动后台失败：{exc}"

def _safe_show_df(df: pd.DataFrame, height: int = 280):
    show_df(df, height=height)


def _parse_dt(value: str):
    if not value:
        return None
    try:
        return datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None


def _recent_trade_blocked(code: str, cooldown_seconds: int) -> tuple[bool, str]:
    """自动模式交易冷却：避免同一股票在几分钟内被重复执行。"""
    if not cooldown_seconds or cooldown_seconds <= 0:
        return False, ""
    df = load_paper_trades()
    if df is None or df.empty:
        return False, ""
    code = str(code).zfill(6)[-6:]
    x = df[df["code"].astype(str).str.zfill(6) == code].copy()
    if x.empty or "datetime" not in x.columns:
        return False, ""
    # load_paper_trades 默认按 datetime 倒序；保险起见仍然再取最大时间
    times = [_parse_dt(v) for v in x["datetime"].tolist()]
    times = [t for t in times if t is not None]
    if not times:
        return False, ""
    last = max(times)
    delta = (datetime.now() - last).total_seconds()
    if delta < cooldown_seconds:
        remain = int(cooldown_seconds - delta)
        return True, f"同一股票交易冷却中，距离上次虚拟交易约{int(delta)}秒，剩余约{remain}秒。"
    return False, ""


def _make_watch_decision(state: dict, strategy_id: str, reason: list[str], risk: list[str] | None = None, audit_status: str = "code_skip_ai") -> dict:
    return {
        "action": "WATCH",
        "code": state.get("code"),
        "name": state.get("name"),
        "strategy_id": strategy_id,
        "setup_type": "watch",
        "confidence": "low",
        "reason": reason,
        "risk": risk or [],
        "order": None,
        "execution_plan": ["继续等待策略触发或二次确认"],
        "invalid_if": [],
        "review_note": "脚本粗筛未放行，未调用AI。",
        "need_human_review": True,
        "audit_status": audit_status,
    }


def _run_one(
    code: str,
    name: str,
    strategy_id: str,
    virtual_cash: float,
    max_positions: int,
    force_ai: bool,
    execute_trade: bool,
    sync_trade_records: bool,
    provider: str,
    model: str,
    trade_cooldown_seconds: int = 0,
    risk_config: dict | None = None,
    fee_rate: float = 0.0003,
    margin_mode: bool = False,
):
    """运行一只股票的一轮判断。

    流程：
    build_market_state -> evaluate_strategy -> 是否调用AI -> audit -> paper execution
    """
    strategy = load_strategy(strategy_id)
    state = build_market_state(code=code, name=name, strategy_id=strategy_id, virtual_cash=virtual_cash, max_positions=max_positions)
    rule_signal = evaluate_strategy(strategy, state)

    # 没触发时，不调用AI。这就是“每10秒脚本粗略判断，没问题才调用AI”的核心。
    if not force_ai and not rule_signal.get("should_call_ai"):
        final_decision = _make_watch_decision(
            state,
            strategy_id,
            reason=rule_signal.get("reason", ["当前未触发策略条件"]),
            risk=rule_signal.get("missing_required", []) + rule_signal.get("forbidden_hit", []),
            audit_status="code_skip_ai",
        )
        save_ai_decision_log(state, rule_signal, "未调用AI：规则未触发", final_decision, final_decision)
        return state, rule_signal, "未调用AI：规则未触发", final_decision, final_decision, {"executed": False, "message": "规则未触发，未调用AI，未执行"}

    # 自动执行时，同一只股票设置冷却；清仓类硬风控不拦截，其他交易信号先冷却。
    preferred_action = rule_signal.get("preferred_action")
    if not force_ai and preferred_action in TRADE_ACTIONS and preferred_action != "PAPER_CLEAR":
        blocked, msg = _recent_trade_blocked(code, int(trade_cooldown_seconds or 0))
        if blocked:
            final_decision = _make_watch_decision(
                state,
                strategy_id,
                reason=["策略触发，但处于自动交易冷却期，暂不调用AI"],
                risk=[msg],
                audit_status="cooldown_skip_ai",
            )
            save_ai_decision_log(state, rule_signal, "未调用AI：交易冷却中", final_decision, final_decision)
            return state, rule_signal, "未调用AI：交易冷却中", final_decision, final_decision, {"executed": False, "message": msg}

    prompt = build_ai_prompt(state, strategy, rule_signal)
    raw_text, ai_decision = call_ai_json(prompt, provider=provider, model=model)
    final_decision = audit_ai_decision(state, ai_decision, strategy)
    save_ai_decision_log(state, rule_signal, raw_text, ai_decision, final_decision)

    exec_result = {"executed": False, "message": "仅判断，未执行虚拟交易"}
    if execute_trade and final_decision.get("audit_status") == "passed" and final_decision.get("action") in TRADE_ACTIONS:
        exec_result = execute_paper_order(
            final_decision,
            state,
            virtual_cash=virtual_cash,
            sync_trade_records=sync_trade_records,
            risk_config=risk_config,
            fee_rate=fee_rate,
            margin_mode=margin_mode,
        )
    return state, rule_signal, raw_text, ai_decision, final_decision, exec_result


def _render_one_result(code: str, name: str, state: dict, rule_signal: dict, raw_text, ai_decision: dict, final_decision: dict, exec_result: dict, expanded: bool = False):
    st.markdown(f"### {code} {name}")
    if st.button("查看K线", key=f"ai_to_kline_{code}", width="stretch"):
        st.session_state["chart_focus_code"] = str(code).zfill(6)[-6:]
        st.session_state["current_page"] = "专业K线 / 分时"
        st.rerun()
    m1, m2, m3, m4, m5, m6 = st.columns(6)
    with m1: st.metric("当前价", state.get("price"))
    with m2: st.metric("MA5", state.get("ma5"))
    with m3: st.metric("MA10", state.get("ma10"))
    with m4: st.metric("MA20", state.get("ma20"))
    with m5: st.metric("粗筛", "触发" if rule_signal.get("should_call_ai") else "未触发")
    with m6: st.metric("最终动作", final_decision.get("action"))

    with st.expander("查看本轮规则/AI/审计明细", expanded=expanded):
        t1, t2, t3 = st.tabs(["脚本粗筛", "AI原始输出", "审计后决策"])
        with t1:
            st.json(rule_signal)
            st.caption("should_call_ai=false 时不会调用AI。自动模式每10秒只做脚本粗筛，触发候选后才消耗API。")
        with t2:
            st.code(raw_text, language="json" if str(raw_text).strip().startswith("{") else "text")
        with t3:
            st.json(final_decision)
            if exec_result.get("executed"):
                st.success(exec_result.get("message"))
            else:
                st.info(exec_result.get("message"))


def _run_batch(
    selected: list[str],
    universe: dict,
    parse_code,
    strategy_id: str,
    virtual_cash: float,
    max_positions: int,
    force_ai: bool,
    execute_trade: bool,
    sync_trade_records: bool,
    provider: str,
    model: str,
    trade_cooldown_seconds: int,
    risk_config: dict | None = None,
    fee_rate: float = 0.0003,
    margin_mode: bool = False,
    render: bool = True,
):
    results = []
    for label in selected:
        code = parse_code(label)
        name = universe.get(code, code)
        with st.spinner(f"正在粗筛/判断 {code} {name} ..."):
            state, rule_signal, raw_text, ai_decision, final_decision, exec_result = _run_one(
                code=code,
                name=name,
                strategy_id=strategy_id,
                virtual_cash=virtual_cash,
                max_positions=int(max_positions),
                force_ai=force_ai,
                execute_trade=execute_trade,
                sync_trade_records=sync_trade_records,
                provider=provider,
                model=model,
                trade_cooldown_seconds=trade_cooldown_seconds,
                risk_config=risk_config,
                fee_rate=fee_rate,
                margin_mode=margin_mode,
            )
        results.append({
            "code": code,
            "name": name,
            "state": state,
            "rule_signal": rule_signal,
            "raw_text": raw_text,
            "ai_decision": ai_decision,
            "final_decision": final_decision,
            "exec_result": exec_result,
        })
        if render:
            _render_one_result(code, name, state, rule_signal, raw_text, ai_decision, final_decision, exec_result, expanded=False)
    return results


def _fmt_money(value: float) -> str:
    try:
        return f"{float(value):,.0f}"
    except Exception:
        return "--"


def _fmt_signed_money(value: float) -> str:
    try:
        return f"{float(value):+,.0f}"
    except Exception:
        return "--"


def _fmt_pct(value: float, signed: bool = False) -> str:
    try:
        return f"{float(value):+.2f}%" if signed else f"{float(value):.2f}%"
    except Exception:
        return "--"


def _paper_data_stamp() -> tuple[int, int, int]:
    stamps = []
    for path in (Path("paper_positions.csv"), Path("paper_trades.csv"), Path("paper_account_ledger.csv")):
        try:
            stamps.append(path.stat().st_mtime_ns)
        except Exception:
            stamps.append(0)
    return stamps[0], stamps[1], stamps[2]


@st.cache_data(ttl=3, show_spinner=False)
def _cached_portfolio_snapshot(virtual_cash: float, positions_stamp: int, trades_stamp: int, offline_mode: bool) -> dict:
    return build_portfolio_snapshot(virtual_cash, offline_mode=offline_mode)


def _portfolio_snapshot(virtual_cash: float, force_refresh: bool = False, offline_mode: bool = True) -> dict:
    if force_refresh:
        _cached_portfolio_snapshot.clear()
    positions_stamp, trades_stamp, ledger_stamp = _paper_data_stamp()
    return _cached_portfolio_snapshot(float(virtual_cash), positions_stamp, trades_stamp + ledger_stamp, bool(offline_mode))


def _portfolio_display_df(snapshot: dict) -> pd.DataFrame:
    df = snapshot.get("positions")
    if df is None or df.empty:
        return pd.DataFrame()
    columns = {
        "code": "代码",
        "name": "名称",
        "volume": "持股数",
        "cost_price": "成本价",
        "current_price": "当前价",
        "cost_value": "持仓成本",
        "market_value": "当前市值",
        "position_pct": "仓位占比(%)",
        "unrealized_pnl": "浮盈浮亏",
        "unrealized_return_pct": "浮动收益率(%)",
        "realized_pnl": "已实现收益",
        "price_source": "价格来源",
        "quote_time": "行情时间",
        "updated_at": "持仓更新时间",
    }
    return df.rename(columns=columns)[list(columns.values())]


def _portfolio_display_df(snapshot: dict) -> pd.DataFrame:
    df = snapshot.get("positions")
    if df is None or df.empty:
        return pd.DataFrame()
    columns = {
        "code": "代码",
        "name": "名称",
        "volume": "持股数",
        "cost_price": "成本价",
        "current_price": "当前价",
        "cost_value": "持仓成本",
        "market_value": "当前市值",
        "position_pct": "单票仓位占比(%)",
        "unrealized_pnl": "浮盈浮亏",
        "unrealized_return_pct": "浮动收益率(%)",
        "cost_return_pct": "距成本涨跌幅(%)",
        "realized_pnl": "已实现收益",
        "strategy_source": "策略来源",
        "last_ai_reason": "最近一次AI理由",
        "current_signal": "当前触发信号",
        "price_source": "价格来源",
        "quote_time": "行情时间",
        "updated_at": "持仓更新时间",
    }
    renamed = df.rename(columns=columns)
    ordered = [c for c in columns.values() if c in renamed.columns]
    rest = [c for c in renamed.columns if c not in ordered]
    return renamed[ordered + rest]


def _heartbeat_table(hb: dict) -> pd.DataFrame:
    if not hb:
        return pd.DataFrame([{"status": "未检测到心跳"}])
    keep = ["time", "status", "pid", "strategy_id", "selection_mode", "selected_count", "current_code", "selected_codes", "message"]
    return pd.DataFrame([{k: hb.get(k, "") for k in keep if k in hb}])


def _inject_ai_selector_css() -> None:
    st.markdown(
        """
        <style>
        div[data-testid="stExpander"]:has(.jzl-ai-selector-marker)
        div[data-testid="stMultiSelect"] div[data-baseweb="select"] > div {
            max-height: 220px !important;
            min-height: 42px !important;
            overflow-y: auto !important;
            overflow-x: hidden !important;
            align-content: flex-start !important;
            align-items: flex-start !important;
            padding-right: 8px !important;
        }
        div[data-testid="stExpander"]:has(.jzl-ai-selector-marker)
        div[data-testid="stMultiSelect"] {
            position: relative !important;
            z-index: 1 !important;
        }
        div[data-testid="stExpander"]:has(.jzl-ai-selector-marker)
        div[data-baseweb="tag"] {
            flex: 0 0 auto !important;
            max-width: 240px !important;
        }
        .jzl-ai-selector-marker {
            display: none;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _selected_stock_df(codes: list[str], universe: dict) -> pd.DataFrame:
    return pd.DataFrame(
        [{"code": code, "name": universe.get(code, code)} for code in codes]
    )


def page_ai_virtual_trader(universe_options_func=None, option_label_func=None, parse_code_func=None):
    _inject_ai_selector_css()
    render_page_header("AI交易员", "虚拟盘模拟，不连接券商；脚本先粗筛，触发后才调用 AI。")

    # 只显示“买卖执行策略”，过滤掉选股评分策略和AI语言策略，避免误选后无法执行。
    strategies = list_execution_strategies()
    if not strategies:
        st.error("未找到可执行的买卖策略文件。请检查 strategies/jzl_wave_core_v1.yaml。")
        return

    universe = universe_options_func() if universe_options_func else {}
    option_label = option_label_func or (lambda c, m: f"{c} {m.get(c, c)}")
    parse_code = parse_code_func or (lambda label: str(label).split()[0].zfill(6)[-6:])
    watch_df = load_watchlist()
    watch_codes = [c for c in watch_df["code"].astype(str).str.zfill(6).tolist() if c in universe]
    base_codes = watch_codes
    labels = [option_label(c, universe) for c in universe.keys()]

    # 页面刷新后恢复上一次“持续运行”的配置。
    # 这样 10 秒自动刷新不会把持续运行状态冲掉。
    auto_file_state = _restore_auto_running_from_file()
    saved_provider = auto_file_state.get("provider", PROVIDER_DEEPSEEK)
    saved_model = auto_file_state.get("model")
    saved_strategy_id = auto_file_state.get("strategy_id")
    saved_selected_codes = [str(x).zfill(6)[-6:] for x in auto_file_state.get("selected_codes", [])]
    saved_selection_mode = str(auto_file_state.get("selection_mode") or "")
    selection_modes = ["收藏自选", "手动多选", "全部股票池"]
    if saved_selection_mode not in selection_modes:
        if universe and len(saved_selected_codes) == len(universe) and set(saved_selected_codes) == set(universe.keys()):
            saved_selection_mode = "全部股票池"
        elif saved_selected_codes and set(saved_selected_codes).issubset(set(watch_codes)):
            saved_selection_mode = "收藏自选"
        else:
            saved_selection_mode = "手动多选"

    summary_box = st.container()
    run_tab, settings_tab, logs_tab = st.tabs(["运行总览", "AI设置 / 策略设置", "持仓与日志"])

    with settings_tab:
        st.markdown("### AI设置")
        c1, c2, c3 = st.columns([1.2, 1.6, 1.2])
        with c1:
            provider_options = [PROVIDER_DEEPSEEK, PROVIDER_OPENAI]
            provider_index = provider_options.index(saved_provider) if saved_provider in provider_options else 0
            provider = st.selectbox("AI来源", provider_options, index=provider_index, format_func=provider_label)
        with c2:
            default_model = DEEPSEEK_MODEL_DEFAULT if provider == PROVIDER_DEEPSEEK else OPENAI_MODEL_DEFAULT
            model = st.text_input("模型名称", value=saved_model or default_model)
        with c3:
            ok, msg = check_api_key(provider)
            if ok:
                st.success("Key正常")
            else:
                st.error("Key未就绪")
            st.caption(msg)

        st.markdown("### 策略设置")
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            strategy_keys = list(strategies.keys())
            strategy_index = strategy_keys.index(saved_strategy_id) if saved_strategy_id in strategy_keys else 0
            strategy_id = st.selectbox("选择策略", strategy_keys, index=strategy_index, format_func=lambda sid: f"{sid}｜{strategies[sid]}")
        with c2:
            virtual_cash = st.number_input("虚拟本金", min_value=10000.0, value=float(auto_file_state.get("virtual_cash", 100000.0)), step=10000.0)
        with c3:
            max_positions = st.number_input("最大持仓数", min_value=1, max_value=10, value=int(auto_file_state.get("max_positions", 3)), step=1)
        with c4:
            execute_trade = st.checkbox("审计通过后执行虚拟盘", value=bool(auto_file_state.get("execute_trade", True)))
        sync_trade_records = st.checkbox("同步到买卖点复盘CSV，用于K线B/S标注", value=bool(auto_file_state.get("sync_trade_records", True)))
        force_ai = st.checkbox("强制调用AI测试，不管策略是否触发；默认不建议开启", value=bool(auto_file_state.get("force_ai", False)))
        offline_mode = st.checkbox("离线行情模式", value=bool(auto_file_state.get("offline_mode", True)), help="不请求网络，持仓估值使用本地行情缓存、最近成交价或最近收盘价。")

        st.markdown("### 账户级风控")
        r1, r2, r3 = st.columns(3)
        with r1:
            max_total_position_pct = st.slider("总仓位上限", 0.10, 1.00, float(auto_file_state.get("max_total_position_pct", 0.80)), 0.05)
            st.caption("所有持仓市值占账户总权益的最高比例。")
        with r2:
            max_single_stock_pct = st.slider("单票仓位上限", 0.05, 1.00, float(auto_file_state.get("max_single_stock_pct", 0.30)), 0.05)
            st.caption("单只股票市值占账户总权益的最高比例。")
        with r3:
            min_cash_reserve_pct = st.slider("现金保留比例", 0.00, 0.50, float(auto_file_state.get("min_cash_reserve_pct", 0.05)), 0.01)
            st.caption("不开启融资模式时，买入后尽量保留的现金比例。")

        r4, r5, r6 = st.columns(3)
        with r4:
            max_add_times_per_stock = st.number_input("单票最多加仓次数", min_value=0, max_value=20, value=int(auto_file_state.get("max_add_times_per_stock", 2)), step=1)
            st.caption("同一股票允许执行 PAPER_ADD 的次数上限。")
        with r5:
            fee_rate = st.number_input("虚拟手续费率", min_value=0.0, max_value=0.02, value=float(auto_file_state.get("fee_rate", 0.0003)), step=0.0001, format="%.4f")
            st.caption("买卖都会计入现金流水。")
        with r6:
            margin_mode = st.checkbox("允许融资/现金为负", value=bool(auto_file_state.get("margin_mode", False)))
            st.caption("关闭时买入会自动缩小到现金可承受的100股整数倍。")

        st.markdown("### 自动运行设置")
        a1, a2, a3 = st.columns(3)
        with a1:
            auto_interval = st.number_input("脚本粗筛刷新间隔，秒", min_value=5, max_value=300, value=int(auto_file_state.get("auto_interval", 10)), step=5)
        with a2:
            trade_cooldown_seconds = st.number_input("同一股票交易冷却，秒", min_value=0, max_value=3600, value=int(auto_file_state.get("trade_cooldown_seconds", 300)), step=30)
        with a3:
            show_last_detail = st.checkbox("展开最近一轮信息", value=bool(auto_file_state.get("show_last_detail", False)))

        risk_config = default_risk_config(int(max_positions))
        risk_config.update({
            "max_total_position_pct": float(max_total_position_pct),
            "max_single_stock_pct": float(max_single_stock_pct),
            "max_positions": int(max_positions),
            "max_add_times_per_stock": int(max_add_times_per_stock),
            "min_cash_reserve_pct": float(min_cash_reserve_pct),
            "trade_cooldown_seconds": int(trade_cooldown_seconds),
            "margin_mode": bool(margin_mode),
        })

        st.markdown("### 观察股票")
        selection_mode = st.radio(
            "股票来源",
            selection_modes,
            index=selection_modes.index(saved_selection_mode),
            horizontal=True,
            key="ai_watch_selection_mode",
        )

        selected_codes: list[str] = []
        selected: list[str] = []

        if selection_mode == "收藏自选":
            watch_labels = [option_label(c, universe) for c in watch_codes]
            saved_watch_codes = [c for c in saved_selected_codes if c in watch_codes]
            if "ai_watch_favorite_selected" not in st.session_state:
                initial_codes = saved_watch_codes or watch_codes
                st.session_state["ai_watch_favorite_selected"] = [option_label(c, universe) for c in initial_codes]
            else:
                st.session_state["ai_watch_favorite_selected"] = [
                    label for label in st.session_state["ai_watch_favorite_selected"] if label in watch_labels
                ]

            with st.expander("收藏自选快捷选择（可展开 / 折叠）", expanded=True):
                st.markdown("<div class='jzl-ai-selector-marker'></div>", unsafe_allow_html=True)
                b1, b2 = st.columns(2)
                with b1:
                    if st.button("载入全部收藏", width="stretch", key="ai_load_all_favorites"):
                        st.session_state["ai_watch_favorite_selected"] = watch_labels
                        st.rerun()
                with b2:
                    if st.button("清空收藏选择", width="stretch", key="ai_clear_favorites"):
                        st.session_state["ai_watch_favorite_selected"] = []
                        st.rerun()
                selected = st.multiselect(
                    "从收藏自选中选择股票",
                    watch_labels,
                    key="ai_watch_favorite_selected",
                    placeholder="收藏自选为空，请先到收藏自选页面添加",
                )
            selected_codes = [parse_code(x) for x in selected]
            if watch_codes:
                st.caption(f"收藏自选共 {len(watch_codes)} 只，当前选择 {len(selected_codes)} 只。")
            else:
                st.info("当前没有收藏自选，请先到【收藏自选】添加，或切换到手动多选。")

        elif selection_mode == "手动多选":
            saved_manual_codes = [c for c in saved_selected_codes if c in universe]
            if "ai_watch_manual_selected" not in st.session_state:
                initial_codes = saved_manual_codes or base_codes
                st.session_state["ai_watch_manual_selected"] = [option_label(c, universe) for c in initial_codes]
            else:
                st.session_state["ai_watch_manual_selected"] = [
                    label for label in st.session_state["ai_watch_manual_selected"] if label in labels
                ]

            with st.expander("手动选择观察股票（可展开 / 折叠）", expanded=True):
                st.markdown("<div class='jzl-ai-selector-marker'></div>", unsafe_allow_html=True)
                b1, b2, b3 = st.columns(3)
                with b1:
                    if st.button("载入全部收藏", width="stretch", key="ai_manual_load_favorites"):
                        st.session_state["ai_watch_manual_selected"] = [option_label(c, universe) for c in watch_codes]
                        st.rerun()
                with b2:
                    if st.button("选择全部股票", width="stretch", key="ai_manual_select_all"):
                        st.session_state["ai_watch_manual_selected"] = labels
                        st.rerun()
                with b3:
                    if st.button("清空选择", width="stretch", key="ai_manual_clear"):
                        st.session_state["ai_watch_manual_selected"] = []
                        st.rerun()
                selected = st.multiselect(
                    "选择要持续盯盘的股票",
                    labels,
                    key="ai_watch_manual_selected",
                )
            selected_codes = [parse_code(x) for x in selected]
            st.caption(f"当前手动选择 {len(selected_codes)} 只股票。")

        else:
            selected_codes = list(universe.keys())
            selected = [option_label(c, universe) for c in selected_codes]
            st.info(f"已选择全部股票池，共 {len(selected_codes)} 只；页面不会渲染大量蓝色标签。")
            st.warning("全部股票池会显著延长每轮扫描时间。AI仍只在脚本规则触发时调用，但建议适当调大刷新间隔。")

        if selected_codes:
            with st.expander(f"查看当前观察股票（{len(selected_codes)}只）", expanded=False):
                show_df(_selected_stock_df(selected_codes, universe), height=300)

        strategy = load_strategy(strategy_id)
        with st.expander("当前策略规则", expanded=False):
            st.json(strategy)

    def _current_auto_config() -> dict:
        """保存当前页面自动运行所需的所有参数。"""
        return {
            "provider": provider,
            "model": model,
            "strategy_id": strategy_id,
            "virtual_cash": float(virtual_cash),
            "max_positions": int(max_positions),
            "force_ai": bool(force_ai),
            "execute_trade": bool(execute_trade),
            "sync_trade_records": bool(sync_trade_records),
            "auto_interval": int(auto_interval),
            "trade_cooldown_seconds": int(trade_cooldown_seconds),
            "max_total_position_pct": float(max_total_position_pct),
            "max_single_stock_pct": float(max_single_stock_pct),
            "max_add_times_per_stock": int(max_add_times_per_stock),
            "min_cash_reserve_pct": float(min_cash_reserve_pct),
            "fee_rate": float(fee_rate),
            "margin_mode": bool(margin_mode),
            "show_last_detail": bool(show_last_detail),
            "offline_mode": bool(offline_mode),
            "selection_mode": selection_mode,
            "selected_codes": selected_codes,
        }

    state_now = _load_auto_state_file()
    auto_running = bool(state_now.get("running", st.session_state.get(AUTO_RUNNING_KEY, False)))
    st.session_state[AUTO_RUNNING_KEY] = auto_running
    alive, hb = _worker_recently_alive(max_age_seconds=max(180, int(auto_interval) * 10))

    with run_tab:
        st.markdown("### 运行控制")
        notice = st.session_state.pop(AUTO_NOTICE_KEY, None)
        if notice:
            level, message = notice
            getattr(st, level, st.info)(message)

        c1, c2, c3, c4 = st.columns([1.25, 1, 1, 1])
        with c1:
            run_once = st.button("运行一次 AI 虚拟交易员", type="primary", width="stretch")
        with c2:
            start_continuous = st.button("开始 / 继续运行", width="stretch")
        with c3:
            pause_continuous = st.button("暂停持续运行", width="stretch")
        with c4:
            close_worker = st.button("关闭后台守护", width="stretch")

        if start_continuous:
            mark_heavy_action()
            if not selected_codes:
                st.error("请先选择至少1只观察股票，再开启持续运行。")
            else:
                _set_auto_running(True, _current_auto_config(), shutdown_requested=False)
                st.session_state[AUTO_LAST_RUN_KEY] = 0.0
                ok_start, start_msg = _start_background_worker()
                if ok_start:
                    st.session_state[AUTO_NOTICE_KEY] = ("success", f"已开启持续运行。{start_msg}")
                    st.rerun()
                else:
                    st.error(start_msg)
                    st.warning("请手动双击 start_ai_worker.bat。")
        elif pause_continuous:
            _set_auto_running(False, _current_auto_config(), shutdown_requested=False)
            st.session_state[AUTO_NOTICE_KEY] = ("info", "已暂停持续运行；后台守护保留，可随时继续。")
            st.rerun()
        elif close_worker:
            _set_auto_running(False, _current_auto_config(), shutdown_requested=True)
            st.session_state[AUTO_NOTICE_KEY] = ("info", "已发送关闭请求；后台守护会安全退出并释放单实例锁。")
            st.rerun()

        if auto_running:
            # 每次渲染只刷新状态文件，真正执行由 ai_auto_worker.py 后台守护进程负责。
            # 不再依赖 meta refresh 执行交易，避免页面刷新导致重复执行或状态丢失。
            _set_auto_running(True, _current_auto_config(), shutdown_requested=False)
            if alive:
                st.success(f"持续运行中：后台守护进程正常。最近心跳：{hb.get('time')}，状态：{hb.get('status')}")
            else:
                st.warning("持续运行状态已开启，但暂未检测到最近心跳。页面切换不会自动启动后台任务；请点击“开始 / 继续运行”。")
        else:
            if alive:
                state_now = _load_auto_state_file()
                if state_now.get("shutdown_requested"):
                    st.info(f"后台守护正在关闭：{hb.get('time')} / {hb.get('status')}")
                else:
                    st.info(f"持续运行已暂停；后台守护待命：{hb.get('time')} / {hb.get('status')}")
            else:
                st.caption("当前未开启持续运行。")

        st.markdown("### 后台守护状态")
        show_df(_heartbeat_table(hb), height=150)
        st.caption("稳定运行建议：开启持续运行后，保持 start_ai_worker.bat 后台窗口不要关闭；页面可刷新，但后台轮询不依赖浏览器。")

        def _validate_before_run() -> bool:
            ok, msg = check_api_key(provider)
            if not ok:
                st.error(msg)
                return False
            if not selected_codes:
                st.error("请至少选择1只股票。")
                return False
            return True

        # 手动运行一次
        if run_once:
            mark_heavy_action()
            if _validate_before_run():
                results = _run_batch(
                    selected=selected,
                    universe=universe,
                    parse_code=parse_code,
                    strategy_id=strategy_id,
                    virtual_cash=virtual_cash,
                    max_positions=int(max_positions),
                    force_ai=force_ai,
                    execute_trade=execute_trade,
                    sync_trade_records=sync_trade_records,
                    provider=provider,
                    model=model,
                    trade_cooldown_seconds=int(trade_cooldown_seconds),
                    risk_config=risk_config,
                    fee_rate=float(fee_rate),
                    margin_mode=bool(margin_mode),
                    render=len(selected_codes) <= 10,
                )
                st.session_state[AUTO_LAST_SUMMARY_KEY] = {"time": datetime.now().strftime("%H:%M:%S"), "count": len(results)}
                if len(selected_codes) > 10:
                    summary_rows = [
                        {
                            "code": item.get("code"),
                            "name": item.get("name"),
                            "action": (item.get("final_decision") or {}).get("action"),
                            "audit_status": (item.get("final_decision") or {}).get("audit_status"),
                            "message": (item.get("exec_result") or {}).get("message"),
                        }
                        for item in results
                    ]
                    st.markdown("### 本轮批量运行结果")
                    show_df(pd.DataFrame(summary_rows), height=420)

        # 自动运行由 ai_auto_worker.py 后台守护进程负责。
        # 页面不再在刷新时直接执行 _run_batch，避免刷新导致状态丢失或重复执行。

        # 最近一轮摘要
        last_summary = st.session_state.get(AUTO_LAST_SUMMARY_KEY)
        if last_summary:
            st.markdown("### 最近一轮自动/手动结果")
            rows = last_summary.get("rows") if isinstance(last_summary, dict) else None
            if rows:
                show_df(pd.DataFrame(rows), height=160)
            else:
                st.caption(str(last_summary))

    # 汇总区域使用 Streamlit 原生 fragment 局部刷新，避免整页强制 reload 导致前端 removeChild 异常。
    refresh_seconds = max(5, min(int(auto_interval), 30))
    with summary_box:
        @st.fragment(run_every=refresh_seconds if auto_running else None)
        def _render_portfolio_summary():
            title_col, button_col = st.columns([4.5, 1.2], vertical_alignment="center")
            with title_col:
                st.markdown("### 持仓与收益总览")
            with button_col:
                refresh_now = st.button("立即计算 / 刷新", key="refresh_ai_portfolio", width="stretch")

            if refresh_now:
                mark_heavy_action()
            snapshot = _portfolio_snapshot(float(virtual_cash), force_refresh=refresh_now, offline_mode=offline_mode)
            render_data_source_badge(snapshot.get("quote_source", "未知"), cached=bool(snapshot.get("used_cache")), fallback=False)
            row1 = st.columns(4)
            with row1[0]:
                metric_card("虚拟本金", _fmt_money(snapshot["initial_capital"]), "收益率计算基准", tone="positive")
            with row1[1]:
                metric_card("账户总权益", _fmt_money(snapshot["total_equity"]), f"可用资金估算 {_fmt_money(snapshot['cash_balance'])}")
            with row1[2]:
                metric_card("持仓总市值", _fmt_money(snapshot["holding_market_value"]), f"{snapshot['holding_count']} 只持仓")
            with row1[3]:
                metric_card("总仓位占比", _fmt_pct(snapshot["position_pct"]), "按账户总权益计算")

            row2 = st.columns(4)
            unrealized_tone = "positive" if snapshot["unrealized_pnl"] >= 0 else "negative"
            realized_tone = "positive" if snapshot["realized_pnl"] >= 0 else "negative"
            total_tone = "positive" if snapshot["total_profit"] >= 0 else "negative"
            with row2[0]:
                metric_card(
                    "浮盈浮亏",
                    _fmt_signed_money(snapshot["unrealized_pnl"]),
                    f"持仓收益率 {_fmt_pct(snapshot['unrealized_return_pct'], signed=True)}",
                    tone=unrealized_tone,
                )
            with row2[1]:
                metric_card("已实现收益", _fmt_signed_money(snapshot["realized_pnl"]), "减仓/清仓已落袋", tone=realized_tone)
            with row2[2]:
                metric_card("总收益", _fmt_signed_money(snapshot["total_profit"]), "已实现 + 当前浮盈浮亏", tone=total_tone)
            with row2[3]:
                quote_time = snapshot.get("quote_time") or "当前使用最近可用价格"
                metric_card("总收益率", _fmt_pct(snapshot["total_return_pct"], signed=True), quote_time, tone=total_tone)

            row3 = st.columns(4)
            with row3[0]:
                metric_card("可用现金", _fmt_money(snapshot["cash_balance"]), "现金流水实时滚动")
            with row3[1]:
                metric_card("今日虚拟交易次数", str(snapshot.get("today_trade_count", 0)), "按虚拟盘成交记录统计")
            with row3[2]:
                metric_card("总收益", _fmt_signed_money(snapshot["total_profit"]), "权益 - 初始资金", tone=total_tone)
            with row3[3]:
                metric_card("持仓数量", str(snapshot["holding_count"]), "账户级风控会限制最大持仓数")

            if auto_running:
                st.caption(f"持续运行时每 {refresh_seconds} 秒自动刷新收益；也可随时点击“立即计算 / 刷新”。")
            else:
                st.caption("当前为手动刷新模式；点击“立即计算 / 刷新”即可重新获取行情并计算收益。")

        _render_portfolio_summary()

    with logs_tab:
        hold_tab, trade_tab, ai_log_tab, worker_log_tab = st.tabs(["虚拟持仓", "虚拟交易记录", "AI决策日志", "后台守护日志"])
        with hold_tab:
            @st.fragment(run_every=refresh_seconds if auto_running else None)
            def _render_live_positions():
                snapshot = _portfolio_snapshot(float(virtual_cash))
                st.caption("持仓期间即按当前价显示仓位占比、浮盈浮亏和收益率，无需等到清仓。")
                _safe_show_df(_portfolio_display_df(snapshot), height=320)

            _render_live_positions()
        with trade_tab:
            _safe_show_df(load_paper_trades().tail(120), height=520)
            st.markdown("### 现金流水")
            _safe_show_df(load_account_ledger().tail(120), height=320)
        with ai_log_tab:
            _safe_show_df(load_ai_logs().tail(120), height=560)
        with worker_log_tab:
            if WORKER_LOG_PATH.exists():
                try:
                    log_df = pd.read_csv(WORKER_LOG_PATH, dtype={"code": str}, encoding="utf-8-sig").tail(120)
                    show_df(log_df, height=520)
                except Exception as exc:
                    st.caption(f"读取后台日志失败：{exc}")
            else:
                st.info("暂无后台守护日志。")

        if st.button("导出虚拟盘数据 Excel", width="stretch"):
            path = export_paper_data(float(virtual_cash))
            st.success(f"已生成：{path}")
            with open(path, "rb") as f:
                st.download_button(f"下载 {Path(path).name}", f, file_name=Path(path).name, width="stretch")
