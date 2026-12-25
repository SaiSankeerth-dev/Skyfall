"""Unified 3-tier UI element grounding router: CDP DOM -> Windows UIA -> Offline Windows OCR."""

from __future__ import annotations

import time
from typing import Any

from .backends import query_custom_grounding
from .browser import BrowserCDPClient
from .desktop import DesktopController
from .ocr import find_ocr_match, ocr_screen
from .verifier import capture_thumb, get_foreground_title, verify_change


def smart_click_target(
    target_text: str,
    desktop: DesktopController,
    browser: BrowserCDPClient,
    *,
    window_query: str = "",
    tab_index: int = 0,
    prefer_cdp: bool = True,
    preferred_tier: str = "",
    verify: bool = False,
    dry_run: bool = False,
    on_preview: Any | None = None,
    frame_tracker: Any | None = None,
    companion: Any | None = None,
) -> dict[str, Any]:
    """Locate and click a labeled UI control in one tool call using the fastest reliable tier.

    Supports preferred_tier ordering, optional dry-run target preview, and before/after
    visual verification that automatically falls through to the next tier on dead clicks.
    """
    q = str(target_text).strip()
    if not q:
        return {"ok": False, "error": "target_text is required."}
    # Always enforce guard check up front so Guide Only / Paused modes fail immediately.
    desktop.guard.check_allowed("click", f"smart:{q}")
    t0 = time.perf_counter()
    attempts: list[str] = []

    if dry_run:
        if on_preview is not None:
            ocr_res = ocr_screen(max_width=1440, max_lines=100)
            if ocr_res.get("ok"):
                hit = find_ocr_match(q, ocr_res.get("lines") or [])
                if hit:
                    cx, cy = hit["center_norm"]
                    on_preview(max(0, cx - 35), max(0, cy - 18), 70, 36, f"DRY-RUN: {q[:20]}")
                    return {
                        "ok": True,
                        "dry_run": True,
                        "tier": "ocr_preview",
                        "matched_text": hit["text"],
                        "center_norm": [cx, cy],
                        "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                    }
        return {
            "ok": True,
            "dry_run": True,
            "tier": "preview_only",
            "target_text": q,
            "note": "Dry-run active: click skipped.",
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }

    before_title = get_foreground_title() if verify else ""
    before_thumb = capture_thumb(frame_tracker=frame_tracker) if verify else None

    def _finish(res: dict[str, Any], tier: str) -> tuple[bool, dict[str, Any]]:
        out = {**res, "tier": tier, "attempts": attempts, "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}
        if not verify:
            return True, out
        ver = verify_change(before_thumb, before_title, settle_s=0.14, frame_tracker=frame_tracker)
        out.update(ver)
        if ver["verified"]:
            return True, out
        attempts.append(f"{tier}:no_change(diff={ver['diff_score']})")
        return False, out

    last_unverified: dict[str, Any] | None = None

    # Tier 0: Optional user-hosted local grounding HTTP endpoint (e.g. UI-TARS / OmniParser)
    g_hit = query_custom_grounding(q)
    if g_hit and g_hit.get("ok"):
        click_res = desktop.click(g_hit["x_norm"], g_hit["y_norm"], "left", 1)
        done, out = _finish({**click_res, "matched_text": g_hit.get("matched_text", q)}, "custom_http")
        if done:
            return out
        last_unverified = out

    pref = preferred_tier.strip().lower()
    if pref == "ocr":
        tier_order = ["ocr", "companion", "uia", "cdp"]
    elif pref == "uia":
        tier_order = ["uia", "companion", "cdp", "ocr"]
    else:
        tier_order = ["companion", "cdp", "uia", "ocr"]

    for tier in tier_order:
        if tier == "companion":
            if companion is None or not getattr(companion, "is_connected", lambda: False)():
                continue
            try:
                comp_res = companion.find_and_click(q, tab_index=tab_index)
                if comp_res.get("ok"):
                    done, out = _finish(comp_res, "companion")
                    if done:
                        return out
                    last_unverified = out
                else:
                    attempts.append("companion:miss")
            except Exception as exc:
                attempts.append(f"companion:err({str(exc)[:40]})")
        elif tier == "cdp":
            if not (prefer_cdp and browser.is_available(timeout=0.35)):
                continue
            try:
                cdp_res = browser.find_and_click(q, tab_index=tab_index)
                if cdp_res.get("ok"):
                    done, out = _finish(cdp_res, "cdp")
                    if done:
                        return out
                    last_unverified = out
                else:
                    attempts.append("cdp:miss")
            except Exception as exc:
                attempts.append(f"cdp:err({str(exc)[:40]})")
        elif tier == "uia":
            try:
                uia_res = desktop.click_ui_element(q, window_query=window_query)
                if uia_res.get("ok"):
                    done, out = _finish(uia_res, "uia")
                    if done:
                        return out
                    last_unverified = out
                else:
                    attempts.append("uia:miss")
            except Exception as exc:
                if "paused" in str(exc).lower() or "blocked" in str(exc).lower() or "guide only" in str(exc).lower():
                    return {"ok": False, "error": str(exc)}
                attempts.append(f"uia:err({str(exc)[:40]})")
        elif tier == "ocr":
            ocr_res = ocr_screen(max_width=1440, max_lines=100)
            if ocr_res.get("ok"):
                hit = find_ocr_match(q, ocr_res.get("lines") or [])
                if hit:
                    cx, cy = hit["center_norm"]
                    click_res = desktop.click(cx, cy, "left", 1)
                    done, out = _finish({**click_res, "matched_text": hit["text"], "center_norm": [cx, cy]}, "ocr")
                    if done:
                        return out
                    last_unverified = out
                else:
                    attempts.append("ocr:miss")
            else:
                attempts.append("ocr:err")

    if last_unverified is not None:
        return {
            **last_unverified,
            "ok": True,
            "warning": "Clicked target, but screen/title did not change after auto-fallback.",
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }

    return {
        "ok": False,
        "error": f"Could not find {q!r} via CDP, UIA, or OCR.",
        "attempts": attempts,
        "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
    }
