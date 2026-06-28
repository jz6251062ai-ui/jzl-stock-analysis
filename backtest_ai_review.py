"""AI-assisted, button-triggered backtest review generation."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from ai_provider import chat_text, has_ai_provider
from equity_explainer import build_equity_explanation

DISCLAIMER = "仅用于研究复盘，不构成投资建议。"


def _records(df: pd.DataFrame | None, limit: int = 30) -> list[dict[str, Any]]:
    if df is None or df.empty:
        return []
    return df.head(limit).where(pd.notna(df.head(limit)), None).to_dict("records")


def build_backtest_review_prompt(metrics_df: pd.DataFrame, trades_df: pd.DataFrame, equity_df: pd.DataFrame,
                                 curve_explanation: dict[str, Any], mode: str = "light") -> str:
    focus = "策略收益、最大回撤、是否跑赢买入持有、交易次数、空仓原因、曲线异常、策略问题和下一步建议"
    if mode in {"deep", "深度复盘"}:
        focus += "；并分析适合/不适合的行情、主升段捕捉、过度交易、减仓敏感度、风控强度、板块适配与拖累股票"
    return f"""请依据下列结构化回测数据生成{mode}复盘。重点：{focus}。
禁止使用“保证收益、必买、满仓”等指令性措辞；必须保留风险提示“{DISCLAIMER}”。

核心指标：{_records(metrics_df, 20)}
交易样本：{_records(trades_df, 40)}
曲线尾部：{_records(equity_df.tail(20) if equity_df is not None else None, 20)}
规则解释：{curve_explanation}

请用 Markdown 输出：摘要、优势、问题、曲线解释、交易行为、适配环境、下一步可验证实验、待向 ChatGPT 追问的问题、风险提示。"""


def _rule_review(metrics_df: pd.DataFrame, explanation: dict[str, Any]) -> str:
    lines = ["# 回测规则复盘", "", explanation.get("summary", "暂无曲线说明。"), "", "## 可能原因"]
    lines += [f"- {x}" for x in explanation.get("possible_causes", [])]
    lines += ["", "## 下一步核对"] + [f"- {x}" for x in explanation.get("review_notes", [])]
    if metrics_df is not None and not metrics_df.empty:
        lines += ["", "## 核心指标", "", metrics_df.head(20).to_markdown(index=False)]
    lines += ["", f"> {DISCLAIMER}"]
    return "\n".join(lines)


def generate_backtest_ai_review(metrics_df: pd.DataFrame, trades_df: pd.DataFrame, equity_df: pd.DataFrame,
                                provider_id: str | None = None, mode: str = "light") -> dict[str, Any]:
    explanation = build_equity_explanation(equity_df, trades_df)
    rule_review = _rule_review(metrics_df, explanation)
    if not has_ai_provider(provider_id):
        return {"ok": False, "ai_used": False, "review": rule_review, "error": "未配置 AI，已生成规则复盘。", "curve_explanation": explanation}
    prompt = build_backtest_review_prompt(metrics_df, trades_df, equity_df, explanation, mode)
    result = chat_text(prompt, provider_id, purpose="backtest_review", max_tokens=3500 if mode in {"deep", "深度复盘"} else 2200)
    review = result.get("content") if result.get("ok") else rule_review
    if DISCLAIMER not in review:
        review = f"{review}\n\n> {DISCLAIMER}"
    return {"ok": bool(result.get("ok")), "ai_used": bool(result.get("ok")), "review": review,
            "error": result.get("error", ""), "curve_explanation": explanation}


def export_backtest_review_markdown(review: str | dict[str, Any], output_path: str | Path) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    content = review.get("review", "") if isinstance(review, dict) else str(review)
    path.write_text(content, encoding="utf-8")
    return path

