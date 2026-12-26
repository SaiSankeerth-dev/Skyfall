"""Skyfall floating desktop Orb, TaskPill, NoticePill, AnnotationOverlay, and CursorRingOverlay.

Clean-room tkinter UI inspired by the layout concepts observed in Skydive's XAML views
(floating icon orb, shimmering TaskWorkingTitle, spinning TaskActivity arc, NoticePill
safety confirmation bar, and click-through cursor/highlight overlays).
"""

from __future__ import annotations

import asyncio
import ctypes
import math
import os
from pathlib import Path
import threading
import time
import tkinter as tk
from tkinter import ttk
from typing import Callable

from dotenv import load_dotenv, set_key

from .agent import AgentCallbacks, SkyfallAgent
from .antigravity_bridge import AntigravityBridge
from .audio import play_cue, speak_error, stop_speech
from .browser import BrowserCDPClient
from .desktop import (
    DesktopController,
    get_active_monitor_index,
    get_primary_bounds,
    list_monitors,
    norm_to_screen,
    set_active_monitor_index,
)
from .hotkeys import GlobalHotkeyListener
from .manager_ui import SkyfallManagerWindow
from .orb_art import render_orb_photo
from .predictor import predict_suggestions
from .safety import SafetyGuard
from .startup import disable_autostart, enable_autostart, is_autostart_enabled
from .wakeword import WakeWordListener, enroll_voice_from_mic


ENV_PATH = Path(__file__).resolve().parent.parent / ".env"

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020


def _make_click_through(win: tk.Toplevel) -> None:
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        target = style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, target)
        ctypes.windll.user32.SetWindowPos(
            hwnd, 0, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED
        )
    except Exception:
        pass


def _get_dpi_scale() -> float:
    """Return Windows system DPI scale factor (e.g. 2.0 on 200% high-DPI displays)."""
    try:
        dpi = ctypes.windll.user32.GetDpiForSystem()
        return max(1.0, min(2.5, dpi / 96.0))
    except Exception:
        return 1.0


def _apply_dwm_polish(win: tk.Tk | tk.Toplevel) -> bool:
    """Enable native Windows 11 DWM rounded corners and soft shadow when supported."""
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        pref = ctypes.c_int(2)  # DWMWCP_ROUND
        hr = ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
        margins = (ctypes.c_int * 4)(1, 1, 1, 1)
        ctypes.windll.dwmapi.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(margins))
        return hr == 0
    except Exception:
        return False


def _apply_round_region(win: tk.Tk | tk.Toplevel, w: int, h: int, radius: int) -> None:
    """Clip a window to a true rounded rectangle/circle via Win32 SetWindowRgn (no square artifacts)."""
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        rgn = ctypes.windll.gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, radius, radius)
        if rgn:
            ctypes.windll.user32.SetWindowRgn(hwnd, rgn, True)
    except Exception:
        pass


class CursorRingOverlay:
    """Click-through target ring with smooth cubic glide and floating action tag."""

    def __init__(self, root: tk.Tk) -> None:
        self._root = root
        self._win = tk.Toplevel(root)
        self._win.overrideredirect(True)
        self._win.attributes("-topmost", True)
        self._win.attributes("-transparentcolor", "#010101")
        self._win.configure(bg="#010101")
        self._w, self._h = 144, 56
        self._canvas = tk.Canvas(self._win, width=self._w, height=self._h, bg="#010101", highlightthickness=0)
        self._canvas.pack()
        self._canvas.create_oval(6, 6, 50, 50, outline="#38BDF8", width=4)
        self._canvas.create_oval(21, 21, 35, 35, fill="#38BDF8", outline="")
        self._tag_bg = self._canvas.create_rectangle(56, 16, 140, 38, fill="#FFFFFF", outline="#0F62FE", width=2)
        self._tag_txt = self._canvas.create_text(98, 27, text="", fill="#0F62FE", font=("Segoe UI Semibold", 8))
        self._win.withdraw()
        self._hide_after_id: str | None = None
        self._anim_after_id: str | None = None
        self._cur_pos: tuple[float, float] | None = None
        _make_click_through(self._win)

    def glide_to(self, screen_x: int, screen_y: int, label: str = "") -> None:
        def _start() -> None:
            if self._anim_after_id:
                self._root.after_cancel(self._anim_after_id)
                self._anim_after_id = None
            if self._hide_after_id:
                self._root.after_cancel(self._hide_after_id)
                self._hide_after_id = None
            self._canvas.itemconfig(self._tag_txt, text=(label[:13] if label else ""))
            st = "normal" if label else "hidden"
            self._canvas.itemconfig(self._tag_bg, state=st)
            self._canvas.itemconfig(self._tag_txt, state=st)
            sx, sy = self._cur_pos or (float(screen_x), float(screen_y))

            def _step(i: int) -> None:
                t = i / 8.0
                eased = 1.0 - (1.0 - t) ** 3
                px = sx + (screen_x - sx) * eased
                py = sy + (screen_y - sy) * eased
                self._cur_pos = (px, py)
                # Subtle expanding ripple ring on arrival (Skydive-style click feedback).
                r_pad = max(2, round(10 - 6 * eased))
                try:
                    ring_id = self._canvas.find_all()[0]
                    self._canvas.coords(ring_id, r_pad, r_pad, 56 - r_pad, 56 - r_pad)
                except Exception:
                    pass
                self._win.geometry(f"{self._w}x{self._h}+{int(px) - 28}+{int(py) - 28}")
                self._win.deiconify()
                if i == 1:
                    _make_click_through(self._win)
                self._win.lift()
                if i < 8:
                    self._anim_after_id = self._root.after(14, lambda: _step(i + 1))
                else:
                    self._anim_after_id = None
                    self._hide_after_id = self._root.after(750, self._win.withdraw)

            _step(1)

        self._root.after(0, _start)


class AnnotationOverlay:
    """Click-through full-screen transparent layer drawing glowing guidance boxes."""

    def __init__(self, root: tk.Tk) -> None:
        self._root = root
        bounds = get_primary_bounds()
        self._bounds = bounds
        self._win = tk.Toplevel(root)
        self._win.overrideredirect(True)
        self._win.attributes("-topmost", True)
        self._win.attributes("-transparentcolor", "#010101")
        self._win.configure(bg="#010101")
        self._win.geometry(f"{bounds.width}x{bounds.height}+{bounds.left}+{bounds.top}")
        self._canvas = tk.Canvas(
            self._win, width=bounds.width, height=bounds.height, bg="#010101", highlightthickness=0
        )
        self._canvas.pack()
        self._win.withdraw()
        _make_click_through(self._win)

    def highlight(self, x_norm: float, y_norm: float, w_norm: float, h_norm: float, label: str = "") -> None:
        def _draw() -> None:
            x1, y1 = norm_to_screen(x_norm, y_norm, self._bounds)
            x2, y2 = norm_to_screen(x_norm + max(10, w_norm), y_norm + max(10, h_norm), self._bounds)
            lx1, ly1 = x1 - self._bounds.left, y1 - self._bounds.top
            lx2, ly2 = x2 - self._bounds.left, y2 - self._bounds.top
            self._canvas.create_rectangle(lx1, ly1, lx2, ly2, outline="#38BDF8", width=4)
            if label:
                self._canvas.create_rectangle(lx1, max(0, ly1 - 24), lx1 + max(80, len(label) * 7 + 16), ly1, fill="#FFFFFF", outline="#0F62FE", width=2)
                self._canvas.create_text(lx1 + 8, max(12, ly1 - 12), text=label[:36], anchor="w", fill="#161922", font=("Segoe UI Semibold", 9))
            self._win.deiconify()
            _make_click_through(self._win)
            self._win.lift()

        self._root.after(0, _draw)

    def clear(self) -> None:
        def _clr() -> None:
            self._canvas.delete("all")
            self._win.withdraw()

        self._root.after(0, _clr)


def _contrast_ink(hex_color: str) -> str:
    """Return high-contrast text ink (#07111E or #FFFFFF) for a bright neon pill background."""
    h = str(hex_color or "").lstrip("#")
    if len(h) != 6:
        return "#FFFFFF"
    try:
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
        return "#07111E" if lum > 0.62 else "#FFFFFF"
    except Exception:
        return "#FFFFFF"


