# -*- coding: utf-8 -*-
"""策略 YAML 读取器。"""
from __future__ import annotations

from pathlib import Path
from typing import Any
from functools import lru_cache
import copy

BASE_DIR = Path(__file__).resolve().parent
STRATEGY_DIR = BASE_DIR / "strategies"
STRATEGY_DIR.mkdir(parents=True, exist_ok=True)


def _require_yaml():
    try:
        import yaml  # type: ignore
        return yaml
    except Exception as exc:
        raise RuntimeError(
            "缺少 PyYAML 依赖。请执行：pip install pyyaml -i https://pypi.tuna.tsinghua.edu.cn/simple"
        ) from exc


def list_strategy_files() -> list[Path]:
    return sorted(STRATEGY_DIR.glob("*.yaml"))


@lru_cache(maxsize=64)
def _load_strategy_cached(path_text: str, modified_ns: int) -> dict[str, Any]:
    yaml = _require_yaml()
    p = Path(path_text)
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    data["_file"] = str(p)
    return data


def load_strategy(path_or_id: str | Path) -> dict[str, Any]:
    p = Path(path_or_id)
    if not p.exists():
        p = STRATEGY_DIR / f"{path_or_id}.yaml"
    if not p.exists():
        raise FileNotFoundError(f"策略文件不存在：{p}")
    return copy.deepcopy(_load_strategy_cached(str(p.resolve()), p.stat().st_mtime_ns))

def save_strategy(data: dict[str, Any], path: Path | str) -> Path:
    yaml = _require_yaml()
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    clean = dict(data or {})
    clean.pop("_file", None)
    text = yaml.safe_dump(clean, allow_unicode=True, sort_keys=False, default_flow_style=False)
    p.write_text(text, encoding="utf-8")
    _load_strategy_cached.cache_clear()
    return p

def is_scoring_strategy(strategy: dict[str, Any]) -> bool:
    sid = str(strategy.get("strategy_id") or "")
    mode = str(strategy.get("mode") or "")
    return bool(strategy.get("is_scoring_strategy")) or mode == "scoring" or "scoring" in sid

def is_execution_strategy(strategy: dict[str, Any]) -> bool:
    sid = str(strategy.get("strategy_id") or "")
    mode = str(strategy.get("mode") or "")
    return bool(strategy.get("is_execution_strategy")) or mode == "execution" or sid.startswith("jzl_wave_") or sid.startswith("jzl_custom_")

def list_strategy_records() -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for p in list_strategy_files():
        try:
            s = load_strategy(p)
            sid = str(s.get("strategy_id") or p.stem)
            name = str(s.get("strategy_name") or sid)
            records.append({
                "strategy_id": sid,
                "strategy_name": name,
                "path": str(p),
                "mode": str(s.get("mode") or ""),
                "is_scoring_strategy": is_scoring_strategy(s),
                "is_execution_strategy": is_execution_strategy(s),
                "enabled": bool(s.get("enabled", True)),
                "data": s,
            })
        except Exception as exc:
            records.append({
                "strategy_id": p.stem,
                "strategy_name": p.stem,
                "path": str(p),
                "mode": "",
                "is_scoring_strategy": False,
                "is_execution_strategy": False,
                "enabled": False,
                "error": str(exc),
                "data": {},
            })
    return records

def list_execution_strategies() -> dict[str, str]:
    return {
        r["strategy_id"]: r["strategy_name"]
        for r in list_strategy_records()
        if r.get("enabled", True) and r.get("is_execution_strategy")
    }

def list_scoring_strategies() -> dict[str, str]:
    return {
        r["strategy_id"]: r["strategy_name"]
        for r in list_strategy_records()
        if r.get("enabled", True) and r.get("is_scoring_strategy")
    }


def list_strategies() -> dict[str, str]:
    out: dict[str, str] = {}
    for p in list_strategy_files():
        try:
            s = load_strategy(p)
            sid = str(s.get("strategy_id") or p.stem)
            name = str(s.get("strategy_name") or sid)
            out[sid] = name
        except Exception:
            out[p.stem] = p.stem
    return out
