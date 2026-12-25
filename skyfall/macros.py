"""Deterministic zero-token local macro store and replay runner (secrets redacted)."""

from __future__ import annotations

import json
from pathlib import Path
import threading
import time
from typing import Any, Callable

from .safety import redact_secrets


DEFAULT_MACROS_PATH = Path(__file__).resolve().parent.parent / "skyfall_macros.json"

# Built-in everyday Windows & browser Flows seeded automatically for new users.
BUILTIN_FLOWS: dict[str, dict[str, Any]] = {
    "New Tab": {
        "description": "Open a new tab in your active browser.",
        "steps": [{"tool": "press_key", "args": {"chord": "ctrl+t"}}],
    },
    "Reopen Closed Tab": {
        "description": "Bring back the last browser tab you accidentally closed.",
        "steps": [{"tool": "press_key", "args": {"chord": "ctrl+shift+t"}}],
    },
    "Copy Page URL": {
        "description": "Copy the current web page link to your clipboard.",
        "steps": [
            {"tool": "press_key", "args": {"chord": "ctrl+l"}},
            {"tool": "wait", "args": {"seconds": 0.12}},
            {"tool": "press_key", "args": {"chord": "ctrl+c"}},
        ],
    },
    "Hard Refresh": {
        "description": "Reload the active page cleanly without old cache.",
        "steps": [{"tool": "press_key", "args": {"chord": "ctrl+shift+r"}}],
    },
    "Snap Window Left": {
        "description": "Move the active window to the left half of your screen.",
        "steps": [{"tool": "press_key", "args": {"chord": "win+left"}}],
    },
    "Snap Window Right": {
        "description": "Move the active window to the right half of your screen.",
        "steps": [{"tool": "press_key", "args": {"chord": "win+right"}}],
    },
    "Take Screenshot": {
        "description": "Open Windows Snipping Tool to capture any area.",
        "steps": [{"tool": "press_key", "args": {"chord": "win+shift+s"}}],
    },
    "Open File Explorer": {
        "description": "Open Windows File Explorer quickly.",
        "steps": [{"tool": "press_key", "args": {"chord": "win+e"}}],
    },
    "Switch Window": {
        "description": "Jump straight back to your previous app.",
        "steps": [{"tool": "press_key", "args": {"chord": "alt+tab"}}],
    },
    "Reset Zoom": {
        "description": "Reset browser or app zoom back to 100%.",
        "steps": [{"tool": "press_key", "args": {"chord": "ctrl+0"}}],
    },
}


class MacroStore:
    """Stores named local desktop/browser action sequences in JSON and replays safely."""

    def __init__(self, path: Path = DEFAULT_MACROS_PATH) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def _load(self) -> dict[str, dict[str, Any]]:
        if not self.path.is_file():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save(self, data: dict[str, dict[str, Any]]) -> None:
        self.path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def seed_builtin_flows(self) -> int:
        """Seed common built-in Flows when a user has no saved flows yet (respects deletions later)."""
        with self._lock:
            existing = self._load()
            if existing:
                return 0
            now = round(time.time(), 1)
            seeded = {
                name: {**cfg, "builtin": True, "updated_at": now}
                for name, cfg in BUILTIN_FLOWS.items()
            }
            self._save(seeded)
            return len(seeded)

    def save(self, name: str, steps: list[dict[str, Any]], description: str = "") -> dict[str, Any]:
        clean_name = redact_secrets(str(name).strip().lower())[:60]
        if not clean_name:
            return {"ok": False, "error": "Macro name is required."}
        if not isinstance(steps, list) or not steps:
            return {"ok": False, "error": "At least one macro step is required."}
        if len(steps) > 25:
            return {"ok": False, "error": "Max 25 steps per macro."}
        def _redact_deep(val: Any) -> Any:
            if isinstance(val, str):
                return redact_secrets(val)
            if isinstance(val, list):
                return [_redact_deep(x) for x in val[:25]]
            if isinstance(val, dict):
                return {str(k): _redact_deep(v) for k, v in val.items()}
            return val

        clean_steps = []
        for st in steps:
            if not isinstance(st, dict) or not st.get("tool"):
                continue
            tool = str(st["tool"]).strip()
            if tool in ("macro_run", "macro_save", "workflow_run", "batch_actions"):
                return {"ok": False, "error": "Recursive macro/workflow/batch calls are not allowed."}
            args = st.get("args") if isinstance(st.get("args"), dict) else {}
            safe_args = _redact_deep(args)
            clean_steps.append({"tool": tool, "args": safe_args})
        if not clean_steps:
            return {"ok": False, "error": "No valid macro steps supplied."}
        with self._lock:
            data = self._load()
            data[clean_name] = {
                "description": redact_secrets(str(description).strip())[:140],
                "steps": clean_steps,
                "updated_at": round(time.time(), 1),
            }
            self._save(data)
        return {"ok": True, "name": clean_name, "step_count": len(clean_steps)}

    def list_macros(self) -> dict[str, Any]:
        with self._lock:
            data = self._load()
        items = [
            {"name": k, "description": v.get("description", ""), "steps": len(v.get("steps") or [])}
            for k, v in sorted(data.items())
        ]
        return {"ok": True, "count": len(items), "macros": items}

    def get(self, name: str) -> dict[str, Any] | None:
        key = str(name).strip().lower()
        with self._lock:
            return self._load().get(key)

    def delete(self, name: str) -> dict[str, Any]:
        key = str(name).strip().lower()
        with self._lock:
            data = self._load()
            existed = key in data
            data.pop(key, None)
            self._save(data)
        return {"ok": True, "deleted": key, "existed": existed}

    def run(self, name: str, executor: Callable[[str, dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
        macro = self.get(name)
        if not macro:
            return {"ok": False, "error": f"Macro {name!r} not found."}
        t0 = time.perf_counter()
        results = []
        for st in macro.get("steps") or []:
            tool = str(st.get("tool", ""))
            args = st.get("args") or {}
            if tool == "wait":
                time.sleep(max(0.0, min(5.0, float(args.get("seconds", 0.2)))))
                results.append({"tool": "wait", "ok": True})
                continue
            res = executor(tool, args)
            results.append({"tool": tool, **res})
            if not res.get("ok", True):
                return {
                    "ok": False,
                    "name": name,
                    "completed": len(results) - 1,
                    "stopped_on": tool,
                    "error": res.get("error", ""),
                    "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                }
        return {
            "ok": True,
            "name": name,
            "completed": len(results),
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }
