"""Modern Edge WebView2 HTML/CSS frontend host for Skyfall (daylight-frost, zero black)."""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
from pathlib import Path
import threading
import time
from typing import Any

from dotenv import load_dotenv
import pyperclip

from .agent import AgentCallbacks, SkyfallAgent
from .antigravity_bridge import AntigravityBridge
from .audio import play_cue, speak_error, stop_speech
from .backends import ENV_PATH, list_backends, save_env_key
from .browser import BrowserCDPClient
from .builtin_actions import add_custom_action, list_builtin_actions, run_builtin_action
from .companion_bridge import CompanionBridge
from .desktop import (
    DesktopController,
    enable_dpi_awareness,
    get_active_monitor_index,
    list_monitors,
    set_active_monitor_index,
)
from .hardware_advisor import recommend_models
from .hotkeys import GlobalHotkeyListener
from .local_router import try_local_command
from .noise_gate import calibrate_noise_floor_from_mic
from .orb_art import render_orb_photo
from .predictor import predict_suggestions
from .safety import RULES_PATH, SafetyGuard, redact_secrets
from .scheduler import MacroScheduler
from .startup import disable_autostart, enable_autostart, is_autostart_enabled
from .task_rules import TASK_RULES_PATH, TaskRuleEngine
from .tray import SkyfallTrayIcon
from .wakeword import WakeWordListener, enroll_voice_from_mic


HTML_PATH = Path(__file__).resolve().parent / "web" / "index.html"


WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020


def _hide_from_alt_tab(hwnd: int) -> None:
    """Hide window from Alt+Tab switcher and Taskbar (remains reachable via Orb + System Tray)."""
    try:
        u32 = ctypes.windll.user32
        ex = u32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        updated = (ex | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
        if updated != ex:
            u32.SetWindowLongW(hwnd, GWL_EXSTYLE, updated)
            u32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED)
    except Exception:
        pass


def _exclude_from_capture(hwnd: int, exclude: bool = False) -> bool:
    """Apply display affinity: WDA_NONE (visible in screenshots/recordings) or WDA_EXCLUDEFROMCAPTURE."""
    try:
        u32 = ctypes.windll.user32
        u32.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        u32.SetWindowDisplayAffinity.restype = ctypes.c_bool
        return bool(u32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE if exclude else WDA_NONE))
    except Exception:
        return False


_MEETING_TOKENS = ("zoom meeting", "google meet", "meet.google.com", "microsoft teams", "cisco webex", "webex meeting")


def _detect_meeting_window(windows: list[dict[str, Any]]) -> str:
    for w in windows:
        t = str(w.get("title") or "").strip()
        low = t.lower()
        if any(tok in low for tok in _MEETING_TOKENS):
            return t
    return ""


class _FloatingCircleOrb:
    """Tiny pure-circle 40dp frosted-pearl floating Orb (zero D3D rectangle, zero shadow box)."""

    def __init__(self, get_visual_state: Any, on_click: Any, *, exclude_from_capture: bool = False) -> None:
        self._get_state = get_visual_state
        self._on_click = on_click
        self._exclude_from_capture = bool(exclude_from_capture)
        self._ready = threading.Event()
        self._root = None
        self._hwnd = None
        self._cursor_overlay = None
        self._annotation_overlay = None
        self._visible = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=3.0)

    def _run(self) -> None:
        import math
        import tkinter as tk
        from ctypes import wintypes

        enable_dpi_awareness()
        root = tk.Tk()
        self._root = root
        root.title("Skyfall Orb")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.attributes("-alpha", 0.98)
        root.configure(bg="#F6F8FC")
        u32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        gdi32.CreateRoundRectRgn.restype = wintypes.HRGN
        gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
        u32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]
        dpi = u32.GetDpiForSystem() or 96
        scale = max(1.0, min(2.5, dpi / 96.0))
        s = round(46 * scale)  # Vibrant slightly larger Orb (~46dp / 92px physical @ 200% DPI)
        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        x0 = (sw - s) // 2
        y0 = round(14 * scale)  # Top-middle anchor
        root.geometry(f"{s}x{s}+{x0}+{y0}")
        canvas = tk.Canvas(root, width=s, height=s, bg="#F6F8FC", highlightthickness=0, cursor="hand2")
        canvas.pack()
        photo_ref = {"img": render_orb_photo(s, status="Standby", bg_hex="#F6F8FC")}
        img_id = canvas.create_image(s / 2, s / 2, image=photo_ref["img"])
        root.update_idletasks()
        hwnd = u32.GetParent(root.winfo_id()) or root.winfo_id()
        self._hwnd = hwnd
        rgn = gdi32.CreateRoundRectRgn(0, 0, s + 1, s + 1, s, s)
        if rgn:
            u32.SetWindowRgn(hwnd, rgn, True)
        _hide_from_alt_tab(hwnd)
        _exclude_from_capture(hwnd, self._exclude_from_capture)

        drag = {"ox": 0, "oy": 0, "moved": False}

        def _down(e: tk.Event) -> None:
            drag["ox"], drag["oy"], drag["moved"] = e.x, e.y, False

        def _move(e: tk.Event) -> None:
            if abs(e.x - drag["ox"]) > 4 or abs(e.y - drag["oy"]) > 4:
                drag["moved"] = True
            root.geometry(f"+{root.winfo_x() + e.x - drag['ox']}+{root.winfo_y() + e.y - drag['oy']}")

        def _up(_e: tk.Event) -> None:
            if not drag["moved"]:
                threading.Thread(target=self._on_click, daemon=True).start()

        canvas.bind("<ButtonPress-1>", _down)
        canvas.bind("<B1-Motion>", _move)
        canvas.bind("<ButtonRelease-1>", _up)

        phase = 0.0
        angle = 0.0
        tick = 0

        def _anim() -> None:
            nonlocal phase, angle, tick
            if self._visible:
                status, energy = self._get_state()
                phase = (phase + 0.16) % (2.0 * math.pi)
                angle = (angle + 12.0) % 360.0
                tick += 1
                busy = status in ("Live", "Acting") or str(status).startswith("Connecting")
                if tick % (1 if busy else 3) == 0:
                    photo_ref["img"] = render_orb_photo(s, status=status, phase=phase, angle_deg=angle, bg_hex="#F6F8FC", energy=energy)
                    canvas.itemconfig(img_id, image=photo_ref["img"])
            root.after(70, _anim)

        root.withdraw()
        try:
            from .overlay import AnnotationOverlay, CursorRingOverlay, SwarmCursorOverlay
            self._cursor_overlay = CursorRingOverlay(root)
            self._annotation_overlay = AnnotationOverlay(root)
            self._swarm_overlay = SwarmCursorOverlay(root, exclude_from_capture=self._exclude_from_capture)
            self._caption_overlay = _LiveCaptionOverlay(root, scale, exclude_from_capture=self._exclude_from_capture)
        except Exception:
            self._cursor_overlay = None
            self._annotation_overlay = None
            self._swarm_overlay = None
            self._caption_overlay = None
        self._ready.set()
        _anim()
        root.mainloop()

    def move_swarm_cursor(self, agent_id: str, label: str, color: str, x_norm: float, y_norm: float, note: str = "") -> None:
        if getattr(self, "_swarm_overlay", None) is not None:
            try:
                self._swarm_overlay.move_cursor(agent_id, label, color, x_norm, y_norm, note)
            except Exception:
                pass

    def remove_swarm_cursor(self, agent_id: str) -> None:
        if getattr(self, "_swarm_overlay", None) is not None:
            try:
                self._swarm_overlay.remove_cursor(agent_id)
            except Exception:
                pass

    def clear_swarm_cursors(self) -> None:
        if getattr(self, "_swarm_overlay", None) is not None:
            try:
                self._swarm_overlay.clear_all()
            except Exception:
                pass

    def show_caption(self, speaker: str, text: str, is_final: bool = True) -> None:
        if getattr(self, "_caption_overlay", None) is not None:
            try:
                self._caption_overlay.show(speaker, text, is_final)
            except Exception:
                pass

    def set_capture_visible(self, visible: bool) -> None:
        exclude = not bool(visible)
        self._exclude_from_capture = exclude
        if self._hwnd:
            _exclude_from_capture(self._hwnd, exclude)
        cap_ov = getattr(self, "_caption_overlay", None)
        if cap_ov is not None and getattr(cap_ov, "_hwnd", None):
            _exclude_from_capture(cap_ov._hwnd, exclude)
        sw_ov = getattr(self, "_swarm_overlay", None)
        if sw_ov is not None and hasattr(sw_ov, "set_exclude_from_capture"):
            sw_ov.set_exclude_from_capture(exclude)

    def clear_caption(self) -> None:
        if getattr(self, "_caption_overlay", None) is not None:
            try:
                self._caption_overlay.clear()
            except Exception:
                pass

    def glide_to(self, x: int, y: int, label: str = "") -> None:
        if self._cursor_overlay is not None:
            try:
                self._cursor_overlay.glide_to(x, y, label)
            except Exception:
                pass

    def highlight(self, x: float, y: float, w: float, h: float, label: str = "") -> None:
        if self._annotation_overlay is not None:
            try:
                self._annotation_overlay.highlight(x, y, w, h, label)
            except Exception:
                pass

    def clear_highlights(self) -> None:
        if self._annotation_overlay is not None:
            try:
                self._annotation_overlay.clear()
            except Exception:
                pass

    def show(self) -> None:
        self._visible = True
        if self._root is not None:
            def _place_and_show() -> None:
                try:
                    u32 = ctypes.windll.user32
                    dpi = u32.GetDpiForSystem() or 96
                    scale = max(1.0, min(2.5, dpi / 96.0))
                    s = round(46 * scale)
                    sw = self._root.winfo_screenwidth()
                    self._root.geometry(f"{s}x{s}+{(sw - s) // 2}+{round(14 * scale)}")
                    self._root.deiconify()
                    self._root.lift()
                except Exception:
                    pass
            try:
                self._root.after(0, _place_and_show)
            except Exception:
                pass

    def hide(self) -> None:
        self._visible = False
        if self._root is not None:
            try:
                self._root.after(0, self._root.withdraw)
            except Exception:
                pass

    def destroy(self) -> None:
        self._visible = False
        if self._root is not None:
            try:
                self._root.after(0, self._root.destroy)
            except Exception:
                pass


