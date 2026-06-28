"""User-managed OpenAI-compatible providers with sanitised call auditing."""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent
CONFIG_PATH = ROOT_DIR / "config" / "ai_providers.json"
LOG_PATH = ROOT_DIR / "logs" / "ai_calls.jsonl"


def _defaults() -> dict[str, Any]:
    return {"default_provider_id": None, "providers": []}


def load_ai_config() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        return _defaults()
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        data.setdefault("providers", [])
        data.setdefault("default_provider_id", None)
        return data
    except Exception:
        return _defaults()


def save_ai_config(config: dict[str, Any]) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")


def list_ai_providers(include_disabled: bool = True) -> list[dict[str, Any]]:
    items = load_ai_config().get("providers", [])
    if not include_disabled:
        items = [x for x in items if x.get("enabled", True)]
    return [dict(x, api_key_masked=mask_api_key(_provider_key(x)), api_key="") for x in items]


def mask_api_key(key: str | None) -> str:
    key = str(key or "")
    return "未配置" if not key else ("*" * max(4, len(key) - 4) + key[-4:])


def _provider_key(provider: dict[str, Any]) -> str:
    env_name = str(provider.get("api_key_env") or "").strip()
    return str(os.environ.get(env_name, "") if env_name else provider.get("api_key") or "")


def upsert_ai_provider(name: str, base_url: str, model: str, api_key: str = "", *,
                       provider_id: str | None = None, enabled: bool = True,
                       set_default: bool = False, api_key_env: str = "") -> str:
    config = load_ai_config()
    pid = provider_id or uuid.uuid4().hex[:12]
    existing = next((p for p in config["providers"] if p.get("provider_id") == pid), None)
    item = existing or {"provider_id": pid, "created_at": datetime.now().isoformat(timespec="seconds")}
    item.update({"name": name.strip() or "AI配置", "base_url": base_url.strip(), "model": model.strip(),
                 "enabled": bool(enabled), "api_key_env": api_key_env.strip(),
                 "updated_at": datetime.now().isoformat(timespec="seconds")})
    if api_key:
        item["api_key"] = api_key.strip()
    elif existing is None:
        item["api_key"] = ""
    if existing is None:
        config["providers"].append(item)
    if set_default or not config.get("default_provider_id"):
        config["default_provider_id"] = pid
    save_ai_config(config)
    return pid


def delete_ai_provider(provider_id: str) -> bool:
    config = load_ai_config()
    before = len(config["providers"])
    config["providers"] = [p for p in config["providers"] if p.get("provider_id") != provider_id]
    if config.get("default_provider_id") == provider_id:
        config["default_provider_id"] = config["providers"][0]["provider_id"] if config["providers"] else None
    save_ai_config(config)
    return len(config["providers"]) < before


def set_default_ai_provider(provider_id: str) -> None:
    config = load_ai_config()
    if not any(p.get("provider_id") == provider_id for p in config["providers"]):
        raise ValueError("AI 配置不存在")
    config["default_provider_id"] = provider_id
    save_ai_config(config)


def get_ai_provider(provider_id: str | None = None) -> dict[str, Any] | None:
    config = load_ai_config()
    pid = provider_id or config.get("default_provider_id")
    provider = next((p for p in config["providers"] if p.get("provider_id") == pid and p.get("enabled", True)), None)
    if provider is None:
        env_key = os.environ.get("OPENAI_API_KEY") or os.environ.get("DEEPSEEK_API_KEY")
        if env_key:
            return {"provider_id": "environment", "name": "环境变量", "api_key": env_key,
                    "base_url": os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
                    "model": os.environ.get("OPENAI_MODEL", "gpt-4o-mini"), "enabled": True}
        return None
    return dict(provider, resolved_api_key=_provider_key(provider))


def has_ai_provider(provider_id: str | None = None) -> bool:
    provider = get_ai_provider(provider_id)
    if not provider:
        return False
    # Local OpenAI-compatible endpoints may intentionally accept an empty key.
    base = str(provider.get("base_url") or "")
    return bool(provider.get("resolved_api_key") or provider.get("api_key") or base.startswith(("http://127.0.0.1", "http://localhost")))


def _audit(provider: dict[str, Any] | None, purpose: str, ok: bool, error: str = "") -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    record = {"timestamp": datetime.now().isoformat(timespec="seconds"), "purpose": purpose,
              "provider_id": (provider or {}).get("provider_id"), "model": (provider or {}).get("model"),
              "ok": bool(ok), "error": str(error)[:500]}
    with LOG_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def chat_text(prompt: str, provider_id: str | None = None, *, purpose: str = "research",
              system_prompt: str = "你是严谨的证券研究复盘助手。", temperature: float = 0.2,
              max_tokens: int = 2400) -> dict[str, Any]:
    provider = get_ai_provider(provider_id)
    if not provider or not has_ai_provider(provider_id):
        _audit(provider, purpose, False, "AI未配置")
        return {"ok": False, "content": "", "error": "未配置可用 AI；已保留规则/原始数据结果。", "provider_id": None}
    try:
        from openai import OpenAI
        key = str(provider.get("resolved_api_key") or provider.get("api_key") or "local-no-key")
        client = OpenAI(api_key=key, base_url=str(provider.get("base_url") or "https://api.openai.com/v1"), timeout=60.0)
        response = client.chat.completions.create(
            model=str(provider.get("model") or "gpt-4o-mini"),
            messages=[{"role": "system", "content": system_prompt}, {"role": "user", "content": prompt}],
            temperature=float(temperature), max_tokens=int(max_tokens),
        )
        content = str(response.choices[0].message.content or "")
        _audit(provider, purpose, True)
        return {"ok": True, "content": content, "error": "", "provider_id": provider.get("provider_id"), "model": provider.get("model")}
    except Exception as exc:
        _audit(provider, purpose, False, str(exc))
        return {"ok": False, "content": "", "error": f"AI 调用失败：{str(exc)[:300]}", "provider_id": provider.get("provider_id")}


def test_ai_connection(provider_id: str | None = None) -> dict[str, Any]:
    return chat_text("只回复：连接成功", provider_id, purpose="connection_test", max_tokens=32)

