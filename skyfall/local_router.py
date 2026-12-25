"""Zero-cloud-latency local fast-path router for deterministic Skyfall commands."""

from __future__ import annotations

import re
import time
from typing import Any
from urllib.parse import quote_plus

from .desktop import DesktopController


_URL_RE = re.compile(r"^(?:go\s+to|open|navigate\s+to)\s+(https?://\S+)$", re.I)
_SEARCH_RE = re.compile(r"^(?:search(?:\s+for)?|google(?:\s+for)?|web\s+search(?:\s+for)?)\s+(.+)$", re.I)
_CLICK_RE = re.compile(r"^click(?:\s+on)?\s+[\"']?(.+?)[\"']?$", re.I)
_BROWSER_TOKENS = ("chrome", "edge", "firefox", "brave", "opera")


def google_web_search_url(query: str) -> str:
    """Return Google's traditional Web results URL (udm=14) to bypass AI Overview/AI Mode."""
    return f"https://www.google.com/search?q={quote_plus(query.strip())}&udm=14"


def _is_browser_active(desktop: DesktopController) -> bool:
    for win in desktop.list_windows():
        if win.get("focused") and any(tok in win.get("title", "").lower() for tok in _BROWSER_TOKENS):
            return True
    return False


def _is_firefox_active(desktop: DesktopController) -> bool:
    for win in desktop.list_windows():
        if win.get("focused") and "firefox" in win.get("title", "").lower():
            return True
    return False


def try_local_command(text: str, desktop: DesktopController) -> dict[str, Any] | None:
    """Execute simple deterministic commands locally in milliseconds, bypassing cloud lag.

    Returns a result dict if handled locally (with `handled=True`), or None to fall through
    to the live AI session. All mutating actions remain gated by desktop.guard.
    """
    raw = text.strip()
    if not raw or len(raw) > 220:
        return None
    low = re.sub(r"[.!?\s]+$", "", raw.lower()).strip()
    t0 = time.perf_counter()

    def _done(action: str, res: dict[str, Any]) -> dict[str, Any]:
        ms = round((time.perf_counter() - t0) * 1000, 1)
        return {"handled": True, "action": action, "latency_ms": ms, **res}

    try:
        # 1. Instant browser shortcuts (works in Chrome, Edge, and Firefox)
        if low in ("new tab", "open new tab", "open a new tab"):
            return _done("ctrl+t", desktop.press_key("ctrl+t"))
        if low in ("close tab", "close this tab"):
            return _done("ctrl+w", desktop.press_key("ctrl+w"))
        if low in ("next tab", "switch tab"):
            return _done("ctrl+tab", desktop.press_key("ctrl+tab"))
        if low in ("prev tab", "previous tab"):
            return _done("ctrl+shift+tab", desktop.press_key("ctrl+shift+tab"))
        if low in ("refresh", "reload", "refresh page", "reload page"):
            return _done("ctrl+r", desktop.press_key("ctrl+r"))
        if low in ("back", "go back"):
            return _done("alt+left", desktop.press_key("alt+left"))
        if low in ("forward", "go forward"):
            return _done("alt+right", desktop.press_key("alt+right"))
        if low in (
            "incognito", "open incognito", "new incognito", "new incognito window",
            "open incognito window", "open incognito browser", "private window",
            "open private window", "new private window",
        ):
            chord = "ctrl+shift+p" if ("private" in low or _is_firefox_active(desktop)) else "ctrl+shift+n"
            return _done(chord, desktop.press_key(chord))
        if low in ("scroll down", "page down"):
            return _done("scroll down", desktop.scroll(500, 500, "down", 5))
        if low in ("scroll up", "page up"):
            return _done("scroll up", desktop.scroll(500, 500, "up", 5))

        # 2. Direct URL navigation in the active tab (no duplicate launch_app!)
        m_url = _URL_RE.match(raw)
        if m_url:
            url = m_url.group(1)
            desktop.guard.check_allowed("browser_navigate", url)
            desktop.press_key("ctrl+l")
            time.sleep(0.05)
            res = desktop.paste_text(url, press_enter=True)
            return _done(f"open {url[:45]}", res)

        # 3. Direct Google Web search (&udm=14 bypasses AI Mode/Overviews in browsers), else UIA Search box
        m_search = _SEARCH_RE.match(raw)
        if m_search:
            query = m_search.group(1).strip()
            if query:
                if _is_browser_active(desktop):
                    search_url = google_web_search_url(query)
                    desktop.guard.check_allowed("browser_navigate", search_url)
                    desktop.press_key("ctrl+l")
                    time.sleep(0.05)
                    res = desktop.paste_text(search_url, press_enter=True)
                    return _done(f"google web '{query[:30]}'", {**res, "url": search_url})
                res = desktop.type_in_ui_element("Search", query, press_enter=True)
                if res.get("ok"):
                    return _done(f"search '{query[:30]}'", res)
                return None

        # 4. Direct labeled button/link click (fall back to AI if not present)
        m_click = _CLICK_RE.match(raw)
        if m_click:
            target = m_click.group(1).strip()
            # Keep ambiguous multi-clause commands on the LLM.
            if target and len(target) <= 48 and " and " not in target.lower() and " then " not in target.lower():
                res = desktop.click_ui_element(target)
                if res.get("ok"):
                    return _done(f"click '{target}'", res)
                return None
    except Exception as exc:
        return _done("blocked", {"ok": False, "error": str(exc)})
    return None