class _LiveCaptionOverlay:
    """Click-through frosted bottom-center live subtitle pill (hidden from Alt+Tab & screen shares)."""

    _COLORS = {
        "you": ("#10B981", "You"),
        "skyfall": ("#0F62FE", "Skyfall"),
        "reminder": ("#D97706", "Reminder"),
        "watcher": ("#0EA5E9", "Watcher"),
        "revoked": ("#DC2626", "Stopped"),
    }

    def __init__(self, root: Any, scale: float, *, exclude_from_capture: bool = False) -> None:
        import tkinter as tk
        from ctypes import wintypes

        self._root = root
        self._tk = tk
        self._scale = scale
        self._hide_id = None
        self._win = tk.Toplevel(root)
        self._win.title("Skyfall Captions")
        self._win.overrideredirect(True)
        self._win.attributes("-topmost", True)
        self._win.attributes("-alpha", 0.94)
        self._win.configure(bg="#F8FAFC")
        self._pad_x = round(14 * scale)
        self._pad_y = round(9 * scale)
        self._max_w = round(min(720 * scale, max(360, root.winfo_screenwidth() * 0.72)))
        self._frame = tk.Frame(self._win, bg="#F8FAFC", highlightbackground="#CBD5E1", highlightthickness=1)
        self._frame.pack(fill="both", expand=True)
        self._dot = tk.Canvas(self._frame, width=round(10 * scale), height=round(10 * scale), bg="#F8FAFC", highlightthickness=0)
        self._dot_oval = self._dot.create_oval(1, 1, round(9 * scale), round(9 * scale), fill="#0F62FE", outline="")
        self._dot.pack(side="left", padx=(self._pad_x, round(6 * scale)), pady=self._pad_y)
        self._speaker_lbl = tk.Label(
            self._frame, text="Skyfall", bg="#F8FAFC", fg="#0F62FE", font=("Segoe UI Semibold", 10)
        )
        self._speaker_lbl.pack(side="left", padx=(0, round(8 * scale)), pady=self._pad_y)
        self._text_lbl = tk.Label(
            self._frame,
            text="",
            bg="#F8FAFC",
            fg="#0F172A",
            font=("Segoe UI", 10),
            justify="left",
            wraplength=max(220, self._max_w - round(130 * scale)),
        )
        self._text_lbl.pack(side="left", padx=(0, self._pad_x), pady=self._pad_y)
        self._win.update_idletasks()
        self._hwnd = ctypes.windll.user32.GetParent(self._win.winfo_id()) or self._win.winfo_id()
        _hide_from_alt_tab(self._hwnd)
        _exclude_from_capture(self._hwnd, exclude_from_capture)
        try:
            from .overlay import _make_click_through
            _make_click_through(self._win)
        except Exception:
            pass
        self._win.withdraw()

    def show(self, speaker: str, text: str, is_final: bool = True) -> None:
        clean = " ".join(str(text or "").split())
        if not clean:
            return
        if len(clean) > 170:
            clean = "..." + clean[-167:].lstrip()
        key = str(speaker or "skyfall").strip().lower()
        color, label = self._COLORS.get(key, ("#0F62FE", str(speaker or "Skyfall")[:12]))
        # Auto-hide after Skyfall finishes speaking (slightly longer while streaming/listening).
        hold_ms = 2600 if (is_final and key == "skyfall") else (4200 if not is_final else 3200)

        def _render() -> None:
            from ctypes import wintypes
            if self._hide_id is not None:
                try:
                    self._root.after_cancel(self._hide_id)
                except Exception:
                    pass
                self._hide_id = None
            self._dot.itemconfig(self._dot_oval, fill=color)
            self._speaker_lbl.config(text=label, fg=color)
            self._text_lbl.config(text=clean)
            self._win.update_idletasks()
            w = min(self._max_w, max(round(160 * self._scale), self._win.winfo_reqwidth()))
            h = max(round(36 * self._scale), self._win.winfo_reqheight())
            sw = self._root.winfo_screenwidth()
            sh = self._root.winfo_screenheight()
            x = (sw - w) // 2
            y = max(round(20 * self._scale), sh - h - round(66 * self._scale))
            self._win.geometry(f"{w}x{h}+{x}+{y}")
            try:
                gdi32 = ctypes.windll.gdi32
                gdi32.CreateRoundRectRgn.restype = wintypes.HRGN
                gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
                ctypes.windll.user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]
                rad = round(18 * self._scale)
                rgn = gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, rad, rad)
                if rgn:
                    ctypes.windll.user32.SetWindowRgn(self._hwnd, rgn, True)
            except Exception:
                pass
            self._win.deiconify()
            try:
                from .overlay import _make_click_through
                _make_click_through(self._win)
            except Exception:
                pass
            self._win.lift()
            self._hide_id = self._root.after(hold_ms, self._win.withdraw)

        try:
            self._root.after(0, _render)
        except Exception:
            pass

    def clear(self) -> None:
        def _clr() -> None:
            if self._hide_id is not None:
                try:
                    self._root.after_cancel(self._hide_id)
                except Exception:
                    pass
                self._hide_id = None
            self._win.withdraw()

        try:
            self._root.after(0, _clr)
        except Exception:
            pass


