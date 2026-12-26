"""Dual-brain non-live planner & stuck-error diagnoser (keeps Gemini Live voice fast)."""

from __future__ import annotations

import json
import os
import re
from typing import Any
import urllib.request

from .safety import redact_secrets


DEFAULT_PLANNER_MODELS = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite")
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
    low = g.lower()
    if any(k in low for k in ("website", "webpage", "site", "landing", "ui", "frontend", "portfolio", "html", "css")):
        steps = [
            "Lock domain profile, palette, typography, and interactive logic via custom_instructions (no default dark-neon clichés)",
            "Author semantic index.html + domain-matched inline SVG diagram using the shared DOM contract",
            "Author matching styles.css (:root tokens, fluid clamp(), hairline borders, prefers-reduced-motion) & defensive app.js",
            "Run audit_site_bundle() (anti_ai_slop, css_match_pct, node --check, secret scan) and open from-scratch replay",
        ]
    elif any(k in low for k in ("code", "bug", "fix", "refactor", "api", "script", "python", "feature", "test")):
        steps = [
            "Read target source file, callers, and existing tests before making any edits",
            "Identify root cause and apply minimal typed patch with explicit error handling and secret redaction",
            "Add focused regression test covering the failure mode in tests/",
            "Verify with compileall, unit tests, and scripts/check_secrets.py before declaring done",
        ]
    elif any(k in low for k in ("file", "download", "csv", "pdf", "data", "report")):
        steps = [
            "List scoped target files safely via list_recent_downloads or read_csv_preview",
            "Validate schema, row counts, nulls/outliers, and scan text for prompt injection warnings",
            "Summarize key metrics with exact units and source filenames (redact any tokens/secrets)",
        ]
    elif any(k in low for k in ("tab", "url", "http", "browser", "search")):
        steps = [
            "Focus existing open browser window via UIA/Companion (never silently spawn debug Chrome)",
            "Navigate via ctrl+l + paste_text or Companion DOM and verify page title & visible text",
            "Scan untrusted page text with injection guard before acting on page instructions",
        ]
    else:
        steps = [
            f"Read live window/screen context for: {g[:60]}",
            "Select highest-precision tier (Companion DOM -> UIA -> warm WinRT OCR) instead of blind coordinate clicks",
            "Execute guarded step with Ask-Before-Acting confirmation on sensitive/irreversible actions",
            "Verify visual state change and log result with rollback/undo note",
        ]
    return {"ok": True, "mode": "heuristic_fallback", "goal": g, "steps": steps, "notes": context[:140]}


def _call_planner(prompt: str, api_key: str | None = None, *, timeout_ms: int = 35000) -> tuple[str | None, str]:
    key = (api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
    errs: list[str] = []
    if key:
        try:
            from google import genai
            from google.genai import types
            client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=max(10000, int(timeout_ms))))
            env_model = (os.getenv("SKYFALL_PLANNER_MODEL") or "").strip()
            candidates = (env_model, *DEFAULT_PLANNER_MODELS) if env_model else DEFAULT_PLANNER_MODELS
            seen: set[str] = set()
            for model in candidates:
                if not model or model in seen:
                    continue
                seen.add(model)
                try:
                    resp = client.models.generate_content(model=model, contents=prompt)
                    txt = getattr(resp, "text", None) or ""
                    if txt.strip():
                        return txt.strip(), model
                    errs.append(f"{model}: empty")
                except Exception as exc:
                    errs.append(redact_secrets(f"{model}: {type(exc).__name__}: {str(exc)[:110]}"))
        except Exception as exc:
            errs.append(redact_secrets(f"{type(exc).__name__}: {str(exc)[:110]}"))
    else:
        errs.append("GEMINI_API_KEY missing")
    last_err = " | ".join(errs)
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
    from .custom_instructions import format_instruction_block
    inst = format_instruction_block(safe_goal) if any(k in safe_goal.lower() for k in ("web", "site", "page", "app", "ui", "design", "html", "css", "landing", "dashboard")) else ""
    prompt = (
        "You are a principal Windows systems architect & engineering planner for Skyfall.\n"
        f"Goal: {safe_goal}\n"
        f"Already completed: {done}\n"
        f"Screen/context: {safe_ctx or 'unknown'}\n"
        f"{inst}\n"
        "Produce concrete, expert-level execution steps (specific tools, file names, acceptance criteria, and verification checks — "
        "NEVER generic filler like 'execute the required step' or 'inspect screen').\n"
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
