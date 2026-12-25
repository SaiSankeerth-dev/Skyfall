"""Async headless background task queue (Claude Duet-style — never steals mouse/keyboard)."""

from __future__ import annotations

import queue
import threading
import time
from typing import Any, Callable
import uuid


class BackgroundTaskQueue:
    """Runs non-GUI Skyfall jobs asynchronously on a dedicated daemon worker thread."""

    def __init__(self, handler: Callable[[str, dict[str, Any]], dict[str, Any]], max_history: int = 30) -> None:
        self._handler = handler
        self._max_history = max(5, int(max_history))
        self._q: queue.Queue[str] = queue.Queue()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._order: list[str] = []
        self._lock = threading.Lock()
        self._worker = threading.Thread(target=self._loop, daemon=True)
        self._worker.start()

    def enqueue(self, task_type: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        jid = uuid.uuid4().hex[:8]
        job = {
            "id": jid,
            "type": str(task_type).strip(),
            "payload": dict(payload or {}),
            "status": "queued",
            "created_at": round(time.time(), 1),
            "result": None,
            "error": "",
        }
        with self._lock:
            self._jobs[jid] = job
            self._order.append(jid)
            if len(self._order) > self._max_history:
                old = self._order.pop(0)
                self._jobs.pop(old, None)
        self._q.put(jid)
        return {"ok": True, "job_id": jid, "status": "queued", "type": job["type"]}

    def list_jobs(self, limit: int = 12) -> dict[str, Any]:
        with self._lock:
            ids = list(reversed(self._order[-max(1, min(self._max_history, int(limit))):]))
            rows = [
                {
                    "id": j["id"],
                    "type": j["type"],
                    "status": j["status"],
                    "error": j["error"],
                    "result": j["result"],
                }
                for jid in ids
                if (j := self._jobs.get(jid)) is not None
            ]
        return {"ok": True, "count": len(rows), "jobs": rows}

    def clear_pending(self) -> int:
        cleared = 0
        while not self._q.empty():
            try:
                jid = self._q.get_nowait()
                with self._lock:
                    j = self._jobs.get(jid)
                    if j and j["status"] == "queued":
                        j["status"] = "cancelled"
                        cleared += 1
                self._q.task_done()
            except queue.Empty:
                break
        return cleared

    def _loop(self) -> None:
        while True:
            jid = self._q.get()
            try:
                with self._lock:
                    job = self._jobs.get(jid)
                    if not job or job["status"] == "cancelled":
                        continue
                    job["status"] = "running"
                    t_type = job["type"]
                    payload = dict(job["payload"])
                try:
                    res = self._handler(t_type, payload)
                    with self._lock:
                        if jid in self._jobs:
                            self._jobs[jid]["status"] = "done" if res.get("ok", True) else "error"
                            self._jobs[jid]["result"] = res
                            self._jobs[jid]["error"] = "" if res.get("ok", True) else str(res.get("error", ""))[:180]
                except Exception as exc:
                    with self._lock:
                        if jid in self._jobs:
                            self._jobs[jid]["status"] = "error"
                            self._jobs[jid]["error"] = str(exc)[:180]
            finally:
                self._q.task_done()