def _apply_window_shape(
    title: str = "Skyfall",
    mode: str = "panel",
    drawer_open: bool = False,
    keep_pos: bool = False,
    confirm_open: bool = False,
    exclude_from_capture: bool = False,
) -> None:
    """Position (or preserve dragged position), compact-size, round, and apply subtle translucency."""
    try:
        from ctypes import wintypes
        u32 = ctypes.windll.user32
        dwm = ctypes.windll.dwmapi
        u32.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT
        ]
        hwnd = u32.FindWindowW(None, title)
        if not hwnd:
            return
        dpi = u32.GetDpiForSystem() or 96
        scale = max(1.0, min(2.5, dpi / 96.0))
        sw = u32.GetSystemMetrics(0)
        sh = u32.GetSystemMetrics(1)
        HWND_TOPMOST = ctypes.c_void_p(-1)
        SWP_SHOWWINDOW = 0x0040
        SWP_NOACTIVATE = 0x0010
        if drawer_open:
            w = min(round(760 * scale), sw - 32)
            h = min(round(480 * scale), sh - 60)
        elif confirm_open:
            w = min(round(596 * scale), sw - 32)
            h = min(round(92 * scale), sh - 60)
        else:
            w = min(round(580 * scale), sw - 32)
            h = min(round(43 * scale), sh - 60)
        if keep_pos:
            r = wintypes.RECT()
            u32.GetWindowRect(hwnd, ctypes.byref(r))
            x = max(0, min(sw - w, r.left))
            y = max(0, min(sh - h, r.top))
        else:
            x = (sw - w) // 2
            y = round(14 * scale)
        u32.SetWindowPos(hwnd, HWND_TOPMOST, x, y, w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW)
        pref = ctypes.c_int(2)  # DWMWCP_ROUND
        dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
        margins = (ctypes.c_int * 4)(1, 1, 1, 1)
        dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(margins))
        GWL_EXSTYLE = -20
        WS_EX_LAYERED = 0x00080000
        LWA_ALPHA = 0x00000002
        ex = u32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        u32.SetWindowLongW(hwnd, GWL_EXSTYLE, (ex | WS_EX_LAYERED | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW)
        u32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED)
        # Collapsed pill: brighter crisp frosted glass (236); confirm bar / expanded drawer: solid white-frost (255).
        alpha = 255 if (drawer_open or confirm_open) else 236
        u32.SetLayeredWindowAttributes(hwnd, 0, alpha, LWA_ALPHA)
        _exclude_from_capture(hwnd, exclude_from_capture)
    except Exception:
        pass


class _OverlayStub:
    """Lightweight click-through stub for highlights when running in pure WebView2 mode."""

    def __init__(self) -> None:
        self.last_ring: tuple[int, int, str] | None = None
        self.highlights: list[tuple[float, float, float, float, str]] = []

    def glide_to(self, x: int, y: int, label: str = "") -> None:
        self.last_ring = (x, y, label)

    def highlight(self, x: float, y: float, w: float, h: float, label: str = "") -> None:
        self.highlights.append((x, y, w, h, label))

    def clear(self) -> None:
        self.highlights.clear()


