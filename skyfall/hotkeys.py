"""Global Windows hotkeys (RegisterHotKey) plus non-destructive double-Esc detector."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import threading
import time
from typing import Callable


user32 = ctypes.windll.user32

MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000

VK_SPACE = 0x20
VK_X = 0x58
VK_ESCAPE = 0x1B

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

HOTKEY_TOGGLE_PAUSE = 1  # Ctrl+Shift+Space
HOTKEY_EMERGENCY_STOP = 2  # Ctrl+Shift+X


class GlobalHotkeyListener:
    """Listens for system-wide Skyfall hotkeys and double-Esc from any Windows app."""

    def __init__(
        self,
        on_toggle_pause: Callable[[], None],
        on_emergency_stop: Callable[[], None],
        on_double_esc: Callable[[], None] | None = None,
        double_esc_window_s: float = 0.6,
    ) -> None:
        self._on_toggle_pause = on_toggle_pause
        self._on_emergency_stop = on_emergency_stop
        self._on_double_esc = on_double_esc
        self._double_esc_window_s = max(0.25, min(1.5, float(double_esc_window_s)))
        self._thread: threading.Thread | None = None
        self._esc_thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._stop_flag = threading.Event()
        self.registered: list[str] = []

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_flag.clear()

        def _hotkey_loop() -> None:
            self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
            ok1 = user32.RegisterHotKey(None, HOTKEY_TOGGLE_PAUSE, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_SPACE)
            ok2 = user32.RegisterHotKey(None, HOTKEY_EMERGENCY_STOP, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_X)
            self.registered = []
            if ok1:
                self.registered.append("Ctrl+Shift+Space")
            if ok2:
                self.registered.append("Ctrl+Shift+X")

            msg = wintypes.MSG()
            try:
                while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    if msg.message == WM_HOTKEY:
                        if msg.wParam == HOTKEY_TOGGLE_PAUSE:
                            self._on_toggle_pause()
                        elif msg.wParam == HOTKEY_EMERGENCY_STOP:
                            self._on_emergency_stop()
            finally:
                if ok1:
                    user32.UnregisterHotKey(None, HOTKEY_TOGGLE_PAUSE)
                if ok2:
                    user32.UnregisterHotKey(None, HOTKEY_EMERGENCY_STOP)

        def _esc_watch_loop() -> None:
            # Non-destructive polling: single Esc still works normally in every app.
            was_down = False
            last_tap_at = 0.0
            while not self._stop_flag.is_set():
                is_down = bool(user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000)
                if is_down and not was_down:
                    now = time.monotonic()
                    if last_tap_at > 0 and (now - last_tap_at) <= self._double_esc_window_s:
                        last_tap_at = 0.0
                        if self._on_double_esc:
                            self._on_double_esc()
                    else:
                        last_tap_at = now
                was_down = is_down
                time.sleep(0.025)

        self._thread = threading.Thread(target=_hotkey_loop, daemon=True)
        self._thread.start()
        if self._on_double_esc:
            self._esc_thread = threading.Thread(target=_esc_watch_loop, daemon=True)
            self._esc_thread.start()

    def stop(self) -> None:
        self._stop_flag.set()
        if self._thread_id is not None:
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            self._thread_id = None
