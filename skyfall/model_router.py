"""Task-aware smart model router (local zero-token vs fast Gemini/Ollama vs heavy delegation)."""

from __future__ import annotations

import os
from typing import Any

from .safety import redact_secrets

_SIMPLE_LOCAL_KWS = (
    "wait", "watch screen", "check downloads", "list windows", "copy", "paste",
    "new tab", "close tab", "screenshot", "ocr", "remind me", "task list",
)
_HEAVY_KWS = (
    "architect", "multi-file", "refactor", "security audit", "debug", "full stack",
    "website", "build app", "deploy", "migration", "benchmark", "reverse engineer",
)


def route_model(task: str, *, prefer_local: bool = False, has_gemini_key: bool | None = None) -> dict[str, Any]:
    """Recommend the fastest, lowest-cost, domain-appropriate execution route for any task."""
    clean = redact_secrets(str(task or "").strip())
    low = clean.lower()
    if has_gemini_key is None:
        has_gemini_key = bool((os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip())
    ollama_model = (os.getenv("SKYFALL_OLLAMA_MODEL") or "qwen2.5:3b").strip()
    heavy_model = (os.getenv("SKYFALL_HEAVY_MODEL") or "gemini-3.1-flash-lite").strip()
    fast_model = (os.getenv("SKYFALL_PLANNER_MODEL") or "gemini-3.5-flash-lite").strip()

    if any(k in low for k in _SIMPLE_LOCAL_KWS) and len(clean) <= 120 and not any(k in low for k in _HEAVY_KWS):
        return {
            "ok": True,
            "tier": "local_deterministic",
            "model": "none (0 cloud tokens)",
            "backend": "local_router",
            "reason": "Direct OS/watcher/file command — runs locally with zero LLM tokens.",
        }
    if prefer_local or not has_gemini_key:
        return {
            "ok": True,
            "tier": "local_ollama",
            "model": ollama_model,
            "backend": "ollama",
            "reason": "Local-only preference or missing Gemini key — routing to local Ollama model.",
        }
    if any(k in low for k in _HEAVY_KWS) or len(clean) > 260:
        return {
            "ok": True,
            "tier": "heavy",
            "model": heavy_model,
            "backend": "gemini_or_antigravity",
            "reason": "Complex engineering/design scope — use stronger planner or Antigravity delegation.",
        }
    return {
        "ok": True,
        "tier": "fast_cloud",
        "model": fast_model,
        "backend": "gemini",
        "reason": "Standard planning/summarization — fastest low-cost Gemini flash-lite route.",
    }
