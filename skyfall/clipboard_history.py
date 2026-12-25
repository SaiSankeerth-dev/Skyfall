"""Redacted local clipboard ring buffer (auto-skips secrets, passwords, OTPs, and API keys)."""

from __future__ import annotations

import re
import threading
import time
from typing import Any

import pyperclip

from .safety import SECRET_RE


_SENSITIVE_CLIP_RE = re.compile(
    r"(password|passwd|cvv|card\s*number|credit\s*card|bank\s*pin|\botp\b|2fa|private\s+key|bearer\s+)",
    re.I,
)


class ClipboardHistory:
    """In-memory ring buffer storing up to max_items recent non-sensitive clipboard copies."""

    def __init__(self, max_items: int = 20) -> None:
        self._max = max(5, int(max_items))
        self._items: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    @staticmethod
    def _is_sensitive(text: str) -> bool:
        return bool(SECRET_RE.search(text) or _SENSITIVE_CLIP_RE.search(text))

    def record(self, text: str | None) -> bool:
        val = str(text or "")
        if not val.strip() or len(val) > 8000:
            return False
        if self._is_sensitive(val):
            return False
        with self._lock:
            if self._items and self._items[0]["text"] == val:
                return False
            self._items.insert(0, {"text": val, "ts": round(time.time(), 1)})
            if len(self._items) > self._max:
                self._items = self._items[: self._max]
        return True

    def poll_once(self) -> bool:
        try:
            return self.record(pyperclip.paste())
        except Exception:
            return False

    def list_items(self, limit: int = 8) -> dict[str, Any]:
        lim = max(1, min(self._max, int(limit)))
        with self._lock:
            rows = [
                {
                    "index": idx,
                    "preview": it["text"].replace("\n", " ")[:100],
                    "chars": len(it["text"]),
                    "ts": it["ts"],
                }
                for idx, it in enumerate(self._items[:lim])
            ]
        return {"ok": True, "count": len(rows), "items": rows}

    def get_text(self, index: int = 0) -> str | None:
        with self._lock:
            if 0 <= int(index) < len(self._items):
                return self._items[int(index)]["text"]
        return None