class SwarmCursorOverlay:
    """HiDPI, click-through multi-cursor swarm overlay with neon glow halos, comet trails, and rounded pills."""

    def __init__(self, root: tk.Tk, *, exclude_from_capture: bool = False) -> None:
        self._root = root
        self._scale = _get_dpi_scale()
        bounds = get_primary_bounds()
        self._bounds = bounds
        self._win = tk.Toplevel(root)
        self._win.title("Skyfall Swarm Cursors")
        self._win.overrideredirect(True)
        self._win.attributes("-topmost", True)
        self._win.attributes("-transparentcolor", "#010101")
        self._win.attributes("-alpha", 0.96)
        self._win.configure(bg="#010101")
        self._win.geometry(f"{bounds.width}x{bounds.height}+{bounds.left}+{bounds.top}")
        self._canvas = tk.Canvas(
            self._win, width=bounds.width, height=bounds.height, bg="#010101", highlightthickness=0
        )
        self._canvas.pack()
        self._win.withdraw()
        self._shown = False
        _make_click_through(self._win)
        self._hwnd = None
        try:
            self._hwnd = ctypes.windll.user32.GetParent(self._win.winfo_id()) or self._win.winfo_id()
            self.set_exclude_from_capture(exclude_from_capture)
        except Exception:
            pass
        self._cursors: dict[str, dict] = {}
        self._anim_id = None
        self._phase = 0.0

    def set_exclude_from_capture(self, exclude: bool) -> bool:
        if not self._hwnd:
            return False
        try:
            u32 = ctypes.windll.user32
            u32.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            u32.SetWindowDisplayAffinity.restype = ctypes.c_bool
            return bool(u32.SetWindowDisplayAffinity(self._hwnd, 0x00000011 if exclude else 0x00000000))
        except Exception:
            return False

    def _sync_bounds(self) -> None:
        b = get_primary_bounds()
        if b != self._bounds:
            self._bounds = b
            self._win.geometry(f"{b.width}x{b.height}+{b.left}+{b.top}")
            self._canvas.config(width=b.width, height=b.height)

    def move_cursor(
        self, agent_id: str, label: str, color: str, x_norm: float, y_norm: float, note: str = ""
    ) -> None:
        def _upd() -> None:
            if not self._shown:
                self._sync_bounds()
                self._scale = _get_dpi_scale()
            sx, sy = norm_to_screen(x_norm, y_norm, self._bounds)
            lx, ly = float(sx - self._bounds.left), float(sy - self._bounds.top)
            cur = self._cursors.get(agent_id)
            if cur is None:
                cur = {
                    "x": lx, "y": ly, "tx": lx, "ty": ly,
                    "t1x": lx, "t1y": ly, "t2x": lx, "t2y": ly,
                    "color": color, "label": label, "note": note,
                    "items": None, "last_tag": "", "last_col": "", "pill_w": 0.0,
                    "pulse": 1.0,
                }
                self._cursors[agent_id] = cur
            else:
                cur["tx"], cur["ty"] = lx, ly
                cur["color"] = color
                cur["label"] = label
                cur["note"] = note
                cur["pulse"] = 1.0
            self._draw_cursor(cur)
            if not self._shown:
                self._shown = True
                self._win.deiconify()
                _make_click_through(self._win)
                self._win.lift()
            if self._anim_id is None:
                self._anim_id = self._root.after(16, self._tick)

        try:
            self._root.after(0, _upd)
        except Exception:
            pass

    def _draw_cursor(self, cur: dict) -> None:
        c = self._canvas
        s = self._scale
        x, y = cur["x"], cur["y"]
        col = cur["color"] or "#00E5FF"
        ink = _contrast_ink(col)
        tag_text = f"{cur['label']}" + (f" · {cur['note']}" if cur["note"] else "")
        tag_text = tag_text[:34]

        # Smooth breathing pulse + arrival flare
        flare = cur.get("pulse", 0.0)
        breathe = 0.5 + 0.5 * math.sin(self._phase)
        outer_r = (16.0 + 4.5 * breathe + 9.0 * flare) * s
        inner_r = (8.5 + 1.5 * breathe) * s
        trail_dx = cur["tx"] - x
        trail_dy = cur["ty"] - y
        moving = (trail_dx * trail_dx + trail_dy * trail_dy) > (3.0 * s * s)

        # Scaled crisp Figma-style pointer arrow
        ptr_pts = [
            x, y,
            x + 1.5 * s, y + 20.5 * s,
            x + 6.8 * s, y + 14.8 * s,
            x + 14.5 * s, y + 13.8 * s,
        ]
        # Bright specular highlight line inside the arrow edge
        spec_pts = [x + 2.6 * s, y + 4.2 * s, x + 3.2 * s, y + 14.8 * s]
        pill_h = round(21.0 * s)
        rad = pill_h / 2.0
        font_pt = max(8, round(8.5 * s / 1.0 if s <= 1.25 else 9))
        # Tk point-sized fonts are already DPI-scaled by Windows; scale padding physically!
        pad_x = round(9.0 * s)

        if cur["items"] is None:
            t2 = c.create_oval(x - 3 * s, y - 3 * s, x + 3 * s, y + 3 * s, fill=col, outline="")
            t1 = c.create_oval(x - 4.5 * s, y - 4.5 * s, x + 4.5 * s, y + 4.5 * s, fill="#FFFFFF", outline=col, width=max(1, round(s * 0.7)))
            outer = c.create_oval(x - outer_r, y - outer_r, x + outer_r, y + outer_r, outline=col, width=max(2, round(2.0 * s)))
            inner = c.create_oval(x - inner_r, y - inner_r, x + inner_r, y + inner_r, outline="#FFFFFF", width=max(1, round(1.5 * s)))
            arrow = c.create_polygon(ptr_pts, fill=col, outline="#FFFFFF", width=max(2, round(1.6 * s)), joinstyle="round")
            spec = c.create_line(*spec_pts, fill="#FFFFFF", width=max(1, round(0.9 * s)))
            # Rounded capsule pill: left cap, right cap, middle body, text
            p_l = c.create_oval(0, 0, pill_h, pill_h, fill=col, outline="#FFFFFF", width=max(1, round(1.1 * s)))
            p_r = c.create_oval(0, 0, pill_h, pill_h, fill=col, outline="#FFFFFF", width=max(1, round(1.1 * s)))
            p_m = c.create_rectangle(0, 0, pill_h, pill_h, fill=col, outline="")
            p_top = c.create_line(0, 0, 1, 0, fill="#FFFFFF", width=max(1, round(1.1 * s)))
            p_bot = c.create_line(0, 0, 1, 0, fill="#FFFFFF", width=max(1, round(1.1 * s)))
            txt = c.create_text(0, 0, text=tag_text, anchor="w", fill=ink, font=("Segoe UI Semibold", font_pt))
            cur["items"] = (t2, t1, outer, inner, arrow, spec, p_l, p_r, p_m, p_top, p_bot, txt)
            cur["last_tag"] = tag_text
            cur["last_col"] = col
            bb = c.bbox(txt)
            tw = (bb[2] - bb[0]) if bb else (len(tag_text) * 6.8 * s)
            cur["pill_w"] = max(pill_h + round(24 * s), tw + pad_x * 2)
        else:
            t2, t1, outer, inner, arrow, spec, p_l, p_r, p_m, p_top, p_bot, txt = cur["items"]
            if tag_text != cur["last_tag"]:
                c.itemconfig(txt, text=tag_text)
                cur["last_tag"] = tag_text
                bb = c.bbox(txt)
                tw = (bb[2] - bb[0]) if bb else (len(tag_text) * 6.8 * s)
                cur["pill_w"] = max(pill_h + round(24 * s), tw + pad_x * 2)
            if col != cur["last_col"]:
                c.itemconfig(t2, fill=col)
                c.itemconfig(t1, outline=col)
                c.itemconfig(outer, outline=col)
                c.itemconfig(arrow, fill=col)
                c.itemconfig(p_l, fill=col)
                c.itemconfig(p_r, fill=col)
                c.itemconfig(p_m, fill=col)
                c.itemconfig(txt, fill=ink)
                cur["last_col"] = col

        t2, t1, outer, inner, arrow, spec, p_l, p_r, p_m, p_top, p_bot, txt = cur["items"]
        pill_w = cur["pill_w"]
        tx1 = x + 15 * s if (x + 15 * s + pill_w) < self._bounds.width - 10 * s else max(6 * s, x - pill_w - 8 * s)
        ty1 = y + 17 * s if (y + 17 * s + pill_h) < self._bounds.height - 10 * s else max(6 * s, y - pill_h - 8 * s)

        if moving:
            c.coords(t2, cur["t2x"] - 2.6 * s, cur["t2y"] - 2.6 * s, cur["t2x"] + 2.6 * s, cur["t2y"] + 2.6 * s)
            c.coords(t1, cur["t1x"] - 4.0 * s, cur["t1y"] - 4.0 * s, cur["t1x"] + 4.0 * s, cur["t1y"] + 4.0 * s)
            c.itemconfig(t2, state="normal")
            c.itemconfig(t1, state="normal")
        else:
            c.itemconfig(t2, state="hidden")
            c.itemconfig(t1, state="hidden")

        c.coords(outer, x - outer_r, y - outer_r, x + outer_r, y + outer_r)
        c.coords(inner, x - inner_r, y - inner_r, x + inner_r, y + inner_r)
        c.coords(arrow, *ptr_pts)
        c.coords(spec, *spec_pts)
        c.coords(p_l, tx1, ty1, tx1 + pill_h, ty1 + pill_h)
        c.coords(p_r, tx1 + pill_w - pill_h, ty1, tx1 + pill_w, ty1 + pill_h)
        c.coords(p_m, tx1 + rad, ty1, tx1 + pill_w - rad, ty1 + pill_h)
        c.coords(p_top, tx1 + rad, ty1, tx1 + pill_w - rad, ty1)
        c.coords(p_bot, tx1 + rad, ty1 + pill_h, tx1 + pill_w - rad, ty1 + pill_h)
        c.coords(txt, tx1 + pad_x, ty1 + rad)

    def _tick(self) -> None:
        self._anim_id = None
        if not self._cursors:
            self._shown = False
            self._win.withdraw()
            return
        self._phase = (self._phase + 0.22) % (2.0 * math.pi)
        moving = False
        for cur in list(self._cursors.values()):
            cur["t2x"] += (cur["t1x"] - cur["t2x"]) * 0.45
            cur["t2y"] += (cur["t1y"] - cur["t2y"]) * 0.45
            cur["t1x"] += (cur["x"] - cur["t1x"]) * 0.55
            cur["t1y"] += (cur["y"] - cur["t1y"]) * 0.55
            dx = cur["tx"] - cur["x"]
            dy = cur["ty"] - cur["y"]
            if abs(dx) > 0.7 or abs(dy) > 0.7:
                cur["x"] += dx * 0.28
                cur["y"] += dy * 0.28
                moving = True
            else:
                cur["x"], cur["y"] = cur["tx"], cur["ty"]
            if cur["pulse"] > 0.02:
                cur["pulse"] *= 0.86
                moving = True
            else:
                cur["pulse"] = 0.0
            self._draw_cursor(cur)
        # Adaptive frame cadence: silky ~60 FPS while gliding/pulsing, relaxed ~20 FPS while idling.
        self._anim_id = self._root.after(16 if moving else 48, self._tick)

    def remove_cursor(self, agent_id: str) -> None:
        def _rem() -> None:
            cur = self._cursors.pop(agent_id, None)
            if cur and cur["items"]:
                for item in cur["items"]:
                    try:
                        self._canvas.delete(item)
                    except Exception:
                        pass
            if not self._cursors:
                if self._anim_id is not None:
                    try:
                        self._root.after_cancel(self._anim_id)
                    except Exception:
                        pass
                    self._anim_id = None
                self._shown = False
                self._win.withdraw()

        try:
            self._root.after(0, _rem)
        except Exception:
            pass

    def clear_all(self) -> None:
        def _clr() -> None:
            if self._anim_id is not None:
                try:
                    self._root.after_cancel(self._anim_id)
                except Exception:
                    pass
                self._anim_id = None
            self._cursors.clear()
            self._canvas.delete("all")
            self._shown = False
            self._win.withdraw()

        try:
            self._root.after(0, _clr)
        except Exception:
            pass


