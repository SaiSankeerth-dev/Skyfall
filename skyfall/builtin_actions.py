"""Everyday zero-risk one-click built-in + user-added Windows & browser actions (SafetyGuard-gated)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .safety import ROOT_DIR


CUSTOM_ACTIONS_PATH = ROOT_DIR / "custom_actions.json"


BUILTIN_ACTIONS: tuple[dict[str, str], ...] = (
    {"id": "desktop", "label": "Desktop", "desc": "Show or hide desktop (Win+D)", "chord": "win+d"},
    {"id": "screenshot", "label": "Screenshot", "desc": "Open Snipping Tool (Win+Shift+S)", "chord": "win+shift+s"},
    {"id": "explorer", "label": "Files", "desc": "Open File Explorer (Win+E)", "chord": "win+e"},
    {"id": "settings", "label": "Settings", "desc": "Open Windows Settings (Win+I)", "chord": "win+i"},
    {"id": "task_mgr", "label": "Task Mgr", "desc": "Open Task Manager (Ctrl+Shift+Esc)", "chord": "ctrl+shift+esc"},
    {"id": "vol_mute", "label": "Mute Audio", "desc": "Toggle system audio mute", "chord": "volume_mute"},
    {"id": "vol_up", "label": "Vol +", "desc": "Raise system volume", "chord": "volume_up"},
    {"id": "vol_down", "label": "Vol -", "desc": "Lower system volume", "chord": "volume_down"},
    {"id": "play_pause", "label": "Play/Pause", "desc": "Toggle active media playback", "chord": "media_play_pause"},
    {"id": "win_clip", "label": "Clipboard", "desc": "Open Windows Clipboard History (Win+V)", "chord": "win+v"},
    {"id": "emoji", "label": "Emoji", "desc": "Open Windows Emoji Picker (Win+.)", "chord": "win+period"},
    {"id": "find", "label": "Find", "desc": "Find text on active page (Ctrl+F)", "chord": "ctrl+f"},
)

_BY_ID = {a["id"]: a for a in BUILTIN_ACTIONS}


def _load_custom(path: Path = CUSTOM_ACTIONS_PATH) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return [x for x in (data if isinstance(data, list) else []) if isinstance(x, dict) and x.get("label") and x.get("chord")]
    except Exception:
        return []


def _save_custom(items: list[dict[str, str]], path: Path = CUSTOM_ACTIONS_PATH) -> None:
    path.write_text(json.dumps(items, indent=2), encoding="utf-8")


def add_custom_action(label: str, chord: str, path: Path = CUSTOM_ACTIONS_PATH) -> dict[str, Any]:
    from .desktop import VK_MAP
    clean_label = str(label or "").strip()[:24]
    clean_chord = str(chord or "").strip().lower()[:40]
    if not clean_label or not clean_chord:
        return {"ok": False, "error": "Enter both a short name and shortcut (e.g. ctrl+shift+n)."}
    parts = [p.strip() for p in clean_chord.split("+") if p.strip()]
    if not parts or len(parts) > 4 or any(p not in VK_MAP for p in parts):
        return {"ok": False, "error": f"Invalid shortcut chord: {clean_chord!r}"}
    clean_chord = "+".join(parts)
    aid = "custom_" + "".join(ch if ch.isalnum() else "_" for ch in clean_label.lower()).strip("_")[:20]
    if not aid or aid == "custom_":
        return {"ok": False, "error": "Action name must contain letters or digits."}
    items = [x for x in _load_custom(path) if x.get("id") != aid]
    items.append({"id": aid, "label": clean_label, "chord": clean_chord, "desc": f"Custom shortcut ({clean_chord})"})
    _save_custom(items, path)
    return {"ok": True, "id": aid, "label": clean_label, "chord": clean_chord}


def list_builtin_actions(custom_path: Path = CUSTOM_ACTIONS_PATH) -> list[dict[str, str]]:
    out = [{"id": a["id"], "label": a["label"], "desc": a["desc"]} for a in BUILTIN_ACTIONS]
    for c in _load_custom(custom_path):
        out.append({"id": c["id"], "label": c["label"], "desc": c.get("desc", c["chord"])})
    return out


def run_builtin_action(action_id: str, desktop: Any, custom_path: Path = CUSTOM_ACTIONS_PATH) -> dict[str, Any]:
    key = str(action_id or "").strip().lower()
    spec = _BY_ID.get(key)
    if spec is None:
        spec = next((c for c in _load_custom(custom_path) if c.get("id") == key), None)
    if spec is None:
        return {"ok": False, "error": f"Unknown built-in action: {action_id!r}"}
    res = desktop.press_key(spec["chord"])
    return {**res, "id": key, "label": spec["label"]}
