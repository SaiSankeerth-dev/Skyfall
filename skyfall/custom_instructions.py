"""Domain-aware custom instructions & anti-AI-slop rules for Skyfall site/app generation."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

from .safety import redact_secrets

CONFIG_PATH = Path(__file__).with_name("custom_instructions.json")

_SLOP_BUZZWORDS = (
    "unrivaled",
    "military-grade",
    "elevate your",
    "next-gen",
    "revolutionize",
    "supercharge",
    "unlock the power",
    "seamless synergy",
    "cutting-edge",
    "game-changer",
    "atelier north",
    "nexus ai",
    "aura studio",
    "vortex labs",
)

_DEFAULT_FALLBACK_PROFILE: dict[str, Any] = {
    "domain": "desktop_utility",
    "label": "Precision Desktop Utility / Developer Tool",
    "theme_mood": "Warm off-white editorial surface with deep charcoal ink and one calm accent.",
    "palette": {
        "bg": "#F7F6F2",
        "surface": "#FFFFFF",
        "ink": "#161614",
        "muted": "#57554E",
        "accent": "#1D4ED8",
        "accent2": "#0F766E",
        "border": "rgba(22, 22, 20, 0.12)",
    },
    "fonts": {"display": "Space Grotesk", "body": "Inter"},
    "layout_style": "Clean top rule nav, asymmetric editorial hero, crisp spec strip, numbered capability index, real interactive inspector.",
    "interactive_logic": "Working domain-matched switcher and instant status feedback (no generic pricing tiers).",
}


def load_custom_instructions(path: Path | None = None) -> dict[str, Any]:
    """Load user-editable custom instructions safely from JSON."""
    p = path or CONFIG_PATH
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {
        "version": 1,
        "global_rules": [
            "Match theme, typography, layout, and interactive logic strictly to the subject.",
            "Avoid generic dark-neon AI gradients, gradient headline text, and hype buzzwords.",
            "Use plain, factual, human-sounding copy.",
        ],
        "anti_ai_slop_bans": list(_SLOP_BUZZWORDS),
        "domain_profiles": {"desktop_utility": _DEFAULT_FALLBACK_PROFILE},
        "user_overrides": [],
    }


def classify_domain_and_logic(prompt: str, *, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Route any prompt to the RIGHT theme, font pairing, layout style, and interactive logic."""
    data = cfg or load_custom_instructions()
    profiles: dict[str, Any] = data.get("domain_profiles") or {}
    low = redact_secrets(prompt or "").lower()

    # Respect explicit dark/light hints from the user without assuming dark neon.
    wants_dark = any(k in low for k in ("dark mode", "obsidian", "midnight", "black background", "neon"))
    wants_light = any(k in low for k in ("light mode", "light theme", "paper", "daylight", "editorial", "human-crafted", "not ai"))

    best_key = "creative_launch" if any(t in low for t in ("3d", "movie", "film", "avengers", "doom", "marvel", "game", "trailer", "poster", "music", "show")) else "desktop_utility"
    best_score = 0
    for key, prof in profiles.items():
        if not isinstance(prof, dict):
            continue
        kws = prof.get("keywords") or []
        score = sum(
            2 if (" " in str(k) and str(k).lower() in low)
            else (1 if (re.search(rf"\b{re.escape(str(k).lower())}\b", low) or (len(str(k)) >= 3 and str(k).lower() in low)) else 0)
            for k in kws
        )
        if score > best_score:
            best_score = score
            best_key = key

    chosen = dict(profiles.get(best_key) or _DEFAULT_FALLBACK_PROFILE)
    chosen["domain"] = best_key
    chosen["palette"] = dict(chosen.get("palette") or _DEFAULT_FALLBACK_PROFILE["palette"])
    chosen["fonts"] = dict(chosen.get("fonts") or _DEFAULT_FALLBACK_PROFILE["fonts"])

    # Honor explicit user polarity hint cleanly.
    if wants_light and best_key == "creative_launch":
        chosen["palette"] = {
            "bg": "#F6F4EF", "surface": "#FFFFFF", "ink": "#161614", "muted": "#57554E",
            "accent": "#9A3412", "accent2": "#1D4ED8", "border": "rgba(22,22,20,0.12)",
        }
        chosen["theme_mood"] = "Light editorial poster aesthetic requested by user — crisp ink, generous whitespace, zero neon."
    elif wants_dark and not wants_light and best_key != "creative_launch":
        chosen["palette"] = {
            "bg": "#111315", "surface": "#181B1F", "ink": "#F2F1EC", "muted": "#9CA3AF",
            "accent": "#60A5FA", "accent2": "#34D399", "border": "rgba(242,241,236,0.12)",
        }
        chosen["theme_mood"] = "Matte charcoal dark theme (requested by user) with subtle hairlines — no neon glow halos."

    chosen["polarity"] = "dark" if chosen["palette"].get("bg", "#F").lower().startswith(("#0", "#1", "#2")) else "light"
    return chosen


