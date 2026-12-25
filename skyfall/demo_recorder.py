"""OpenAdapt-style learn-by-watching click/window recorder (zero keyboard password capture)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import threading
import time
from typing import Any

from .desktop import get_primary_bounds, screen_to_norm
from .verifier import get_foreground_title


user32 = ctypes.windll.user32
VK_LBUTTON = 0x01
VK_RBUTTON = 0x02

_SKIP_TITLES = ("skyfall", "skyfall orb", "password", "sign in", "login", "checkout", "payment", "bank", "billing")


class DemoRecorder:
    """Observes user mouse clicks and window switches locally without capturing typed passwords."""

    def __init__(self, max_events: int = 40) -> None:
        self._max = max(5, int(max_events))
        self._active = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._events: list[dict[str, Any]] = []
        self._last_title = ""

    @property
    def active(self) -> bool:
        return self._active

    def start(self) -> dict[str, Any]:
        if self._active:
            return {"ok": True, "already_recording": True, "events": len(self._events)}
        with self._lock:
            self._events.clear()
            self._last_title = get_foreground_title()
        self._stop.clear()
        self._active = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return {"ok": True, "recording": True, "note": "Click/window steps recorded; typed passwords are never captured."}

    def stop(self) -> list[dict[str, Any]]:
        self._active = False
        self._stop.set()
        with self._lock:
            out = list(self._events)
            self._events.clear()
        return out

    def _is_sensitive_window(self, title: str) -> bool:
        low = title.lower()
        return (not low) or any(tok in low for tok in _SKIP_TITLES)

    def _loop(self) -> None:
        prev_l = False
        prev_r = False
        pt = wintypes.POINT()
        while not self._stop.is_set():
            title = get_foreground_title()
            if title and title != self._last_title:
                self._last_title = title
                if not self._is_sensitive_window(title):
                    self._append({"tool": "activate_window", "args": {"title_query": title[:60]}})
            l_down = bool(user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)
            r_down = bool(user32.GetAsyncKeyState(VK_RBUTTON) & 0x8000)
            if (l_down and not prev_l) or (r_down and not prev_r):
                if not self._is_sensitive_window(title):
                    user32.GetCursorPos(ctypes.byref(pt))
                    nx, ny = screen_to_norm(pt.x, pt.y, get_primary_bounds())
                    btn = "left" if (l_down and not prev_l) else "right"
                    self._append({"tool": "click", "args": {"x": nx, "y": ny, "button": btn, "clicks": 1}})
            prev_l, prev_r = l_down, r_down
            time.sleep(0.03)

    def _append(self, step: dict[str, Any]) -> None:
        with self._lock:
            if len(self._events) < self._max:
                self._events.append(step)
