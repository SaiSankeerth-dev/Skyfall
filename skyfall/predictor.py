"""Context-aware local intent predictor combining active window context and KnowledgeGraph history."""

from __future__ import annotations

from typing import Any

from .knowledge_graph import KnowledgeGraph


BROWSER_TOKENS = ("chrome", "firefox", "edge", "brave", "opera")
EDITOR_TOKENS = ("visual studio code", "vscode", "code", "cursor", "notepad")


def predict_suggestions(
    active_window: str,
    kg: KnowledgeGraph | None = None,
    last_tool: str = "",
    limit: int = 4,
) -> list[dict[str, str]]:
    """Return 1..limit instant one-click quick actions relevant to the current window and workflow graph."""
    win = (active_window or "").lower()
    suggestions: list[dict[str, str]] = []
    seen: set[str] = set()

    def _add(label: str, command: str) -> None:
        key = command.strip().lower()
        if key not in seen and len(suggestions) < limit:
            seen.add(key)
            suggestions.append({"label": label, "command": command})

    # 1. Learned next steps from the local SQLite Knowledge Graph (highest signal).
    if kg is not None and last_tool:
        for item in kg.suggest_next(last_tool, limit=2):
            act = str(item.get("action", "")).replace("_", " ").strip()
            if act and act not in ("wait seconds", "kg query"):
                _add(f"Next: {act[:18]}", act)

    # 2. Active-window contextual defaults (fast local actions, zero cloud wait).
    if any(tok in win for tok in BROWSER_TOKENS):
        _add("New Tab", "new tab")
        _add("Incognito", "incognito")
        _add("Next Tab", "next tab")
        _add("Scroll Down", "scroll down")
    elif any(tok in win for tok in EDITOR_TOKENS):
        _add("Scroll Down", "scroll down")
        _add("Scroll Up", "scroll up")
    else:
        _add("New Tab", "new tab")
        _add("Scroll Down", "scroll down")

    _add("Refresh", "refresh")
    return suggestions[:limit]
