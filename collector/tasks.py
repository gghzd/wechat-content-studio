"""In-process background task registry with progress reporting.

Collection / refresh endpoints start a task in a daemon thread and return its id.
The UI polls ``/api/tasks/<id>`` to show a progress bar, current stage and can
request cooperative cancellation. State is intentionally kept in memory only:
restarting the local service clears the task list (the collected data itself is
already persisted in SQLite).
"""
from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict
from typing import Any, Callable

MAX_TASKS = 60
MAX_LOGS = 80

_LOCK = threading.RLock()
_TASKS: "OrderedDict[str, dict[str, Any]]" = OrderedDict()


def _now() -> float:
    return time.time()


def _append_log(task: dict[str, Any], text: str, level: str = "info") -> None:
    text = (text or "").strip()
    if not text:
        return
    logs = task.setdefault("logs", [])
    if logs and logs[-1].get("text") == text and logs[-1].get("level") == level:
        return
    logs.append({"ts": _now(), "level": level, "text": text[:300]})
    if len(logs) > MAX_LOGS:
        del logs[: len(logs) - MAX_LOGS]


def create(
    kind: str,
    title: str,
    *,
    total: int = 0,
    message: str = "",
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    tid = uuid.uuid4().hex[:10]
    now = _now()
    task: dict[str, Any] = {
        "id": tid,
        "kind": kind,
        "title": title,
        "status": "queued",
        "total": int(total or 0),
        "done": 0,
        "ok": 0,
        "failed": 0,
        "percent": 0 if total else None,
        "stage": "queued",
        "current": "",
        "message": message or "等待开始…",
        "error": None,
        "created_at": now,
        "started_at": None,
        "finished_at": None,
        "cancel_requested": False,
        "logs": [],
        "result": None,
        "meta": meta or {},
    }
    with _LOCK:
        _TASKS[tid] = task
        # Trim old finished tasks, never running ones.
        if len(_TASKS) > MAX_TASKS:
            finished = [k for k, v in _TASKS.items() if v["status"] not in ("queued", "running")]
            for k in finished[: max(0, len(_TASKS) - MAX_TASKS)]:
                _TASKS.pop(k, None)
    return task


def get(task_id: str) -> dict[str, Any] | None:
    with _LOCK:
        return _TASKS.get(task_id)


def report(task_id: str, **fields: Any) -> None:
    """Update progress fields (done/total/ok/failed/stage/current/message)."""
    with _LOCK:
        task = _TASKS.get(task_id)
        if not task:
            return
        message = fields.get("message")
        for key in ("done", "total", "ok", "failed", "stage", "current"):
            if key in fields and fields[key] is not None:
                task[key] = fields[key]
        if message is not None:
            task["message"] = str(message)
            if message:
                _append_log(task, str(message), "info")
        total = int(task.get("total") or 0)
        done = int(task.get("done") or 0)
        if total > 0:
            task["percent"] = max(0, min(100, round(done * 100 / total)))
        elif task["status"] == "done":
            task["percent"] = 100


def log(task_id: str, text: str, level: str = "info") -> None:
    with _LOCK:
        task = _TASKS.get(task_id)
        if task:
            _append_log(task, text, level)


def is_cancelled(task_id: str) -> bool:
    with _LOCK:
        task = _TASKS.get(task_id)
        return bool(task and task.get("cancel_requested"))


def cancel(task_id: str) -> dict[str, Any] | None:
    with _LOCK:
        task = _TASKS.get(task_id)
        if not task:
            return None
        if task["status"] in ("queued", "running"):
            task["cancel_requested"] = True
            task["message"] = "正在取消…"
            _append_log(task, "收到取消请求，将在当前步骤完成后停止", "warn")
        return task


def submit(
    kind: str,
    title: str,
    fn: Callable[[dict[str, Any]], Any],
    *,
    total: int = 0,
    message: str = "",
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a task and run ``fn(task)`` in a background thread."""
    task = create(kind, title, total=total, message=message, meta=meta)
    tid = task["id"]

    def runner() -> None:
        with _LOCK:
            task["status"] = "running"
            task["started_at"] = _now()
            task["stage"] = "start"
            task["message"] = message or "已开始"
            _append_log(task, task["message"])
        try:
            result = fn(task)
            with _LOCK:
                task["result"] = result
                if task.get("cancel_requested"):
                    task["status"] = "cancelled"
                    task["stage"] = "cancelled"
                else:
                    task["status"] = "done"
                    task["stage"] = "done"
                total_n = int(task.get("total") or 0)
                if task["status"] == "done" and total_n > 0:
                    task["done"] = max(int(task.get("done") or 0), total_n)
                if task["status"] == "done":
                    task["percent"] = 100
                task["message"] = "已取消" if task["status"] == "cancelled" else "已完成"
        except Exception as exc:  # surface failures to the UI
            with _LOCK:
                task["status"] = "error"
                task["stage"] = "error"
                task["error"] = str(exc) or exc.__class__.__name__
                task["message"] = f"失败：{task['error']}"
                _append_log(task, task["message"], "error")
        finally:
            with _LOCK:
                task["finished_at"] = _now()

    threading.Thread(target=runner, name=f"wxc-task-{tid}", daemon=True).start()
    return task


def _elapsed(task: dict[str, Any]) -> float:
    start = task.get("started_at") or task.get("created_at") or _now()
    end = task.get("finished_at") or _now()
    return round(max(0.0, end - start), 1)


def snapshot(task_id: str, *, include_result: bool = True) -> dict[str, Any] | None:
    with _LOCK:
        task = _TASKS.get(task_id)
        if not task:
            return None
        out: dict[str, Any] = {
            "id": task["id"], "kind": task["kind"], "title": task["title"],
            "status": task["status"], "total": task["total"], "done": task["done"],
            "ok": task["ok"], "failed": task["failed"], "percent": task["percent"],
            "stage": task["stage"], "current": task["current"], "message": task["message"],
            "error": task["error"], "created_at": task["created_at"],
            "started_at": task["started_at"], "finished_at": task["finished_at"],
            "cancel_requested": task["cancel_requested"],
            "elapsed": _elapsed(task),
            "logs": [dict(x) for x in task.get("logs", [])],
            "meta": dict(task.get("meta") or {}),
        }
        if include_result:
            out["result"] = task.get("result")
        return out


def list_tasks(*, active_only: bool = False, limit: int = 20, include_result: bool = False) -> list[dict[str, Any]]:
    with _LOCK:
        items = list(_TASKS.values())
    if active_only:
        items = [t for t in items if t["status"] in ("queued", "running")]
    items = sorted(items, key=lambda t: t.get("created_at") or 0, reverse=True)[: max(1, limit)]
    out = []
    for t in items:
        snap = snapshot(t["id"], include_result=include_result)
        if snap:
            out.append(snap)
    return out


def clear_finished() -> int:
    """Remove finished tasks from memory; returns how many were removed."""
    with _LOCK:
        keys = [k for k, v in _TASKS.items() if v["status"] not in ("queued", "running")]
        for k in keys:
            _TASKS.pop(k, None)
        return len(keys)