# Daylight pearl/porcelain palette (clean Windows 11 Light Mica feel — zero black surfaces)
BG_MAIN = "#F7F8FA"
BG_CARD = "#FFFFFF"
BG_SUB = "#ECEEF3"
BG_SUB_HOVER = "#DFE3EB"
BORDER_OUTER = "#CFD6E2"
BORDER_CARD = "#E2E6EE"
INK = "#161922"
INK_MUTED = "#5B6474"
INK_FAINT = "#8892A2"
ACCENT = "#0F62FE"
ACCENT_HOVER = "#0353E9"
GOOD = "#15803D"
GOOD_BG = "#DCFCE7"
WARN = "#B45309"
WARN_BG = "#FEF3C7"
ERR = "#B91C1C"
ERR_BG = "#FEE2E2"


class NoticePillWindow:
    """Floating daylight-frost toast & HITL confirmation pill anchored cleanly below TaskPill."""

    def __init__(self, root: tk.Tk) -> None:
        self._root = root
        self._scale = _get_dpi_scale()
        self._win = tk.Toplevel(root)
        self._win.overrideredirect(True)
        self._win.attributes("-topmost", True)
        self._win.attributes("-alpha", 0.98)
        self._win.configure(bg=BG_MAIN)
        border = tk.Frame(self._win, bg=BORDER_OUTER, padx=1, pady=1)
        border.pack(fill="both", expand=True)
        self._body = tk.Frame(border, bg=BG_CARD, padx=14, pady=10)
        self._body.pack(fill="both", expand=True)
        self._title_var = tk.StringVar()
        self._reason_var = tk.StringVar()
        tk.Label(self._body, textvariable=self._title_var, fg=INK, bg=BG_CARD, font=("Segoe UI Semibold", 9)).pack(anchor="w")
        tk.Label(self._body, textvariable=self._reason_var, fg=INK_MUTED, bg=BG_CARD, font=("Segoe UI", 8), wraplength=round(300 * self._scale), justify="left").pack(anchor="w", pady=(2, 0))
        self._btn_row = tk.Frame(self._body, bg=BG_CARD)
        self._hide_after: str | None = None
        self._pending_cancel: Callable[[], None] | None = None
        self._win.withdraw()

    def cancel_pending(self) -> None:
        """Immediately deny and close any active HITL confirmation prompt."""
        cb = self._pending_cancel
        if cb:
            self._pending_cancel = None
            cb()

    def _place(self) -> None:
        self._win.update_idletasks()
        w = max(round(200 * self._scale), self._win.winfo_reqwidth())
        h = self._win.winfo_reqheight()
        sw = self._root.winfo_screenwidth()
        sh = self._root.winfo_screenheight()
        # Anchor cleanly below the main TaskPill/Orb so Stop/Pause buttons are never covered!
        try:
            root_bottom = self._root.winfo_y() + self._root.winfo_height()
            y = root_bottom + round(10 * self._scale)
            if y + h > sh - round(60 * self._scale):
                y = max(12, self._root.winfo_y() - h - round(10 * self._scale))
        except Exception:
            y = round(92 * self._scale)
        self._win.geometry(f"{w}x{h}+{(sw - w) // 2}+{y}")
        _apply_round_region(self._win, w, h, round(12 * self._scale))
        self._win.deiconify()
        self._win.lift()

    def show_toast(self, title: str, message: str, duration_ms: int = 3200) -> None:
        def _show() -> None:
            for c in self._btn_row.winfo_children():
                c.destroy()
            self._btn_row.pack_forget()
            self._title_var.set(title)
            self._reason_var.set(message)
            self._place()
            if self._hide_after:
                self._root.after_cancel(self._hide_after)
            self._hide_after = self._root.after(duration_ms, self._win.withdraw)

        self._root.after(0, _show)

    def confirm_sync(self, action: str, reason: str, timeout_s: float = 25.0) -> bool:
        """Block worker thread until user clicks Allow/Block (safe default: Block on timeout)."""
        done = threading.Event()
        result = {"approved": False}

        def _decide(ok: bool) -> None:
            result["approved"] = ok
            self._pending_cancel = None
            done.set()
            self._root.after(0, self._win.withdraw)

        self._pending_cancel = lambda: _decide(False)

        def _show() -> None:
            if self._hide_after:
                self._root.after_cancel(self._hide_after)
                self._hide_after = None
            play_cue("blocked")
            self._title_var.set(f"Action blocked: {action}")
            self._reason_var.set(reason)
            for c in self._btn_row.winfo_children():
                c.destroy()
            tk.Button(self._btn_row, text="Block", bg=ERR_BG, fg=ERR, relief="flat", padx=12, pady=3, command=lambda: _decide(False)).pack(side="right", padx=(6, 0))
            tk.Button(self._btn_row, text="Allow Once", bg=ACCENT, fg="white", relief="flat", padx=12, pady=3, command=lambda: _decide(True)).pack(side="right")
            self._btn_row.pack(fill="x", pady=(8, 0))
            self._place()

        self._root.after(0, _show)
        if not done.wait(timeout=timeout_s):
            self._pending_cancel = None
            self._root.after(0, self._win.withdraw)
            return False
        return result["approved"]


