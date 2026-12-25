"""Local one-shot voice/toast reminders cancelled cleanly on stop or double-Esc."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable
import uuid


class ReminderManager:
    """Schedules lightweight local timers that notify once via toast and SAPI speech."""

    def __init__(self, on_fire: Callable[[str], None]) -> None:
        self._on_fire = on_fire
        self._lock = threading.Lock()
        self._items: dict[str, dict[str, Any]] = {}

    def add(self, label: str, seconds: float) -> dict[str, Any]:
        clean = str(label or "Reminder").strip()[:100]
        delay = max(1.0, min(86400.0, float(seconds)))
        rid = uuid.uuid4().hex[:6]
        due_at = time.time() + delay

        def _fire() -> None:
            with self._lock:
                if rid not in self._items:
                    return
                self._items.pop(rid, None)
            try:
                self._on_fire(clean)
            except Exception:
                pass

        timer = threading.Timer(delay, _fire)
        timer.daemon = True
        with self._lock:
            self._items[rid] = {"id": rid, "label": clean, "due_at": due_at, "seconds": delay, "timer": timer}
        timer.start()
        return {"ok": True, "id": rid, "label": clean, "in_seconds": round(delay, 1)}

    def list_pending(self) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            rows = [
                {"id": it["id"], "label": it["label"], "remaining_s": max(0.0, round(it["due_at"] - now, 1))}
                for it in sorted(self._items.values(), key=lambda x: x["due_at"])
            ]
        return {"ok": True, "count": len(rows), "reminders": rows}

    def cancel_all(self) -> int:
        with self._lock:
            items = list(self._items.values())
            self._items.clear()
        for it in items:
            try:
                it["timer"].cancel()
            except Exception:
                pass
        return len(items)
