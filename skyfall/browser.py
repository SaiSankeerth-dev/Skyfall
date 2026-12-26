"""Lightweight Chrome DevTools Protocol (CDP) bridge with persistent WebSocket connection."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import threading
import time
from typing import Any
from urllib.parse import urlparse
import urllib.request

import websockets

from .safety import SafetyGuard, redact_secrets


DEFAULT_CDP_PORT = 9222
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _find_chrome_executable() -> str | None:
    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        str(Path(os.getenv("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    ]
    for path in candidates:
        if path and Path(path).is_file():
            return path
    return None


_TRAVERSE_JS = """
const __skyCollect = (sel, maxItems) => {
  const results = [];
  window.__skyfallMap = [];
  const visit = (root, ox, oy, depth) => {
    if (!root || depth > 5 || results.length >= maxItems) return;
    let els = [];
    try { els = Array.from(root.querySelectorAll(sel)); } catch (_) {}
    for (const el of els) {
      if (results.length >= maxItems) break;
      const r = el.getBoundingClientRect();
      if (r.width < 2 || r.height < 2) continue;
      const top = r.top + oy;
      const bottom = r.bottom + oy;
      if (bottom < 0 || top > window.innerHeight + 800) continue;
      const label = (el.innerText || el.value || el.getAttribute('aria-label') || el.getAttribute('title') || el.getAttribute('placeholder') || el.getAttribute('name') || '').trim().replace(/\\s+/g, ' ').slice(0, 90);
      if (!label && !['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName)) continue;
      const id = window.__skyfallMap.length;
      window.__skyfallMap.push({ el, ox, oy });
      try { el.setAttribute('data-skyfall-id', String(id)); } catch (_) {}
      results.push({
        id,
        tag: el.tagName.toLowerCase(),
        type: el.getAttribute('type') || undefined,
        text: label,
        cx: Math.round(r.left + ox + r.width / 2),
        cy: Math.round(r.top + oy + r.height / 2),
        in_iframe: depth > 0,
      });
    }
    let all = [];
    try { all = Array.from(root.querySelectorAll('*')); } catch (_) {}
    for (const node of all) {
      if (results.length >= maxItems) break;
      if (node.shadowRoot) {
        visit(node.shadowRoot, ox, oy, depth);
      }
      if (node.tagName === 'IFRAME' || node.tagName === 'FRAME') {
        try {
          if (node.contentDocument) {
            const fr = node.getBoundingClientRect();
            visit(node.contentDocument, ox + fr.left, oy + fr.top, depth + 1);
          }
        } catch (_) {}
      }
    }
  };
  visit(document, 0, 0, 0);
  return results;
};
const __skyResolve = (id) => {
  const entry = Array.isArray(window.__skyfallMap) ? window.__skyfallMap[id] : null;
  if (entry && entry.el && entry.el.isConnected) return entry;
  const fallback = document.querySelector(`[data-skyfall-id="${id}"]`);
  return fallback ? { el: fallback, ox: 0, oy: 0 } : null;
};
const __skyCenter = (entry) => {
  const el = entry.el;
  try { el.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' }); } catch (_) {}
  const r = el.getBoundingClientRect();
  let ox = 0, oy = 0;
  let win = el.ownerDocument?.defaultView;
  while (win && win !== window && win.frameElement) {
    const fr = win.frameElement.getBoundingClientRect();
    ox += fr.left;
    oy += fr.top;
    win = win.parent;
  }
  return { cx: Math.round(r.left + ox + r.width / 2), cy: Math.round(r.top + oy + r.height / 2), w: r.width, h: r.height };
};
"""


class BrowserCDPClient:
    """Instant DOM snapshot, click, type, and navigation over a persistent CDP WebSocket."""

    def __init__(self, port: int = DEFAULT_CDP_PORT, guard: SafetyGuard | None = None) -> None:
        self.port = port
        self.guard = guard or SafetyGuard()
        self._msg_id = 0
        self._ws_url: str | None = None
        self._ws: Any = None
        self._avail_cache: tuple[float, bool] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: threading.Thread | None = None
        self._tabs_cache: tuple[float, list[dict[str, Any]]] | None = None
        self._lock = threading.Lock()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._loop is None or self._loop.is_closed():
                loop = asyncio.new_event_loop()
                self._loop = loop
                self._loop_thread = threading.Thread(target=loop.run_forever, daemon=True)
                self._loop_thread.start()
            return self._loop

    def close(self) -> None:
        if self._loop and not self._loop.is_closed():
            if self._ws is not None:
                try:
                    asyncio.run_coroutine_threadsafe(self._ws.close(), self._loop).result(timeout=1.5)
                except Exception:
                    pass
            self._loop.call_soon_threadsafe(self._loop.stop)
        self._ws = None
        self._ws_url = None
        self._loop = None

    def is_available(self, timeout: float = 0.8, use_cache: bool = True) -> bool:
        now = time.monotonic()
        if use_cache and self._avail_cache is not None and now < self._avail_cache[0]:
            return self._avail_cache[1]
        # Fast TCP loopback probe (~1ms when closed vs ~350ms urllib timeout).
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=min(float(timeout), 0.08)):
                pass
        except OSError:
            self._avail_cache = (now + 2.5, False)
            return False
        ok = False
        try:
            with _LOCAL_OPENER.open(f"{self.base_url}/json/version", timeout=timeout) as resp:
                ok = resp.status == 200
        except Exception:
            ok = False
        self._avail_cache = (now + (1.0 if ok else 2.5), ok)
        return ok

    def launch_debug_browser(self, url: str = "about:blank", wait_s: float = 8.0) -> dict[str, Any]:
        self.guard.check_allowed("browser_launch", url)
        self.guard.check_allowed("browser_navigate", url)
        if self.is_available():
            return {"ok": True, "already_running": True, "port": self.port, "ready": True}
        exe = _find_chrome_executable()
        if not exe:
            return {"ok": False, "error": "Chrome or Edge executable not found."}
        profile_dir = Path(__file__).resolve().parent.parent / ".chrome-profile"
        profile_dir.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(
            [
                exe,
                f"--remote-debugging-port={self.port}",
                f"--user-data-dir={profile_dir}",
                "--no-first-run",
                "--no-default-browser-check",
                url,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._tabs_cache = None
        self._avail_cache = None
        deadline = time.monotonic() + max(0.0, float(wait_s))
        while time.monotonic() < deadline:
            if self.is_available(timeout=0.4, use_cache=False):
                return {"ok": True, "launched": exe, "port": self.port, "url": url, "ready": True}
            time.sleep(0.25)
        return {
            "ok": False,
            "error": f"Chrome launched but CDP port {self.port} did not respond within {wait_s:.0f}s.",
        }

    def list_tabs(self, force_refresh: bool = False) -> list[dict[str, Any]]:
        now = time.monotonic()
        if not force_refresh and self._tabs_cache and (now - self._tabs_cache[0]) < 1.5:
            return self._tabs_cache[1]
        if not self.is_available(timeout=1.0):
            raise RuntimeError(
                f"Debug Chrome (port {self.port}) is not ready yet. Call browser_launch first or use activate_window('Chrome') for your existing Chrome window."
            )
        with _LOCAL_OPENER.open(f"{self.base_url}/json/list", timeout=3.0) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        tabs: list[dict[str, Any]] = []
        for t in raw:
            if t.get("type") != "page":
                continue
            tabs.append(
                {
                    "index": len(tabs),
                    "id": t.get("id", ""),
                    "title": (t.get("title") or "")[:100],
                    "url": (t.get("url") or "")[:180],
                    "ws_url": t.get("webSocketDebuggerUrl", ""),
                }
            )
        self._tabs_cache = (now, tabs)
        return tabs

    def _get_tab(self, tab_index: int = 0) -> dict[str, Any]:
        tabs = self.list_tabs()
        if not tabs:
            raise RuntimeError("No browser page tabs open on CDP port.")
        tab = tabs[max(0, min(len(tabs) - 1, int(tab_index)))]
        if not tab["ws_url"]:
            raise RuntimeError("Selected tab has no webSocketDebuggerUrl.")
        return tab

    async def _send_cdp_async(self, ws_url: str, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        parsed = urlparse(str(ws_url or ""))
        if parsed.scheme != "ws" or (parsed.hostname or "").lower() not in _LOOPBACK_HOSTS:
            raise RuntimeError(f"Refusing non-loopback CDP WebSocket URL: {ws_url!r}")
        if self._ws is None or self._ws_url != ws_url or getattr(self._ws, "state", None) and self._ws.state.name != "OPEN":
            if self._ws is not None:
                try:
                    await self._ws.close()
                except Exception:
                    pass
            self._ws = await websockets.connect(ws_url, open_timeout=3, max_size=4 * 1024 * 1024)
            self._ws_url = ws_url

        self._msg_id += 1
        req_id = self._msg_id
        payload = {"id": req_id, "method": method, "params": params or {}}
        await self._ws.send(json.dumps(payload))
        while True:
            raw = await asyncio.wait_for(self._ws.recv(), timeout=5.0)
            msg = json.loads(raw)
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(str(msg["error"]))
                return msg.get("result", {})

    def _send_cdp(self, ws_url: str, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        loop = self._ensure_loop()
        try:
            return asyncio.run_coroutine_threadsafe(self._send_cdp_async(ws_url, method, params), loop).result(timeout=7.0)
        except Exception:
            # Drop stale socket once and retry cleanly
            self._ws = None
            self._ws_url = None
            return asyncio.run_coroutine_threadsafe(self._send_cdp_async(ws_url, method, params), loop).result(timeout=7.0)

    def _eval_js(self, tab_index: int, expression: str) -> Any:
        tab = self._get_tab(tab_index)
        result = self._send_cdp(
            tab["ws_url"],
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
        )
        if result.get("exceptionDetails"):
            raise RuntimeError(str(result["exceptionDetails"].get("text", "JS error")))
        return result.get("result", {}).get("value")

    def navigate(self, url: str, tab_index: int = 0) -> dict[str, Any]:
        raw = str(url or "").strip()
        if any(ch in raw for ch in ("\r", "\n", "\x00")):
            return {"ok": False, "error": "URL contains invalid control characters."}
        parsed = urlparse(raw)
        if raw.lower() != "about:blank" and (parsed.scheme not in ("http", "https") or not parsed.netloc):
            return {"ok": False, "error": f"Blocked invalid URL: {raw[:60]}"}
        self.guard.check_allowed("browser_navigate", raw)
        tab = self._get_tab(tab_index)
        self._tabs_cache = None
        self._send_cdp(tab["ws_url"], "Page.navigate", {"url": raw})
        return {"ok": True, "tab": tab_index, "url": raw}

    def _dispatch_trusted_click(self, ws_url: str, cx: float, cy: float) -> None:
        self._send_cdp(ws_url, "Input.dispatchMouseEvent", {"type": "mouseMoved", "x": cx, "y": cy, "button": "none"})
        time.sleep(0.03)
        self._send_cdp(ws_url, "Input.dispatchMouseEvent", {"type": "mousePressed", "x": cx, "y": cy, "button": "left", "clickCount": 1})
        time.sleep(0.045)
        self._send_cdp(ws_url, "Input.dispatchMouseEvent", {"type": "mouseReleased", "x": cx, "y": cy, "button": "left", "clickCount": 1})

    def snapshot(self, tab_index: int = 0, max_items: int = 90) -> dict[str, Any]:
        tab = self._get_tab(tab_index)
        js = f"""
        (() => {{
          {_TRAVERSE_JS}
          const sel = 'a,button,input,textarea,select,[role="button"],[role="link"],[role="tab"],[role="menuitem"],[contenteditable="true"]';
          const items = __skyCollect(sel, {int(max_items)});
          return {{ title: document.title, url: location.href, count: items.length, elements: items }};
        }})()
        """
        data = self._eval_js(tab_index, js)
        return {"ok": True, "tab": tab_index, "tab_title": tab["title"], **data}

    def click_element(self, element_id: int, tab_index: int = 0) -> dict[str, Any]:
        self.guard.check_allowed("browser_click", f"id={element_id}")
        tab = self._get_tab(tab_index)
        js = f"""
        (() => {{
          {_TRAVERSE_JS}
          const entry = __skyResolve({int(element_id)});
          if (!entry) return {{ ok: false, error: 'Element id not found; run browser_snapshot first or use browser_find_and_click.' }};
          const box = __skyCenter(entry);
          try {{ entry.el.focus(); }} catch (_) {{}}
          return {{
            ok: true,
            clicked: (entry.el.innerText || entry.el.value || entry.el.getAttribute('aria-label') || entry.el.tagName).trim().slice(0, 70),
            cx: box.cx, cy: box.cy, w: box.w, h: box.h,
          }};
        }})()
        """
        info = self._eval_js(tab_index, js)
        if not info.get("ok"):
            return info
        if info.get("w", 0) >= 1 and info.get("h", 0) >= 1:
            try:
                self._dispatch_trusted_click(tab["ws_url"], float(info["cx"]), float(info["cy"]))
                return {"ok": True, "clicked": info["clicked"], "method": "cdp_trusted_mouse", "coords": [info["cx"], info["cy"]]}
            except Exception:
                pass
        # Fallback JS click if viewport coordinates were not dispatchable.
        fb = self._eval_js(
            tab_index,
            f"(() => {{ {_TRAVERSE_JS} const e = __skyResolve({int(element_id)}); if (e) {{ e.el.click(); return true; }} return false; }})()",
        )
        return {"ok": bool(fb), "clicked": info["clicked"], "method": "js_click_fallback"}

    def find_and_click(self, text_query: str, tab_index: int = 0) -> dict[str, Any]:
        """Find a button, link, or tab by text across main DOM, Shadow DOM, and same-origin iframes and click it."""
        self.guard.check_allowed("browser_click", f"text={text_query}")
        tab = self._get_tab(tab_index)
        safe_q = json.dumps(text_query.strip().lower())
        js = f"""
        (() => {{
          {_TRAVERSE_JS}
          const q = {safe_q};
          const sel = 'a,button,input[type="submit"],input[type="button"],[role="button"],[role="link"],[role="tab"],[role="menuitem"]';
          const items = __skyCollect(sel, 250);
          let best = null, bestScore = 0;
          for (const it of items) {{
            const t = (it.text || '').toLowerCase();
            let s = 0;
            if (t === q) s = 100;
            else if (t.startsWith(q)) s = 85;
            else if (t.includes(q)) s = Math.max(55, 78 - Math.floor((t.length - q.length) / 4));
            if (s > bestScore) {{ bestScore = s; best = it; }}
          }}
          if (!best) return {{ ok: false, error: 'No matching clickable element found for query.', sample: items.slice(0, 15).map(i => i.text) }};
          const entry = __skyResolve(best.id);
          const box = __skyCenter(entry);
          try {{ entry.el.focus(); }} catch (_) {{}}
          return {{ ok: true, id: best.id, clicked: best.text, cx: box.cx, cy: box.cy, w: box.w, h: box.h, in_iframe: best.in_iframe }};
        }})()
        """
        info = self._eval_js(tab_index, js)
        if not info.get("ok"):
            return info
        try:
            self._dispatch_trusted_click(tab["ws_url"], float(info["cx"]), float(info["cy"]))
            return {"ok": True, "clicked": info["clicked"], "in_iframe": info["in_iframe"], "method": "cdp_trusted_mouse"}
        except Exception:
            self._eval_js(
                tab_index,
                f"(() => {{ {_TRAVERSE_JS} const e = __skyResolve({int(info['id'])}); if (e) e.el.click(); }})()",
            )
            return {"ok": True, "clicked": info["clicked"], "method": "js_click_fallback"}

    def scroll_page(self, direction: str = "down", amount: int = 500, tab_index: int = 0) -> dict[str, Any]:
        self.guard.check_allowed("scroll", f"cdp {direction} {amount}")
        tab = self._get_tab(tab_index)
        d = direction.lower()
        amt = max(50, min(2500, int(amount)))
        dx = -amt if d == "left" else (amt if d == "right" else 0)
        dy = -amt if d == "up" else (amt if d == "down" else 0)
        self._send_cdp(
            tab["ws_url"],
            "Input.dispatchMouseEvent",
            {"type": "mouseWheel", "x": 400, "y": 400, "deltaX": dx, "deltaY": dy},
        )
        return {"ok": True, "direction": d, "amount": amt}

    def read_text(self, tab_index: int = 0, max_chars: int = 4000) -> dict[str, Any]:
        limit = max(200, min(10000, int(max_chars)))
        js = f"""
        (() => {{
          const parts = [];
          const grab = (doc, depth) => {{
            if (!doc || depth > 4) return;
            try {{
              const txt = (doc.body?.innerText || '').trim();
              if (txt) parts.push(txt);
              for (const f of doc.querySelectorAll('iframe,frame')) {{
                try {{ if (f.contentDocument) grab(f.contentDocument, depth + 1); }} catch (_) {{}}
              }}
            }} catch (_) {{}}
          }};
          grab(document, 0);
          return {{ title: document.title, url: location.href, text: parts.join('\\n---\\n').slice(0, {limit}) }};
        }})()
        """
        data = self._eval_js(tab_index, js)
        safe_txt = redact_secrets(str(data.get("text", "")))
        return {"ok": True, "tab": tab_index, "chars": len(safe_txt), **data, "text": safe_txt}

    def type_element(
        self, element_id: int, text: str, press_enter: bool = False, tab_index: int = 0
    ) -> dict[str, Any]:
        self.guard.check_allowed("browser_type", text)
        tab = self._get_tab(tab_index)
        safe_text = json.dumps(text)
        enter_js = (
            """
            el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true }));
            el.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true }));
            if (el.form && el.form.requestSubmit) el.form.requestSubmit();
            """
            if press_enter
            else ""
        )
        js = f"""
        (() => {{
          {_TRAVERSE_JS}
          const entry = __skyResolve({int(element_id)});
          if (!entry) return {{ ok: false, error: 'Element id not found; run browser_snapshot first.' }};
          const el = entry.el;
          el.scrollIntoView({{ block: 'center', behavior: 'instant' }});
          el.focus();
          if (el.isContentEditable) {{
            el.innerText = {safe_text};
          }} else {{
            const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value')?.set;
            if (setter) setter.call(el, {safe_text});
            else el.value = {safe_text};
          }}
          el.dispatchEvent(new Event('input', {{ bubbles: true }}));
          el.dispatchEvent(new Event('change', {{ bubbles: true }}));
          {enter_js}
          return {{ ok: true, typed_chars: {len(text)}, press_enter: {'true' if press_enter else 'false'} }};
        }})()
        """
        res = self._eval_js(tab_index, js)
        if res.get("ok") and press_enter:
            try:
                self._send_cdp(tab["ws_url"], "Input.dispatchKeyEvent", {"type": "keyDown", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
                self._send_cdp(tab["ws_url"], "Input.dispatchKeyEvent", {"type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
            except Exception:
                pass
        return res
