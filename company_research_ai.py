"""AI report layer for company research snapshots."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from ai_provider import chat_text, has_ai_provider

DISCLAIMER = "仅用于研究复盘，不构成投资建议。"


def _serialise(value: Any) -> Any:
    if isinstance(value, pd.DataFrame):
        return value.tail(30).where(pd.notna(value.tail(30)), None).to_dict("records")
    return value


def generate_company_research_ai(snapshot: dict[str, Any], mode: str = "轻量粗筛",
                                 provider_id: str | None = None) -> dict[str, Any]:
    raw_summary = {k: _serialise(v) for k, v in snapshot.items() if k not in {"daily_bars"} or isinstance(v, pd.DataFrame)}
    if not has_ai_provider(provider_id):
        return {"ok": False, "ai_used": False, "content": "", "raw_data": snapshot, "error": "未配置 AI；原始研究数据仍可正常查看。"}
    prompt = f"""基于以下公司研究数据生成“{mode}”报告。必须区分事实、推断和缺失数据，不得编造公告或新闻。
模式可包含轻量粗筛、深度研究、交易观察计划。禁止保证收益、必买、满仓等措辞。
数据：{raw_summary}
请输出 Markdown：公司画像、趋势与技术结构、资金流、板块联动、风险/缺失数据、可验证观察计划。结尾写“{DISCLAIMER}”。"""
    result = chat_text(prompt, provider_id, purpose="company_research", max_tokens=3200)
    content = result.get("content", "")
    if content and DISCLAIMER not in content: content += f"\n\n> {DISCLAIMER}"
    return {"ok": bool(result.get("ok")), "ai_used": bool(result.get("ok")), "content": content,
            "raw_data": snapshot, "error": result.get("error", "")}


def export_company_research_markdown(report: str | dict[str, Any], output_path: str | Path) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    content = report.get("content", "") if isinstance(report, dict) else str(report)
    path.write_text(content, encoding="utf-8")
    return path