class CaptionWindow:
    """Selectable, copyable frosted-light Live Captions & Error bar anchored near bottom-center."""

    def __init__(self, root: tk.Tk) -> None:
        self._root = root
        self._scale = _get_dpi_scale()
        self._win = tk.Toplevel(root)
        self._win.overrideredirect(True)
        self._win.attributes("-topmost", True)
        self._win.attributes("-alpha", 0.96)
        self._win.configure(bg=BG_MAIN)
        self._visible = False
        self._last_error = ""
        self._live_line_tag: str | None = None
        self._drag_offset = (0, 0)

        border = tk.Frame(self._win, bg=BORDER_OUTER, padx=1, pady=1)
        border.pack(fill="both", expand=True)
        body = tk.Frame(border, bg=BG_MAIN, padx=10, pady=7)
        body.pack(fill="both", expand=True)

        hdr = tk.Frame(body, bg=BG_MAIN)
        hdr.pack(fill="x", pady=(0, 4))
        hdr.bind("<ButtonPress-1>", self._start_drag)
        hdr.bind("<B1-Motion>", self._on_drag)
        title = tk.Label(
            hdr,
            text="Live Captions   ·   Esc×2 to Stop",
            fg=INK_MUTED,
            bg=BG_MAIN,
            font=("Segoe UI Semibold", 8),
        )
        title.pack(side="left")
        title.bind("<ButtonPress-1>", self._start_drag)
        title.bind("<B1-Motion>", self._on_drag)
        tk.Button(hdr, text="×", bg=BG_MAIN, fg=INK_MUTED, relief="flat", command=self.hide).pack(side="right")
        tk.Button(hdr, text="Clear", bg=BG_SUB, fg=INK, relief="flat", padx=7, pady=1, font=("Segoe UI", 7), command=self.clear).pack(side="right", padx=3)
        tk.Button(hdr, text="Copy All", bg=BG_SUB, fg=INK, relief="flat", padx=7, pady=1, font=("Segoe UI", 7), command=self.copy_all).pack(side="right", padx=3)
        tk.Button(hdr, text="Copy Error", bg=ERR_BG, fg=ERR, relief="flat", padx=7, pady=1, font=("Segoe UI", 7), command=self.copy_error).pack(side="right", padx=3)

        self._text = tk.Text(
            body,
            height=4,
            bg=BG_CARD,
            fg=INK,
            insertbackground=ACCENT,
            selectbackground="#DBEAFE",
            selectforeground=INK,
            relief="flat",
            font=("Segoe UI", 8),
            wrap="word",
            state="disabled",
            highlightbackground=BORDER_CARD,
            highlightthickness=1,
        )
        self._text.pack(fill="both", expand=True)
        self._text.tag_configure("You", foreground=ACCENT, font=("Segoe UI Semibold", 8))
        self._text.tag_configure("Fast", foreground=GOOD, font=("Segoe UI Semibold", 8))
        self._text.tag_configure("LOCK", foreground=WARN, font=("Segoe UI Semibold", 8))
        self._text.tag_configure("Skyfall", foreground=INK, font=("Segoe UI Semibold", 8))
        self._text.tag_configure("Action", foreground=INK_MUTED)
        self._text.tag_configure("ERROR", foreground=ERR, font=("Segoe UI Semibold", 8))
        self._text.tag_configure("REVOKED", foreground=WARN, font=("Segoe UI Semibold", 8))
        self._win.withdraw()

    def _start_drag(self, event: tk.Event) -> None:
        self._drag_offset = (event.x, event.y)

    def _on_drag(self, event: tk.Event) -> None:
        x = self._win.winfo_x() + event.x - self._drag_offset[0]
        y = self._win.winfo_y() + event.y - self._drag_offset[1]
        self._win.geometry(f"+{x}+{y}")

    def show(self) -> None:
        if self._visible:
            self._win.lift()
            return
        self._visible = True
        self._win.update_idletasks()
        sw = self._root.winfo_screenwidth()
        sh = self._root.winfo_screenheight()
        w = min(sw - 32, round(540 * self._scale))
        h = max(self._win.winfo_reqheight(), round(108 * self._scale))
        x = (sw - w) // 2
        y = max(16, sh - h - round(54 * self._scale))
        self._win.geometry(f"{w}x{h}+{x}+{y}")
        _apply_round_region(self._win, w, h, round(12 * self._scale))
        self._win.deiconify()
        self._win.lift()

    def hide(self) -> None:
        self._visible = False
        self._win.withdraw()

    def toggle(self) -> None:
        if self._visible:
            self.hide()
        else:
            self.show()

    def push(self, speaker: str, text: str, is_final: bool = True) -> None:
        def _upd() -> None:
            if speaker in ("ERROR", "REVOKED"):
                self._last_error = f"{speaker}: {text}"
                if not self._visible:
                    self.show()
            self._text.config(state="normal")
            if self._live_line_tag == speaker:
                try:
                    self._text.delete("live_start", "end-1c")
                    self._text.mark_unset("live_start")
                except Exception:
                    pass
                self._live_line_tag = None
            else:
                self._text.insert("end", "\n" if self._text.index("end-1c") != "1.0" else "")
            if not is_final:
                self._text.mark_set("live_start", "end-1c")
                self._text.mark_gravity("live_start", "left")
                self._live_line_tag = speaker
            self._text.insert("end", f"{speaker}: ", speaker)
            self._text.insert("end", text, speaker if speaker in ("ERROR", "REVOKED") else "")
            # Keep buffer compact (~250 lines max)
            line_count = int(self._text.index("end-1c").split(".")[0])
            if line_count > 250:
                self._text.delete("1.0", f"{line_count - 200}.0")
            self._text.see("end")
            self._text.config(state="disabled")

        self._root.after(0, _upd)

    def clear(self) -> None:
        self._live_line_tag = None
        self._text.config(state="normal")
        self._text.delete("1.0", "end")
        self._text.config(state="disabled")

    def copy_all(self) -> None:
        content = self._text.get("1.0", "end-1c").strip()
        self._root.clipboard_clear()
        self._root.clipboard_append(content)

    def copy_error(self) -> None:
        content = self._last_error or self._text.get("1.0", "end-1c").strip()
        self._root.clipboard_clear()
        self._root.clipboard_append(content)


class _HoverButton(tk.Button):
    """Flat modern pill button with smooth hover color feedback."""

    def __init__(self, master: tk.Misc, bg: str, hover_bg: str, **kwargs) -> None:
        self._base_bg = bg
        self._hover_bg = hover_bg
        super().__init__(
            master,
            bg=bg,
            activebackground=hover_bg,
            activeforeground=kwargs.get("fg", "#F8FAFC"),
            relief="flat",
            bd=0,
            highlightthickness=0,
            cursor="hand2",
            **kwargs,
        )
        self.bind("<Enter>", lambda _e: self.config(bg=self._hover_bg))
        self.bind("<Leave>", lambda _e: self.config(bg=self._base_bg))

    def set_colors(self, bg: str, hover_bg: str) -> None:
        self._base_bg = bg
        self._hover_bg = hover_bg
        self.config(bg=bg, activebackground=hover_bg)


