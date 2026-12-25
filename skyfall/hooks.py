"""ECC-inspired lifecycle hooks (PreToolUse, PostToolUse, SessionStart, SessionEnd) for Skyfall."""

from __future__ import annotations

import json
from pathlib import Path
import re
import threading
import time
from typing import Any

from .safety import ROOT_DIR, _safe_compile, redact_secrets


HOOKS_PATH = ROOT_DIR / "hooks.json"

DEFAULT_HOOKS: dict[str, Any] = {
    "enabled": True,
    "protected_paths": [
        ".env",
        "safety_rules.json",
        "task_rules.json",
        "voice_profile.npz",
        "package-lock.json",
        "poetry.lock",
        "uv.lock",
    ],
    "session_auto_recap": True,
    "post_failure_learn": True,
    "blocked_pre_tool_patterns": [
        r"\b(git\s+push\s+--force|git\s+reset\s+--hard)\b",
        r"\b(drop\s+table|truncate\s+table)\b",
    ],
}


class HookEngine:
    """Runs safe PreToolUse / PostToolUse / SessionStart / SessionEnd automation hooks."""

    def __init__(self, path: Path = HOOKS_PATH) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._cfg: dict[str, Any] = dict(DEFAULT_HOOKS)
        self._blocked_res: tuple[re.Pattern[str], ...] = ()
        self._mtime: float = 0.0
        self.reload(force=True)

    def reload(self, force: bool = False) -> None:
        with self._lock:
            cfg = dict(DEFAULT_HOOKS)
            if self.path.is_file():
                try:
                    mt = self.path.stat().st_mtime
                    if not force and mt == self._mtime:
                        return
                    loaded = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        cfg.update(loaded)
                    self._mtime = mt
                except Exception:
                    pass
            self._cfg = cfg
            pats = []
            for p in cfg.get("blocked_pre_tool_patterns", []):
                rx = _safe_compile(p)
                if rx is not None:
                    pats.append(rx)
            self._blocked_res = tuple(pats)

    def pre_tool_use(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """Return {'allow': True} or {'allow': False, 'reason': '...'} before executing a tool."""
        self.reload(force=False)
        with self._lock:
            if not self._cfg.get("enabled", True):
                return {"allow": True}
            protected = tuple(str(x).lower() for x in self._cfg.get("protected_paths", []))
            blocked_res = self._blocked_res
        blob = redact_secrets(json.dumps(args or {}, default=str))
        low_blob = blob.lower()
        # Block dangerous irreversible VCS / DB commands typed into shell/fields/browser.
        if tool in ("type_text", "paste_text", "type_in_ui_element", "browser_type", "launch_app", "paste_from_history"):
            for rx in blocked_res:
                if rx.search(blob):
                    return {"allow": False, "reason": f"Hook blocked destructive command pattern ({rx.pattern[:36]})."}
        # Prevent casual destructive edits to protected config / secret / lock files.
        if tool in ("type_text", "paste_text", "type_in_ui_element", "browser_type", "launch_app"):
            for pp in protected:
                if pp and pp in low_blob and any(v in low_blob for v in ("del ", "rm ", "remove-item", "set-content", "out-file", "mv ", "move-item", "overwrite", "unlink", "truncate")):
                    return {"allow": False, "reason": f"Hook protected critical file '{pp}' from destructive action."}
        return {"allow": True}

    def post_tool_use(
        self,
        tool: str,
        args: dict[str, Any],
        result: dict[str, Any],
        *,
        memory: Any | None = None,
        kg: Any | None = None,
        prev_failed_tool: str = "",
    ) -> dict[str, Any]:
        """Run continuous-learning post-action hooks (records recovery patterns cleanly)."""
        with self._lock:
            if not self._cfg.get("enabled", True) or not self._cfg.get("post_failure_learn", True):
                return {"hooked": False}
        if result.get("ok", True) and prev_failed_tool and prev_failed_tool != tool:
            if kg is not None:
                try:
                    kg.upsert_edge(prev_failed_tool, "fixed_by", tool, 1.0)
                except Exception:
                    pass
            if memory is not None:
                try:
                    memory.save(
                        f"fix:{prev_failed_tool}->{tool}",
                        f"Recovered from '{prev_failed_tool}' failure by using '{tool}'.",
                        tags="hook,learning,fix",
                    )
                except Exception:
                    pass
            return {"hooked": True, "learned_fix": f"{prev_failed_tool}->{tool}"}
        return {"hooked": False}

    def session_start(self, memory: Any | None = None, kg: Any | None = None) -> str:
        """Build a compact persisted context string on session start."""
        bits: list[str] = []
        if memory is not None:
            try:
                rec = memory.list_recent(4).get("results") or []
                if rec:
                    bits.append("Recent memory: " + "; ".join(f"{r['key']}" for r in rec))
            except Exception:
                pass
        if kg is not None:
            try:
                top = kg.summary_top(4)
                if top:
                    bits.append("Learned flows: " + "; ".join(top))
            except Exception:
                pass
        return ". ".join(bits)

    def session_end(
        self,
        *,
        goal: str,
        completed_steps: list[str],
        action_count: int,
        memory: Any | None = None,
    ) -> dict[str, Any]:
        """Persist a concise redacted recap into local SQLite memory on session exit."""
        with self._lock:
            if not self._cfg.get("enabled", True) or not self._cfg.get("session_auto_recap", True):
                return {"saved": False}
        if action_count <= 0 and not goal and not completed_steps:
            return {"saved": False}
        stamp = time.strftime("%Y-%m-%d %H:%M")
        done = ", ".join(redact_secrets(s)[:60] for s in completed_steps[-6:]) or "none"
        body = f"Goal: {redact_secrets(goal) or 'general session'} | Actions: {action_count} | Completed: {done}"
        if memory is not None:
            try:
                memory.save(f"recap:{stamp}", body, tags="session,recap,hook")
                return {"saved": True, "key": f"recap:{stamp}"}
            except Exception:
                return {"saved": False}
        return {"saved": False}
