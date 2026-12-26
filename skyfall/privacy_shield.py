"""Local cloud-frame Privacy Shield — blocks screenshots from leaving Windows when sensitive windows are open."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import re
import threading
import time
from typing import Any

from .safety import _safe_compile

user32 = ctypes.windll.user32
try:
    dwmapi = ctypes.windll.dwmapi
except Exception:
    dwmapi = None

_SKIP_TITLES = frozenset({"skyfall", "skyfall orb", "program manager", "windows input experience", ""})

DEFAULT_PRIVACY_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "password_manager",
        re.compile(
            r"\b(1password|bitwarden|keepassxc?|dashlane|lastpass|proton\s*pass|enpass|nordpass|roboform|credential\s+manager)\b",
            re.I,
        ),
    ),
    (
        "secret_file",
        re.compile(
            r"(?:^|[\s\\/'\"(\[])(?:\.env(?:\.[a-z0-9_-]+)?|id_rsa|id_ed25519|[a-z0-9_.-]+\.(?:pem|pfx|p12)|secrets\.json|pairing\.json|credentials\.json)(?:$|[\s\\/'\")\].,;:*])",
            re.I,
        ),
    ),
    (
        "banking_auth",
        re.compile(
            r"\b(netbanking|online\s+banking|two-factor|one-time\s+password|verification\s+code|seed\s+phrase|recovery\s+phrase|private\s+key|stripe\s+checkout|paypal\s+checkout)\b",
            re.I,
        ),
    ),
)


@dataclass(frozen=True)
class PrivacyVerdict:
    blocked: bool
    reason: str = ""
    category: str = ""
    matched_title: str = ""


def _is_cloaked(hwnd: int) -> bool:
    if dwmapi is None:
        return False
    cloaked = wintypes.DWORD(0)
    try:
        res = dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd),
            14,  # DWMWA_CLOAKED
            ctypes.byref(cloaked),
            ctypes.sizeof(cloaked),
        )
        return res == 0 and bool(cloaked.value)
    except Exception:
        return False


def list_visible_app_titles() -> list[str]:
    """Return foreground + visible non-minimized top-level window titles (fast Win32 EnumWindows)."""
    titles: list[str] = []
    seen: set[str] = set()

    def _add(raw: str) -> None:
        t = raw.strip()
        low = t.lower()
        if not t or low in _SKIP_TITLES or low in seen:
            return
        seen.add(low)
        titles.append(t)

    try:
        fg = user32.GetForegroundWindow()
        if fg:
            ln = user32.GetWindowTextLengthW(fg)
            if ln > 0:
                buf = ctypes.create_unicode_buffer(ln + 1)
                user32.GetWindowTextW(fg, buf, ln + 1)
                _add(buf.value)
    except Exception:
        pass

    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd: int, _lp: int) -> bool:
        try:
            if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                return True
            if _is_cloaked(hwnd):
                return True
            ln = user32.GetWindowTextLengthW(hwnd)
            if ln <= 0:
                return True
            rect = wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                if (rect.right - rect.left) < 80 or (rect.bottom - rect.top) < 50:
                    return True
            buf = ctypes.create_unicode_buffer(ln + 1)
            user32.GetWindowTextW(hwnd, buf, ln + 1)
            _add(buf.value)
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(EnumWindowsProc(_cb), 0)
    except Exception:
        pass
    return titles


class PrivacyShield:
    """Blocks cloud screenshot frames when password managers, secret files, or sensitive auth tabs are visible."""

    def __init__(
        self,
        enabled: bool = True,
        custom_patterns: list[str] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self.enabled = bool(enabled)
        self._custom_res: tuple[re.Pattern[str], ...] = self._compile_custom(custom_patterns)
        self.blocked_frames: int = 0
        self.last_blocked_reason: str = ""
        self.last_blocked_category: str = ""
        self._last_alert_at: float = 0.0
        self._last_alert_cat: str = ""

    @staticmethod
    def _compile_custom(patterns: list[str] | None) -> tuple[re.Pattern[str], ...]:
        if not patterns:
            return ()
        out: list[re.Pattern[str]] = []
        for p in patterns[:40]:
            rx = _safe_compile(str(p))
            if rx is not None:
                out.append(rx)
        return tuple(out)

    def update_config(self, enabled: bool | None = None, custom_patterns: list[str] | None = None) -> None:
        with self._lock:
            if enabled is not None:
                self.enabled = bool(enabled)
            if custom_patterns is not None:
                self._custom_res = self._compile_custom(custom_patterns)

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self.enabled = bool(enabled)
            state = self.enabled
            count = self.blocked_frames
        return {"ok": True, "enabled": state, "blocked_frames": count}

    def check(self, titles: list[str] | None = None) -> PrivacyVerdict:
        """Inspect active/visible window titles. Pass explicit `titles` in tests to bypass Win32."""
        with self._lock:
            if not self.enabled:
                return PrivacyVerdict(blocked=False)
            custom = self._custom_res
        win_titles = titles if titles is not None else list_visible_app_titles()
        for raw_title in win_titles:
            t = str(raw_title or "").strip()
            if not t or t.lower() in _SKIP_TITLES:
                continue
            for cat, rx in DEFAULT_PRIVACY_RULES:
                if rx.search(t):
                    short = t[:48]
                    return PrivacyVerdict(
                        blocked=True,
                        reason=f"Sensitive window visible ({cat.replace('_', ' ')}): {short}",
                        category=cat,
                        matched_title=short,
                    )
            for rx in custom:
                if rx.search(t):
                    short = t[:48]
                    return PrivacyVerdict(
                        blocked=True,
                        reason=f"Matched custom privacy rule: {short}",
                        category="custom",
                        matched_title=short,
                    )
        return PrivacyVerdict(blocked=False)

    def record_block(self, verdict: PrivacyVerdict, alert_cooldown_s: float = 4.0) -> bool:
        """Count a blocked cloud frame; returns True if caller should emit a debounced toast/caption."""
        now = time.monotonic()
        with self._lock:
            self.blocked_frames += 1
            self.last_blocked_reason = verdict.reason
            self.last_blocked_category = verdict.category
            should_alert = (verdict.category != self._last_alert_cat) or ((now - self._last_alert_at) >= alert_cooldown_s)
            if should_alert:
                self._last_alert_at = now
                self._last_alert_cat = verdict.category
            return should_alert

    def reset_counts(self) -> None:
        with self._lock:
            self.blocked_frames = 0
            self.last_blocked_reason = ""
            self.last_blocked_category = ""
            self._last_alert_at = 0.0
            self._last_alert_cat = ""

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self.enabled,
                "blocked_frames": self.blocked_frames,
                "last_reason": self.last_blocked_reason,
                "last_category": self.last_blocked_category,
            }