class SkyfallApp:
    """Floating supersampled glowing Orb + sleek glass TaskPill/Drawer desktop companion."""

    def __init__(self, start_as_orb: bool = True, enable_wake_word: bool = False, start_hidden: bool = False) -> None:
        load_dotenv(ENV_PATH)
        self.root = tk.Tk()
        self.root.title("Skyfall")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.96)
        self.root.configure(bg=BG_MAIN)

        self._drag_offset = (0, 0)
        self._drag_moved = False
        self._scale = _get_dpi_scale()
        self._orb_size = round(48 * self._scale)  # sleek antialiased ~48dp floating orb
        self._mini_size = round(22 * self._scale * 0.85)
        self._mode = "orb" if start_as_orb else "expanded"
        self._hidden = start_hidden
        self._drawer_open = False
        self._worker_thread: threading.Thread | None = None
        self._session_started_at: float | None = None
        self._status = "Standby" if enable_wake_word else "Idle"
        self._spin_angle = 0.0
        self._pulse_phase = 0.0
        self._last_revoke_at = 0.0
        self._anim_tick = 0
        self._orb_photo = None
        self._mini_photo = None

        self.cursor_ring = CursorRingOverlay(self.root)
        self.annotations = AnnotationOverlay(self.root)
        self.notice = NoticePillWindow(self.root)
        self.captions = CaptionWindow(self.root)
        self.guard = SafetyGuard(
            confirm_callback=lambda action, reason: self.notice.confirm_sync(
                action, reason, timeout_s=float(self.guard.rules.get("confirm_timeout_s", 25.0))
            )
        )
        self.browser = BrowserCDPClient(guard=self.guard)
        self.antigravity = AntigravityBridge()
        self.desktop = DesktopController(
            guard=self.guard,
            on_action_visual=lambda x, y, lbl: self.cursor_ring.glide_to(x, y, lbl),
        )
        self.agent = SkyfallAgent(
            desktop=self.desktop,
            browser=self.browser,
            antigravity=self.antigravity,
            callbacks=AgentCallbacks(
                on_status=lambda s: self.root.after(0, lambda: self._on_agent_status(s)),
                on_log=lambda m: self.root.after(0, lambda: self._append_log(m)),
                on_notice=lambda t, m: self.notice.show_toast(t, m),
                on_task_title=lambda t: self.root.after(0, lambda: self.task_title_var.set(t or "Skyfall")),
                on_highlight=lambda x, y, w, h, lbl: self.annotations.highlight(x, y, w, h, lbl),
                on_clear_highlights=self.annotations.clear,
                on_caption=self.captions.push,
            ),
        )
        self.wake = WakeWordListener(
            on_wake=lambda sim: self.root.after(0, lambda: self._on_wake_triggered(sim)),
            on_sleep=lambda: self.root.after(0, self._on_sleep_triggered),
            on_status=lambda m: self.root.after(0, lambda: self._append_log(m)),
            on_rejected=lambda sim: self.root.after(
                0,
                lambda: self._on_wake_rejected(sim),
            ),
            threshold=float(self.guard.rules.get("voice_lock_threshold", 0.78)),
        )
        self.hotkeys = GlobalHotkeyListener(
            on_toggle_pause=lambda: self.root.after(0, self._toggle_pause),
            on_emergency_stop=lambda: self.root.after(0, self._emergency_stop_and_revoke),
            on_double_esc=lambda: self.root.after(0, self._emergency_stop_and_revoke),
            double_esc_window_s=float(self.guard.rules.get("double_esc_window_s", 0.6)),
        )
        self.hotkeys.start()

        self._build_orb_ui()
        self._build_panel_ui()
        self.manager = SkyfallManagerWindow(
            root=self.root,
            memory=self.agent.memory,
            kg=self.agent.kg,
            macros=self.agent.macros,
            guard=self.guard,
            on_run_macro=lambda name: self._run_macro_bg(name),
            on_rules_changed=lambda: self.profile_btn.config(text=f"Mode: {self.guard.profile_label()}"),
            scale=self._scale,
        )
        if enable_wake_word:
            self.wake.start()
            self._update_wake_ui()
        self._apply_mode(initial=True)
        if self._hidden:
            self.root.withdraw()
        self._animate()
        self._poll_inbox()

    def _status_color(self) -> str:
        if self._status.startswith("Connecting"):
            return "#FACC15"
        return {
            "Idle": "#64748B",
            "Standby": "#38BDF8",
            "Stopped": "#64748B",
            "Live": "#34D399",
            "Acting": "#A855F7",
            "Paused": "#F59E0B",
            "Blocked": "#F87171",
        }.get(self._status, "#64748B")

    def _build_orb_ui(self) -> None:
        s = self._orb_size
        self.orb_frame = tk.Frame(self.root, bg=BG_MAIN)
        self.orb_canvas = tk.Canvas(
            self.orb_frame, width=s, height=s, bg=BG_MAIN, highlightthickness=0, cursor="hand2"
        )
        self.orb_canvas.pack()
        self._orb_photo = render_orb_photo(s, status=self._status, phase=0.0, angle_deg=0.0, bg_hex=BG_MAIN)
        self._orb_img_id = self.orb_canvas.create_image(s / 2, s / 2, image=self._orb_photo)
        self.orb_canvas.bind("<ButtonPress-1>", self._start_drag)
        self.orb_canvas.bind("<B1-Motion>", self._on_drag)
        self.orb_canvas.bind("<ButtonRelease-1>", self._orb_release)

    def _build_panel_ui(self) -> None:
        # Clean Spotlight / Windows 11 Light-Frost command pill (no black surfaces!)
        self.panel_border = tk.Frame(self.root, bg=BORDER_OUTER, padx=1, pady=1)
        main = tk.Frame(self.panel_border, bg=BG_MAIN, padx=14, pady=10)
        main.pack(fill="both", expand=True)

        bar = tk.Frame(main, bg=BG_MAIN)
        bar.pack(fill="x")
        bar.bind("<ButtonPress-1>", self._start_drag)
        bar.bind("<B1-Motion>", self._on_drag)

        # Mini frosted orb badge
        ms = self._mini_size
        self.spinner = tk.Canvas(bar, width=ms, height=ms, bg=BG_MAIN, highlightthickness=0)
        self.spinner.pack(side="left", padx=(0, 10))
        self._mini_photo = render_orb_photo(ms, status=self._status, phase=0.0, angle_deg=0.0, bg_hex=BG_MAIN)
        self._mini_img_id = self.spinner.create_image(ms / 2, ms / 2, image=self._mini_photo)
        self.spinner.bind("<ButtonPress-1>", self._start_drag)
        self.spinner.bind("<B1-Motion>", self._on_drag)

        # Refined two-line editorial title + live subtitle
        title_col = tk.Frame(bar, bg=BG_MAIN)
        title_col.pack(side="left", padx=(0, 12))
        title_col.bind("<ButtonPress-1>", self._start_drag)
        title_col.bind("<B1-Motion>", self._on_drag)
        self.task_title_var = tk.StringVar(value="Skyfall")
        self.title_lbl = tk.Label(title_col, textvariable=self.task_title_var, fg=INK, bg=BG_MAIN, font=("Segoe UI Semibold", 10), anchor="w")
        self.title_lbl.pack(anchor="w")
        self.title_lbl.bind("<ButtonPress-1>", self._start_drag)
        self.title_lbl.bind("<B1-Motion>", self._on_drag)
        self.subtitle_var = tk.StringVar(value="Listening for 'Wake up Skyfall'" if self._status == "Standby" else "Ready on desktop")
        self.subtitle_lbl = tk.Label(title_col, textvariable=self.subtitle_var, fg=INK_MUTED, bg=BG_MAIN, font=("Segoe UI", 8), anchor="w")
        self.subtitle_lbl.pack(anchor="w")

        self.timer_var = tk.StringVar(value="00:00")
        tk.Label(bar, textvariable=self.timer_var, fg=INK_MUTED, bg=BG_SUB, font=("Segoe UI", 8), padx=8, pady=3).pack(side="left", padx=(0, 8))

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Sky.TCombobox",
            fieldbackground=BG_CARD,
            background=BG_CARD,
            foreground=INK,
            bordercolor=BORDER_CARD,
            lightcolor=BORDER_CARD,
            darkcolor=BORDER_CARD,
            arrowcolor=INK_MUTED,
            padding=3,
        )
        self.model_var = tk.StringVar(value="gemini-3.8-live")
        ttk.Combobox(
            bar, textvariable=self.model_var,
            values=["gemini-3.8-live", "gemini-4-live", "gemini-3.8-live-extended-thinking"],
            state="readonly", width=15, style="Sky.TCombobox",
        ).pack(side="left", padx=(0, 8))

        self.start_btn = _HoverButton(bar, text="▶ Start", bg=ACCENT, hover_bg=ACCENT_HOVER, fg="#FFFFFF", font=("Segoe UI Semibold", 8), padx=12, pady=5, command=self._toggle_session)
        self.start_btn.pack(side="left", padx=2)
        self.pause_btn = _HoverButton(bar, text="❚❚", bg=BG_SUB, hover_bg=BG_SUB_HOVER, fg=INK, font=("Segoe UI", 8), padx=8, pady=5, command=self._toggle_pause)
        self.pause_btn.pack(side="left", padx=2)
        self.mute_var = tk.BooleanVar(value=False)
        self.mute_btn = _HoverButton(bar, text="Mic", bg=BG_SUB, hover_bg=BG_SUB_HOVER, fg=INK, font=("Segoe UI", 8), padx=9, pady=5, command=self._toggle_mute)
        self.mute_btn.pack(side="left", padx=2)
        _HoverButton(bar, text="Web", bg=BG_SUB, hover_bg=BG_SUB_HOVER, fg=INK, font=("Segoe UI", 8), padx=9, pady=5, command=self._open_cdp_browser).pack(side="left", padx=2)
        _HoverButton(bar, text="CC", bg=BG_SUB, hover_bg=BG_SUB_HOVER, fg=INK, font=("Segoe UI", 8), padx=8, pady=5, command=self.captions.toggle).pack(side="left", padx=2)
        self.log_btn = _HoverButton(bar, text="•••", bg=BG_SUB, hover_bg=BG_SUB_HOVER, fg=INK, font=("Segoe UI Semibold", 8), padx=8, pady=5, command=self._toggle_drawer)
        self.log_btn.pack(side="left", padx=2)
        _HoverButton(bar, text="—", bg=BG_SUB, hover_bg=BG_SUB_HOVER, fg=INK_MUTED, font=("Segoe UI", 9), padx=8, pady=4, command=lambda: self._set_mode("orb")).pack(side="left", padx=2)
        _HoverButton(bar, text="×", bg=BG_MAIN, hover_bg=ERR_BG, fg=INK_MUTED, font=("Segoe UI", 11), padx=6, pady=1, command=self._quit).pack(side="right", padx=(4, 0))

        self.drawer = tk.Frame(main, bg=BG_MAIN)

        ctl_card = tk.Frame(self.drawer, bg=BG_CARD, padx=10, pady=8, highlightbackground=BORDER_CARD, highlightthickness=1)
        ctl_card.pack(fill="x", pady=(0, 8))
        ag_text = "Antigravity Connected" if self.antigravity.is_connected else "Local Bridge Ready"
        ag_color = GOOD if self.antigravity.is_connected else ACCENT
        tk.Label(ctl_card, text=f"● {ag_text}", fg=ag_color, bg=BG_CARD, font=("Segoe UI Semibold", 8)).pack(side="left")

        _HoverButton(ctl_card, text="Manage", bg=BG_SUB, hover_bg=BG_SUB_HOVER, fg=INK, font=("Segoe UI", 7), padx=8, pady=3, command=lambda: self.manager.show()).pack(side="right", padx=(4, 0))
        self.monitor_btn = _HoverButton(ctl_card, text=f"Mon {get_active_monitor_index()}", bg=BG_SUB, hover_bg=BG_SUB_HOVER, fg=INK, font=("Segoe UI", 7), padx=8, pady=3, command=self._cycle_monitor)
        self.monitor_btn.pack(side="right", padx=(4, 0))
        _HoverButton(ctl_card, text="Reload", bg=BG_SUB, hover_bg=BG_SUB_HOVER, fg=INK, font=("Segoe UI", 7), padx=8, pady=3, command=self._reload_safety_rules).pack(side="right", padx=(4, 0))
        self.profile_btn = _HoverButton(ctl_card, text=f"Mode: {self.guard.profile_label()}", bg="#EFF6FF", hover_bg="#DBEAFE", fg=ACCENT, font=("Segoe UI Semibold", 7), padx=9, pady=3, command=self._cycle_profile)
        self.profile_btn.pack(side="right", padx=(4, 0))
        self.autostart_btn = _HoverButton(ctl_card, text="Startup: On" if is_autostart_enabled() else "Startup: Off", bg=GOOD_BG if is_autostart_enabled() else BG_SUB, hover_bg="#BBF7D0" if is_autostart_enabled() else BG_SUB_HOVER, fg=GOOD if is_autostart_enabled() else INK, font=("Segoe UI", 7), padx=9, pady=3, command=self._toggle_autostart)
        self.autostart_btn.pack(side="right", padx=(4, 0))
        self.enroll_btn = _HoverButton(ctl_card, text="Voice: Locked" if self.wake.voice_locked else "Enroll Voice", bg=GOOD_BG if self.wake.voice_locked else BG_SUB, hover_bg="#BBF7D0" if self.wake.voice_locked else BG_SUB_HOVER, fg=GOOD if self.wake.voice_locked else INK, font=("Segoe UI", 7), padx=9, pady=3, command=self._enroll_voice)
        self.enroll_btn.pack(side="right", padx=(4, 0))
        self.wake_btn = _HoverButton(ctl_card, text="Wake: Off", bg=BG_SUB, hover_bg=BG_SUB_HOVER, fg=INK, font=("Segoe UI", 7), padx=9, pady=3, command=self._toggle_wake_word)
        self.wake_btn.pack(side="right", padx=(4, 0))

        self.metrics_var = tk.StringVar(value="Capture -   ·   Skipped 0   ·   Action -   ·   Fast 0   ·   Step -")
        tk.Label(self.drawer, textvariable=self.metrics_var, fg=INK_MUTED, bg=BG_SUB, font=("Segoe UI", 8), anchor="w", padx=10, pady=4).pack(fill="x", pady=(0, 6))

        # Proactive quick-action chips + live TaskActivity checklist strip
        self.suggest_row = tk.Frame(self.drawer, bg=BG_MAIN)
        self.suggest_row.pack(fill="x", pady=(0, 6))
        self._last_suggest_key = ""
        self._refresh_suggestions()

        self.checklist_var = tk.StringVar(value="")
        self.checklist_lbl = tk.Label(
            self.drawer,
            textvariable=self.checklist_var,
            fg=INK,
            bg=BG_CARD,
            font=("Segoe UI", 8),
            anchor="w",
            justify="left",
            padx=10,
            pady=5,
            highlightbackground=BORDER_CARD,
            highlightthickness=1,
        )
        self._last_checklist_sig = ""

        key_row = tk.Frame(self.drawer, bg=BG_MAIN)
        key_row.pack(fill="x", pady=(0, 8))
        tk.Label(key_row, text="Gemini Key", fg=INK_MUTED, bg=BG_MAIN, font=("Segoe UI", 8)).pack(side="left")
        self.key_var = tk.StringVar(value=os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "")
        tk.Entry(key_row, textvariable=self.key_var, show="*", bg=BG_CARD, fg=INK, insertbackground=ACCENT, relief="flat", highlightbackground=BORDER_CARD, highlightthickness=1).pack(side="left", fill="x", expand=True, padx=8, ipady=3)
        _HoverButton(key_row, text="Save", bg=BG_SUB, hover_bg=BG_SUB_HOVER, fg=INK, font=("Segoe UI", 8), padx=12, pady=3, command=self._save_key).pack(side="left")

        self.log_box = tk.Text(self.drawer, height=6, bg=BG_CARD, fg=INK, relief="flat", font=("Segoe UI", 8), wrap="word", state="disabled", padx=8, pady=6, highlightbackground=BORDER_CARD, highlightthickness=1)
        self.log_box.pack(fill="both", expand=True, pady=(0, 8))
        self.log_box.tag_configure("fast", foreground=GOOD, font=("Segoe UI Semibold", 8))
        self.log_box.tag_configure("err", foreground=ERR, font=("Segoe UI Semibold", 8))

        cmd_row = tk.Frame(self.drawer, bg=BG_CARD, padx=6, pady=4, highlightbackground=BORDER_OUTER, highlightthickness=1)
        cmd_row.pack(fill="x")
        self.cmd_var = tk.StringVar()
        cmd_entry = tk.Entry(cmd_row, textvariable=self.cmd_var, bg=BG_CARD, fg=INK, insertbackground=ACCENT, relief="flat", font=("Segoe UI", 9))
        cmd_entry.pack(side="left", fill="x", expand=True, padx=(4, 8), ipady=4)
        cmd_entry.bind("<Return>", lambda _e: self._send_command())
        _HoverButton(cmd_row, text="Send", bg=ACCENT, hover_bg=ACCENT_HOVER, fg="#FFFFFF", font=("Segoe UI Semibold", 8), padx=14, pady=5, command=self._send_command).pack(side="right")

        key_state = "loaded" if self.key_var.get().strip() else "missing"
        self._append_log(f"Ready (API key {key_state}). Try 'new tab', 'incognito', or 'click <label>'. Esc×2 stops everything.")

    def _toggle_drawer(self) -> None:
        self._drawer_open = not self._drawer_open
        if self._drawer_open:
            self.drawer.pack(fill="both", expand=True, pady=(10, 0))
            self.log_btn.set_colors("#DBEAFE", "#BFDBFE")
            self.log_btn.config(fg=ACCENT)
        else:
            self.drawer.pack_forget()
            self.log_btn.set_colors(BG_SUB, BG_SUB_HOVER)
            self.log_btn.config(fg=INK)
        if self._mode == "expanded":
            self._apply_mode(initial=False)

    def _set_mode(self, mode: str) -> None:
        self._mode = mode
        self._apply_mode(initial=False)

    def _apply_mode(self, initial: bool) -> None:
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        if self._mode == "orb":
            self.panel_border.pack_forget()
            self.root.attributes("-transparentcolor", "")
            self.root.configure(bg=BG_MAIN)
            self.orb_frame.pack()
            s = self._orb_size
            if initial:
                # Compact glowing circular icon near bottom-center (above taskbar)
                x = (sw - s) // 2
                y = sh - s - round(76 * self._scale)
            else:
                x = max(8, min(sw - s - 8, self.root.winfo_x()))
                y = max(8, min(sh - s - 8, self.root.winfo_y()))
            self.root.geometry(f"{s}x{s}+{x}+{y}")
            _apply_round_region(self.root, s, s, s)
        else:
            self.orb_frame.pack_forget()
            self.root.attributes("-transparentcolor", "")
            self.root.configure(bg=BG_MAIN)
            self.panel_border.pack(fill="both", expand=True)
            self.root.update_idletasks()
            w = max(self.root.winfo_reqwidth() + 14, round(580 * self._scale))
            w = min(w, sw - 32)
            h = self.root.winfo_reqheight()
            x = max(16, min(sw - w - 16, (sw - w) // 2))
            y = max(16, round(18 * self._scale))
            self.root.geometry(f"{w}x{h}+{x}+{y}")
            radius = round(22 * self._scale) if not self._drawer_open else round(16 * self._scale)
            _apply_round_region(self.root, w, h, radius)
            _apply_dwm_polish(self.root)

    def _orb_release(self, _event: tk.Event) -> None:
        if not self._drag_moved:
            self._set_mode("expanded")

    def _start_drag(self, event: tk.Event) -> None:
        self._drag_offset = (event.x, event.y)
        self._drag_moved = False

    def _on_drag(self, event: tk.Event) -> None:
        dx = abs(event.x - self._drag_offset[0])
        dy = abs(event.y - self._drag_offset[1])
        if dx > 4 or dy > 4:
            self._drag_moved = True
        x = self.root.winfo_x() + event.x - self._drag_offset[0]
        y = self.root.winfo_y() + event.y - self._drag_offset[1]
        self.root.geometry(f"+{x}+{y}")

    def _animate(self) -> None:
        self._pulse_phase = (self._pulse_phase + 0.16) % (2.0 * math.pi)
        self._spin_angle = (self._spin_angle + 12.0) % 360.0
        self._anim_tick += 1
        busy = self._status == "Acting" or self._status.startswith("Connecting")

        # Throttle supersampled Pillow orb rendering to ~12 FPS active / ~4 FPS idle (voice-reactive!).
        energy = float(getattr(getattr(self.agent, "_audio_engine", None), "mic_level", 0.0)) if self._status in ("Live", "Acting") else 0.0
        every = 1 if busy or self._status == "Live" else 3
        if self._anim_tick % every == 0:
            if self._mode == "orb":
                self._orb_photo = render_orb_photo(self._orb_size, status=self._status, phase=self._pulse_phase, angle_deg=self._spin_angle, bg_hex=BG_MAIN, energy=energy)
                self.orb_canvas.itemconfig(self._orb_img_id, image=self._orb_photo)
            else:
                self._mini_photo = render_orb_photo(self._mini_size, status=self._status, phase=self._pulse_phase, angle_deg=self._spin_angle, bg_hex=BG_MAIN, energy=energy)
                self.spinner.itemconfig(self._mini_img_id, image=self._mini_photo)

        if busy:
            self.title_lbl.config(fg=ACCENT if math.sin(self._pulse_phase) > 0 else INK)
        else:
            self.title_lbl.config(fg=INK)

        if self._session_started_at is not None:
            elapsed = int(time.monotonic() - self._session_started_at)
            self.timer_var.set(f"{elapsed // 60:02d}:{elapsed % 60:02d}")
        if self._drawer_open:
            m = self.agent.get_metrics()
            self.metrics_var.set(
                f"{m['backend']} {m['cap_ms']}ms ({m['kb']}KB)   ·   Skipped {m['skip']}   ·   Action {m['act_ms']}ms   ·   Fast {m['fast']}   ·   Step {m['step']}"
            )
            if self._anim_tick % 18 == 0:
                self._refresh_suggestions()
            self._refresh_checklist()
        self.root.after(70, self._animate)

    def _refresh_suggestions(self) -> None:
        win_title = ""
        try:
            for w in self.desktop.list_windows():
                if w.get("focused") and w["title"].lower() != "skyfall":
                    win_title = w["title"]
                    break
        except Exception:
            pass
        last_tool = getattr(self.agent, "_last_tool_name", "")
        sig = f"{win_title[:28]}|{last_tool}"
        if sig == self._last_suggest_key:
            return
        self._last_suggest_key = sig
        for ch in self.suggest_row.winfo_children():
            ch.destroy()
        tk.Label(self.suggest_row, text="Quick", fg=INK_FAINT, bg=BG_MAIN, font=("Segoe UI Semibold", 7)).pack(side="left", padx=(0, 6))
        for item in predict_suggestions(win_title, self.agent.kg, last_tool=last_tool, limit=4):
            cmd = item["command"]
            _HoverButton(
                self.suggest_row,
                text=item["label"],
                bg=BG_CARD,
                hover_bg="#EFF6FF",
                fg=INK,
                font=("Segoe UI", 7),
                padx=8,
                pady=2,
                command=lambda c=cmd: self._run_quick_suggestion(c),
            ).pack(side="left", padx=2)

    def _run_quick_suggestion(self, command: str) -> None:
        self.cmd_var.set(command)
        self._send_command()

    def _refresh_checklist(self) -> None:
        steps = list(getattr(self.agent, "_checklist", []))
        idx = int(getattr(self.agent, "_checklist_idx", 0))
        sig = f"{idx}|{tuple(steps)}"
        if sig == self._last_checklist_sig:
            return
        self._last_checklist_sig = sig
        if not steps:
            self.checklist_lbl.pack_forget()
            return
        lines = []
        for i, st in enumerate(steps[:6]):
            mark = "✓" if i < idx else ("●" if i == idx else "○")
            lines.append(f"{mark}  {st[:64]}")
        if len(steps) > 6:
            lines.append(f"   +{len(steps) - 6} more steps")
        self.checklist_var.set("\n".join(lines))
        if not self.checklist_lbl.winfo_ismapped():
            self.checklist_lbl.pack(fill="x", pady=(0, 6), after=self.suggest_row)

    def _poll_inbox(self) -> None:
        for cmd in self.antigravity.pop_inbox_commands():
            kind = cmd.get("type")
            if kind == "notice":
                self.notice.show_toast(str(cmd.get("title", "Antigravity")), str(cmd.get("message", "")))
            elif kind == "title":
                self.task_title_var.set(str(cmd.get("title", "Skyfall"))[:60])
            elif kind == "highlight":
                self.annotations.highlight(
                    float(cmd.get("x", 0)), float(cmd.get("y", 0)),
                    float(cmd.get("width", 100)), float(cmd.get("height", 60)),
                    str(cmd.get("label", "")),
                )
            elif kind == "clear_highlights":
                self.annotations.clear()
        self.root.after(600, self._poll_inbox)

    def _on_agent_status(self, status: str) -> None:
        self._set_status(status)
        if status in ("Stopped", "Idle"):
            self.wake.pause_for_session(False)
            if self.wake.enabled:
                self._status = "Standby"
        elif status == "Live" or status.startswith("Connecting"):
            self.wake.pause_for_session(True)

    def _set_status(self, status: str) -> None:
        self._status = status
        if status in ("Idle", "Stopped", "Standby"):
            self._session_started_at = None
            self.start_btn.config(text="▶ Start")
            self.start_btn.set_colors(ACCENT, ACCENT_HOVER)
            if status == "Standby" or self.wake.enabled:
                lock = " • Voice Locked" if self.wake.voice_locked else ""
                self.subtitle_var.set(f"Say 'Skyfall wake up'{lock}")
            else:
                self.subtitle_var.set("Ready • Voice & Desktop")
        elif status == "Live":
            if self._session_started_at is None:
                self._session_started_at = time.monotonic()
            lock = " • Owner Voice Only" if self.wake.voice_locked else ""
            self.subtitle_var.set(f"Live{lock}")
        elif status == "Acting":
            self.subtitle_var.set("Acting on desktop...")
        elif status.startswith("Connecting"):
            self.subtitle_var.set("Connecting to Gemini Live...")
        elif status == "Paused":
            self.subtitle_var.set("Paused • Safety Gate Active")

    def _update_wake_ui(self) -> None:
        if self.wake.enabled:
            self.wake_btn.config(text="Wake: On", fg=GOOD)
            self.wake_btn.set_colors(GOOD_BG, "#BBF7D0")
        else:
            self.wake_btn.config(text="Wake: Off", fg=INK)
            self.wake_btn.set_colors(BG_SUB, BG_SUB_HOVER)
        if self.wake.voice_locked:
            self.enroll_btn.config(text="Voice: Locked", fg=GOOD)
            self.enroll_btn.set_colors(GOOD_BG, "#BBF7D0")
        else:
            self.enroll_btn.config(text="Enroll Voice", fg=INK)
            self.enroll_btn.set_colors(BG_SUB, BG_SUB_HOVER)

    def _toggle_wake_word(self) -> None:
        if self.wake.enabled:
            self.wake.stop()
            if self._status == "Standby":
                self._set_status("Idle")
            self._append_log("Wake word listener paused.")
        else:
            self.wake.start()
            if self._status in ("Idle", "Stopped"):
                self._set_status("Standby")
            self.notice.show_toast("Wake Word On", "Say 'Skyfall wake up' to start.")
        self._update_wake_ui()

    def _toggle_autostart(self) -> None:
        if is_autostart_enabled():
            disable_autostart()
            self.autostart_btn.config(text="Startup: Off", fg=INK)
            self.autostart_btn.set_colors(BG_SUB, BG_SUB_HOVER)
            self.notice.show_toast("Auto-Start Off", "Removed Skyfall from Windows Startup.")
        else:
            res = enable_autostart(wake=True)
            if res.get("ok"):
                self.autostart_btn.config(text="Startup: On", fg=GOOD)
                self.autostart_btn.set_colors(GOOD_BG, "#BBF7D0")
                self.notice.show_toast("Auto-Start On", "Hidden listener starts on login until 'Wake up Skyfall'.")
            else:
                self._append_log(f"Auto-Start error: {res.get('error')}")

    def _enroll_voice(self) -> None:
        self.notice.show_toast("Enrolling Voice (4s)", "Say 'Skyfall, wake up' clearly twice...")
        self._append_log("Recording 4s voice sample — speak clearly now...")
        self.wake.pause_for_session(True)

        def _rec() -> None:
            res = enroll_voice_from_mic(seconds=4.0)
            self.wake.reload_profile()
            self.agent.reload_voice_profile()
            self.wake.pause_for_session(bool(self._worker_thread and self._worker_thread.is_alive()))

            def _ui() -> None:
                self._update_wake_ui()
                if res.get("ok"):
                    self.notice.show_toast("Voice Locked", "Matched voices only for wake-up and live mic.")
                    self._append_log("Voiceprint saved locally (voice_profile.npz). Note: lightweight spectral filter.")
                else:
                    self.notice.show_toast("Enroll Failed", str(res.get("error", "")))
                    self._append_log(f"Enroll failed: {res.get('error')}")

            self.root.after(0, _ui)

        threading.Thread(target=_rec, daemon=True).start()

    def _on_wake_triggered(self, sim: float) -> None:
        if self._worker_thread and self._worker_thread.is_alive():
            return
        self._hidden = False
        self.root.deiconify()
        self.root.lift()
        self._set_mode("orb")
        play_cue("start")
        speak_error("Skyfall is awake and ready.")
        msg = f"Wake matched ({sim:.2f})" if self.wake.voice_locked else "Wake phrase heard"
        self.notice.show_toast("Skyfall Awake", msg)
        self._append_log(msg)
        self._toggle_session()

    def _on_wake_rejected(self, sim: float) -> None:
        self._append_log(f"Wake ignored: voice mismatch (sim={sim:.2f}).")
        self.captions.push("LOCK", f"Ignored wake phrase from non-owner voice (match {sim:.2f}).", True)

    def _on_sleep_triggered(self) -> None:
        if self._worker_thread and self._worker_thread.is_alive():
            self._toggle_session()
        self._hidden = True
        self.captions.hide()
        self.root.withdraw()
        speak_error("Skyfall is going to sleep.")

    def _append_log(self, msg: str) -> None:
        self.log_box.config(state="normal")
        tag = "fast" if msg.startswith("FastPath") else ("err" if ("ERROR" in msg or "failed" in msg.lower() or "Blocked" in msg) else "")
        self.log_box.insert("end", msg + "\n", tag)
        self.log_box.see("end")
        self.log_box.config(state="disabled")

    def _save_key(self) -> None:
        key = self.key_var.get().strip()
        if not key:
            self._append_log("Enter a valid GEMINI_API_KEY first.")
            return
        ENV_PATH.touch(exist_ok=True)
        set_key(str(ENV_PATH), "GEMINI_API_KEY", key)
        os.environ["GEMINI_API_KEY"] = key
        self._append_log("Saved GEMINI_API_KEY to local .env.")

    def _open_cdp_browser(self) -> None:
        try:
            res = self.browser.launch_debug_browser("https://www.google.com")
            self.notice.show_toast("Browser", f"CDP Chrome ready on port {self.browser.port}")
            self._append_log(f"CDP browser: {res}")
        except Exception as exc:
            self._append_log(f"CDP browser blocked/error: {exc}")

    def _toggle_session(self) -> None:
        if self._worker_thread and self._worker_thread.is_alive():
            self.agent.stop()
            self._session_started_at = None
            self.start_btn.config(text="▶ Start")
            self.start_btn.set_colors(ACCENT, ACCENT_HOVER)
            self.notice.show_toast("Stopping", "Closing live session...")
            return
        key = self.key_var.get().strip()
        if not key:
            self.notice.show_toast("API Key Missing", "Paste GEMINI_API_KEY and click Save.")
            return
        self.guard.resume()
        self.wake.pause_for_session(True)
        self.captions.show()
        self.start_btn.config(text="■ Stop")
        self.start_btn.set_colors(ERR, "#991B1B")
        self._session_started_at = time.monotonic()
        self.timer_var.set("00:00")
        model = self.model_var.get()

        def _runner() -> None:
            asyncio.run(self.agent.run(api_key=key, model=model))

        self._worker_thread = threading.Thread(target=_runner, daemon=True)
        self._worker_thread.start()

    def _toggle_pause(self, force_pause: bool = False) -> None:
        if force_pause or not self.guard.paused:
            self.guard.pause("Paused by hotkey/button.")
            play_cue("pause")
            self.pause_btn.config(text="▶", fg=WARN)
            self.pause_btn.set_colors(WARN_BG, "#FDE68A")
            self._set_status("Paused")
            self.notice.show_toast("Safety Pause", "AI paused. Press Ctrl+Shift+Space to resume.")
        else:
            self.guard.resume()
            play_cue("resume")
            self.pause_btn.config(text="❚❚", fg=INK)
            self.pause_btn.set_colors(BG_SUB, BG_SUB_HOVER)
            self._set_status("Live")
            self.notice.show_toast("Resumed", "AI desktop control resumed.")

    def _emergency_stop_and_revoke(self) -> None:
        now = time.monotonic()
        if now - self._last_revoke_at < 1.2:
            return
        self._last_revoke_at = now
        self.notice.cancel_pending()
        stop_speech()
        self.guard.revoke("Stopped and revoked by double-Esc / Ctrl+Shift+X.")
        self.annotations.clear()
        self.agent.revoke()
        play_cue("stop")
        self.task_title_var.set("Skyfall")
        self.pause_btn.config(text="❚❚", fg=INK)
        self.pause_btn.set_colors(BG_SUB, BG_SUB_HOVER)
        self._set_status("Stopped")
        self.wake.pause_for_session(False)
        self.captions.show()
        self.notice.show_toast("Stopped & Revoked", "Esc×2 stopped Skyfall and revoked all active control.")

    def _toggle_mute(self) -> None:
        muted = not self.mute_var.get()
        self.mute_var.set(muted)
        self.agent.set_muted(muted)
        self.mute_btn.config(text="Muted" if muted else "Mic")

    def _cycle_monitor(self) -> None:
        mons = list_monitors()
        if len(mons) <= 1:
            self.notice.show_toast("Monitors", "Only 1 monitor detected.")
            return
        cur = get_active_monitor_index()
        nxt = (cur % len(mons)) + 1
        actual = set_active_monitor_index(nxt)
        self.monitor_btn.config(text=f"Mon {actual}")
        self.agent.frame_tracker.close()
        self.notice.show_toast("Monitor Switched", f"Capturing monitor {actual} of {len(mons)}.")

    def _run_macro_bg(self, name: str) -> None:
        res = self.agent.macros.run(name, self.agent._execute_tool)
        if res.get("ok"):
            self.root.after(0, lambda: self.notice.show_toast("Macro Done", f"{name} ({res.get('completed')} steps, {res.get('latency_ms')}ms)"))
            self.root.after(0, lambda: self._append_log(f"FastPath: macro '{name}' ({res.get('latency_ms')}ms)"))
        else:
            self.root.after(0, lambda: self._append_log(f"Macro Error ({name}): {res.get('error')}"))

    def _reload_safety_rules(self) -> None:
        self.guard.reload_rules()
        self.profile_btn.config(text=f"Mode: {self.guard.profile_label()}")
        self.notice.show_toast("Rules Reloaded", "safety_rules.json applied live.")
        self._append_log("Reloaded safety_rules.json live.")

    def _cycle_profile(self) -> None:
        names = self.guard.profile_names() or ["balanced", "strict", "readonly"]
        try:
            idx = (names.index(self.guard.active_profile) + 1) % len(names)
        except ValueError:
            idx = 0
        res = self.guard.set_profile(names[idx])
        label = res["label"]
        self.profile_btn.config(text=f"Mode: {label}")
        if res["readonly"]:
            self.profile_btn.set_colors(WARN_BG, "#FDE68A")
            self.profile_btn.config(fg=WARN)
        elif res["profile"] == "strict":
            self.profile_btn.set_colors(ERR_BG, "#FECACA")
            self.profile_btn.config(fg=ERR)
        else:
            self.profile_btn.set_colors("#EFF6FF", "#DBEAFE")
            self.profile_btn.config(fg=ACCENT)
        self.notice.show_toast("Permission Profile", f"Switched to {label} mode.")
        self._append_log(f"Permission profile: {label} (readonly={res['readonly']})")

    def _send_command(self) -> None:
        text = self.cmd_var.get().strip()
        if not text:
            return
        self.cmd_var.set("")
        # Allow local fast-path shortcuts even before starting the cloud session.
        if not (self._worker_thread and self._worker_thread.is_alive()):
            from .local_router import try_local_command
            fast = try_local_command(text, self.desktop) if not self.guard.paused else None
            if fast is not None:
                self.agent.fast_commands_run += 1
                self.agent.last_action_ms = float(fast.get("latency_ms", 0.0))
                if fast.get("ok", True):
                    msg = f"{fast.get('action')} ({fast.get('latency_ms')}ms)"
                    self._append_log(f"FastPath: {msg}")
                    self.captions.push("Fast", msg, True)
                    self.notice.show_toast("Fast Path", msg)
                else:
                    self._append_log(f"FastPath Blocked: {fast.get('error', '')}")
                return
            self._append_log("Click Start first to connect Skyfall (or type 'new tab', 'incognito', 'click <label>').")
            return
        self.agent.send_text(text)

    def _quit(self) -> None:
        stop_speech()
        self.wake.stop()
        self.hotkeys.stop()
        self.notice.cancel_pending()
        self.agent.revoke()
        self.annotations.clear()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()
