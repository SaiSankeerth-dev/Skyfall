"""Declarative interval & folder-watcher macro trigger scheduler (SafetyGuard-gated)."""

from __future__ import annotations

import json
from pathlib import Path
import threading
import time
from typing import Any, Callable

from .safety import ROOT_DIR


SCHEDULES_PATH = ROOT_DIR / "schedules.json"


class MacroScheduler:
    """Runs enabled scheduled/folder-watched macros cleanly without bypassing SafetyGuard."""

    def __init__(
        self,
        *,
        path: Path = SCHEDULES_PATH,
        run_macro: Callable[[str], dict[str, Any]],
        is_paused: Callable[[], bool],
        on_event: Callable[[str], None] | None = None,
    ) -> None:
        self.path = path
        self._run_macro = run_macro
        self._is_paused = is_paused
        self._on_event = on_event
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_run: dict[str, float] = {}
        self._seen_files: dict[str, set[str]] = {}

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _load(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not data.get("enabled", False):
                return []
            items = data.get("schedules") or []
            return [x for x in items if isinstance(x, dict) and x.get("enabled", False)]
        except Exception:
            return []

    def tick_once(self) -> list[str]:
        """Evaluate all enabled triggers once and return names of triggered macros."""
        if self._is_paused():
            return []
        fired: list[str] = []
        now = time.monotonic()
        for item in self._load():
            sid = str(item.get("id") or item.get("macro") or "")
            macro_name = str(item.get("macro") or "").strip()
            if not sid or not macro_name:
                continue
            kind = str(item.get("type") or "").lower()
            if kind == "interval":
                every = max(10.0, float(item.get("interval_s", 300)))
                last = self._last_run.get(sid)
                if last is None:
                    self._last_run[sid] = now
                    continue
                if (now - last) >= every:
                    self._last_run[sid] = now
                    self._trigger(macro_name, f"interval {int(every)}s")
                    fired.append(macro_name)
            elif kind == "watch_folder":
                folder = Path(str(item.get("folder") or "")).expanduser()
                if not folder.is_dir():
                    continue
                suffix = str(item.get("suffix") or "").lower()
                cur = {
                    p.name for p in folder.iterdir()
                    if p.is_file() and (not suffix or p.name.lower().endswith(suffix))
                }
                if sid not in self._seen_files:
                    self._seen_files[sid] = cur
                    continue
                new_files = sorted(cur - self._seen_files[sid])
                self._seen_files[sid] = cur
                if new_files:
                    self._trigger(macro_name, f"new file: {new_files[0]}")
                    fired.append(macro_name)
        return fired

    def _trigger(self, macro_name: str, reason: str) -> None:
        if self._on_event:
            try:
                self._on_event(f"Schedule triggered macro '{macro_name}' ({reason})")
            except Exception:
                pass
        try:
            self._run_macro(macro_name)
        except Exception:
            pass

    def _loop(self) -> None:
        while not self._stop.wait(timeout=3.0):
            try:
                self.tick_once()
            except Exception:
                pass
