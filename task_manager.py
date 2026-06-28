"""Persistent progress records and partial exports for long-running jobs."""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

ROOT_DIR = Path(__file__).resolve().parent
TASK_DIR = ROOT_DIR / "exports" / "tasks"


def _ensure() -> None:
    TASK_DIR.mkdir(parents=True, exist_ok=True)


def _path(task_id: str) -> Path:
    return TASK_DIR / f"task_{task_id}.json"


def _save(task: dict[str, Any]) -> dict[str, Any]:
    _ensure()
    _path(task["task_id"]).write_text(json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8")
    return task


def create_task(task_type: str, total: int, label: str = "", metadata: dict | None = None) -> dict[str, Any]:
    task_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
    now = datetime.now().isoformat(timespec="seconds")
    return _save({
        "task_id": task_id, "task_type": task_type, "label": label or task_type, "status": "running",
        "total": max(0, int(total)), "processed": 0, "success": 0, "failed": 0,
        "current_batch": "准备中", "started_at": now, "updated_at": now,
        "elapsed_seconds": 0.0, "estimated_remaining_seconds": None, "failures": [],
        "metadata": metadata or {},
    })


def update_task(task: dict[str, Any], *, processed: int | None = None, success: int | None = None,
                failed: int | None = None, current_batch: str | None = None,
                failure: dict | str | None = None) -> dict[str, Any]:
    if processed is not None: task["processed"] = int(processed)
    if success is not None: task["success"] = int(success)
    if failed is not None: task["failed"] = int(failed)
    if current_batch is not None: task["current_batch"] = str(current_batch)
    if failure is not None:
        task.setdefault("failures", []).append(failure if isinstance(failure, dict) else {"error": str(failure)})
    started = datetime.fromisoformat(task["started_at"])
    elapsed = max(0.0, (datetime.now() - started).total_seconds())
    task["elapsed_seconds"] = round(elapsed, 1)
    done, total = int(task.get("processed", 0)), int(task.get("total", 0))
    task["estimated_remaining_seconds"] = round(elapsed / done * (total - done), 1) if done > 0 and total > done else 0.0 if total and done >= total else None
    task["updated_at"] = datetime.now().isoformat(timespec="seconds")
    return _save(task)


def complete_task(task: dict[str, Any]) -> dict[str, Any]:
    task["status"] = "completed"
    task["processed"] = max(int(task.get("processed", 0)), int(task.get("total", 0)))
    task["current_batch"] = "已完成"
    return update_task(task)


def fail_task(task: dict[str, Any], error: str) -> dict[str, Any]:
    task["status"] = "failed"
    task["current_batch"] = "失败"
    return update_task(task, failure={"error": str(error)})


def export_failures(task: dict[str, Any]) -> Path:
    _ensure()
    path = TASK_DIR / f"failures_{task['task_id']}.csv"
    pd.DataFrame(task.get("failures") or [], columns=None).to_csv(path, index=False, encoding="utf-8-sig")
    return path


def save_backtest_exports(task_id: str, metrics: pd.DataFrame | None = None, matrix: pd.DataFrame | None = None,
                          trades: pd.DataFrame | None = None, equity: pd.DataFrame | None = None,
                          review: str | None = None) -> dict[str, Path]:
    _ensure()
    outputs: dict[str, Path] = {}
    for name, frame in {"metrics": metrics, "matrix": matrix, "trades": trades, "equity": equity}.items():
        if frame is not None:
            path = TASK_DIR / f"backtest_{name}_{task_id}.csv"
            frame.to_csv(path, index=False, encoding="utf-8-sig")
            outputs[name] = path
    if review is not None:
        path = TASK_DIR / f"backtest_review_{task_id}.md"
        path.write_text(review, encoding="utf-8")
        outputs["review"] = path
    return outputs


def list_tasks(limit: int = 100) -> list[dict[str, Any]]:
    _ensure()
    tasks: list[dict[str, Any]] = []
    for path in sorted(TASK_DIR.glob("task_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]:
        try: tasks.append(json.loads(path.read_text(encoding="utf-8")))
        except Exception: continue
    return tasks

