"""Lightweight undo checkpoint stack for reversible desktop actions and clipboard snapshots."""

from __future__ import annotations

from dataclasses import dataclass
import threading
import time
from typing import Any

import pyperclip


@dataclass
class UndoEntry:
    kind: str  # "hotkey" | "clipboard" | "note"
    action: str
    detail: str
    created_at: float
    clipboard_before: str | None = None


class UndoStack:
    """Bounded undo stack allowing instant rollback of typing, pasting, or tab closes."""

    def __init__(self, max_entries: int = 30) -> None:
        self._max = max(5, int(max_entries))
        self._entries: list[UndoEntry] = []
        self._lock = threading.Lock()

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def snapshot_clipboard(self) -> str | None:
        from .clipboard_history import ClipboardHistory
        try:
            val = pyperclip.paste()
            if not val:
                return None
            text = str(val)[:20000]
            if ClipboardHistory._is_sensitive(text):
                return None
            return text
        except Exception:
            return None

    def record(self, action: str, detail: str = "", clipboard_before: str | None = None) -> None:
        act = action.strip().lower()
        low_det = detail.strip().lower()
        entry: UndoEntry | None = None
        if act == "paste_text":
            entry = UndoEntry("clipboard", act, detail[:60], time.time(), clipboard_before)
        elif act in ("type_text", "type_in_ui_element", "browser_type"):
            entry = UndoEntry("hotkey", act, "ctrl+z", time.time())
        elif act == "press_key" and low_det in ("ctrl+w", "ctrl+f4"):
            entry = UndoEntry("hotkey", act, "ctrl+shift+t", time.time())
        elif act in ("press_key",) and low_det in ("ctrl+x", "backspace", "delete"):
            entry = UndoEntry("hotkey", act, "ctrl+z", time.time())
        if entry is not None:
            with self._lock:
                self._entries.append(entry)
                if len(self._entries) > self._max:
                    self._entries = self._entries[-self._max:]

    def count(self) -> int:
        with self._lock:
            return len(self._entries)

    def undo_last(self, desktop: Any) -> dict[str, Any]:
        """Execute the safest inverse for the latest reversible action."""
        with self._lock:
            if not self._entries:
                return {"ok": False, "error": "Nothing reversible in the undo stack."}
            entry = self._entries.pop()
        if entry.kind == "clipboard":
            res = desktop.press_key("ctrl+z")
            restored = False
            if entry.clipboard_before is not None:
                try:
                    pyperclip.copy(entry.clipboard_before)
                    restored = True
                except Exception:
                    restored = False
            return {
                **res,
                "undid": entry.action,
                "method": "ctrl+z+clipboard_restore" if restored else "ctrl+z",
                "clipboard_restored": restored,
                "remaining": self.count(),
            }
        if entry.kind == "hotkey":
            res = desktop.press_key(entry.detail)
            return {**res, "undid": entry.action, "inverse": entry.detail, "remaining": self.count()}
        return {"ok": False, "error": f"Action '{entry.action}' is not automatically reversible."}
