"""Pluggable backend descriptors & optional local HTTP grounding adapter for Skyfall."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
import urllib.request

from dotenv import set_key

from .desktop import capture_screen_jpeg


ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def is_safe_endpoint_url(url: str, *, allow_remote_env: str = "") -> bool:
    """Allow loopback HTTP(S) endpoints by default; remote hosts require explicit opt-in env + HTTPS."""
    raw = str(url or "").strip()
    if not raw or any(ch in raw for ch in ("\r", "\n", "\x00")):
        return False
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not host:
        return False
    if host in _LOOPBACK_HOSTS:
        return True
    if allow_remote_env and os.getenv(allow_remote_env, "").strip() == "1" and parsed.scheme == "https":
        return True
    return False


def save_env_key(key: str, value: str) -> dict[str, Any]:
    """Persist a supported configuration key to local .env without echoing raw secrets."""
    allowed = {
        "GEMINI_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "NVIDIA_API_KEY",
        "OPENROUTER_API_KEY",
        "GROQ_API_KEY",
        "DEEPSEEK_API_KEY",
        "MISTRAL_API_KEY",
        "XAI_API_KEY",
        "TOGETHER_API_KEY",
        "FIREWORKS_API_KEY",
        "PERPLEXITY_API_KEY",
        "COHERE_API_KEY",
        "AZURE_OPENAI_API_KEY",
        "HUGGINGFACE_API_KEY",
        "REPLICATE_API_TOKEN",
        "CEREBRAS_API_KEY",
        "SAMBANOVA_API_KEY",
        "DASHSCOPE_API_KEY",
        "CUSTOM_API_KEY",
        "SKYFALL_GROUNDING_URL",
        "SKYFALL_OLLAMA_MODEL",
        "SKYFALL_OLLAMA_URL",
    }
    k = str(key).strip().upper()
    if k not in allowed:
        return {"ok": False, "error": f"Unsupported env key: {k}"}
    v = str(value).strip()
    if any(ch in v for ch in ("\r", "\n", "\x00")):
        return {"ok": False, "error": "Value contains invalid control characters."}
    if k == "SKYFALL_GROUNDING_URL" and v and not is_safe_endpoint_url(v, allow_remote_env="SKYFALL_ALLOW_REMOTE_GROUNDING"):
        return {"ok": False, "error": "Grounding URL must be loopback http(s)://127.0.0.1 or localhost (remote HTTPS requires SKYFALL_ALLOW_REMOTE_GROUNDING=1)."}
    if k == "SKYFALL_OLLAMA_URL" and v and not is_safe_endpoint_url(v, allow_remote_env="SKYFALL_ALLOW_REMOTE_OLLAMA"):
        return {"ok": False, "error": "Ollama URL must be loopback http(s)://127.0.0.1 or localhost (remote HTTPS requires SKYFALL_ALLOW_REMOTE_OLLAMA=1)."}
    ENV_PATH.touch(exist_ok=True)
    set_key(str(ENV_PATH), k, v)
    os.environ[k] = v
    return {"ok": True, "key": k, "set": bool(v)}


def list_backends() -> list[dict[str, Any]]:
    """Return honest live readiness descriptors for active and optional backends."""
    has_gemini = bool(os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"))
    has_openai = bool(os.getenv("OPENAI_API_KEY"))
    grounding_url = (os.getenv("SKYFALL_GROUNDING_URL") or "").strip()
    grounding_ok = False
    if is_safe_endpoint_url(grounding_url, allow_remote_env="SKYFALL_ALLOW_REMOTE_GROUNDING"):
        try:
            with _LOCAL_OPENER.open(grounding_url.rstrip("/") + "/health", timeout=0.5) as resp:
                grounding_ok = 200 <= resp.status < 300
        except Exception:
            grounding_ok = False
    return [
        {
            "id": "gemini_live",
            "name": "Gemini Live",
            "transport": "Cloud WebSocket (WSS v1alpha)",
            "active": True,
            "configured": has_gemini,
            "note": "Primary voice + vision brain running 67 non-blocking tools.",
        },
        {
            "id": "custom_grounding_http",
            "name": "Local Grounding Endpoint",
            "transport": "Optional HTTP (Tier 0)",
            "active": bool(grounding_url and grounding_ok),
            "configured": bool(grounding_url),
            "endpoint": grounding_url or "Not configured",
            "note": "Set SKYFALL_GROUNDING_URL (e.g. local UI-TARS / OmniParser server). Falls back to CDP -> UIA -> OCR automatically.",
        },
        {
            "id": "openai_realtime_webrtc",
            "name": "OpenAI Realtime (WebRTC)",
            "transport": "WebRTC Adapter (Optional)",
            "active": False,
            "configured": has_openai,
            "note": "Adapter slot ready. Requires OPENAI_API_KEY and a separate WebRTC client session; Gemini Live itself only supports WSS.",
        },
    ]


def query_custom_grounding(target_text: str, timeout_s: float = 2.5) -> dict[str, Any] | None:
    """Optional Tier-0 call to a user-hosted grounding HTTP server.

    Expects JSON response: {"ok": true, "x_norm": 0..1000, "y_norm": 0..1000, "label": "..."}.
    Returns None cleanly if SKYFALL_GROUNDING_URL is unset or unreachable.
    """
    url = (os.getenv("SKYFALL_GROUNDING_URL") or "").strip()
    if not is_safe_endpoint_url(url, allow_remote_env="SKYFALL_ALLOW_REMOTE_GROUNDING"):
        return None
    try:
        jpg_bytes, _bounds = capture_screen_jpeg(max_width=1280, quality=76)
        payload = json.dumps(
            {"query": target_text, "image_b64": base64.b64encode(jpg_bytes).decode("ascii")}
        ).encode("utf-8")
        req = urllib.request.Request(
            url.rstrip("/") + "/ground",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with _LOCAL_OPENER.open(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if data.get("ok") and "x_norm" in data and "y_norm" in data:
            return {
                "ok": True,
                "x_norm": float(data["x_norm"]),
                "y_norm": float(data["y_norm"]),
                "matched_text": str(data.get("label", target_text)),
            }
    except Exception:
        return None
    return None
