"""Zero-token local foreground app focus tracker & context summary (no screenshots)."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from .verifier import get_foreground_title


def _bucket_app(title: str) -> str:
    low = title.lower()
    if not low or low in ("skyfall", "skyfall orb", "taskbar", "program manager"):
        return ""
    for sep in (" — ", " - ", " | "):
        if sep in title:
            tail = title.rsplit(sep, 1)[-1].strip()
            if tail:
                return tail[:40]
    return title[:40].strip()


class ContextFocusTracker:
    """Tracks time spent per active app window locally without capturing pixels or calling APIs."""

    def __init__(self, on_switch: Callable[[str], None] | None = None, poll_s: float = 1.5) -> None:
        self._on_switch = on_switch
        self._poll_s = max(0.5, float(poll_s))
        self._lock = threading.Lock()
        self._totals: dict[str, float] = {}
        self._current_app: str = ""
        self._current_title: str = ""
        self._since: float = time.monotonic()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def sample_once(self, title: str | None = None) -> str | None:
        raw = title if title is not None else get_foreground_title()
        app = _bucket_app(raw)
        if not app:
            return None
        now = time.monotonic()
        switched_to: str | None = None
        with self._lock:
            if self._current_app and self._current_app != app:
                self._totals[self._current_app] = self._totals.get(self._current_app, 0.0) + max(0.0, now - self._since)
                self._current_app = app
                self._current_title = raw
                self._since = now
                switched_to = app
            elif not self._current_app:
                self._current_app = app
                self._current_title = raw
                self._since = now
            else:
                self._current_title = raw
        if switched_to and self._on_switch:
            try:
                self._on_switch(switched_to)
            except Exception:
                pass
        return switched_to

    def summary(self, limit: int = 8) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            snap = dict(self._totals)
            if self._current_app:
                snap[self._current_app] = snap.get(self._current_app, 0.0) + max(0.0, now - self._since)
            cur = self._current_app
        ranked = sorted(snap.items(), key=lambda kv: kv[1], reverse=True)[:limit]
        return {
            "ok": True,
            "active_app": cur,
            "apps": [{"app": k, "seconds": round(v, 1)} for k, v in ranked],
        }

    def _loop(self) -> None:
        while not self._stop.wait(timeout=self._poll_s):
            try:
                self.sample_once()
            except Exception:
                pass
