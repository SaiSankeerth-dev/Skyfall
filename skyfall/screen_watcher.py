"""Zero-token local screen watcher using DXGI/thumbnail diffs and offline Windows OCR."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable
import uuid

import numpy as np

from .safety import redact_secrets

VALID_MODES = frozenset({"text_appears", "screen_changes", "screen_settles"})
MAX_WATCHERS = 4


def _frame_mad(a: np.ndarray | None, b: np.ndarray | None) -> float:
    if a is None or b is None or a.shape != b.shape or a.size == 0:
        return 0.0
    return float(np.mean(np.abs(a.astype(np.float32) - b.astype(np.float32))))


class ScreenWatcherManager:
    """Watches the screen locally for text, movement, or idle settle — zero cloud tokens while waiting."""

    def __init__(
        self,
        on_fire: Callable[[str, str], None],
        thumb_fn: Callable[[], np.ndarray | None] | None = None,
        ocr_text_fn: Callable[[], str] | None = None,
        privacy_check_fn: Callable[[], bool] | None = None,
    ) -> None:
        self._on_fire = on_fire
        self._thumb_fn = thumb_fn
        self._ocr_text_fn = ocr_text_fn
        self._privacy_check_fn = privacy_check_fn
        self._lock = threading.Lock()
        self._items: dict[str, dict[str, Any]] = {}

    def start_watch(
        self,
        label: str,
        mode: str = "text_appears",
        *,
        match_text: str = "",
        interval_s: float = 4.0,
        timeout_s: float = 600.0,
        change_threshold: float = 8.0,
        settle_checks: int = 3,
    ) -> dict[str, Any]:
        clean_mode = str(mode or "text_appears").strip().lower()
        if clean_mode not in VALID_MODES:
            return {"ok": False, "error": f"Unsupported mode '{clean_mode}'. Use: text_appears, screen_changes, screen_settles."}
        clean_label = redact_secrets(str(label or "Screen watch").strip()[:80])
        clean_match = str(match_text or "").strip()[:120]
        if clean_mode == "text_appears" and not clean_match:
            return {"ok": False, "error": "match_text is required for mode='text_appears'."}
        if clean_mode == "text_appears" and self._ocr_text_fn is None:
            return {"ok": False, "error": "Offline OCR function is not configured."}
        if clean_mode in ("screen_changes", "screen_settles") and self._thumb_fn is None:
            return {"ok": False, "error": "Screen thumbnail function is not configured."}

        poll_s = max(0.5 if self._thumb_fn is not None and clean_mode != "text_appears" else 2.0, min(60.0, float(interval_s)))
        limit_s = max(2.0, min(3600.0, float(timeout_s)))
        thr = max(1.0, min(60.0, float(change_threshold)))
        needed_settle = max(2, min(12, int(settle_checks)))

        with self._lock:
            if len(self._items) >= MAX_WATCHERS:
                return {"ok": False, "error": f"Maximum {MAX_WATCHERS} active screen watchers reached. Cancel one first."}
            wid = uuid.uuid4().hex[:6]
            stop_ev = threading.Event()
            entry: dict[str, Any] = {
                "id": wid,
                "label": clean_label,
                "mode": clean_mode,
                "match_text": redact_secrets(clean_match) if clean_match else "",
                "interval_s": round(poll_s, 1),
                "timeout_s": round(limit_s, 1),
                "started_at": time.monotonic(),
                "checks": 0,
                "stop": stop_ev,
                "thread": None,
            }
            self._items[wid] = entry

        def _worker() -> None:
            deadline = time.monotonic() + limit_s
            prev_thumb: np.ndarray | None = None
            settle_streak = 0
            needle = clean_match.lower()
            try:
                if clean_mode in ("screen_changes", "screen_settles") and self._thumb_fn is not None:
                    prev_thumb = self._thumb_fn()
                while not stop_ev.is_set() and time.monotonic() < deadline:
                    if stop_ev.wait(timeout=poll_s):
                        return
                    with self._lock:
                        if wid not in self._items:
                            return
                        self._items[wid]["checks"] += 1

                    if clean_mode == "text_appears":
                        if self._privacy_check_fn is not None and self._privacy_check_fn():
                            continue
                        assert self._ocr_text_fn is not None
                        hay = str(self._ocr_text_fn() or "").lower()
                        if needle in hay:
                            self._trigger_and_remove(wid, clean_label, f"Detected text '{redact_secrets(clean_match)}' on screen.")
                            return
                    else:
                        assert self._thumb_fn is not None
                        cur = self._thumb_fn()
                        if cur is None:
                            continue
                        diff = _frame_mad(prev_thumb, cur)
                        prev_thumb = cur
                        if clean_mode == "screen_changes":
                            if diff >= thr:
                                self._trigger_and_remove(wid, clean_label, f"Screen changed (diff {diff:.1f}).")
                                return
                        elif clean_mode == "screen_settles":
                            if diff < thr:
                                settle_streak += 1
                                if settle_streak >= needed_settle:
                                    self._trigger_and_remove(wid, clean_label, f"Screen settled ({settle_streak} quiet checks).")
                                    return
                            else:
                                settle_streak = 0
            except Exception:
                pass
            finally:
                with self._lock:
                    self._items.pop(wid, None)

        th = threading.Thread(target=_worker, daemon=True)
        with self._lock:
            if wid in self._items:
                self._items[wid]["thread"] = th
        th.start()
        return {
            "ok": True,
            "id": wid,
            "label": clean_label,
            "mode": clean_mode,
            "interval_s": round(poll_s, 1),
            "timeout_s": round(limit_s, 1),
        }

    def _trigger_and_remove(self, wid: str, label: str, detail: str) -> None:
        with self._lock:
            entry = self._items.pop(wid, None)
        if entry is None:
            return
        try:
            self._on_fire(label, redact_secrets(detail))
        except Exception:
            pass

    def list_watchers(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            rows = [
                {
                    "id": it["id"],
                    "label": it["label"],
                    "mode": it["mode"],
                    "match_text": it["match_text"],
                    "checks": it["checks"],
                    "remaining_s": max(0.0, round(it["timeout_s"] - (now - it["started_at"]), 1)),
                }
                for it in self._items.values()
            ]
        return {"ok": True, "count": len(rows), "watchers": rows}

    def cancel_all(self) -> int:
        with self._lock:
            items = list(self._items.values())
            self._items.clear()
        for it in items:
            try:
                it["stop"].set()
            except Exception:
                pass
        return len(items)
