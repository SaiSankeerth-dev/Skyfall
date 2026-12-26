"""High-DPI Windows capture, frame diffing, Win32 SendInput control, and UI Automation."""

from __future__ import annotations

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import io
import os
import subprocess
import threading
import time
from typing import Callable
from urllib.parse import urlparse
import webbrowser

import mss
import numpy as np
from PIL import Image
import pyperclip
import uiautomation as auto

from .safety import SafetyGuard, redact_secrets


def enable_dpi_awareness() -> None:
    """Ensure 1:1 physical pixel coordinates across high-DPI Windows monitors."""
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass


enable_dpi_awareness()

user32 = ctypes.windll.user32

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x01000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
SW_RESTORE = 9

UIA_INTERACTIVE_TYPES = frozenset({
    "ButtonControl",
    "EditControl",
    "HyperlinkControl",
    "MenuItemControl",
    "TabItemControl",
    "CheckBoxControl",
    "RadioButtonControl",
    "ComboBoxControl",
    "ListItemControl",
    "TreeItemControl",
    "SwitchControl",
    "DataItemControl",
    "DocumentControl",
})

_STOP_WORDS = frozenset({"the", "and", "for", "with", "tab", "window", "global", "google", "mozilla", "microsoft"})

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]


VK_MAP: dict[str, int] = {
    "ctrl": 0x11,
    "control": 0x11,
    "lctrl": 0xA2,
    "rctrl": 0xA3,
    "alt": 0x12,
    "menu": 0x12,
    "shift": 0x10,
    "win": 0x5B,
    "lwin": 0x5B,
    "super": 0x5B,
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "insert": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "capslock": 0x14,
    "printscreen": 0x2C,
    "period": 0xBE,
    "volume_mute": 0xAD,
    "volume_down": 0xAE,
    "volume_up": 0xAF,
    "media_next": 0xB0,
    "media_prev": 0xB1,
    "media_play_pause": 0xB3,
    **{f"f{i}": 0x70 + i - 1 for i in range(1, 13)},
    **{chr(c): ord(chr(c).upper()) for c in range(ord("a"), ord("z") + 1)},
    **{str(d): 0x30 + d for d in range(10)},
}

EXTENDED_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B}


@dataclass(frozen=True)
class ScreenBounds:
    left: int
    top: int
    width: int
    height: int


_ACTIVE_MONITOR_INDEX = 1
_LOCAL_MSS = threading.local()
_BOUNDS_CACHE: tuple[float, int, ScreenBounds] | None = None


def _get_local_sct() -> mss.MSS:
    sct = getattr(_LOCAL_MSS, "sct", None)
    if sct is None:
        sct = mss.MSS()
        _LOCAL_MSS.sct = sct
    return sct


def list_monitors() -> list[dict]:
    """List connected physical displays (1-based mss indices)."""
    sct = _get_local_sct()
    out = []
    for idx in range(1, len(sct.monitors)):
        m = sct.monitors[idx]
        out.append({
            "index": idx,
            "left": int(m["left"]),
            "top": int(m["top"]),
            "width": int(m["width"]),
            "height": int(m["height"]),
        })
    return out


def get_active_monitor_index() -> int:
    return _ACTIVE_MONITOR_INDEX


def set_active_monitor_index(index: int) -> int:
    global _ACTIVE_MONITOR_INDEX, _BOUNDS_CACHE
    mons = list_monitors()
    if not mons:
        _ACTIVE_MONITOR_INDEX = 1
        _BOUNDS_CACHE = None
        return 1
    _ACTIVE_MONITOR_INDEX = max(1, min(len(mons), int(index)))
    _BOUNDS_CACHE = None
    return _ACTIVE_MONITOR_INDEX


def get_primary_bounds() -> ScreenBounds:
    global _BOUNDS_CACHE
    now = time.monotonic()
    mon_idx = _ACTIVE_MONITOR_INDEX
    if _BOUNDS_CACHE is not None and now < _BOUNDS_CACHE[0] and _BOUNDS_CACHE[1] == mon_idx:
        return _BOUNDS_CACHE[2]
    sct = _get_local_sct()
    idx = max(1, min(len(sct.monitors) - 1, mon_idx))
    mon = sct.monitors[idx]
    bounds = ScreenBounds(
        left=int(mon["left"]),
        top=int(mon["top"]),
        width=int(mon["width"]),
        height=int(mon["height"]),
    )
    _BOUNDS_CACHE = (now + 2.0, mon_idx, bounds)
    return bounds


def norm_to_screen(x_norm: float, y_norm: float, bounds: ScreenBounds | None = None) -> tuple[int, int]:
    b = bounds or get_primary_bounds()
    cx = max(0.0, min(1000.0, float(x_norm)))
    cy = max(0.0, min(1000.0, float(y_norm)))
    return (
        b.left + round((cx / 1000.0) * max(1, b.width - 1)),
        b.top + round((cy / 1000.0) * max(1, b.height - 1)),
    )


def screen_to_norm(x: int, y: int, bounds: ScreenBounds | None = None) -> tuple[int, int]:
    b = bounds or get_primary_bounds()
    nx = round(((x - b.left) / max(1, b.width - 1)) * 1000.0)
    ny = round(((y - b.top) / max(1, b.height - 1)) * 1000.0)
    return max(0, min(1000, nx)), max(0, min(1000, ny))


def capture_screen_jpeg(max_width: int = 1280, quality: int = 72) -> tuple[bytes, ScreenBounds]:
    sct = _get_local_sct()
    idx = max(1, min(len(sct.monitors) - 1, _ACTIVE_MONITOR_INDEX))
    mon = sct.monitors[idx]
    bounds = ScreenBounds(int(mon["left"]), int(mon["top"]), int(mon["width"]), int(mon["height"]))
    raw = sct.grab(mon)
    img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    if img.width > max_width:
        scale = max_width / img.width
        img = img.resize((max_width, max(1, round(img.height * scale))), Image.Resampling.BILINEAR)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=False)
    return buf.getvalue(), bounds


