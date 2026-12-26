"""Lightweight modular custom MCP client registry (JSON-RPC 2.0 over loopback/HTTPS HTTP)."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any
import urllib.request

from .backends import is_safe_endpoint_url
from .daily_planner import user_data_dir
from .injection_guard import scan_untrusted_text
from .safety import redact_secrets

_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,32}$")
_SAFE_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class MCPRegistry:
    """Stores per-Windows-user MCP server definitions and calls JSON-RPC 2.0 tools safely."""

    def __init__(self, path: Path | None = None, *, username: str | None = None) -> None:
        self.path = Path(path) if path else (user_data_dir(username) / "mcp_servers.json")

    def _load(self) -> dict[str, dict[str, Any]]:
        if not self.path.is_file():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("servers"), dict):
                return dict(raw["servers"])
        except Exception:
            pass
        return {}

    def _save(self, servers: dict[str, dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"servers": servers}, indent=2), encoding="utf-8")

    def list_servers(self) -> dict[str, Any]:
        servers = self._load()
        rows = [
            {"name": k, "url": v.get("url", ""), "enabled": bool(v.get("enabled", True)), "description": v.get("description", "")}
            for k, v in sorted(servers.items())
        ]
        return {"ok": True, "count": len(rows), "servers": rows, "config_path": str(self.path)}

    def add_server(self, name: str, url: str, description: str = "", *, enabled: bool = True) -> dict[str, Any]:
        clean_name = str(name or "").strip()
        clean_url = str(url or "").strip()
        if not _NAME_RE.match(clean_name):
            return {"ok": False, "error": "Server name must be 1-32 chars [a-zA-Z0-9_-]."}
        if not is_safe_endpoint_url(clean_url, allow_remote_env="SKYFALL_ALLOW_REMOTE_MCP"):
            return {"ok": False, "error": "Only loopback http://127.0.0.1 / localhost endpoints are allowed by default (set SKYFALL_ALLOW_REMOTE_MCP=1 for remote HTTPS)."}
        servers = self._load()
        servers[clean_name] = {
            "url": clean_url,
            "description": redact_secrets(str(description or "").strip())[:160],
            "enabled": bool(enabled),
        }
        self._save(servers)
        return {"ok": True, "name": clean_name, "url": clean_url, "enabled": bool(enabled)}

    def remove_server(self, name: str) -> dict[str, Any]:
        servers = self._load()
        if name not in servers:
            return {"ok": False, "error": f"Unknown MCP server: {name!r}"}
        servers.pop(name, None)
        self._save(servers)
        return {"ok": True, "removed": name}

    def _rpc(self, name: str, method: str, params: dict[str, Any] | None = None, *, timeout: float = 8.0) -> dict[str, Any]:
        servers = self._load()
        spec = servers.get(str(name or "").strip())
        if not spec:
            return {"ok": False, "error": f"Unknown MCP server: {name!r}. Register it in mcp_servers.json first."}
        if not spec.get("enabled", True):
            return {"ok": False, "error": f"MCP server {name!r} is disabled."}
        url = str(spec.get("url") or "").strip()
        if not is_safe_endpoint_url(url, allow_remote_env="SKYFALL_ALLOW_REMOTE_MCP"):
            return {"ok": False, "error": "Blocked unsafe MCP endpoint URL."}
        payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with _SAFE_OPENER.open(req, timeout=timeout) as resp:
                raw = resp.read(200_000).decode("utf-8", errors="replace")
            data = json.loads(raw)
        except Exception as exc:
            return {"ok": False, "error": redact_secrets(f"MCP RPC failed ({method}): {type(exc).__name__}: {str(exc)[:140]}")}
        if isinstance(data, dict) and data.get("error"):
            return {"ok": False, "error": redact_secrets(str(data["error"]))[:220]}
        result = data.get("result") if isinstance(data, dict) else data
        return {"ok": True, "result": result}

    def discover_tools(self, name: str) -> dict[str, Any]:
        res = self._rpc(name, "tools/list", {})
        if not res.get("ok"):
            return res
        raw_tools = (res.get("result") or {}).get("tools") or []
        tools = [
            {"name": str(t.get("name", "")), "description": redact_secrets(str(t.get("description", "")))[:160]}
            for t in raw_tools[:40]
            if isinstance(t, dict) and t.get("name")
        ]
        return {"ok": True, "server": name, "count": len(tools), "tools": tools}

    def call_tool(self, name: str, tool_name: str, arguments: dict[str, Any] | None = None, *, guard: Any | None = None) -> dict[str, Any]:
        clean_tool = str(tool_name or "").strip()
        if not clean_tool:
            return {"ok": False, "error": "tool_name is required."}
        if guard is not None:
            decision = guard.evaluate_target("mcp_call", f"{name}:{clean_tool}")
            if not decision.allowed:
                return {"ok": False, "blocked": True, "error": decision.reason}
        res = self._rpc(name, "tools/call", {"name": clean_tool, "arguments": dict(arguments or {})})
        if not res.get("ok"):
            return res
        txt = redact_secrets(json.dumps(res.get("result"), ensure_ascii=False))[:4000]
        inj = scan_untrusted_text(txt)
        out: dict[str, Any] = {"ok": True, "server": name, "tool": clean_tool, "output": txt}
        if inj.get("flagged"):
            out["security_warning"] = inj.get("warning") or "Potential prompt injection detected in MCP response."
        return out