def extract_user_constraints(prompt: str) -> list[str]:
    """Pull explicit aesthetic/functional directives the user asked for so specialists never ignore them."""
    low = redact_secrets(prompt or "").lower()
    constraints: list[str] = []
    if any(k in low for k in ("light", "paper", "daylight", "white background", "clean")):
        constraints.append("User requested a LIGHT, clean, readable surface.")
    if any(k in low for k in ("dark", "charcoal", "obsidian", "midnight")):
        constraints.append("User requested a DARK surface (keep it matte and restrained unless neon is explicitly asked).")
    if any(k in low for k in ("minimal", "simple", "calm", "editorial", "human")):
        constraints.append("User requested MINIMAL/CALM human-crafted restraint — no decorative clutter, glowing shadows, or hype words.")
    if any(k in low for k in ("warm", "cream", "cozy", "coffee", "bakery", "linen")):
        constraints.append("User requested a WARM organic palette (cream/linen/espresso/terracotta tones).")
    if any(k in low for k in ("calculator", "estimator", "pricing")):
        constraints.append("Include a working calculator/estimator control with live calculated output.")
    if any(k in low for k in ("menu", "catalog", "filter")):
        constraints.append("Include working category filter tabs updating displayed items cleanly.")
    if any(k in low for k in ("install", "powershell", "cli", "command")):
        constraints.append("Include a readable, non-truncated copyable CLI/installer command strip.")
    return constraints


def format_instruction_block(prompt: str, *, profile: dict[str, Any] | None = None, cfg: dict[str, Any] | None = None) -> str:
    """Build a crisp custom-instruction directive block for Art Director / HTML / CSS / JS / Coder."""
    data = cfg or load_custom_instructions()
    prof = profile or classify_domain_and_logic(prompt, cfg=data)
    constraints = extract_user_constraints(prompt)
    rules = "\n".join(f"- {r}" for r in (data.get("global_rules") or [])[:7])
    bans = "\n".join(f"- AVOID: {b}" for b in (data.get("anti_ai_slop_bans") or [])[:6])
    overrides = "\n".join(f"- USER RULE: {u}" for u in (data.get("user_overrides") or [])[:6])
    locked = ("\nLocked explicit prompt constraints:\n" + "\n".join(f"- LOCKED: {c}" for c in constraints)) if constraints else ""
    return (
        f"Custom Skyfall Design & Logic Instructions (domain={prof['domain']} / {prof.get('label', '')}):\n"
        f"- Theme mood: {prof.get('theme_mood', '')}\n"
        f"- Target palette: {json.dumps(prof.get('palette', {}))}\n"
        f"- Target fonts: {json.dumps(prof.get('fonts', {}))}\n"
        f"- Layout architecture: {prof.get('layout_style', '')}\n"
        f"- Domain-matched interactive logic: {prof.get('interactive_logic', '')}\n"
        f"{rules}\n"
        f"{bans}\n"
        f"{overrides}{locked}"
    ).strip()


def detect_ai_slop(html_txt: str, css_txt: str, *, prompt: str = "") -> dict[str, Any]:
    """Mechanically flag generic AI-looking clichés in generated HTML/CSS."""
    low_h = (html_txt or "").lower()
    low_c = (css_txt or "").lower()
    low_p = (prompt or "").lower()
    allow_neon = any(k in low_p for k in ("neon", "cyberpunk", "vaporwave", "synthwave"))
    issues: list[str] = []

    for phrase in _SLOP_BUZZWORDS:
        if phrase in low_h:
            issues.append(f"buzzword:{phrase}")

    if not allow_neon:
        neon_hits = len(re.findall(r"#00f0ff|#00e5ff|#a855f7|#ec4899|rgba\(\s*0\s*,\s*240\s*,\s*255", low_c))
        if neon_hits >= 3:
            issues.append(f"neon_cyan_default({neon_hits})")

    if "-webkit-text-fill-color: transparent" in low_c or "-webkit-text-fill-color:transparent" in low_c:
        issues.append("gradient_headline_text")

    if not allow_neon and len(re.findall(r"drop-shadow\([^)]*rgba\([^)]*0\.2|box-shadow:[^;]*0 0 (?:2[5-9]|[3-9]\d)px", low_c)) >= 2:
        issues.append("excessive_glow_shadows")

    # Monospace used as global body font harms human editorial feel.
    if re.search(r"--font-body\s*:[^;]*(?:jetbrains mono|fira code|consolas|courier)", low_c):
        issues.append("monospace_body_prose")

    return {"ok": len(issues) == 0, "issues": issues}
