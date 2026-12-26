"""Local 127.0.0.1:9223 WebSocket bridge for the Skyfall Companion browser extension."""

from __future__ import annotations

import asyncio
import hmac
import json
from pathlib import Path
import secrets
import threading
from typing import Any
import uuid

from .injection_guard import scan_untrusted_text
from .safety import ROOT_DIR, SafetyGuard, redact_secrets


DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 9223
PAIRING_PATH = ROOT_DIR / "extension" / "pairing.json"


def _load_or_create_token(path: Path = PAIRING_PATH) -> str:
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            tok = str(data.get("token") or "").strip()
            if len(tok) >= 24:
                return tok
    except Exception:
        pass
    tok = secrets.token_urlsafe(32)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"token": tok}), encoding="utf-8")
    except Exception:
        pass
    return tok


def _is_allowed_origin(origin: str) -> bool:
    """Allow extension origins (or headerless authenticated local clients); block regular web pages."""
    o = (origin or "").strip().lower()
    if not o:
        return True
    return o.startswith(("chrome-extension://", "extension://", "moz-extension://"))


class CompanionBridge:
    """Runs a token-authenticated localhost WebSocket server for regular signed-in tabs."""

    def __init__(
        self,
        guard: SafetyGuard | None = None,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        token: str | None = None,
        require_auth: bool = True,
    ) -> None:
        self.guard = guard
        self.host = host
        self.port = int(port)
        self.require_auth = bool(require_auth)
        self.token = token if token is not None else (_load_or_create_token() if self.require_auth else "")
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ws: Any = None
        self._pending: dict[str, tuple[threading.Event, dict[str, Any]]] = {}
        self._lock = threading.Lock()
        self._stop_ev: asyncio.Event | None = None
        self._running = False
        self.last_error = ""

    def is_connected(self) -> bool:
        return self._ws is not None

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        loop, ev = self._loop, self._stop_ev
        if loop and not loop.is_closed() and ev is not None:
            try:
                loop.call_soon_threadsafe(ev.set)
            except RuntimeError:
                pass
        self._ws = None

    def _run_loop(self) -> None:
        try:
            asyncio.run(self._serve())
        except Exception as exc:
            self.last_error = str(exc)[:120]
        finally:
            self._running = False
            self._ws = None

    async def _serve(self) -> None:
        from websockets.asyncio.server import serve

        self._loop = asyncio.get_running_loop()
        self._stop_ev = asyncio.Event()

        async def _handler(ws: Any) -> None:
            origin = ""
            try:
                req = getattr(ws, "request", None)
                if req is not None and hasattr(req, "headers"):
                    origin = str(req.headers.get("Origin", ""))
            except Exception:
                origin = ""
            if not _is_allowed_origin(origin):
                await ws.close(code=1008, reason="Web origins forbidden")
                return
            authed = not self.require_auth
            if self.require_auth:
                try:
                    raw_hello = await asyncio.wait_for(ws.recv(), timeout=2.5)
                    hello = json.loads(raw_hello)
                    supplied = str(hello.get("token") or "")
                    if hello.get("hello") == "skyfall-companion" and self.token and hmac.compare_digest(supplied, self.token):
                        authed = True
                except Exception:
                    authed = False
                if not authed:
                    await ws.close(code=1008, reason="Authentication required")
                    return
            # Register authenticated socket without closing another unauthenticated probe.
            self._ws = ws
            try:
                async for raw in ws:
                    try:
                        data = json.loads(raw)
                    except Exception:
                        continue
                    req_id = data.get("id")
                    if req_id and req_id in self._pending:
                        ev, holder = self._pending[req_id]
                        holder["result"] = data.get("result") or {"ok": False, "error": "empty result"}
                        ev.set()
            finally:
                if self._ws is ws:
                    self._ws = None
                with self._lock:
                    for ev, holder in self._pending.values():
                        holder.setdefault("result", {"ok": False, "error": "Companion extension disconnected."})
                        ev.set()

        try:
            async with serve(_handler, self.host, self.port):
                await self._stop_ev.wait()
        except OSError as exc:
            self.last_error = str(exc)[:120]

    def call(self, cmd: str, args: dict[str, Any] | None = None, timeout_s: float = 4.0) -> dict[str, Any]:
        ws = self._ws
        loop = self._loop
        if ws is None or loop is None or loop.is_closed():
            return {"ok": False, "error": "Companion extension not connected."}
        req_id = uuid.uuid4().hex[:10]
        ev = threading.Event()
        holder: dict[str, Any] = {}
        with self._lock:
            self._pending[req_id] = (ev, holder)
        payload = json.dumps({"id": req_id, "cmd": cmd, "args": args or {}})
        try:
            asyncio.run_coroutine_threadsafe(ws.send(payload), loop)
        except Exception as exc:
            with self._lock:
                self._pending.pop(req_id, None)
            return {"ok": False, "error": str(exc)}
        ev.wait(timeout=timeout_s)
        with self._lock:
            self._pending.pop(req_id, None)
        return holder.get("result") or {"ok": False, "error": f"Companion '{cmd}' timed out."}

    def find_and_click(self, query: str, tab_index: int = 0) -> dict[str, Any]:
        if self.guard:
            self.guard.check_allowed("click", f"companion:{query}")
        return self.call("find_and_click", {"query": query, "tab_index": tab_index})

    def read_text(self, tab_index: int = 0, max_chars: int = 4000) -> dict[str, Any]:
        res = self.call("read_text", {"tab_index": tab_index, "max_chars": max_chars})
        if res.get("ok") and res.get("text"):
            text = redact_secrets(str(res["text"]))
            inj = scan_untrusted_text(text)
            res = {**res, "text": text}
            if inj["flagged"]:
                if self.guard:
                    self.guard.log_event("INJECTION", f"companion.read_text: {inj['matches']}")
                res["security_warning"] = inj["warning"]
                res["injection_matches"] = inj["matches"]
        return res

    def list_tabs(self) -> dict[str, Any]:
        return self.call("list_tabs", {})

    def navigate(self, url: str, tab_index: int = 0) -> dict[str, Any]:
        from urllib.parse import urlparse
        raw = str(url or "").strip()
        if any(ch in raw for ch in ("\r", "\n", "\x00")):
            return {"ok": False, "error": "URL contains invalid control characters."}
        parsed = urlparse(raw)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return {"ok": False, "error": f"Blocked invalid URL: {raw[:60]}"}
        if self.guard:
            self.guard.check_allowed("browser_navigate", raw)
        return self.call("navigate", {"url": raw, "tab_index": tab_index})

    def scroll(self, direction: str = "down", amount: int = 500, tab_index: int = 0) -> dict[str, Any]:
        if self.guard:
            self.guard.check_allowed("scroll", f"companion:{direction}")
        return self.call("scroll", {"direction": direction, "amount": amount, "tab_index": tab_index})

    def swarm_inspect(self, max_agents: int = 4, tab_index: int = 0) -> dict[str, Any]:
        res = self.call("swarm_inspect", {"max_agents": max_agents, "tab_index": tab_index}, timeout_s=5.0)
        if res.get("ok") and isinstance(res.get("findings"), list):
            clean = []
            for f in res["findings"]:
                txt = redact_secrets(str(f.get("text", "")))
                inj = scan_untrusted_text(txt)
                clean.append({**f, "text": txt, "flagged": bool(inj["flagged"])})
            res = {**res, "findings": clean}
        return res
