"""Dual-brain non-live planner & stuck-error diagnoser (keeps Gemini Live voice fast)."""

from __future__ import annotations

import json
import os
import re
from typing import Any
import urllib.request

from .safety import redact_secrets


DEFAULT_PLANNER_MODELS = ("gemini-2.5-flash", "gemini-2.0-flash")
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _call_ollama_fallback(prompt: str) -> tuple[str | None, str]:
    """Optional offline BYOM fallback using local Ollama (127.0.0.1:11434) when Gemini is unavailable."""
    from .backends import is_safe_endpoint_url
    model = (os.getenv("SKYFALL_OLLAMA_MODEL") or "").strip()
    base = (os.getenv("SKYFALL_OLLAMA_URL") or "http://127.0.0.1:11434").rstrip("/")
    if not is_safe_endpoint_url(base, allow_remote_env="SKYFALL_ALLOW_REMOTE_OLLAMA"):
        return None, "ollama:unsafe_url"
    try:
        if not model:
            with _LOCAL_OPENER.open(f"{base}/api/tags", timeout=0.4) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            models = [m.get("name") for m in (data.get("models") or []) if m.get("name")]
            if not models:
                return None, "ollama:no_models"
            model = str(models[0])
        body = json.dumps({"model": model, "prompt": prompt, "stream": False}).encode("utf-8")
        req = urllib.request.Request(f"{base}/api/generate", data=body, headers={"Content-Type": "application/json"})
        with _LOCAL_OPENER.open(req, timeout=20.0) as resp:
            out = json.loads(resp.read().decode("utf-8", errors="replace"))
        txt = str(out.get("response") or "").strip()
        return (txt, f"ollama:{model}") if txt else (None, "ollama:empty")
    except Exception:
        return None, "ollama:unavailable"


def _extract_json_block(text: str) -> dict[str, Any] | None:
    cleaned = text.strip()
    m = re.search(r"\{.*\}", cleaned, re.S)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _heuristic_plan(goal: str, context: str = "") -> dict[str, Any]:
    g = goal.strip()
    steps = [
        f"Inspect active window and current screen state for: {g[:60]}",
        "Locate target controls using smart_click or read_page_text",
        "Execute the required step and verify the visual change",
        "Record progress and ask user before any sensitive or final submit action",
    ]
    if "tab" in g.lower() or "url" in g.lower() or "http" in g.lower():
        steps = [
            "Open or focus the target browser window",
            "Use ctrl+l + paste_text or ctrl+t to navigate cleanly",
            "Verify page title and visible text with read_page_text",
        ]
    return {"ok": True, "mode": "heuristic_fallback", "goal": g, "steps": steps, "notes": context[:140]}


def _call_planner(prompt: str, api_key: str | None = None) -> tuple[str | None, str]:
    key = (api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
    if key:
        try:
            from google import genai
            client = genai.Client(api_key=key)
            last_err = ""
            for model in DEFAULT_PLANNER_MODELS:
                try:
                    resp = client.models.generate_content(model=model, contents=prompt)
                    txt = getattr(resp, "text", None) or ""
                    if txt.strip():
                        return txt.strip(), model
                except Exception as exc:
                    last_err = f"{model}: {type(exc).__name__}: {str(exc)[:100]}"
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {str(exc)[:100]}"
    else:
        last_err = "GEMINI_API_KEY missing"
    # BYOM local Ollama fallback if Gemini key is missing or rate-limited.
    oll_txt, oll_meta = _call_ollama_fallback(prompt)
    if oll_txt:
        return oll_txt, oll_meta
    return None, f"{last_err}; {oll_meta}"


def deep_plan(
    goal: str,
    context: str = "",
    completed_steps: list[str] | None = None,
    *,
    api_key: str | None = None,
) -> dict[str, Any]:
    """Generate a crisp numbered execution plan off the live voice loop."""
    safe_goal = redact_secrets(goal).strip()[:300]
    safe_ctx = redact_secrets(context).strip()[:1200]
    done = ", ".join(redact_secrets(s)[:80] for s in (completed_steps or [])[-8:]) or "none"
    if not safe_goal:
        return {"ok": False, "error": "goal is required."}
    prompt = (
        "You are a concise Windows desktop automation planner for Skyfall.\n"
        f"Goal: {safe_goal}\n"
        f"Already completed: {done}\n"
        f"Screen/context: {safe_ctx or 'unknown'}\n"
        "Return ONLY valid JSON: "
        '{"steps": ["step 1", "step 2", ...], "risk_notes": "short note"}. '
        "Max 8 concrete, safe steps. Never submit exams, quizzes, or enter passwords/payments."
    )
    raw, meta = _call_planner(prompt, api_key=api_key)
    if raw:
        parsed = _extract_json_block(raw)
        if parsed and isinstance(parsed.get("steps"), list):
            steps = [redact_secrets(str(s).strip())[:140] for s in parsed["steps"] if str(s).strip()][:8]
            if steps:
                return {
                    "ok": True,
                    "mode": meta,
                    "goal": safe_goal,
                    "steps": steps,
                    "risk_notes": redact_secrets(str(parsed.get("risk_notes", "")))[:180],
                }
    return _heuristic_plan(safe_goal, safe_ctx)


def diagnose_stuck(
    error: str,
    context: str = "",
    recent_tools: list[str] | None = None,
    *,
    api_key: str | None = None,
) -> dict[str, Any]:
    """Diagnose a repeated error or dead click and propose one concrete recovery strategy."""
    safe_err = redact_secrets(error).strip()[:300]
    safe_ctx = redact_secrets(context).strip()[:1000]
    tools = ", ".join(recent_tools[-6:]) if recent_tools else "none"
    prompt = (
        "You are debugging a Windows automation action for Skyfall.\n"
        f"Error: {safe_err}\n"
        f"Recent tools: {tools}\n"
        f"Context: {safe_ctx or 'none'}\n"
        "Return ONLY valid JSON: "
        '{"cause": "short cause", "recovery_tool": "smart_click|read_page_text|ocr_screen|activate_window|ask_user", "next_action": "short instruction"}.'
    )
    raw, meta = _call_planner(prompt, api_key=api_key)
    if raw:
        parsed = _extract_json_block(raw)
        if parsed and parsed.get("next_action"):
            return {
                "ok": True,
                "mode": meta,
                "cause": redact_secrets(str(parsed.get("cause", "")))[:180],
                "recovery_tool": str(parsed.get("recovery_tool", "read_page_text"))[:40],
                "next_action": redact_secrets(str(parsed.get("next_action", "")))[:200],
            }
    low = safe_err.lower()
    if "9222" in low or "cdp" in low:
        return {"ok": True, "mode": "heuristic_fallback", "cause": "Debug Chrome port 9222 is closed.", "recovery_tool": "smart_click", "next_action": "Switch to UIA/OCR via smart_click on the open browser window."}
    if "no_change" in low or "not found" in low:
        return {"ok": True, "mode": "heuristic_fallback", "cause": "Target label or bounds did not match.", "recovery_tool": "ocr_screen", "next_action": "Run ocr_screen or read_page_text to inspect exact visible text."}
    return {"ok": True, "mode": "heuristic_fallback", "cause": safe_err or "Action failed.", "recovery_tool": "read_page_text", "next_action": "Read the active window text and confirm the exact button or ask the user."}
