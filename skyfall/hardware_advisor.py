"""Local Windows hardware profiler recommending best cloud & offline Ollama models for the laptop."""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
from typing import Any


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def detect_hardware() -> dict[str, Any]:
    """Detect RAM (GB), logical CPU threads, GPU name, and GPU VRAM (GB) with zero third-party deps."""
    ram_gb = 0.0
    try:
        ms = _MEMORYSTATUSEX()
        ms.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
        ram_gb = round(ms.ullTotalPhys / (1024.0 ** 3), 1)
    except Exception:
        ram_gb = 0.0

    cores = int(os.cpu_count() or 1)
    gpu_name = "Unknown GPU"
    vram_gb = 0.0
    is_dedicated = False
    try:
        ps_cmd = (
            "Get-CimInstance Win32_VideoController | "
            "Select-Object Name,AdapterRAM | ConvertTo-Json -Compress"
        )
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            parsed = json.loads(proc.stdout.strip())
            gpus = parsed if isinstance(parsed, list) else [parsed]
            best_vram = -1
            for g in gpus:
                nm = str(g.get("Name") or "").strip()
                ar = int(g.get("AdapterRAM") or 0)
                if ar < 0:
                    ar = 0
                if nm and (ar > best_vram or gpu_name == "Unknown GPU"):
                    best_vram = ar
                    gpu_name = nm
                    vram_gb = round(ar / (1024.0 ** 3), 1)
            low = gpu_name.lower()
            is_dedicated = any(k in low for k in ("nvidia", "rtx", "gtx", "radeon rx"))
    except Exception:
        pass

    return {
        "ram_gb": ram_gb,
        "cpu_threads": cores,
        "gpu": gpu_name,
        "vram_gb": vram_gb,
        "dedicated_gpu": is_dedicated,
    }


def recommend_models(hw: dict[str, Any] | None = None) -> dict[str, Any]:
    """Recommend best Gemini Live model, offline Ollama model, and capture tier for a Windows laptop."""
    info = hw if hw is not None else detect_hardware()
    ram = float(info.get("ram_gb") or 0.0)
    cores = int(info.get("cpu_threads") or 1)
    vram = float(info.get("vram_gb") or 0.0)
    dedicated = bool(info.get("dedicated_gpu", False))

    if dedicated and vram >= 10.0 and ram >= 24.0:
        tier = "high"
        ollama = "qwen2.5:14b"
        ollama_fast = "qwen2.5:7b"
        cap = "960x600 @ q60 (DXGI fast)"
        reason = f"Dedicated {vram:.0f} GB VRAM + {ram:.0f} GB RAM handles 14B local planning comfortably."
    elif ram >= 24.0 and cores >= 8:
        tier = "upper_mid"
        ollama = "qwen2.5:7b"
        ollama_fast = "qwen2.5:3b"
        cap = "960x600 @ q58 (DXGI fast)"
        reason = f"{ram:.0f} GB RAM + {cores} threads runs 7B local planning smoothly (3B for fastest reply)."
    elif ram >= 14.0:
        tier = "mid"
        ollama = "qwen2.5:3b"
        ollama_fast = "llama3.2:1b"
        cap = "960x600 @ q55 (DXGI balanced)"
        reason = f"{ram:.0f} GB RAM fits 3B local models without crowding Chrome/Windows."
    elif ram >= 8.0:
        tier = "light"
        ollama = "llama3.2:1b"
        ollama_fast = "llama3.2:1b"
        cap = "800x500 @ q50 (lightweight)"
        reason = f"{ram:.0f} GB RAM works best with cloud Gemini Live + 1B local fallback."
    else:
        tier = "cloud_only"
        ollama = "none (use cloud Gemini)"
        ollama_fast = "none"
        cap = "640x400 @ q48 (ultra-light)"
        reason = "Under 8 GB RAM — skip local Ollama models and stay on cloud Gemini Live."

    gemini_live = "gemini-3.8-live"
    gemini_planner = "gemini-3.5-flash-lite"
    pull_cmd = f"ollama pull {ollama}" if not ollama.startswith("none") else ""
    return {
        "ok": True,
        "tier": tier,
        "hardware": info,
        "recommended_live_model": gemini_live,
        "recommended_thinking_model": "gemini-3.8-live-extended-thinking",
        "recommended_planner_model": gemini_planner,
        "recommended_ollama_model": ollama,
        "recommended_ollama_fast": ollama_fast,
        "ollama_pull_cmd": pull_cmd,
        "capture_profile": cap,
        "reason": reason,
    }