class FrameDiffTracker:
    """Hardware DXGI Desktop Duplication capture (dxcam BGRA) with automatic mss fallback."""

    def __init__(self, threshold: float = 4.5, heartbeat_s: float = 6.0, use_dxgi: bool = True) -> None:
        self.threshold = threshold
        self.heartbeat_s = heartbeat_s
        self._last_thumb: np.ndarray | None = None
        self._last_verify_thumb: np.ndarray | None = None
        self._last_sent_at: float = 0.0
        self._last_jpeg: bytes | None = None
        self._last_bounds: ScreenBounds | None = None
        self._local = threading.local()
        self._use_dxgi = use_dxgi
        self._dxgi_cam = None
        self._dxgi_failed = False
        self._dxgi_lock = threading.Lock()
        self.backend: str = "init"
        self.frames_sent: int = 0
        self.frames_skipped: int = 0
        self.last_capture_ms: float = 0.0
        self.last_frame_kb: float = 0.0

    def _get_sct(self) -> mss.MSS:
        sct = getattr(self._local, "sct", None)
        if sct is None:
            sct = mss.MSS()
            self._local.sct = sct
        return sct

    def _get_dxgi(self):
        if not self._use_dxgi or self._dxgi_failed:
            return None
        with self._dxgi_lock:
            if self._dxgi_cam is None and not self._dxgi_failed:
                try:
                    import dxcam
                    cam = dxcam.create(output_color="BGRA")
                    if cam is None:
                        self._dxgi_failed = True
                        return None
                    self._dxgi_cam = cam
                    self.backend = "dxgi"
                except Exception:
                    self._dxgi_failed = True
                    return None
            return self._dxgi_cam

    def close(self) -> None:
        with self._dxgi_lock:
            cam, self._dxgi_cam = self._dxgi_cam, None
        if cam is not None:
            try:
                cam.release()
            except Exception:
                pass

    def _encode_bgra(self, arr: np.ndarray, max_width: int, quality: int) -> bytes:
        h, w = arr.shape[:2]
        stride = max(1, w // max(1, int(max_width)))
        if stride >= 2 and (w // stride) <= int(max_width * 1.15):
            small_rgb = np.ascontiguousarray(arr[::stride, ::stride, 2::-1])
            img = Image.fromarray(small_rgb, mode="RGB")
        else:
            img = Image.fromarray(np.ascontiguousarray(arr[:, :, 2::-1]), mode="RGB")
            if img.width > max_width:
                scale = max_width / img.width
                img = img.resize((max_width, max(1, round(img.height * scale))), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=False)
        return buf.getvalue()

    def capture_if_changed(
        self, max_width: int = 960, quality: int = 58, force: bool = False
    ) -> tuple[bytes | None, ScreenBounds]:
        t0 = time.perf_counter()
        now = time.monotonic()
        arr: np.ndarray | None = None
        bounds: ScreenBounds | None = self._last_bounds

        # Primary fast path: hardware DXGI Desktop Duplication (~5ms skip, ~20ms grab) on monitor 1.
        cam = self._get_dxgi() if _ACTIVE_MONITOR_INDEX == 1 else None
        if cam is not None:
            try:
                with self._dxgi_lock:
                    frame = cam.grab()
                if bounds is None or bounds.width != cam.width or bounds.height != cam.height:
                    bounds = ScreenBounds(0, 0, int(cam.width), int(cam.height))
                    self._last_bounds = bounds
                if frame is None:
                    # DXGI guarantees desktop pixels did not change since last grab!
                    if not force and self._last_sent_at > 0 and (now - self._last_sent_at < self.heartbeat_s):
                        self.frames_skipped += 1
                        self.last_capture_ms = (time.perf_counter() - t0) * 1000.0
                        return None, bounds
                    if self._last_jpeg is not None:
                        self._last_sent_at = now
                        self.frames_sent += 1
                        self.last_capture_ms = (time.perf_counter() - t0) * 1000.0
                        return self._last_jpeg, bounds
                    # No cached frame yet (very first grab on a static screen): seed via mss.
                else:
                    arr = frame
                    self._last_verify_thumb = arr[::32, ::32, 1].astype(np.int16).copy()
                    self.backend = "dxgi"
            except Exception:
                self.close()
                self._dxgi_failed = True
                arr = None

        # Fallback path: persistent mss GDI capture.
        if arr is None:
            sct = self._get_sct()
            idx = max(1, min(len(sct.monitors) - 1, _ACTIVE_MONITOR_INDEX))
            mon = sct.monitors[idx]
            bounds = ScreenBounds(int(mon["left"]), int(mon["top"]), int(mon["width"]), int(mon["height"]))
            self._last_bounds = bounds
            raw = sct.grab(mon)
            arr = np.frombuffer(raw.raw, dtype=np.uint8).reshape(raw.height, raw.width, 4)
            if self.backend != "dxgi":
                self.backend = "mss"

        # Zero-copy strided thumbnail diff check (~1.6ms).
        self._last_verify_thumb = arr[::32, ::32, 1].astype(np.int16).copy()
        thumb = arr[::64, ::64, 1].astype(np.int16)
        should_send = force or self._last_thumb is None or (now - self._last_sent_at >= self.heartbeat_s)
        if not should_send and self._last_thumb is not None:
            should_send = float(np.mean(np.abs(thumb - self._last_thumb))) >= self.threshold
        if not should_send:
            self.frames_skipped += 1
            self.last_capture_ms = (time.perf_counter() - t0) * 1000.0
            return None, bounds

        self._last_thumb = thumb
        self._last_sent_at = now
        data = self._encode_bgra(arr, max_width, quality)
        self._last_jpeg = data
        self.frames_sent += 1
        self.last_capture_ms = (time.perf_counter() - t0) * 1000.0
        self.last_frame_kb = len(data) / 1024.0
        return data, bounds

    def grab_verify_thumb(self) -> np.ndarray | None:
        """Ultra-fast ~1-13ms DXGI thumbnail grab for before/after action verification (race-free)."""
        if _ACTIVE_MONITOR_INDEX == 1:
            cam = self._get_dxgi()
            if cam is not None:
                try:
                    with self._dxgi_lock:
                        frame = cam.grab()
                    if frame is not None:
                        th = frame[::32, ::32, 1].astype(np.int16).copy()
                        self._last_verify_thumb = th
                        return th
                    if self._last_verify_thumb is not None:
                        return self._last_verify_thumb
                except Exception:
                    pass
        try:
            sct = self._get_sct()
            idx = max(1, min(len(sct.monitors) - 1, _ACTIVE_MONITOR_INDEX))
            mon = sct.monitors[idx]
            raw = sct.grab(mon)
            arr = np.frombuffer(raw.raw, dtype=np.uint8).reshape(raw.height, raw.width, 4)
            th = arr[::32, ::32, 1].astype(np.int16).copy()
            self._last_verify_thumb = th
            return th
        except Exception:
            return None


def _screen_to_abs(sx: int, sy: int) -> tuple[int, int]:
    """Map physical desktop pixels to SendInput [0..65535] virtual-desktop coordinates."""
    vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    vw = max(2, user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
    vh = max(2, user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
    ax = max(0, min(65535, round((sx - vx) * 65535.0 / (vw - 1))))
    ay = max(0, min(65535, round((sy - vy) * 65535.0 / (vh - 1))))
    return ax, ay


def _title_tokens(text: str) -> set[str]:
    cleaned = "".join(ch.lower() if ch.isalnum() else " " for ch in text)
    return {tok for tok in cleaned.split() if len(tok) >= 2 and tok not in _STOP_WORDS}


def score_window_title(query: str, title: str) -> int:
    """Rank how strongly an OS window title matches a user/model window query."""
    q = query.strip().lower()
    t = title.strip().lower()
    if not q or not t:
        return 0
    if q == t:
        return 100
    if q in t:
        return 80
    # Split on tab separators ('|', '-', '—') and score exact segment matches first.
    q_parts = [p.strip() for p in q.replace("—", "|").replace(" - ", "|").split("|") if len(p.strip()) >= 3]
    for part in q_parts:
        if part in t and part not in ("google chrome", "mozilla firefox", "microsoft edge"):
            return 65
    qt = _title_tokens(q)
    tt = _title_tokens(t)
    if qt and tt:
        overlap = qt & tt
        if overlap:
            return min(60, 20 * len(overlap) + (15 if len(overlap) == len(qt) else 0))
    return 0


def _score_element_name(query: str, name: str, control_type: str = "", type_filter: str = "") -> int:
    """Score how well a UIA control name matches a target button/link/field query."""
    q = query.strip().lower()
    n = name.strip().lower()
    if not q or not n:
        return 0
    if type_filter:
        tf = type_filter.strip().lower().removesuffix("control")
        cf = control_type.strip().lower().removesuffix("control")
        if tf and tf != cf:
            return 0
    if n == q:
        return 100
    if n.startswith(q):
        return 85
    if q in n:
        # Favor tighter matches so "Users" beats a long sentence containing "users".
        return max(55, 78 - max(0, len(n) - len(q)) // 4)
    qt = _title_tokens(q)
    nt = _title_tokens(n)
    if qt and nt:
        overlap = qt & nt
        if overlap:
            return round(50 * len(overlap) / max(1, len(qt)))
    return 0


_SELF_SKIP_TITLES = frozenset({"skyfall", "skyfall orb", "taskbar", "program manager", "windows input experience"})


def _hwnd_pid(hwnd: int) -> int:
    pid = wintypes.DWORD(0)
    try:
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        return int(pid.value)
    except Exception:
        return 0


def _self_hwnds_covering(points: list[tuple[int, int]], own_pid: int | None = None, margin_px: int = 2) -> list[int]:
    """Return visible top-level Skyfall HWNDs whose screen rect covers any target (x, y) point."""
    if not points:
        return []
    pid = os.getpid() if own_pid is None else int(own_pid)
    hits: list[int] = []
    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd: int, _lp: int) -> bool:
        try:
            if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                return True
            if _hwnd_pid(hwnd) != pid:
                return True
            rect = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return True
            if (rect.right - rect.left) <= 4 or (rect.bottom - rect.top) <= 4:
                return True
            l, t, r, b = rect.left - margin_px, rect.top - margin_px, rect.right + margin_px, rect.bottom + margin_px
            if any(l <= px <= r and t <= py <= b for px, py in points):
                hits.append(int(hwnd))
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(EnumWindowsProc(_cb), 0)
    except Exception:
        pass
    return hits


class DesktopController:
    """Safety-gated mouse, keyboard, clipboard, window, and UIA control on Windows."""

    def __init__(
        self,
        guard: SafetyGuard | None = None,
        on_action_visual: Callable[[int, int, str], None] | None = None,
    ) -> None:
        self.guard = guard or SafetyGuard()
        self.on_action_visual = on_action_visual
        self._uia_cache: dict[int, tuple[float, str, list[dict]]] = {}
        self._uia_cache_lock = threading.Lock()
        self._uia_cache_ttl_s = 2.5
        self._own_pid: int = os.getpid()
        self._last_user_hwnd: int = 0

    def is_own_window(self, hwnd: int) -> bool:
        if not hwnd:
            return False
        if _hwnd_pid(hwnd) == self._own_pid:
            return True
        try:
            ln = user32.GetWindowTextLengthW(wintypes.HWND(hwnd))
            if ln > 0:
                buf = ctypes.create_unicode_buffer(ln + 1)
                user32.GetWindowTextW(wintypes.HWND(hwnd), buf, ln + 1)
                if buf.value.strip().lower() in ("skyfall", "skyfall orb"):
                    return True
        except Exception:
            pass
        return False

    def update_last_user_window(self, hwnd: int | None = None) -> int:
        """Remember the latest visible non-Skyfall foreground window so input returns there."""
        try:
            h = int(hwnd if hwnd is not None else user32.GetForegroundWindow())
            if h and user32.IsWindow(h) and user32.IsWindowVisible(h) and not self.is_own_window(h):
                ln = user32.GetWindowTextLengthW(h)
                if ln > 0:
                    buf = ctypes.create_unicode_buffer(ln + 1)
                    user32.GetWindowTextW(h, buf, ln + 1)
                    title = buf.value.strip().lower()
                    if title and title not in _SELF_SKIP_TITLES:
                        self._last_user_hwnd = h
        except Exception:
            pass
        return self._last_user_hwnd

    def ensure_user_focus(self) -> bool:
        """If Skyfall's panel/orb holds keyboard focus, hand focus back to the user's app on screen."""
        try:
            fg = int(user32.GetForegroundWindow())
        except Exception:
            return False
        if fg and not self.is_own_window(fg):
            self.update_last_user_window(fg)
            return True
        target = self._last_user_hwnd
        if not (target and user32.IsWindow(target) and user32.IsWindowVisible(target) and not self.is_own_window(target)):
            target = 0
            for w in self.list_windows():
                if w["title"].lower() in _SELF_SKIP_TITLES or self.is_own_window(w["hwnd"]):
                    continue
                target = int(w["hwnd"])
                break
        if not target:
            return False
        return self._focus_hwnd(target)

    def _focus_hwnd(self, target: int) -> bool:
        try:
            if user32.IsIconic(target):
                user32.ShowWindow(target, 9)  # SW_RESTORE
            if user32.SetForegroundWindow(target):
                time.sleep(0.025)
                return True
            cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
            tgt_tid = user32.GetWindowThreadProcessId(wintypes.HWND(target), None)
            attached = False
            try:
                if tgt_tid and tgt_tid != cur_tid:
                    attached = bool(user32.AttachThreadInput(cur_tid, tgt_tid, True))
                user32.BringWindowToTop(wintypes.HWND(target))
                user32.SetForegroundWindow(wintypes.HWND(target))
            finally:
                if attached:
                    user32.AttachThreadInput(cur_tid, tgt_tid, False)
            time.sleep(0.025)
            return int(user32.GetForegroundWindow()) == target
        except Exception:
            return False

    @contextmanager
    def _hide_self_under(self, *points: tuple[int, int]):
        """Temporarily hide Skyfall's topmost panel/orb if it covers the target screen coordinate."""
        hidden = _self_hwnds_covering(list(points), own_pid=self._own_pid)
        if not hidden:
            yield
            return
        for hwnd in hidden:
            try:
                user32.ShowWindow(wintypes.HWND(hwnd), 0)  # SW_HIDE
            except Exception:
                pass
        time.sleep(0.015)
        try:
            yield
        finally:
            for hwnd in hidden:
                try:
                    user32.ShowWindow(wintypes.HWND(hwnd), 4)  # SW_SHOWNOACTIVATE
                    user32.SetWindowPos(
                        wintypes.HWND(hwnd),
                        ctypes.c_void_p(-1),  # HWND_TOPMOST
                        0, 0, 0, 0,
                        0x0002 | 0x0001 | 0x0010,  # SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
                    )
                except Exception:
                    pass

    def invalidate_uia_cache(self) -> None:
        with self._uia_cache_lock:
            self._uia_cache.clear()

    def _emit_visual(self, x: int, y: int, label: str) -> None:
        if self.on_action_visual:
            try:
                self.on_action_visual(x, y, label)
            except Exception:
                pass

    @staticmethod
    def _send_inputs(items: list[INPUT]) -> None:
        arr = (INPUT * len(items))(*items)
        sent = user32.SendInput(len(items), arr, ctypes.sizeof(INPUT))
        if sent != len(items):
            raise OSError(f"SendInput sent {sent}/{len(items)} events")

    def _move_pointer_abs(self, sx: int, sy: int) -> tuple[int, int]:
        """Move cursor reliably with both SetCursorPos and SendInput absolute virtual-desktop event."""
        self.guard.mark_ai_cursor(sx, sy)
        user32.SetCursorPos(sx, sy)
        ax, ay = _screen_to_abs(sx, sy)
        evt = INPUT(type=INPUT_MOUSE)
        evt.union.mi = MOUSEINPUT(
            ax, ay, 0, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, 0, 0
        )
        self._send_inputs([evt])
        self.guard.mark_ai_cursor(sx, sy)
        return self.guard.get_cursor_pos()

    def _click_screen_px(self, sx: int, sy: int, button: str = "left", clicks: int = 1) -> dict:
        with self._hide_self_under((sx, sy)):
            actual_x, actual_y = self._move_pointer_abs(sx, sy)
            time.sleep(0.025)  # Let hover states/menus settle before pressing down.
            self._emit_visual(sx, sy, f"{button} click")

            btn = button.lower()
            if btn == "right":
                down_flag, up_flag = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
            elif btn == "middle":
                down_flag, up_flag = MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP
            else:
                down_flag, up_flag = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP

            count = max(1, min(3, int(clicks)))
            for i in range(count):
                self.guard.mark_ai_cursor(sx, sy)
                down = INPUT(type=INPUT_MOUSE)
                down.union.mi = MOUSEINPUT(0, 0, 0, down_flag, 0, 0)
                self._send_inputs([down])
                time.sleep(0.035)  # Real button hold so React/Cloudscape/Chrome never drops 0ms clicks.
                up = INPUT(type=INPUT_MOUSE)
                up.union.mi = MOUSEINPUT(0, 0, 0, up_flag, 0, 0)
                self._send_inputs([up])
                if i + 1 < count:
                    time.sleep(0.055)
            self.guard.mark_ai_cursor(sx, sy)
            self.invalidate_uia_cache()
            final_x, final_y = self.guard.get_cursor_pos()
        self.update_last_user_window()
        return {
            "ok": True,
            "screen_x": sx,
            "screen_y": sy,
            "cursor_actual": [final_x, final_y],
            "moved_ok": abs(final_x - sx) <= 4 and abs(final_y - sy) <= 4,
            "button": btn,
            "clicks": count,
            "move_check": [actual_x, actual_y],
        }

    def move(self, x_norm: float, y_norm: float) -> dict:
        self.guard.check_allowed("move", f"{x_norm},{y_norm}")
        sx, sy = norm_to_screen(x_norm, y_norm)
        ax, ay = self._move_pointer_abs(sx, sy)
        self._emit_visual(sx, sy, "move")
        return {
            "ok": True,
            "screen_x": sx,
            "screen_y": sy,
            "cursor_actual": [ax, ay],
            "moved_ok": abs(ax - sx) <= 4 and abs(ay - sy) <= 4,
        }

    def click(self, x_norm: float, y_norm: float, button: str = "left", clicks: int = 1) -> dict:
        self.guard.check_allowed("click", f"{button} x{clicks} @ ({x_norm},{y_norm})")
        sx, sy = norm_to_screen(x_norm, y_norm)
        return self._click_screen_px(sx, sy, button=button, clicks=clicks)

    def drag(self, x1_norm: float, y1_norm: float, x2_norm: float, y2_norm: float) -> dict:
        self.guard.check_allowed("drag", f"({x1_norm},{y1_norm})->({x2_norm},{y2_norm})")
        sx1, sy1 = norm_to_screen(x1_norm, y1_norm)
        sx2, sy2 = norm_to_screen(x2_norm, y2_norm)
        with self._hide_self_under((sx1, sy1), (sx2, sy2)):
            self._move_pointer_abs(sx1, sy1)
            time.sleep(0.04)
            self._emit_visual(sx1, sy1, "drag")

            down = INPUT(type=INPUT_MOUSE)
            down.union.mi = MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTDOWN, 0, 0)
            self._send_inputs([down])
            time.sleep(0.03)
            for step in range(1, 13):
                ix = round(sx1 + (sx2 - sx1) * (step / 12))
                iy = round(sy1 + (sy2 - sy1) * (step / 12))
                self._move_pointer_abs(ix, iy)
                time.sleep(0.015)
            up = INPUT(type=INPUT_MOUSE)
            up.union.mi = MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTUP, 0, 0)
            self._send_inputs([up])
            self._emit_visual(sx2, sy2, "drop")
            self.guard.mark_ai_cursor(sx2, sy2)
        return {"ok": True, "from": [sx1, sy1], "to": [sx2, sy2]}

    def scroll(self, x_norm: float, y_norm: float, direction: str = "down", clicks: int = 4) -> dict:
        self.guard.check_allowed("scroll", f"{direction} x{clicks}")
        sx, sy = norm_to_screen(x_norm, y_norm)
        with self._hide_self_under((sx, sy)):
            self._move_pointer_abs(sx, sy)
            time.sleep(0.025)
            self._emit_visual(sx, sy, f"scroll {direction}")
            d = direction.lower()
            delta = 120 * max(1, min(20, int(clicks)))
            if d in ("down", "left"):
                delta = -delta
            flag = MOUSEEVENTF_HWHEEL if d in ("left", "right") else MOUSEEVENTF_WHEEL
            evt = INPUT(type=INPUT_MOUSE)
            evt.union.mi = MOUSEINPUT(0, 0, ctypes.c_uint32(delta).value, flag, 0, 0)
            self._send_inputs([evt])
            self.invalidate_uia_cache()
        return {"ok": True, "direction": d, "clicks": clicks}

    def type_text(self, text: str, press_enter: bool = False) -> dict:
        self.guard.check_allowed("type_text", text)
        self.ensure_user_focus()
        events: list[INPUT] = []
        for ch in text:
            if ch == "\n":
                if events:
                    self._send_inputs(events)
                    events.clear()
                self._press_chord_raw("enter")
                continue
            code = ord(ch)
            d = INPUT(type=INPUT_KEYBOARD)
            d.union.ki = KEYBDINPUT(0, code, KEYEVENTF_UNICODE, 0, 0)
            u = INPUT(type=INPUT_KEYBOARD)
            u.union.ki = KEYBDINPUT(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0)
            events.extend((d, u))
            if len(events) >= 80:
                self._send_inputs(events)
                events.clear()
                time.sleep(0.01)
        if events:
            self._send_inputs(events)
        if press_enter:
            time.sleep(0.02)
            self._press_chord_raw("enter")
        self.invalidate_uia_cache()
        return {"ok": True, "chars": len(text), "press_enter": press_enter}

    def paste_text(self, text: str, press_enter: bool = False) -> dict:
        self.guard.check_allowed("paste_text", text)
        self.ensure_user_focus()
        pyperclip.copy(text)
        time.sleep(0.025)
        self._press_chord_raw("ctrl+v")
        if press_enter:
            time.sleep(0.025)
            self._press_chord_raw("enter")
        self.invalidate_uia_cache()
        return {"ok": True, "pasted_chars": len(text), "press_enter": press_enter}

    def _press_chord_raw(self, chord: str) -> None:
        parts = [p.strip().lower() for p in chord.split("+") if p.strip()]
        vks = []
        for p in parts:
            if p not in VK_MAP:
                raise ValueError(f"Unknown key name: {p!r}")
            vks.append(VK_MAP[p])
        downs, ups = [], []
        for vk in vks:
            d = INPUT(type=INPUT_KEYBOARD)
            d.union.ki = KEYBDINPUT(vk, 0, KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0, 0, 0)
            downs.append(d)
        for vk in reversed(vks):
            u = INPUT(type=INPUT_KEYBOARD)
            u.union.ki = KEYBDINPUT(
                vk, 0, KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0), 0, 0
            )
            ups.append(u)
        self._send_inputs(downs + ups)

    def press_key(self, chord: str) -> dict:
        self.guard.check_allowed("press_key", chord)
        self.ensure_user_focus()
        self._press_chord_raw(chord)
        return {"ok": True, "chord": chord}

    @staticmethod
    def list_windows() -> list[dict]:
        bounds = get_primary_bounds()
        windows: list[dict] = []
        fg = user32.GetForegroundWindow()
        EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def callback(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if not title:
                return True
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            if (rect.right - rect.left) <= 20 or (rect.bottom - rect.top) <= 20:
                return True
            nx, ny = screen_to_norm((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2, bounds)
            windows.append(
                {
                    "hwnd": int(hwnd),
                    "title": title,
                    "focused": int(hwnd) == int(fg),
                    "center_norm": [nx, ny],
                    "rect": [rect.left, rect.top, rect.right, rect.bottom],
                }
            )
            return True

        user32.EnumWindows(EnumWindowsProc(callback), 0)
        return windows[:30]

    @staticmethod
    def _force_foreground(hwnd: int) -> bool:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        user32.BringWindowToTop(hwnd)
        ok = bool(user32.SetForegroundWindow(hwnd))
        if user32.GetForegroundWindow() == hwnd:
            return True
        # Windows blocks background SetForegroundWindow unless input threads briefly attach.
        fg = user32.GetForegroundWindow()
        cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        attached = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached = bool(user32.AttachThreadInput(fg_tid, cur_tid, True))
            user32.BringWindowToTop(hwnd)
            ok = bool(user32.SetForegroundWindow(hwnd)) or ok
        finally:
            if attached:
                user32.AttachThreadInput(fg_tid, cur_tid, False)
        time.sleep(0.08)
        return user32.GetForegroundWindow() == hwnd or ok

    def activate_window(self, title_query: str) -> dict:
        self.guard.check_allowed("activate_window", title_query)
        wins = self.list_windows()
        ranked = sorted(
            ((score_window_title(title_query, w["title"]), w) for w in wins),
            key=lambda pair: pair[0],
            reverse=True,
        )
        best_score, best_win = ranked[0] if ranked else (0, None)
        if best_score <= 0 or best_win is None:
            # Helpful fallback hint listing open browser/app windows so model stops guessing tab names.
            sample = [w["title"][:60] for w in wins[:8] if w["title"].lower() != "skyfall"]
            return {
                "ok": False,
                "error": f"No visible window matched {title_query!r}",
                "available_windows": sample,
            }
        verified = self._force_foreground(best_win["hwnd"])
        self.invalidate_uia_cache()
        return {
            "ok": True,
            "activated": best_win["title"],
            "match_score": best_score,
            "foreground_verified": verified,
        }

    @staticmethod
    def _resolve_app_path(name: str) -> str | None:
        """Resolve common Start Menu shortcuts or per-user Programs EXEs safely (no shell)."""
        needle = re.sub(r"[^a-z0-9]+", "", str(name or "").lower())
        if not needle or len(needle) < 2:
            return None
        roots = [
            Path(os.getenv("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
            Path(os.getenv("PROGRAMDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        ]
        for base in roots:
            if not base.is_dir():
                continue
            for lnk in base.rglob("*.lnk"):
                stem = re.sub(r"[^a-z0-9]+", "", lnk.stem.lower())
                if stem == needle or (len(needle) >= 4 and needle in stem):
                    return str(lnk)
        local_prog = Path(os.getenv("LOCALAPPDATA", "")) / "Programs"
        if local_prog.is_dir():
            for d in local_prog.iterdir():
                if not d.is_dir():
                    continue
                if needle in re.sub(r"[^a-z0-9]+", "", d.name.lower()):
                    for exe in d.glob("*.exe"):
                        if "uninstall" not in exe.name.lower():
                            return str(exe)
        return None

    def launch_app(self, target: str) -> dict:
        raw = str(target or "").strip()
        self.guard.check_allowed("launch_app", raw)
        low = raw.lower()
        if low.startswith(("http://", "https://")) or low == "about:blank":
            if low != "about:blank":
                parsed = urlparse(raw)
                if parsed.scheme not in ("http", "https") or not parsed.netloc:
                    return {"ok": False, "error": f"Blocked invalid URL: {raw[:60]}"}
            webbrowser.open(raw)
            time.sleep(0.4)
            return {"ok": True, "launched": raw}
        # 1. If a matching window is already open, focus it cleanly instead of failing with WinError 2.
        best_hwnd, best_title, best_score = 0, "", 0
        for w in self.list_windows():
            wt = str(w.get("title") or "")
            if wt.lower() in _SELF_SKIP_TITLES:
                continue
            sc = score_window_title(raw, wt)
            if sc > best_score:
                best_score = sc
                best_hwnd = int(w.get("hwnd") or 0)
                best_title = wt
        if best_hwnd and best_score >= 2:
            if self._focus_hwnd(best_hwnd):
                return {"ok": True, "focused_existing": True, "window": best_title}
        # 2. Try os.startfile directly, then Start Menu / Programs shortcut resolution.
        try:
            os.startfile(raw)
            time.sleep(0.4)
            return {"ok": True, "launched": raw}
        except FileNotFoundError:
            resolved = self._resolve_app_path(raw)
            if resolved:
                os.startfile(resolved)
                time.sleep(0.4)
                return {"ok": True, "launched": raw, "resolved_path": resolved}
            return {"ok": False, "error": f"App '{raw}' is not open and was not found on PATH or Start Menu."}

    @staticmethod
    def clipboard_read() -> dict:
        return {"ok": True, "text": redact_secrets(pyperclip.paste()[:4000])}

    @classmethod
    def _pick_target_uia_window(cls, window_query: str = "") -> tuple[object | None, str]:
        if window_query.strip():
            best_score = 0
            best_ctrl = None
            for child in auto.GetRootControl().GetChildren():
                nm = (child.Name or "").strip()
                sc = score_window_title(window_query, nm)
                if sc > best_score:
                    best_score = sc
                    best_ctrl = child
            if best_ctrl is not None:
                return best_ctrl, (best_ctrl.Name or "").strip()
        fg = auto.GetForegroundControl()
        fg_name = (fg.Name or "").strip() if fg else ""
        if fg_name and fg_name.lower() not in _SELF_SKIP_TITLES:
            return fg, fg_name
        # If Skyfall's bar, orb, captions, or Taskbar hold focus, inspect the active app window behind it.
        for w in cls.list_windows():
            if w["title"].lower() in _SELF_SKIP_TITLES:
                continue
            try:
                ctrl = auto.ControlFromHandle(w["hwnd"])
                if ctrl:
                    return ctrl, w["title"]
            except Exception:
                continue
        return fg, fg_name

    @classmethod
    def _find_primary_document(cls, target: object) -> object | None:
        """Return the largest visible DocumentControl inside a browser/Electron window, if present."""
        bounds = get_primary_bounds()
        best = None
        best_score = 0
        stack: list[tuple[object, int]] = [(target, 0)]
        visited = 0
        while stack and visited < 600:
            ctrl, depth = stack.pop(0)
            visited += 1
            if depth > 12:
                continue
            try:
                if ctrl.ControlTypeName == "DocumentControl":
                    r = ctrl.BoundingRectangle
                    if r and r.width() >= 250 and r.height() >= 180 and r.right > bounds.left and r.bottom > bounds.top:
                        nm = (ctrl.Name or "").strip()
                        area = min(r.width(), bounds.width) * min(r.height(), bounds.height)
                        # Strongly prefer the named web page document over unnamed chrome wrappers.
                        score = area + (10_000_000 if nm else 0)
                        if score > best_score:
                            best_score = score
                            best = ctrl
                if depth < 12:
                    for ch in ctrl.GetChildren():
                        stack.append((ch, depth + 1))
            except Exception:
                continue
        return best

    @classmethod
    def _walk_ui_elements(
        cls,
        window_query: str = "",
        max_elements: int = 80,
        max_depth: int = 26,
        max_visited: int = 2500,
        prefer_document: bool = True,
    ) -> tuple[str, list[dict]]:
        bounds = get_primary_bounds()
        elements: list[dict] = []
        with auto.UIAutomationInitializerInThread():
            target, win_name = cls._pick_target_uia_window(window_query)
            if not target:
                return "", []
            root = cls._find_primary_document(target) if prefer_document else None
            start = root if root is not None else target
            stack: list[tuple[object, int]] = [(start, 0)]
            visited = 0
            seen_keys: set[tuple[str, str, int, int]] = set()
            while stack and len(elements) < max_elements and visited < max_visited:
                ctrl, depth = stack.pop(0)
                visited += 1
                if depth > max_depth:
                    continue
                try:
                    ctype = ctrl.ControlTypeName
                    name = (ctrl.Name or "").strip()
                    rect = ctrl.BoundingRectangle
                    if (
                        name
                        and ctype in UIA_INTERACTIVE_TYPES
                        and ctype != "DocumentControl"
                        and rect
                        and rect.width() > 4
                        and rect.height() > 4
                        and rect.right > bounds.left
                        and rect.bottom > bounds.top
                        and rect.left < bounds.left + bounds.width
                        and rect.top < bounds.top + bounds.height
                    ):
                        cx = (max(bounds.left, rect.left) + min(bounds.left + bounds.width, rect.right)) // 2
                        cy = (max(bounds.top, rect.top) + min(bounds.top + bounds.height, rect.bottom)) // 2
                        short_type = ctype.removesuffix("Control")
                        dedupe = (short_type, name[:40].lower(), cx // 8, cy // 8)
                        if dedupe not in seen_keys:
                            seen_keys.add(dedupe)
                            nx, ny = screen_to_norm(cx, cy, bounds)
                            elements.append(
                                {
                                    "type": short_type,
                                    "name": name[:80],
                                    "center_norm": [nx, ny],
                                    "screen_center": [cx, cy],
                                    "depth": depth,
                                }
                            )
                    if depth < max_depth:
                        for child in ctrl.GetChildren():
                            stack.append((child, depth + 1))
                except Exception:
                    continue
        return win_name, elements

    @classmethod
    def get_ui_elements(cls, max_elements: int = 80, window_query: str = "") -> dict:
        limit = max(10, min(150, int(max_elements)))
        win_name, raw = cls._walk_ui_elements(
            window_query=window_query,
            max_elements=limit,
            max_depth=26,
            max_visited=3000,
            prefer_document=True,
        )
        if not raw:
            win_name, raw = cls._walk_ui_elements(
                window_query=window_query,
                max_elements=limit,
                max_depth=26,
                max_visited=3000,
                prefer_document=False,
            )
        compact = [
            {"type": el["type"], "name": el["name"], "center_norm": el["center_norm"]}
            for el in raw[:limit]
        ]
        return {"window": win_name, "count": len(compact), "elements": compact}

    def click_ui_element(
        self,
        name_query: str,
        control_type: str = "",
        window_query: str = "",
        button: str = "left",
        clicks: int = 1,
    ) -> dict:
        """Find a button/link/tab/input by visible name via UI Automation and click its exact center."""
        self.guard.check_allowed("click", f"ui:{name_query}")
        bounds = get_primary_bounds()
        # Fast path: reuse cached element rects for this window within TTL (avoids ~700ms COM walk).
        with auto.UIAutomationInitializerInThread():
            target, win_name = self._pick_target_uia_window(window_query)
            if not target:
                return {"ok": False, "error": "No target window found for UI Automation."}
            hwnd = 0
            try:
                hwnd = int(target.NativeWindowHandle or 0)
            except Exception:
                hwnd = 0
            now = time.monotonic()
            cached = None
            with self._uia_cache_lock:
                if hwnd and hwnd in self._uia_cache:
                    ts, c_name, c_items = self._uia_cache[hwnd]
                    if (now - ts) <= self._uia_cache_ttl_s:
                        cached = (c_name, c_items)
            if cached is not None:
                c_name, c_items = cached
                best_hit = None
                best_sc = 0
                for it in c_items:
                    sc = _score_element_name(name_query, it["name"], it["type"] + "Control", control_type)
                    if sc > best_sc:
                        best_sc = sc
                        best_hit = it
                if best_hit is not None and best_sc >= 75:
                    cx, cy = best_hit["screen_center"]
                    click_res = self._click_screen_px(cx, cy, button=button, clicks=clicks)
                    return {
                        **click_res,
                        "window": c_name,
                        "element": best_hit["name"],
                        "element_type": best_hit["type"],
                        "center_norm": best_hit["center_norm"],
                        "method": "uia_cached_click",
                    }
            doc = self._find_primary_document(target)
            roots = [doc, target] if doc is not None else [target]
            best_score = 0
            best_ctrl = None
            best_meta: dict = {}
            cached_items: list[dict] = []
            for root_idx, start_root in enumerate(roots):
                stack: list[tuple[object, int]] = [(start_root, 0)]
                visited = 0
                while stack and visited < 2200:
                    ctrl, depth = stack.pop(0)
                    visited += 1
                    if depth > 26:
                        continue
                    try:
                        ctype = ctrl.ControlTypeName
                        if ctype in UIA_INTERACTIVE_TYPES and ctype != "DocumentControl":
                            nm = (ctrl.Name or "").strip()
                            if nm:
                                rect = ctrl.BoundingRectangle
                                if rect and rect.width() > 2 and rect.height() > 2:
                                    if root_idx == 0 and len(cached_items) < 180:
                                        ccx = max(bounds.left + 2, min(bounds.left + bounds.width - 2, (rect.left + rect.right) // 2))
                                        ccy = max(bounds.top + 2, min(bounds.top + bounds.height - 2, (rect.top + rect.bottom) // 2))
                                        cnx, cny = screen_to_norm(ccx, ccy, bounds)
                                        cached_items.append({
                                            "type": ctype.removesuffix("Control"),
                                            "name": nm[:80],
                                            "screen_center": [ccx, ccy],
                                            "center_norm": [cnx, cny],
                                        })
                                    sc = _score_element_name(name_query, nm, ctype, control_type)
                                    if sc > 0:
                                        adj = sc + (10 if (doc is not None and root_idx == 0) else 0)
                                        if adj > best_score:
                                            best_score = adj
                                            best_ctrl = ctrl
                                            best_meta = {"name": nm[:80], "type": ctype.removesuffix("Control"), "rect": rect}
                        if depth < 26:
                            for ch in ctrl.GetChildren():
                                stack.append((ch, depth + 1))
                    except Exception:
                        continue
                if hwnd and root_idx == 0 and cached_items:
                    with self._uia_cache_lock:
                        self._uia_cache[hwnd] = (time.monotonic(), win_name, cached_items)
                if best_score >= 85 and doc is not None and root_idx == 0:
                    break

            if best_ctrl is None:
                sample = [f"{e['type']}:{e['name'][:36]}" for e in cached_items[:20]]
                return {
                    "ok": False,
                    "error": f"UI element {name_query!r} not found in {win_name!r}.",
                    "sample_elements": sample,
                }

            # Ensure matched window is in front and element is scrolled into view.
            try:
                if hasattr(best_ctrl, "GetScrollItemPattern"):
                    sp = best_ctrl.GetScrollItemPattern()
                    if sp:
                        sp.ScrollIntoView()
                        time.sleep(0.06)
            except Exception:
                pass
            try:
                rect = best_ctrl.BoundingRectangle
            except Exception:
                rect = best_meta["rect"]

            if window_query.strip():
                wins = self.list_windows()
                ranked = sorted(((score_window_title(window_query, w["title"]), w) for w in wins), key=lambda p: p[0], reverse=True)
                if ranked and ranked[0][0] > 0:
                    self._force_foreground(ranked[0][1]["hwnd"])

            if rect and rect.width() > 2 and rect.height() > 2:
                cx = max(bounds.left + 2, min(bounds.left + bounds.width - 2, (rect.left + rect.right) // 2))
                cy = max(bounds.top + 2, min(bounds.top + bounds.height - 2, (rect.top + rect.bottom) // 2))
                click_res = self._click_screen_px(cx, cy, button=button, clicks=clicks)
                nx, ny = screen_to_norm(cx, cy, bounds)
                return {
                    **click_res,
                    "window": win_name,
                    "element": best_meta["name"],
                    "element_type": best_meta["type"],
                    "center_norm": [nx, ny],
                    "method": "uia_center_click",
                }

            # Fallback to UIA InvokePattern if element lacks a screen rectangle.
            if button.lower() == "left":
                try:
                    inv = best_ctrl.GetInvokePattern()
                    if inv:
                        inv.Invoke()
                        return {
                            "ok": True,
                            "window": win_name,
                            "element": best_meta["name"],
                            "element_type": best_meta["type"],
                            "method": "uia_invoke",
                        }
                except Exception:
                    pass
            return {"ok": False, "error": f"Element {best_meta['name']!r} had no clickable bounds."}

    def type_in_ui_element(
        self,
        name_query: str,
        text: str,
        press_enter: bool = False,
        clear_first: bool = True,
        window_query: str = "",
    ) -> dict:
        """Click a labeled input box via UI Automation, optionally clear it, and enter text safely."""
        click_res = self.click_ui_element(name_query, control_type="", window_query=window_query, button="left", clicks=1)
        if not click_res.get("ok"):
            return click_res
        time.sleep(0.06)
        if clear_first:
            self._press_chord_raw("ctrl+a")
            time.sleep(0.03)
            self._press_chord_raw("backspace")
            time.sleep(0.03)
        if len(text) > 24 or "\n" in text or not text.isascii():
            type_res = self.paste_text(text, press_enter=press_enter)
        else:
            type_res = self.type_text(text, press_enter=press_enter)
        return {**type_res, "element": click_res.get("element", name_query), "window": click_res.get("window", "")}

    @classmethod
    def read_page_text(cls, max_chars: int = 4000, window_query: str = "") -> dict:
        """Read visible text from the active browser document (preferred) or app window via UI Automation."""
        limit = max(200, min(10000, int(max_chars)))
        chunks: list[str] = []
        seen: set[str] = set()
        total = 0
        with auto.UIAutomationInitializerInThread():
            target, win_name = cls._pick_target_uia_window(window_query)
            if not target:
                return {"ok": False, "error": "No visible window found to read."}
            doc = cls._find_primary_document(target)
            start = doc if doc is not None else target
            stack: list[tuple[object, int]] = [(start, 0)]
            visited = 0
            while stack and visited < 3000 and total < limit:
                ctrl, depth = stack.pop(0)
                visited += 1
                if depth > 28:
                    continue
                try:
                    ctype = ctrl.ControlTypeName
                    if ctype in ("TextControl", "HyperlinkControl", "ButtonControl", "ListItemControl", "TreeItemControl", "DataItemControl", "HeadingControl", "EditControl"):
                        txt = (ctrl.Name or "").strip()
                        if txt and txt not in seen and len(txt) <= 400:
                            seen.add(txt)
                            chunks.append(txt)
                            total += len(txt) + 1
                    if depth < 28:
                        for ch in ctrl.GetChildren():
                            stack.append((ch, depth + 1))
                except Exception:
                    continue
        joined = redact_secrets("\n".join(chunks)[:limit])
        return {"ok": True, "window": win_name, "source": "document" if doc is not None else "window", "chars": len(joined), "text": joined}
