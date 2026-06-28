"""Persistent long-task centre."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from task_manager import TASK_DIR, list_tasks
from ui_components import render_page_header, render_task_progress, show_df


def render_long_task_page() -> None:
    render_page_header("任务中心", "查看全市场扫描、批量回测、批量公司研究与资金流更新的进度和导出。",
                       {"结果目录": str(TASK_DIR)})
    tasks = list_tasks()
    if not tasks:
        st.info("暂无长任务记录。重任务只会在相应页面点击按钮后建立。")
        return
    labels = {f"{t.get('updated_at')} · {t.get('label')} · {t.get('status')}": t for t in tasks}
    selected = labels[st.selectbox("任务", list(labels), key="task_center_choice")]
    render_task_progress(selected)
    failures = pd.DataFrame(selected.get("failures") or [])
    show_df(failures, 260)
    files = sorted(TASK_DIR.glob(f"*{selected['task_id']}*"))
    st.caption("任务产物")
    for path in files:
        st.download_button(path.name, path.read_bytes(), file_name=path.name, key=f"download_{path.name}")

