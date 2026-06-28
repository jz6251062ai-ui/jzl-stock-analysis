"""AI provider settings page. Calls occur only on explicit button clicks."""
from __future__ import annotations

import streamlit as st

from ai_provider import delete_ai_provider, list_ai_providers, set_default_ai_provider, test_ai_connection, upsert_ai_provider
from ui_components import render_info_box, render_page_header, show_df


def render_ai_settings_page() -> None:
    render_page_header("AI 接口", "管理多个云端或本地 OpenAI 兼容接口。Key 在页面只显示掩码，日志永不记录 Key。")
    render_info_box("保存配置不会调用 AI；只有点击“测试连接”或研究页的 AI 按钮才会发起请求。")
    providers = list_ai_providers()
    show_df(__import__("pandas").DataFrame(providers).drop(columns=["api_key"], errors="ignore"), 260)
    with st.expander("新增或更新 AI 配置", expanded=True):
        ids = {f"{p.get('name')} · {p.get('model')}": p.get("provider_id") for p in providers}
        selected_label = st.selectbox("编辑配置", ["新配置"] + list(ids), key="ai_edit_provider")
        selected = next((p for p in providers if p.get("provider_id") == ids.get(selected_label)), {})
        c1, c2 = st.columns(2)
        name = c1.text_input("配置名称", value=str(selected.get("name") or ""), key="ai_name")
        model = c2.text_input("模型", value=str(selected.get("model") or ""), key="ai_model", placeholder="gpt-4o-mini / deepseek-chat")
        base = st.text_input("Base URL", value=str(selected.get("base_url") or ""), key="ai_base", placeholder="https://api.openai.com/v1 或 http://127.0.0.1:11434/v1")
        key = st.text_input("API Key（留空保留旧 Key）", type="password", key="ai_key")
        env = st.text_input("或使用环境变量名", value=str(selected.get("api_key_env") or ""), key="ai_env")
        c1, c2 = st.columns(2)
        enabled = c1.checkbox("启用", value=bool(selected.get("enabled", True)), key="ai_enabled")
        default = c2.checkbox("设为默认", value=False, key="ai_default")
        if st.button("保存 AI 配置", type="primary", key="ai_save"):
            if not name.strip() or not model.strip() or not base.strip(): st.warning("名称、Base URL、Model 都必须填写。")
            else:
                upsert_ai_provider(name, base, model, key, provider_id=ids.get(selected_label), enabled=enabled, set_default=default, api_key_env=env)
                st.success("配置已保存。")
                st.rerun()
    if providers:
        labels = {f"{p.get('name')} · {p.get('api_key_masked')}": p.get("provider_id") for p in providers}
        chosen = st.selectbox("操作配置", list(labels), key="ai_action_provider")
        c1, c2, c3 = st.columns(3)
        if c1.button("测试连接", key="ai_test"):
            with st.spinner("正在测试..."):
                result = test_ai_connection(labels[chosen])
            st.success(result.get("content") or "连接成功") if result.get("ok") else st.error(result.get("error"))
        if c2.button("设为默认", key="ai_set_default"):
            set_default_ai_provider(labels[chosen]); st.success("已设为默认。")
        if c3.button("删除配置", key="ai_delete"):
            delete_ai_provider(labels[chosen]); st.rerun()