class SkyfallWebApp:
    """Runs Skyfall's live engines inside a crisp frameless Edge WebView2 window."""

    def __init__(self, start_as_orb: bool = False, enable_wake_word: bool = True, start_hidden: bool = False) -> None:
        load_dotenv(ENV_PATH)
        self._window = None
        self._mode = "orb" if start_as_orb else "panel"
        self._drawer_open = False
        self._hidden = start_hidden
        self._status = "Standby" if enable_wake_word else "Idle"
        self._title = "Skyfall"
        self._feed: list[dict[str, str]] = []
        self._last_error = ""
        self._toast: dict[str, Any] | None = None
        self._toast_until = 0.0
        self._pending_confirm: dict[str, str] | None = None
        self._confirm_event: threading.Event | None = None
        self._confirm_result = False
        self._confirm_queue: list[tuple[str, str, str, threading.Event, dict[str, bool]]] = []
        self._confirm_lock = threading.Lock()
        self._confirm_seq = 0
        self._pre_confirm_mode: str | None = None
        self._muted = False
        self._worker_thread: threading.Thread | None = None
        self._session_started_at: float | None = None
        self._last_revoke_at = 0.0
        self._has_positioned_panel = False
        self._lock = threading.Lock()
        self._visuals = _OverlayStub()
        self._orb_win = _FloatingCircleOrb(
            get_visual_state=lambda: (
                self._status,
                float(getattr(getattr(self.agent, "_audio_engine", None), "mic_level", 0.0))
                if (self._worker_thread and self._worker_thread.is_alive())
                else 0.0,
            ),
            on_click=lambda: self.set_mode("panel"),
        )
        # Re-use Orb's Tk thread for true click-through highlight boxes & click ripples in WebView2 mode.
        self._visuals.glide_to = self._orb_win.glide_to
        self._visuals.highlight = self._orb_win.highlight
        self._visuals.clear = self._orb_win.clear_highlights

        self.task_rules = TaskRuleEngine()
        self.guard = SafetyGuard(confirm_callback=self._confirm_sync, task_rules=self.task_rules)
        self._live_captions_enabled = bool(self.guard.rules.get("live_captions_enabled", True))
        self._allow_screen_capture = bool(self.guard.rules.get("allow_screen_capture", True))
        self._orb_win.set_capture_visible(self._allow_screen_capture)
        self.companion = CompanionBridge(guard=self.guard)
        self.companion.start()
        self.browser = BrowserCDPClient(guard=self.guard)
        self.antigravity = AntigravityBridge()
        self.desktop = DesktopController(guard=self.guard, on_action_visual=self._orb_win.glide_to)
        self.agent = SkyfallAgent(
            desktop=self.desktop,
            browser=self.browser,
            antigravity=self.antigravity,
            callbacks=AgentCallbacks(
                on_status=self._on_agent_status,
                on_log=lambda m: self._push_feed("Action", m),
                on_notice=self._show_toast,
                on_task_title=lambda t: setattr(self, "_title", t or "Skyfall"),
                on_highlight=self._orb_win.highlight,
                on_clear_highlights=self._orb_win.clear_highlights,
                on_caption=self._on_caption,
                on_before_action=self._on_before_action,
                on_swarm_cursor_move=self._orb_win.move_swarm_cursor,
                on_swarm_cursor_clear=self._orb_win.remove_swarm_cursor,
            ),
            task_rules=self.task_rules,
            companion=self.companion,
        )
        self.scheduler = MacroScheduler(
            run_macro=lambda name: self.agent.macros.run(name, self.agent._execute_tool),
            is_paused=lambda: self.guard.paused,
            on_event=lambda msg: self._push_feed("Action", msg),
        )
        self.agent.macros.seed_builtin_flows()
        self.agent.memory.seed_builtin_memories()
        self.agent.kg.seed_builtin_edges()
        self.scheduler.start()
        self.agent.focus_tracker.start()
        # Pre-warm DXGI Desktop Duplication in background so first Start frame avoids ~800ms cold init.
        threading.Thread(target=self.agent.frame_tracker._get_dxgi, daemon=True).start()
        self.tray = SkyfallTrayIcon(
            on_open_panel=lambda: self.set_mode("panel"),
            on_orb=lambda: self.set_mode("orb"),
            on_toggle_pause=self.toggle_pause,
            on_toggle_dry_run=self.toggle_dry_run,
            on_sleep=self._on_sleep_triggered,
            on_quit=self.quit_app,
        )
        self.tray.start()
        self.wake = WakeWordListener(
            on_wake=self._on_wake_triggered,
            on_sleep=self._on_sleep_triggered,
            on_status=lambda m: self._push_feed("Action", m),
            on_rejected=lambda sim: self._push_feed("LOCK", f"Ignored non-owner wake voice ({sim:.2f})."),
            threshold=float(self.guard.rules.get("voice_lock_threshold", 0.78)),
        )
        self.hotkeys = GlobalHotkeyListener(
            on_toggle_pause=self.toggle_pause,
            on_emergency_stop=self._emergency_stop_and_revoke,
            on_double_esc=self._emergency_stop_and_revoke,
            double_esc_window_s=float(self.guard.rules.get("double_esc_window_s", 0.6)),
        )
        self.hotkeys.start()
        if enable_wake_word:
            self.wake.start()
        self._in_meeting = False
        self._meeting_stop = threading.Event()
        self._meeting_thread = threading.Thread(target=self._meeting_watch_loop, daemon=True)
        self._meeting_thread.start()

    def _meeting_watch_loop(self) -> None:
        while not self._meeting_stop.wait(timeout=3.0):
            try:
                hit = _detect_meeting_window(self.desktop.list_windows())
                if hit and not self._in_meeting:
                    self._in_meeting = True
                    self._orb_win.hide()
                    if self._window:
                        try:
                            self._window.hide()
                        except Exception:
                            pass
                    self._push_feed("Action", "Meeting detected — Skyfall hidden for privacy.")
                elif not hit and self._in_meeting:
                    self._in_meeting = False
                    if not self._hidden:
                        if self._mode == "orb":
                            self._orb_win.show()
                        elif self._window:
                            try:
                                self._window.show()
                            except Exception:
                                pass
                # Keep Skyfall above borderless/F11 fullscreen windows (never steals focus, skips meetings).
                if not self._in_meeting and not self._hidden:
                    u32 = ctypes.windll.user32
                    from ctypes import wintypes
                    u32.SetWindowPos.argtypes = [
                        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT
                    ]
                    HWND_TOPMOST = ctypes.c_void_p(-1)
                    flags = 0x0001 | 0x0002 | 0x0010  # NOSIZE | NOMOVE | NOACTIVATE
                    hwnd = self._orb_win._hwnd if self._mode == "orb" else u32.FindWindowW(None, "Skyfall")
                    if hwnd:
                        _hide_from_alt_tab(hwnd)
                        _exclude_from_capture(hwnd, not self._allow_screen_capture)
                        u32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags)
            except Exception:
                pass

    def _push_feed(self, speaker: str, text: str) -> None:
        safe = redact_secrets(str(text)).strip()
        if not safe:
            return
        with self._lock:
            if speaker in ("ERROR", "REVOKED"):
                self._last_error = f"{speaker}: {safe}"
                display = safe[:280]
            else:
                display = self._friendly_label(safe)[:280]
            self._feed.append({"speaker": speaker, "text": display})
            if len(self._feed) > 80:
                self._feed = self._feed[-60:]

    @staticmethod
    def _friendly_label(text: str) -> str:
        t = text.strip()
        low = t.lower()
        friendly_prefixes = (
            ("smart_click(", "Finding & clicking on screen"),
            ("click_ui_element(", "Clicking button"),
            ("type_in_ui_element(", "Typing into field"),
            ("read_page_text(", "Reading page text"),
            ("ocr_screen(", "Reading text from image"),
            ("press_key(", "Pressing shortcut"),
            ("activate_window(", "Switching window"),
            ("batch_actions(", "Running quick steps"),
            ("deep_plan(", "Planning steps"),
            ("diagnose_stuck(", "Diagnosing issue"),
            ("demo_record_start(", "Watching your demo"),
            ("demo_record_stop(", "Saved demo"),
            ("get_active_task_rule(", "Checking app rules"),
            ("undo_last_action(", "Undoing last action"),
            ("set_reminder(", "Setting reminder"),
            ("workflow_run(", "Running flow"),
            ("queue_background_task(", "Queued background job"),
        )
        for pref, nice in friendly_prefixes:
            if low.startswith(pref):
                # Keep short readable detail if quotes exist
                import re
                m = re.search(r"['\"]([^'\"]{1,36})['\"]", t)
                return f"{nice}: {m.group(1)}" if m else f"{nice}..."
        return t

    def _on_caption(self, speaker: str, text: str, is_final: bool) -> None:
        if is_final:
            self._push_feed(speaker, text)
        sp_low = str(speaker or "").strip().lower()
        if sp_low == "revoked":
            self._orb_win.clear_caption()
            return
        if self._live_captions_enabled and sp_low in ("you", "skyfall", "reminder", "watcher"):
            self._orb_win.show_caption(speaker, text, is_final)

    def _show_toast(self, title: str, message: str, duration_s: float = 3.5) -> None:
        self._toast = {"title": str(title), "message": redact_secrets(str(message))[:120]}
        self._toast_until = time.monotonic() + duration_s

    def _refresh_active_confirm_locked(self) -> None:
        if self._confirm_queue:
            cid, act, reason, ev, _holder = self._confirm_queue[0]
            self._confirm_event = ev
            self._pending_confirm = {"id": cid, "action": act, "reason": redact_secrets(reason)[:120]}
        else:
            self._confirm_event = None
            self._pending_confirm = None

    def _confirm_sync(self, action: str, reason: str) -> bool:
        timeout_s = float(self.guard.rules.get("confirm_timeout_s", 25.0))
        ev = threading.Event()
        holder = {"approved": False}
        with self._confirm_lock:
            self._confirm_seq += 1
            cid = f"c{self._confirm_seq}"
            was_empty = len(self._confirm_queue) == 0
            self._confirm_queue.append((cid, action, reason, ev, holder))
            self._refresh_active_confirm_locked()
        if was_empty and getattr(self, "_pre_confirm_mode", None) is None:
            self._pre_confirm_mode = getattr(self, "_mode", "panel")
        if getattr(self, "_window", None) and not getattr(self, "_drawer_open", False):
            # Show compact pill + confirm banner (NEVER expand full empty white drawer!)
            self.set_mode("panel")
        play_cue("blocked")
        ev.wait(timeout=timeout_s)
        restore_mode: str | None = None
        with self._confirm_lock:
            self._confirm_queue = [q for q in self._confirm_queue if q[0] != cid]
            self._refresh_active_confirm_locked()
            if not self._confirm_queue:
                restore_mode = getattr(self, "_pre_confirm_mode", None)
                self._pre_confirm_mode = None
        if restore_mode is not None and not getattr(self, "_drawer_open", False) and getattr(self, "_window", None):
            self.set_mode(restore_mode)
        return bool(holder["approved"])

    def decide_confirm(self, approved: bool, confirm_id: str = "") -> dict[str, Any]:
        with self._confirm_lock:
            if not self._confirm_queue:
                return {"ok": False, "error": "No pending confirmation."}
            target = None
            if confirm_id:
                target = next((q for q in self._confirm_queue if q[0] == confirm_id), None)
            if target is None:
                target = self._confirm_queue[0]
            target[4]["approved"] = bool(approved)
            target[3].set()
        return {"ok": True}

    def _on_agent_status(self, status: str) -> None:
        self._status = status
        if status == "Live" and self._session_started_at is None:
            self._session_started_at = time.monotonic()
            self.wake.pause_for_session(True)
        elif status.startswith("Connecting"):
            self.wake.pause_for_session(True)
        elif status in ("Stopped", "Idle"):
            self._session_started_at = None
            self.wake.pause_for_session(False)
            if self.wake.enabled:
                self._status = "Standby"

    def _on_wake_triggered(self, sim: float) -> None:
        if self._worker_thread and self._worker_thread.is_alive():
            return
        self._hidden = False
        if self._window:
            try:
                self._window.show()
            except Exception:
                pass
        self.set_mode("orb")
        play_cue("start")
        speak_error("Skyfall is awake and ready.")
        self._show_toast("Skyfall Awake", f"Voice matched ({sim:.2f})" if self.wake.voice_locked else "Wake phrase heard")
        self.toggle_session("gemini-3.8-live")

    def _on_sleep_triggered(self) -> None:
        if self._worker_thread and self._worker_thread.is_alive():
            self.toggle_session("gemini-3.8-live")
        self._hidden = True
        self._orb_win.hide()
        if self._window:
            try:
                self._window.hide()
            except Exception:
                pass
        speak_error("Skyfall is going to sleep.")

    def _emergency_stop_and_revoke(self) -> None:
        now = time.monotonic()
        if now - self._last_revoke_at < 1.2:
            return
        self._last_revoke_at = now
        stop_speech()
        with self._confirm_lock:
            for _cid, _act, _rsn, ev, holder in self._confirm_queue:
                holder["approved"] = False
                ev.set()
            self._confirm_queue.clear()
            self._refresh_active_confirm_locked()
        self.guard.revoke("Stopped and revoked by double-Esc / Ctrl+Shift+X.")
        self.agent.revoke()
        self._title = "Skyfall"
        self._status = "Stopped"
        self._session_started_at = None
        self._orb_win.clear_caption()
        self._orb_win.clear_swarm_cursors()
        play_cue("stop")
        self._show_toast("Stopped & Revoked", "Esc×2 stopped Skyfall and revoked all control.")

    def _resize_window(self) -> None:
        if not self._window:
            return
        try:
            if self._mode == "orb":
                self._drawer_open = False
                self._window.hide()
                if not self._hidden:
                    self._orb_win.show()
                return
            self._orb_win.hide()
            keep = self._has_positioned_panel
            self._has_positioned_panel = True
            self._window.show()
            confirm_open = bool(self._pending_confirm) and not self._drawer_open
            excl = not self._allow_screen_capture
            _apply_window_shape("Skyfall", mode="panel", drawer_open=self._drawer_open, keep_pos=keep, confirm_open=confirm_open, exclude_from_capture=excl)
            threading.Timer(0.08, lambda: _apply_window_shape("Skyfall", mode="panel", drawer_open=self._drawer_open, keep_pos=True, confirm_open=bool(self._pending_confirm) and not self._drawer_open, exclude_from_capture=not self._allow_screen_capture)).start()
        except Exception:
            pass

    def _subtitle(self) -> str:
        if self._status == "Standby" or (self._status in ("Idle", "Stopped") and self.wake.enabled):
            return "Say 'Wake up Skyfall'"
        if self._status == "Live":
            return "Live · Voice Lock" if self.wake.voice_locked else "Live on desktop"
        if self._status == "Acting":
            return "Acting on desktop..."
        if self._status.startswith("Connecting"):
            return "Connecting..."
        if self._status == "Paused":
            return "Paused · Safety Gate"
        return "Ready on desktop"

    # ---- JS API methods exposed via window.pywebview.api ----
    def _on_before_action(self, tool_name: str) -> None:
        """Auto-collapse the expanded drawer during desktop actions so Skyfall never blocks the screen."""
        if self._drawer_open and tool_name in {
            "click", "click_ui_element", "smart_click", "click_screen_text",
            "type_in_ui_element", "drag", "scroll", "type_text", "paste_text",
            "press_key", "activate_window", "browser_click", "browser_find_and_click",
            "batch_actions",
        }:
            self._drawer_open = False
            self._resize_window()

    def get_state(self) -> dict[str, Any]:
        running = bool(self._worker_thread and self._worker_thread.is_alive())
        elapsed = int(time.monotonic() - self._session_started_at) if self._session_started_at is not None else 0
        now_m = time.monotonic()
        self.desktop.update_last_user_window()
        win_title = ""
        try:
            fg_t = self.guard._foreground_title()
            if fg_t and fg_t.lower() not in ("skyfall", "skyfall orb"):
                win_title = fg_t
        except Exception:
            pass
        # Cache suggestions (1.5s) and autostart disk check (3.0s) so polling stays sub-millisecond.
        last_tool = getattr(self.agent, "_last_tool_name", "")
        s_cache = getattr(self, "_sug_cache", None)
        if s_cache is None or (now_m - s_cache[0]) > 1.5 or s_cache[1] != (win_title, last_tool):
            s_val = predict_suggestions(win_title, self.agent.kg, last_tool, 4)
            self._sug_cache = (now_m, (win_title, last_tool), s_val)
        else:
            s_val = s_cache[2]
        a_cache = getattr(self, "_auto_cache", None)
        if a_cache is None or (now_m - a_cache[0]) > 3.0:
            a_val = is_autostart_enabled()
            self._auto_cache = (now_m, a_val)
        else:
            a_val = a_cache[1]
        toast = self._toast if (self._toast and now_m < self._toast_until) else None
        mic_level = float(getattr(getattr(self.agent, "_audio_engine", None), "mic_level", 0.0)) if running else 0.0
        with self._lock:
            feed_copy = list(self._feed[-35:])
        return {
            "mode": self._mode,
            "drawer_open": self._drawer_open,
            "status": self._status,
            "title": self._title,
            "subtitle": self._subtitle(),
            "timer": f"{elapsed // 60:02d}:{elapsed % 60:02d}",
            "running": running,
            "paused": self.guard.paused,
            "muted": self._muted,
            "mic_level": round(mic_level, 3),
            "pending_confirm": self._pending_confirm,
            "toast": toast,
            "metrics": self.agent.get_metrics(),
            "suggestions": s_val,
            "checklist": list(getattr(self.agent, "_checklist", [])),
            "checklist_idx": int(getattr(self.agent, "_checklist_idx", 0)),
            "feed": feed_copy,
            "wake_enabled": self.wake.enabled,
            "voice_locked": self.wake.voice_locked,
            "profile": self.guard.active_profile,
            "profile_label": self.guard.profile_label(),
            "readonly": self.guard.readonly,
            "autostart": a_val,
            "monitor": get_active_monitor_index(),
            "dry_run": bool(self.guard.dry_run),
            "privacy_shield": bool(self.agent.privacy_shield.enabled),
            "shield_blocked": int(self.agent.privacy_shield.blocked_frames),
            "shield_reason": str(self.agent.privacy_shield.last_blocked_reason),
            "watcher_count": len(self.agent.screen_watcher.list_watchers().get("watchers") or []),
            "swarm_active": int(self.agent.swarm.status().get("active_count", 0)),
            "live_captions": bool(self._live_captions_enabled),
            "allow_screen_capture": bool(self._allow_screen_capture),
            "undo_count": int(self.agent.undo.count()),
            "session_actions": len(self.agent.telemetry._session_actions),
            "companion_connected": self.companion.is_connected(),
            "noise_floor": self.agent.noise_gate.noise_floor,
            "api_key_ready": bool((os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()),
            "demo_recording": bool(self.agent.demo_recorder.active),
            "ext_path": str(Path(__file__).resolve().parent.parent / "extension"),
        }

    def start_drag(self) -> dict[str, Any]:
        """Record starting HWND position for silky WebView2 JS -> Win32 drag."""
        try:
            from ctypes import wintypes
            u32 = ctypes.windll.user32
            hwnd = u32.FindWindowW(None, "Skyfall")
            if hwnd:
                r = wintypes.RECT()
                u32.GetWindowRect(hwnd, ctypes.byref(r))
                self._drag_origin = (r.left, r.top)
                self._has_positioned_panel = True
                return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": False}

    def drag_move(self, dx_css: float, dy_css: float) -> dict[str, Any]:
        """Move panel by screen-space CSS delta from drag origin (works reliably on Edge WebView2)."""
        try:
            from ctypes import wintypes
            origin = getattr(self, "_drag_origin", None)
            if not origin:
                return {"ok": False}
            u32 = ctypes.windll.user32
            u32.SetWindowPos.argtypes = [
                wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT
            ]
            hwnd = u32.FindWindowW(None, "Skyfall")
            if hwnd:
                dpi = u32.GetDpiForSystem() or 96
                scale = max(1.0, min(2.5, dpi / 96.0))
                sw, sh = u32.GetSystemMetrics(0), u32.GetSystemMetrics(1)
                r = wintypes.RECT()
                u32.GetWindowRect(hwnd, ctypes.byref(r))
                rw, rh = r.right - r.left, r.bottom - r.top
                nx = max(-rw + 80, min(sw - 80, round(origin[0] + float(dx_css) * scale)))
                ny = max(0, min(sh - 40, round(origin[1] + float(dy_css) * scale)))
                u32.SetWindowPos(hwnd, ctypes.c_void_p(-1), nx, ny, 0, 0, 0x0001 | 0x0010)  # NOSIZE | NOACTIVATE
                return {"ok": True, "x": nx, "y": ny}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": False}

    def fit_panel(self, css_w: float, css_h: float) -> dict[str, Any]:
        """Tight-fit the collapsed WebView2 pill to its exact rendered content width/height (zero empty space)."""
        if self._mode != "panel" or self._drawer_open or self._pending_confirm:
            return {"ok": False}
        try:
            from ctypes import wintypes
            u32 = ctypes.windll.user32
            u32.SetWindowPos.argtypes = [
                wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT
            ]
            hwnd = u32.FindWindowW(None, "Skyfall")
            if not hwnd:
                return {"ok": False}
            dpi = u32.GetDpiForSystem() or 96
            scale = max(1.0, min(2.5, dpi / 96.0))
            sw, sh = u32.GetSystemMetrics(0), u32.GetSystemMetrics(1)
            w = min(sw - 24, max(round(360 * scale), round((float(css_w) + 2) * scale)))
            h = max(round(38 * scale), round(float(css_h) * scale))
            r = wintypes.RECT()
            u32.GetWindowRect(hwnd, ctypes.byref(r))
            x = (sw - w) // 2 if not self._has_positioned_panel else max(0, min(sw - w, r.left))
            y = round(14 * scale) if not self._has_positioned_panel else max(0, min(sh - h, r.top))
            u32.SetWindowPos(hwnd, ctypes.c_void_p(-1), x, y, w, h, 0x0010 | 0x0040)
            return {"ok": True, "w": w, "h": h}
        except Exception:
            return {"ok": False}

    def set_mode(self, mode: str) -> dict[str, Any]:
        self._mode = "orb" if mode == "orb" else "panel"
        if self._mode == "orb":
            self._drawer_open = False
        self._resize_window()
        return {"ok": True, "mode": self._mode}

    def set_drawer(self, is_open: bool) -> dict[str, Any]:
        self._drawer_open = bool(is_open)
        self._resize_window()
        return {"ok": True, "open": self._drawer_open}

    def toggle_session(self, model: str = "gemini-3.8-live") -> dict[str, Any]:
        if self._worker_thread and self._worker_thread.is_alive():
            self.agent.stop()
            self._session_started_at = None
            self._status = "Standby" if self.wake.enabled else "Idle"
            self._orb_win.clear_caption()
            self._show_toast("Stopping", "Closing live session...")
            return {"ok": True, "running": False}
        key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
        if not key:
            self._show_toast("API Key Missing", "Add GEMINI_API_KEY under ••• → Guide.")
            return {"ok": False, "error": "Add API key in Guide"}
        self.guard.resume()
        if self._drawer_open:
            self._drawer_open = False
            self._resize_window()
        self._session_started_at = time.monotonic()
        self._status = f"Connecting ({model})..."
        threading.Thread(target=self.desktop.ensure_user_focus, daemon=True).start()

        def _runner() -> None:
            # Release wake-word mic off the UI click thread so Start responds instantly.
            try:
                self.wake.pause_for_session(True)
            except Exception:
                pass
            asyncio.run(self.agent.run(api_key=key, model=model))

        self._worker_thread = threading.Thread(target=_runner, daemon=True)
        self._worker_thread.start()
        return {"ok": True, "running": True}

    def toggle_pause(self) -> dict[str, Any]:
        if not self.guard.paused:
            self.guard.pause("Paused by user.")
            self._status = "Paused"
            play_cue("pause")
            self._show_toast("Paused", "Press Ctrl+Shift+Space to resume.")
        else:
            self.guard.resume()
            self._status = "Live" if (self._worker_thread and self._worker_thread.is_alive()) else "Idle"
            play_cue("resume")
            self._show_toast("Resumed", "Desktop control resumed.")
        return {"ok": True, "paused": self.guard.paused}

    def toggle_mute(self) -> dict[str, Any]:
        self._muted = not self._muted
        self.agent.set_muted(self._muted)
        return {"ok": True, "muted": self._muted}

    def open_cdp_browser(self) -> dict[str, Any]:
        try:
            res = self.browser.launch_debug_browser("https://www.google.com")
            self._show_toast("Debug Chrome", f"Port {self.browser.port} ready." if res.get("ok") else str(res.get("error", "")))
            return res
        except Exception as exc:
            self._show_toast("Browser Error", str(exc))
            return {"ok": False, "error": str(exc)}

    def send_command(self, text: str) -> dict[str, Any]:
        cleaned = str(text or "").strip()
        if not cleaned:
            return {"ok": False}
        if not (self._worker_thread and self._worker_thread.is_alive()):
            if cleaned.lower().startswith("run macro "):
                if self.guard.paused:
                    return {"ok": False, "error": "AI desktop control is paused by user."}
                mname = cleaned[10:].strip()
                res = self.agent.macros.run(mname, self.agent._execute_tool)
                self.agent.fast_commands_run += 1
                self.agent.last_action_ms = float(res.get("latency_ms", 0.0))
                self._push_feed("You", cleaned)
                self._push_feed("Fast" if res.get("ok") else "ERROR", f"macro '{mname}' ({res.get('latency_ms')}ms)")
                return res
            fast = try_local_command(cleaned, self.desktop) if not self.guard.paused else None
            if fast is not None:
                self.agent.fast_commands_run += 1
                self.agent.last_action_ms = float(fast.get("latency_ms", 0.0))
                self._push_feed("You", cleaned)
                self._push_feed("Fast" if fast.get("ok", True) else "ERROR", f"{fast.get('action')} ({fast.get('latency_ms')}ms)")
                return fast
            self._push_feed("Action", "Click Start first to connect Gemini Live (or use 'new tab', 'incognito', 'click <label>').")
            return {"ok": False, "error": "Not connected."}
        self.agent.send_text(cleaned)
        return {"ok": True}

    def copy_last_error(self) -> dict[str, Any]:
        text = self._last_error or "\n".join(f"{it['speaker']}: {it['text']}" for it in self._feed[-10:])
        pyperclip.copy(text)
        self._show_toast("Copied", "Last error copied to clipboard.")
        return {"ok": True}

    def toggle_wake(self) -> dict[str, Any]:
        if self.wake.enabled:
            self.wake.stop()
            if self._status == "Standby":
                self._status = "Idle"
        else:
            self.wake.start()
            if self._status in ("Idle", "Stopped"):
                self._status = "Standby"
            self._show_toast("Wake Word On", "Say 'Wake up Skyfall' anytime.")
        return {"ok": True, "enabled": self.wake.enabled}

    def enroll_voice(self) -> dict[str, Any]:
        self._show_toast("Enrolling (4s)", "Say 'Skyfall, wake up' twice clearly...")
        self.wake.pause_for_session(True)

        def _rec() -> None:
            res = enroll_voice_from_mic(seconds=4.0)
            self.wake.reload_profile()
            self.agent.reload_voice_profile()
            self.wake.pause_for_session(bool(self._worker_thread and self._worker_thread.is_alive()))
            if res.get("ok"):
                self._show_toast("Voice Locked", "Spectral voice filter saved locally.")
                self._push_feed("LOCK", "Voice profile saved (voice_profile.npz).")
            else:
                self._show_toast("Enroll Failed", str(res.get("error", "")))

        threading.Thread(target=_rec, daemon=True).start()
        return {"ok": True}

    def cycle_profile(self) -> dict[str, Any]:
        names = self.guard.profile_names() or ["balanced", "strict", "readonly"]
        idx = (names.index(self.guard.active_profile) + 1) % len(names) if self.guard.active_profile in names else 0
        res = self.guard.set_profile(names[idx])
        self._show_toast("Mode", f"Switched to {res['label']}.")
        return res

    def toggle_autostart(self) -> dict[str, Any]:
        if is_autostart_enabled():
            disable_autostart()
            self._show_toast("Startup Off", "Removed from Windows Startup.")
            return {"ok": True, "enabled": False}
        res = enable_autostart(wake=True, hidden=True)
        self._show_toast("Startup On", "Hidden wake listener launches on boot.")
        return res

    def cycle_monitor(self) -> dict[str, Any]:
        mons = list_monitors()
        if len(mons) <= 1:
            self._show_toast("Monitors", "Only 1 monitor detected.")
            return {"ok": True, "monitor": 1}
        nxt = (get_active_monitor_index() % len(mons)) + 1
        actual = set_active_monitor_index(nxt)
        self.agent.frame_tracker.close()
        self._show_toast("Monitor", f"Switched to monitor {actual}.")
        return {"ok": True, "monitor": actual}

    def search_memory(self, query: str) -> dict[str, Any]:
        return self.agent.memory.search(query, limit=20)

    def add_memory(self, key: str, content: str, tags: str = "user") -> dict[str, Any]:
        clean_k = str(key or "").strip()
        clean_c = str(content or "").strip()
        if not clean_k or not clean_c:
            return {"ok": False, "error": "Enter both a title and note."}
        res = self.agent.memory.save(clean_k, clean_c, tags)
        if res.get("ok"):
            self._show_toast("Memory Saved", clean_k[:40])
        return res

    def delete_memory(self, key: str) -> dict[str, Any]:
        return self.agent.memory.delete(key)

    def query_graph(self, entity: str) -> dict[str, Any]:
        return self.agent.kg.query(entity, limit=25)

    def add_graph_edge(self, src: str, rel: str, dst: str) -> dict[str, Any]:
        s = str(src or "").strip()
        r = str(rel or "followed_by").strip() or "followed_by"
        d = str(dst or "").strip()
        if not s or not d:
            return {"ok": False, "error": "Enter both 'From' and 'To'."}
        res = self.agent.kg.upsert_edge(s, r, d, 1.0)
        if res.get("ok"):
            self._show_toast("Graph Updated", f"{s[:20]} → {d[:20]}")
        return res

    def list_macros(self) -> dict[str, Any]:
        return self.agent.macros.list_macros()

    def run_macro(self, name: str) -> dict[str, Any]:
        threading.Thread(
            target=lambda: self._show_toast("Flow", f"Ran '{name}'." if self.agent.macros.run(name, self.agent._execute_tool).get("ok") else f"Flow '{name}' failed."),
            daemon=True,
        ).start()
        return {"ok": True}

    def delete_macro(self, name: str) -> dict[str, Any]:
        return self.agent.macros.delete(name)

    def save_session_macro(self, name: str = "") -> dict[str, Any]:
        clean = (name or "").strip() or f"flow_{time.strftime('%H%M%S')}"
        steps = self.agent.telemetry.session_steps_for_macro()
        if not steps:
            self._show_toast("Flows", "No successful actions recorded in this session yet.")
            return {"ok": False, "error": "No eligible actions yet."}
        res = self.agent.macros.save(clean, steps, "Recorded from Skyfall session")
        if res.get("ok"):
            self._show_toast("Flow Saved", f"Saved '{clean}' ({len(steps)} steps).")
        return res

    def toggle_dry_run(self) -> dict[str, Any]:
        res = self.guard.set_dry_run(not self.guard.dry_run)
        self._show_toast("Dry-Run", "Preview only (no clicks/typing)." if res["dry_run"] else "Live actions enabled.")
        return res

    def toggle_privacy_shield(self) -> dict[str, Any]:
        res = self.agent.privacy_shield.set_enabled(not self.agent.privacy_shield.enabled)
        self.guard.log_event("PRIVACY_SHIELD", f"Privacy Shield set to {res['enabled']}")
        self._show_toast("Privacy Shield", "Blocking sensitive windows from cloud frames." if res["enabled"] else "Privacy Shield turned off.")
        return res

    def cancel_watchers(self) -> dict[str, Any]:
        n = self.agent.screen_watcher.cancel_all()
        self._show_toast("Watchers", f"Cancelled {n} screen watcher(s)." if n else "No active screen watchers.")
        return {"ok": True, "cancelled": n}

    def toggle_live_captions(self) -> dict[str, Any]:
        self._live_captions_enabled = not self._live_captions_enabled
        if not self._live_captions_enabled:
            self._orb_win.clear_caption()
        self._show_toast("Live Captions", "Floating on-screen captions enabled." if self._live_captions_enabled else "Floating captions hidden.")
        return {"ok": True, "live_captions": self._live_captions_enabled}

    def toggle_screen_capture(self) -> dict[str, Any]:
        self._allow_screen_capture = not self._allow_screen_capture
        self.guard.rules["allow_screen_capture"] = self._allow_screen_capture
        self._orb_win.set_capture_visible(self._allow_screen_capture)
        try:
            u32 = ctypes.windll.user32
            panel_hwnd = u32.FindWindowW(None, "Skyfall")
            if panel_hwnd:
                _exclude_from_capture(panel_hwnd, not self._allow_screen_capture)
        except Exception:
            pass
        try:
            rules_p = Path(__file__).resolve().parent.parent / "safety_rules.json"
            if rules_p.is_file():
                data = json.loads(rules_p.read_text(encoding="utf-8"))
                data["allow_screen_capture"] = self._allow_screen_capture
                rules_p.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        except Exception:
            pass
        msg = "Visible in screenshots & recordings." if self._allow_screen_capture else "Hidden from screen capture (meeting-share safe)."
        self._show_toast("Screen Capture", msg)
        return {"ok": True, "allow_screen_capture": self._allow_screen_capture}

    def spawn_swarm(self, goal: str) -> dict[str, Any]:
        clean = str(goal or "").strip()
        if not clean:
            return self.agent.swarm.run_live_demo()
        res = self.agent.swarm.spawn(clean, visual_pace_s=0.55)
        if res.get("ok"):
            self._show_toast("Agent Swarm", f"Launched {res['count']} parallel agent(s).")
        return res

    def run_swarm_demo(self) -> dict[str, Any]:
        res = self.agent.swarm.run_live_demo()
        if res.get("ok"):
            self._show_toast("Swarm Live", "4 real agents working in parallel with floating cursors.")
        return res

    def get_swarm_status(self) -> dict[str, Any]:
        return self.agent.swarm.status(12)

    def stop_swarm(self) -> dict[str, Any]:
        n = self.agent.swarm.stop_all()
        self._orb_win.clear_swarm_cursors()
        self._orb_win.clear_highlights()
        self._show_toast("Agent Swarm", f"Stopped {n} agent(s)." if n else "No active agents.")
        return {"ok": True, "stopped": n}

    def open_swarm_report(self) -> dict[str, Any]:
        p = Path(self.agent.swarm.last_report_path or (Path(__file__).resolve().parent.parent / "exports" / "swarm_report.html"))
        if not p.is_file():
            self._show_toast("Report", "Run Live Demo first to generate swarm_report.html.")
            return {"ok": False, "error": "No report yet."}
        try:
            os.startfile(str(p))
            return {"ok": True, "path": str(p)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def build_site_swarm(self, prompt: str) -> dict[str, Any]:
        clean = str(prompt or "").strip() or "Modern AI developer studio landing page"
        res = self.agent.swarm.build_website(clean, open_browser=True)
        if res.get("ok"):
            self._show_toast("Site Builder", "4 expert agents building & opening your site with live replay.")
        return res

    def open_last_site(self) -> dict[str, Any]:
        site_dir = self.agent.swarm.last_site_dir
        if not site_dir:
            self._show_toast("Site Builder", "Click Build Site first.")
            return {"ok": False, "error": "No site built yet."}
        idx = Path(site_dir) / "index.html"
        if not idx.is_file():
            return {"ok": False, "error": "Site is still building."}
        try:
            os.startfile(str(idx))
            return {"ok": True, "path": str(idx)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def add_daily_task(self, title: str, due: str = "", priority: str = "medium", duration_min: int = 30) -> dict[str, Any]:
        res = self.agent.daily_planner.add_task(title, due=due, priority=priority, duration_min=int(duration_min or 30))
        if res.get("ok"):
            note = " + reminder set" if res.get("reminder_armed") else ""
            self._show_toast("Task Added", f"{res['title'][:36]}{note}")
        return res

    def list_daily_tasks(self, status: str = "todo") -> dict[str, Any]:
        return self.agent.daily_planner.list_tasks(status, 40)

    def complete_daily_task(self, task_id: str) -> dict[str, Any]:
        res = self.agent.daily_planner.complete_task(task_id)
        if res.get("ok"):
            self._show_toast("Task Done", str(res.get("title", ""))[:40])
        return res

    def delete_daily_task(self, task_id: str) -> dict[str, Any]:
        return self.agent.daily_planner.delete_task(task_id)

    def run_plan_day(self, work_start: str = "09:00", work_end: str = "18:00") -> dict[str, Any]:
        res = self.agent.daily_planner.plan_day(work_start=work_start, work_end=work_end, include_signals=True)
        if res.get("ok"):
            self._show_toast("Day Plan", res.get("briefing", "Updated schedule."))
        return res

    def audit_repo(self, target: str) -> dict[str, Any]:
        from .repo_audit import audit_repo_readonly
        return audit_repo_readonly(target)

    def undo_last(self) -> dict[str, Any]:
        res = self.agent.undo.undo_last(self.desktop)
        self._show_toast("Undo", f"Undid {res.get('undid')}" if res.get("ok") else str(res.get("error", "")))
        return res

    def export_timeline(self) -> dict[str, Any]:
        res = self.agent.telemetry.export_timeline()
        if res.get("ok"):
            self._show_toast("Timeline Exported", f"{res['events']} events saved to exports/.")
        return res

    def get_telemetry(self) -> dict[str, Any]:
        return self.agent.telemetry.summary()

    def get_rules_text(self) -> str:
        try:
            return Path(RULES_PATH).read_text(encoding="utf-8")
        except Exception:
            return json.dumps(self.guard.rules, indent=2)

    @staticmethod
    def _validate_rule_regexes(items: Any) -> str | None:
        from .safety import _safe_compile
        if items is None:
            return None
        if not isinstance(items, list):
            return "Pattern list must be a JSON array."
        for p in items:
            if not isinstance(p, str) or _safe_compile(p) is None:
                return f"Invalid or unsafe regex pattern: {str(p)[:40]}"
        return None

    def save_rules_text(self, raw: str) -> dict[str, Any]:
        try:
            if len(str(raw)) > 64000:
                raise ValueError("Rules file too large.")
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError("Root must be a JSON object.")
            for field in ("dangerous_patterns", "sensitive_input_patterns", "privacy_shield_patterns"):
                if field in parsed:
                    err = self._validate_rule_regexes(parsed[field])
                    if err:
                        raise ValueError(err)
            Path(RULES_PATH).write_text(json.dumps(parsed, indent=2), encoding="utf-8")
            self.guard.reload_rules()
            self.agent.privacy_shield.update_config(
                enabled=bool(self.guard.rules.get("privacy_shield_enabled", True)),
                custom_patterns=list(self.guard.rules.get("privacy_shield_patterns") or []),
            )
            self._show_toast("Rules Saved", "safety_rules.json reloaded live.")
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_task_rules_text(self) -> str:
        try:
            return Path(TASK_RULES_PATH).read_text(encoding="utf-8")
        except Exception:
            return "{}"

    def save_task_rules_text(self, raw: str) -> dict[str, Any]:
        try:
            if len(str(raw)) > 64000:
                raise ValueError("Task rules file too large.")
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError("Root must be a JSON object.")
            if isinstance(parsed.get("default"), dict) and "blocked_patterns" in parsed["default"]:
                err = self._validate_rule_regexes(parsed["default"]["blocked_patterns"])
                if err:
                    raise ValueError(err)
            if "rules" in parsed:
                if not isinstance(parsed["rules"], list):
                    raise ValueError("'rules' must be a JSON array.")
                for entry in parsed["rules"]:
                    if isinstance(entry, dict) and "blocked_patterns" in entry:
                        err = self._validate_rule_regexes(entry["blocked_patterns"])
                        if err:
                            raise ValueError(err)
            Path(TASK_RULES_PATH).write_text(json.dumps(parsed, indent=2), encoding="utf-8")
            self.task_rules.reload(force=True)
            self._show_toast("Task Rules Saved", "task_rules.json reloaded live.")
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def list_backends(self) -> list[dict[str, Any]]:
        return list_backends()

    def get_hardware_advice(self) -> dict[str, Any]:
        cached = getattr(self, "_hw_advice", None)
        if cached is None:
            cached = recommend_models()
            self._hw_advice = cached
        return cached

    def save_env(self, key: str, value: str) -> dict[str, Any]:
        res = save_env_key(key, value)
        if res.get("ok"):
            self._show_toast("Saved", f"Updated {res['key']} in local .env.")
        return res

    def calibrate_mic(self) -> dict[str, Any]:
        res = calibrate_noise_floor_from_mic(self.agent.noise_gate, seconds=1.5)
        if res.get("ok"):
            self._show_toast("Mic Calibrated", f"Noise floor {res['noise_floor']} (thr {res['threshold']}).")
        return res

    def toggle_demo_record(self, save_name: str = "") -> dict[str, Any]:
        if self.agent.demo_recorder.active:
            steps = self.agent.demo_recorder.stop()
            clean = (save_name or "").strip() or f"demo_{time.strftime('%H%M%S')}"
            if not steps:
                self._show_toast("Demo Recorder", "No clicks recorded.")
                return {"ok": False, "recording": False, "recorded_steps": 0}
            res = self.agent.macros.save(clean, steps, "Learned from your demo")
            if res.get("ok"):
                self._show_toast("Demo Saved", f"Saved '{clean}' ({len(steps)} steps).")
            return {**res, "recording": False, "recorded_steps": len(steps)}
        res = self.agent.demo_recorder.start()
        self._show_toast("Watching Demo", "Click through the task, then press Stop & Save.")
        return res

    def list_workflows(self) -> dict[str, Any]:
        return self.agent.workflows.list_workflows()

    def get_builtin_actions(self) -> list[dict[str, str]]:
        return list_builtin_actions()

    def run_builtin(self, action_id: str) -> dict[str, Any]:
        res = run_builtin_action(action_id, self.desktop)
        self._show_toast("Action", res.get("label", action_id) if res.get("ok") else str(res.get("error", "")))
        return res

    def add_custom_action(self, label: str, chord: str) -> dict[str, Any]:
        res = add_custom_action(label, chord)
        self._show_toast("Action Added" if res.get("ok") else "Action Error", res.get("label") or str(res.get("error", "")))
        return res

    def run_workflow(self, name: str) -> dict[str, Any]:
        threading.Thread(
            target=lambda: self._show_toast(
                "Flow",
                f"{name} finished." if self.agent.workflows.run(
                    name,
                    self.agent._execute_tool,
                    get_windows=self.desktop.list_windows,
                ).get("ok") else f"{name} stopped on error.",
            ),
            daemon=True,
        ).start()
        return {"ok": True}

    def copy_extension_path(self) -> dict[str, Any]:
        p = str(Path(__file__).resolve().parent.parent / "extension")
        pyperclip.copy(p)
        self._show_toast("Copied Folder", "Paste in chrome://extensions → Load unpacked.")
        return {"ok": True, "path": p}

    def quit_app(self) -> dict[str, Any]:
        stop_speech()
        self.wake.stop()
        self.hotkeys.stop()
        self._meeting_stop.set()
        self.scheduler.stop()
        self.agent.focus_tracker.stop()
        self.agent.reminders.cancel_all()
        self.companion.stop()
        self.tray.stop()
        self.agent.revoke()
        self.agent.swarm.shutdown()
        self._orb_win.clear_swarm_cursors()
        self._orb_win.destroy()
        if self._window:
            try:
                self._window.destroy()
            except Exception:
                pass
        return {"ok": True}

    def run(self) -> None:
        import webview

        start_panel_hidden = self._hidden or (self._mode == "orb")
        self._window = webview.create_window(
            "Skyfall",
            url=str(HTML_PATH),
            js_api=self,
            width=580,
            height=43,
            min_size=(200, 38),
            y=22,
            frameless=True,
            shadow=True,
            transparent=False,
            easy_drag=False,
            on_top=True,
            resizable=False,
            hidden=start_panel_hidden,
            background_color="#F6F8FC",
        )

        def _on_loaded() -> None:
            if self._mode == "orb" and not self._hidden:
                self._orb_win.show()
            elif not self._hidden:
                self._has_positioned_panel = True
                _apply_window_shape("Skyfall", mode="panel", drawer_open=self._drawer_open, keep_pos=False, confirm_open=bool(self._pending_confirm) and not self._drawer_open, exclude_from_capture=not self._allow_screen_capture)
                threading.Timer(0.15, lambda: _apply_window_shape("Skyfall", mode="panel", drawer_open=self._drawer_open, keep_pos=True, confirm_open=bool(self._pending_confirm) and not self._drawer_open, exclude_from_capture=not self._allow_screen_capture)).start()

        self._window.events.loaded += _on_loaded
        webview.start(gui="edgechromium", debug=False)
