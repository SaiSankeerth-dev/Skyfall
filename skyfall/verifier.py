"""Before/after visual & window-title action verification for dead-click detection."""

from __future__ import annotations

import ctypes
import threading
import time
from typing import Any

import mss
import numpy as np

from .desktop import get_active_monitor_index


user32 = ctypes.windll.user32
_LOCAL_MSS = threading.local()


def _get_local_sct() -> mss.MSS:
    sct = getattr(_LOCAL_MSS, "sct", None)
    if sct is None:
        sct = mss.MSS()
        _LOCAL_MSS.sct = sct
    return sct


def get_foreground_title() -> str:
    """Return active foreground window title cheaply via Win32."""
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value.strip()
    except Exception:
        return ""


def capture_thumb(
    stride: int = 32,
    region_norm: tuple[float, float, float, float] | None = None,
    frame_tracker: Any | None = None,
) -> np.ndarray | None:
    """Capture a lightweight strided green-channel thumbnail (~1-13ms via DXGI, persistent mss fallback)."""
    if region_norm is None and frame_tracker is not None and hasattr(frame_tracker, "grab_verify_thumb"):
        th = frame_tracker.grab_verify_thumb()
        if th is not None:
            return th
    try:
        sct = _get_local_sct()
        idx = max(1, min(len(sct.monitors) - 1, get_active_monitor_index()))
        mon = sct.monitors[idx]
        if region_norm is not None:
            x1, y1, x2, y2 = region_norm
            mw, mh = int(mon["width"]), int(mon["height"])
            left = int(mon["left"]) + max(0, min(mw - 20, round((x1 / 1000.0) * mw)))
            top = int(mon["top"]) + max(0, min(mh - 20, round((y1 / 1000.0) * mh)))
            right = int(mon["left"]) + max(left - int(mon["left"]) + 20, min(mw, round((x2 / 1000.0) * mw)))
            bottom = int(mon["top"]) + max(top - int(mon["top"]) + 20, min(mh, round((y2 / 1000.0) * mh)))
            box = {"left": left, "top": top, "width": right - left, "height": bottom - top}
            raw = sct.grab(box)
            step = max(4, stride // 2)
        else:
            raw = sct.grab(mon)
            step = max(8, stride)
        arr = np.frombuffer(raw.raw, dtype=np.uint8).reshape(raw.height, raw.width, 4)
        return arr[::step, ::step, 1].astype(np.int16).copy()
    except Exception:
        return None


def diff_stats(before: np.ndarray | None, after: np.ndarray | None, pixel_eps: int = 6) -> tuple[float, float]:
    """Return (mean_abs_diff, changed_pixel_ratio) between two thumbnails."""
    if before is None or after is None or before.shape != after.shape or before.size == 0:
        return 0.0, 0.0
    delta = np.abs(after - before)
    mean_abs = float(np.mean(delta))
    changed_ratio = float(np.mean(delta >= pixel_eps))
    return mean_abs, changed_ratio


def verify_change(
    before_thumb: np.ndarray | None,
    before_title: str,
    *,
    settle_s: float = 0.14,
    threshold: float = 0.9,
    ratio_threshold: float = 0.008,
    region_norm: tuple[float, float, float, float] | None = None,
    frame_tracker: Any | None = None,
) -> dict[str, Any]:
    """Wait briefly for UI settle and report whether pixels or window title changed."""
    t0 = time.perf_counter()
    if settle_s > 0:
        time.sleep(settle_s)
    after_title = get_foreground_title()
    after_thumb = capture_thumb(region_norm=region_norm, frame_tracker=frame_tracker)
    title_changed = bool(before_title and after_title and before_title != after_title)
    mean_diff, changed_ratio = diff_stats(before_thumb, after_thumb)
    verified = title_changed or mean_diff >= threshold or changed_ratio >= ratio_threshold
    return {
        "verified": verified,
        "diff_score": round(mean_diff, 2),
        "changed_ratio": round(changed_ratio, 4),
        "title_changed": title_changed,
        "verify_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }
