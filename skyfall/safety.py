"""Configurable safety failsafes, HITL confirmation gate, rate limiter, and redacted audit log."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import queue
import re
import threading
import time
from typing import Any, Callable


from urllib.parse import urlparse


user32 = ctypes.windll.user32

ROOT_DIR = Path(__file__).resolve().parent.parent
RULES_PATH = ROOT_DIR / "safety_rules.json"

SECRET_RE = re.compile(
    r"(AQ\.[A-Za-z0-9_\-]{12,}"
    r"|AIza[0-9A-Za-z_\-]{20,}"
    r"|sk-[A-Za-z0-9_\-]{16,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|(?:AKIA|ASIA)[0-9A-Z]{16}"
    r"|nvapi-[A-Za-z0-9_\-]{16,}"
    r"|gsk_[A-Za-z0-9]{16,}"
    r"|hf_[A-Za-z0-9]{20,}"
    r"|r8_[A-Za-z0-9]{20,}"
    r"|ya29\.[A-Za-z0-9_\-]{16,}"
    r"|xox[baprs]-[A-Za-z0-9\-]{10,}"
    r"|(?:pk|rk)_live_[A-Za-z0-9]{16,}"
    r"|Bearer\s+[A-Za-z0-9_\-\.]{20,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----)"
)

_SHELL_META_RE = re.compile(r"[&|;^`<>%\r\n\x00]")
_UNSAFE_QUANT_RE = re.compile(r"\((?:[^()]|\([^()]*\))*[+*][^()]*\)[+*]")


def _safe_compile(pattern: str) -> re.Pattern[str] | None:
    s = str(pattern or "")
    if not s or len(s) > 250 or _UNSAFE_QUANT_RE.search(s):
        return None
    try:
        return re.compile(s, re.I)
    except re.error:
        return None

DEFAULT_DANGEROUS_PATTERNS = (
    r"\b(rm\s+-rf|del\s+/[sqf]|rmdir\s+/s|remove-item\s+.*-recurse)\b",
    r"\b(format\s+[a-z]:|diskpart|bcdedit|cipher\s+/w)\b",
    r"\b(shutdown|restart-computer|stop-computer)\b",
    r"\b(reg\s+delete|regedit|net\s+user|icacls\s+.*\/grant)\b",
    r"\b(powershell\s+-enc|invoke-expression|iex\s*\()\b",
)

_RISKY_UI_RE = re.compile(
    r"\b(delete|remove|terminate|destroy|uninstall|send|submit|purchase|buy\s+now|place\s+order|pay\s+now|checkout|publish|post\s+now|empty\s+trash|sign\s+out|log\s+out|format|wipe|reset\s+password|revoke|close\s+all)\b",
    re.I,
)

DEFAULT_RULES: dict[str, Any] = {
    "confirm_shell_launch": True,
    "confirm_app_launch": True,
    "confirm_browser_launch": True,
    "confirm_risky_actions": True,
    "confirm_calendar_actions": True,
    "shell_launch_tokens": ["cmd", "powershell", "wt", "terminal", "regedit"],
    "dangerous_patterns": list(DEFAULT_DANGEROUS_PATTERNS),
    "sensitive_input_patterns": [r"(password|passwd|cvv|card\s*number|credit\s*card|bank\s*pin|otp|2fa)"],
    "allowed_url_schemes": ["http://", "https://", "about:blank"],
    "hijack_threshold_px_logical": 140,
    "hijack_window_s": 1.5,
    "max_actions_per_sec": 10.0,
    "corner_failsafe_enabled": True,
    "double_esc_window_s": 0.6,
    "confirm_timeout_s": 25.0,
    "voice_lock_enabled": True,
    "voice_lock_threshold": 0.78,
    "dry_run": False,
    "verify_actions": True,
    "privacy_shield_enabled": True,
    "privacy_shield_patterns": [],
    "max_steps_per_task": 45,
    "max_session_minutes": 25,
    "max_no_change_streak": 4,
    "active_profile": "balanced",
    "profiles": {
        "strict": {
            "label": "Strict",
            "readonly": False,
            "confirm_shell_launch": True,
            "max_actions_per_sec": 6.0,
            "corner_failsafe_enabled": True,
            "voice_lock_enabled": True,
        },
        "balanced": {
            "label": "Balanced",
            "readonly": False,
            "confirm_shell_launch": True,
            "max_actions_per_sec": 10.0,
            "corner_failsafe_enabled": True,
            "voice_lock_enabled": True,
        },
        "readonly": {
            "label": "Guide Only",
            "readonly": True,
            "confirm_shell_launch": True,
            "max_actions_per_sec": 4.0,
            "corner_failsafe_enabled": True,
            "voice_lock_enabled": True,
        },
    },
}

POINTER_ACTIONS = frozenset({"click", "move", "drag", "scroll"})


def load_rules(path: Path = RULES_PATH) -> dict[str, Any]:
    """Load editable safety rules from safety_rules.json, falling back to safe defaults."""
    cfg = dict(DEFAULT_RULES)
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg.update(loaded)
        except Exception:
            pass
    return cfg


def redact_secrets(text: str) -> str:
    """Mask API keys or tokens before writing logs or showing notices."""
    return SECRET_RE.sub("[REDACTED_SECRET]", str(text))


@dataclass(frozen=True)
class SafetyVerdict:
    allowed: bool
    needs_confirmation: bool
    reason: str = ""


def _dpi_scale() -> float:
    try:
        return max(1.0, min(2.5, ctypes.windll.user32.GetDpiForSystem() / 96.0))
    except Exception:
        return 1.0


class SafetyGuard:
    """Enforces pause, revoke, corner killswitch, burst mouse-yield, rate limits, and HITL gates."""

    def __init__(
        self,
        *,
        rules: dict[str, Any] | None = None,
        hijack_threshold_px: int | None = None,
        hijack_window_s: float | None = None,
        max_actions_per_sec: float | None = None,
        audit_log_path: Path | None = None,
        confirm_callback: Callable[[str, str], bool] | None = None,
        task_rules: Any | None = None,
    ) -> None:
        self.rules = rules if rules is not None else load_rules()
        self.paused = False
        self.dry_run = bool(self.rules.get("dry_run", False))
        self.verify_actions = bool(self.rules.get("verify_actions", True))
        self.max_steps_per_task = max(1, int(self.rules.get("max_steps_per_task", 45)))
        self.max_session_minutes = max(1.0, float(self.rules.get("max_session_minutes", 25)))
        self.max_no_change_streak = max(1, int(self.rules.get("max_no_change_streak", 4)))
        self.task_rules = task_rules
        self.hijack_threshold_px = (
            hijack_threshold_px
            if hijack_threshold_px is not None
            else round(float(self.rules.get("hijack_threshold_px_logical", 140)) * _dpi_scale())
        )
        self.hijack_window_s = float(
            hijack_window_s if hijack_window_s is not None else self.rules.get("hijack_window_s", 1.5)
        )
        rate = float(
            max_actions_per_sec if max_actions_per_sec is not None else self.rules.get("max_actions_per_sec", 10.0)
        )
        self.min_action_interval = 1.0 / max(0.5, rate)
        self.corner_failsafe_enabled = bool(self.rules.get("corner_failsafe_enabled", True))
        self._last_action_at: float = 0.0
        self._expected_pos: tuple[int, int] | None = None
        self._expected_set_at: float = 0.0
        self._ignore_until: float = 0.0
        self._lock = threading.Lock()
        self.audit_log_path = audit_log_path or (ROOT_DIR / "skyfall_actions.log")
        self.confirm_callback = confirm_callback
        self._compile_patterns()
        self.active_profile: str = str(self.rules.get("active_profile", "balanced")).lower()
        self.readonly: bool = False
        if rules is None or "active_profile" in rules or "profiles" in rules:
            self._apply_profile_overrides(self.active_profile)
        self._log_q: queue.Queue[str] = queue.Queue()
        self._log_thread = threading.Thread(target=self._log_writer, daemon=True)
        self._log_thread.start()

    def profile_names(self) -> list[str]:
        profs = self.rules.get("profiles") or DEFAULT_RULES["profiles"]
        return list(profs.keys())

    def profile_label(self, name: str | None = None) -> str:
        profs = self.rules.get("profiles") or DEFAULT_RULES["profiles"]
        key = (name or self.active_profile).lower()
        return str((profs.get(key) or {}).get("label", key.title()))

    def _apply_profile_overrides(self, profile_name: str) -> None:
        profs = self.rules.get("profiles") or DEFAULT_RULES["profiles"]
        cfg = profs.get(profile_name.lower())
        if not isinstance(cfg, dict):
            self.active_profile = "balanced"
            cfg = profs.get("balanced") or {}
        else:
            self.active_profile = profile_name.lower()
        self.readonly = bool(cfg.get("readonly", False))
        if "confirm_shell_launch" in cfg:
            self._confirm_shell = bool(cfg["confirm_shell_launch"])
        if "max_actions_per_sec" in cfg:
            self.min_action_interval = 1.0 / max(0.5, float(cfg["max_actions_per_sec"]))
        if "corner_failsafe_enabled" in cfg:
            self.corner_failsafe_enabled = bool(cfg["corner_failsafe_enabled"])
        if "voice_lock_enabled" in cfg:
            self.rules["voice_lock_enabled"] = bool(cfg["voice_lock_enabled"])

    def set_profile(self, profile_name: str) -> dict[str, Any]:
        with self._lock:
            self._apply_profile_overrides(profile_name)
        self.log_event("PROFILE", f"Switched permission profile to {self.active_profile} (readonly={self.readonly})")
        return {"ok": True, "profile": self.active_profile, "label": self.profile_label(), "readonly": self.readonly}

    def _compile_patterns(self) -> None:
        self._dangerous_res = tuple(
            rx for p in self.rules.get("dangerous_patterns", DEFAULT_DANGEROUS_PATTERNS) if (rx := _safe_compile(p)) is not None
        )
        self._sensitive_res = tuple(
            rx for p in self.rules.get("sensitive_input_patterns", DEFAULT_RULES["sensitive_input_patterns"]) if (rx := _safe_compile(p)) is not None
        )
        self._shell_tokens = tuple(str(t).lower() for t in self.rules.get("shell_launch_tokens", []))
        self._allowed_schemes = tuple(str(s).lower() for s in self.rules.get("allowed_url_schemes", ["http://", "https://", "about:blank"]))
        self._confirm_shell = bool(self.rules.get("confirm_shell_launch", True))
        self._confirm_app = bool(self.rules.get("confirm_app_launch", True))
        self._confirm_browser_launch = bool(self.rules.get("confirm_browser_launch", True))
        self._confirm_risky = bool(self.rules.get("confirm_risky_actions", True))
        self._confirm_calendar = bool(self.rules.get("confirm_calendar_actions", True))

    def reload_rules(self, path: Path = RULES_PATH) -> None:
        with self._lock:
            self.rules = load_rules(path)
            self.hijack_threshold_px = round(float(self.rules.get("hijack_threshold_px_logical", 140)) * _dpi_scale())
            self.hijack_window_s = float(self.rules.get("hijack_window_s", 1.5))
            self.min_action_interval = 1.0 / max(0.5, float(self.rules.get("max_actions_per_sec", 10.0)))
            self.corner_failsafe_enabled = bool(self.rules.get("corner_failsafe_enabled", True))
            self.dry_run = bool(self.rules.get("dry_run", False))
            self.verify_actions = bool(self.rules.get("verify_actions", True))
            self.max_steps_per_task = max(1, int(self.rules.get("max_steps_per_task", 45)))
            self.max_session_minutes = max(1.0, float(self.rules.get("max_session_minutes", 25)))
            self.max_no_change_streak = max(1, int(self.rules.get("max_no_change_streak", 4)))
            self._compile_patterns()
            self._apply_profile_overrides(self.rules.get("active_profile", self.active_profile))
        if self.task_rules is not None:
            try:
                self.task_rules.reload(force=True)
            except Exception:
                pass
        self.log_event("RULES", "Reloaded safety_rules.json")

    def set_dry_run(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self.dry_run = bool(enabled)
            self.rules["dry_run"] = self.dry_run
        self.log_event("DRY_RUN", f"Dry-run mode set to {self.dry_run}")
        return {"ok": True, "dry_run": self.dry_run}

    @staticmethod
    def _foreground_title() -> str:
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

    def _log_writer(self) -> None:
        while True:
            line = self._log_q.get()
            try:
                with self.audit_log_path.open("a", encoding="utf-8") as fh:
                    fh.write(line)
            except Exception:
                pass
            finally:
                self._log_q.task_done()

    def flush_log(self, timeout_s: float = 0.5) -> None:
        done = threading.Event()

        def _wait() -> None:
            self._log_q.join()
            done.set()

        threading.Thread(target=_wait, daemon=True).start()
        done.wait(timeout=timeout_s)

    def pause(self, reason: str = "User paused AI control.") -> None:
        with self._lock:
            self.paused = True
        self.log_event("PAUSE", reason)

    def revoke(self, reason: str = "Revoked by double-Esc.") -> None:
        with self._lock:
            self.paused = True
            self._expected_pos = None
            self._expected_set_at = 0.0
        self.log_event("REVOKED", reason)

    def resume(self) -> None:
        with self._lock:
            self.paused = False
            self._expected_pos = None
            self._expected_set_at = 0.0
            self._ignore_until = time.monotonic() + 0.3
        self.log_event("RESUME", "AI control resumed by user.")

    def mark_ai_cursor(self, x: int, y: int) -> None:
        with self._lock:
            now = time.monotonic()
            self._expected_pos = (x, y)
            self._expected_set_at = now
            self._ignore_until = now + 0.25

    @staticmethod
    def get_cursor_pos() -> tuple[int, int]:
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y

    def log_event(self, kind: str, detail: str) -> None:
        ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self._log_q.put(f"{ts} [{kind}] {redact_secrets(detail)}\n")

    def evaluate_target(self, action: str, detail: str) -> SafetyVerdict:
        """Check whether an app launch, URL, calendar, or UI action requires confirmation."""
        if action == "browser_launch":
            if self._confirm_browser_launch:
                return SafetyVerdict(False, True, f"Allow opening a separate debug Chrome/Edge window ({detail[:45]})?")
            return SafetyVerdict(True, False)
        if action == "calendar_add":
            if self._confirm_calendar:
                return SafetyVerdict(False, True, f"Add calendar event: {detail[:70]}?")
            return SafetyVerdict(True, False)
        if action == "launch_app":
            raw = detail.strip()
            lower = raw.lower()
            if not lower:
                return SafetyVerdict(False, False, "Empty launch target.")
            if any(ch in raw for ch in ("\r", "\n", "\x00")):
                return SafetyVerdict(False, False, "Launch target contains invalid control characters.")
            if lower.startswith(("http://", "https://", "about:")):
                if _SHELL_META_RE.search(raw) or any(ch.isspace() or ch in ("'", '"') for ch in raw):
                    return SafetyVerdict(False, True, f"URL contains unsafe shell/control characters: {raw[:60]}")
                if lower == "about:blank":
                    return SafetyVerdict(True, False)
                if lower.startswith(("http://", "https://")):
                    parsed = urlparse(raw)
                    if parsed.scheme in ("http", "https") and parsed.netloc:
                        if self._confirm_app:
                            return SafetyVerdict(False, True, f"Open link in browser: {raw[:60]}?")
                        return SafetyVerdict(True, False)
                return SafetyVerdict(False, False, f"Malformed or disallowed URL: {raw[:60]}")
            for pat in self._dangerous_res:
                if pat.search(raw):
                    return SafetyVerdict(False, True, f"Potentially destructive command: {raw[:60]}")
            if _SHELL_META_RE.search(raw):
                return SafetyVerdict(False, True, f"Launch target contains shell operators: {raw[:60]}")
            if self._confirm_shell and any(tok in lower for tok in self._shell_tokens):
                return SafetyVerdict(False, True, f"Shell/admin launch requested: {raw[:60]}")
            if self._confirm_app:
                return SafetyVerdict(False, True, f"Open app '{raw[:60]}'?")
        elif action == "click":
            if self._confirm_risky and _RISKY_UI_RE.search(detail):
                return SafetyVerdict(False, True, f"Allow risky click action: {detail[:65]}?")
        elif action in ("type_text", "paste_text", "browser_type"):
            for pat in self._dangerous_res:
                if pat.search(detail):
                    return SafetyVerdict(False, True, "Text contains a potentially destructive command.")
            for pat in self._sensitive_res:
                if pat.search(detail):
                    return SafetyVerdict(False, True, "Text looks like sensitive credentials/payment data.")
        elif action == "browser_navigate":
            lower = detail.strip().lower()
            if not lower.startswith(self._allowed_schemes):
                return SafetyVerdict(False, False, f"Blocked non-HTTP URL scheme: {detail[:50]}")
        return SafetyVerdict(True, False)

    def check_allowed(self, action: str = "input", detail: str = "") -> None:
        """Verify AI is allowed to act now; raises RuntimeError if paused, hijacked, or denied."""
        with self._lock:
            if self.paused:
                raise RuntimeError("AI desktop control is paused by user.")
            if self.readonly:
                raise RuntimeError("Blocked by safety policy: Guide Only (read-only) profile is active.")
            cx, cy = self.get_cursor_pos()
            if self.corner_failsafe_enabled and cx <= 4 and cy <= 4:
                self.paused = True
                raise RuntimeError("Emergency top-left corner failsafe triggered; AI paused.")
            now = time.monotonic()
            if (
                action in POINTER_ACTIONS
                and self._expected_pos is not None
                and now > self._ignore_until
                and (now - self._expected_set_at) <= self.hijack_window_s
            ):
                ex, ey = self._expected_pos
                if math.hypot(cx - ex, cy - ey) > self.hijack_threshold_px:
                    self.paused = True
                    raise RuntimeError("User moved the mouse during action; AI paused.")
            wait = self.min_action_interval - (now - self._last_action_at)
            if wait > 0:
                time.sleep(min(wait, 0.5))
            self._last_action_at = time.monotonic()

        verdict = self.evaluate_target(action, detail)
        if verdict.allowed and self.task_rules is not None:
            fg = self._foreground_title()
            if fg.lower() not in ("skyfall", "skyfall orb"):
                _rule, rule_verdict = self.task_rules.evaluate(action, detail, window_title=fg)
                if not rule_verdict.allowed:
                    verdict = rule_verdict
        if not verdict.allowed:
            if verdict.needs_confirmation and self.confirm_callback:
                approved = bool(self.confirm_callback(action, verdict.reason))
                self.log_event("CONFIRM" if approved else "BLOCKED", f"{action}: {verdict.reason}")
                if not approved:
                    raise RuntimeError(f"Blocked by user safety confirmation: {verdict.reason}")
            else:
                self.log_event("BLOCKED", f"{action}: {verdict.reason}")
                raise RuntimeError(f"Blocked by safety policy: {verdict.reason}")
        else:
            self.log_event("ACTION", f"{action} {detail[:100]}")
