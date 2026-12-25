"""Antigravity bridge using the documented ConversationService Connect HTTP+JSON API.

Reads ANTIGRAVITY_LS_ADDRESS and ANTIGRAVITY_CSRF_TOKEN from the environment (or .env).
When launched standalone without those variables, queues tasks into a local outbox folder
so Antigravity can pick them up safely without probing undocumented ports.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from typing import Any
import urllib.error
from urllib.parse import urlparse
import urllib.request
import uuid


BRIDGE_DIR = Path(__file__).resolve().parent.parent / "bridge"
_TASK_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_ALLOWED_INBOX_TYPES = frozenset({"notice", "title", "highlight", "clear_highlights"})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class AntigravityBridge:
    """Connects Skyfall's live voice/screen agent to Antigravity conversations."""

    def __init__(self) -> None:
        self.address = os.getenv("ANTIGRAVITY_LS_ADDRESS", "").strip()
        self.csrf_token = os.getenv("ANTIGRAVITY_CSRF_TOKEN", "").strip()
        self.project_id = os.getenv("ANTIGRAVITY_PROJECT_ID", "").strip()
        self.bridge_dir = BRIDGE_DIR
        self.bridge_dir.mkdir(parents=True, exist_ok=True)
        self.inbox_dir = self.bridge_dir / "inbox"
        self.outbox_dir = self.bridge_dir / "outbox"
        self.inbox_dir.mkdir(parents=True, exist_ok=True)
        self.outbox_dir.mkdir(parents=True, exist_ok=True)

    @property
    def is_connected(self) -> bool:
        return bool(self.address and self.csrf_token)

    def _post(self, method: str, body: dict[str, Any]) -> dict[str, Any]:
        if not self.is_connected:
            raise RuntimeError("ANTIGRAVITY_LS_ADDRESS / ANTIGRAVITY_CSRF_TOKEN not configured.")
        raw_addr = self.address.strip()
        if raw_addr.startswith(("http://", "https://")):
            base = raw_addr.rstrip("/")
        else:
            base = f"http://{raw_addr.rstrip('/')}"
        parsed = urlparse(base)
        host = (parsed.hostname or "").lower()
        if parsed.scheme == "http" and host not in _LOOPBACK_HOSTS:
            raise RuntimeError("Refusing to send CSRF token over plaintext HTTP to non-loopback host.")
        if parsed.scheme not in ("http", "https") or not host:
            raise RuntimeError("Invalid ANTIGRAVITY_LS_ADDRESS.")
        url = f"{base}/product.v1.ConversationService/{method}"
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "x-antigravity-csrf-token": self.csrf_token,
            },
        )
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def create_task(self, prompt: str, title: str = "", model: str = "flash") -> dict[str, Any]:
        """Delegate a deep task to Antigravity, falling back to local bridge outbox."""
        clean_prompt = prompt.strip()
        if not clean_prompt:
            return {"ok": False, "error": "Empty prompt."}

        if self.is_connected:
            payload: dict[str, Any] = {
                "model": model,
                "tags": ["skyfall"],
                "prompt": [{"text": clean_prompt}],
            }
            if title.strip():
                payload["title"] = title.strip()[:80]
            if self.project_id:
                payload["projectId"] = self.project_id
            try:
                res = self._post("CreateConversation", payload)
                conv = res.get("conversation", {})
                return {
                    "ok": True,
                    "mode": "live-api",
                    "conversation_id": conv.get("id", ""),
                    "title": conv.get("annotations", {}).get("title") or conv.get("state", {}).get("summary", ""),
                }
            except (urllib.error.URLError, RuntimeError, TimeoutError) as exc:
                return {"ok": False, "mode": "live-api", "error": str(exc)}

        # Standalone fallback: write a structured task packet into bridge/outbox
        task_id = uuid.uuid4().hex[:12]
        packet = {
            "id": task_id,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "title": title.strip()[:80] or clean_prompt[:60],
            "model": model,
            "prompt": clean_prompt,
            "status": "queued",
        }
        out_file = self.outbox_dir / f"{task_id}.json"
        out_file.write_text(json.dumps(packet, indent=2), encoding="utf-8")
        return {
            "ok": True,
            "mode": "queued-outbox",
            "task_id": task_id,
            "file": str(out_file),
            "note": "Saved to bridge/outbox because ANTIGRAVITY_LS_ADDRESS is not set in this standalone launch.",
        }

    def list_tasks(self, page_size: int = 10) -> dict[str, Any]:
        """List recent Antigravity conversations or queued local outbox packets."""
        if self.is_connected:
            try:
                res = self._post(
                    "ListConversations",
                    {"pageSize": max(1, min(30, int(page_size))), "includeArchived": False},
                )
                items = [
                    {
                        "id": c.get("id", ""),
                        "title": c.get("annotations", {}).get("title") or c.get("state", {}).get("summary", ""),
                        "run_state": c.get("state", {}).get("runState", ""),
                    }
                    for c in res.get("conversations", [])
                ]
                return {"ok": True, "mode": "live-api", "tasks": items}
            except Exception as exc:
                return {"ok": False, "mode": "live-api", "error": str(exc)}

        queued = []
        for path in sorted(self.outbox_dir.glob("*.json"), reverse=True)[:page_size]:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                queued.append({"id": data.get("id"), "title": data.get("title"), "status": data.get("status")})
            except Exception:
                continue
        return {"ok": True, "mode": "queued-outbox", "tasks": queued}

    def get_task(self, conversation_id: str) -> dict[str, Any]:
        """Read status of one Antigravity conversation or queued packet."""
        if self.is_connected:
            try:
                res = self._post("GetConversation", {"conversationId": conversation_id})
                c = res.get("conversation", {})
                return {
                    "ok": True,
                    "mode": "live-api",
                    "id": c.get("id", ""),
                    "title": c.get("annotations", {}).get("title") or c.get("state", {}).get("summary", ""),
                    "run_state": c.get("state", {}).get("runState", ""),
                }
            except Exception as exc:
                return {"ok": False, "mode": "live-api", "error": str(exc)}

        cid = str(conversation_id or "").strip()
        if not _TASK_ID_RE.match(cid):
            return {"ok": False, "mode": "queued-outbox", "error": f"Invalid task ID: {cid!r}"}
        outbox_root = self.outbox_dir.resolve()
        path = (outbox_root / f"{cid}.json").resolve()
        try:
            path.relative_to(outbox_root)
        except ValueError:
            return {"ok": False, "mode": "queued-outbox", "error": "Task path outside outbox."}
        if path.is_file():
            return {"ok": True, "mode": "queued-outbox", **json.loads(path.read_text(encoding="utf-8"))}
        return {"ok": False, "mode": "queued-outbox", "error": f"Task {cid!r} not found."}

    def pop_inbox_commands(self) -> list[dict[str, Any]]:
        """Consume optional safe JSON UI command packets dropped into bridge/inbox."""
        cmds: list[dict[str, Any]] = []
        for path in sorted(self.inbox_dir.glob("*.json")):
            try:
                if path.stat().st_size > 16384:
                    path.unlink(missing_ok=True)
                    continue
                data = json.loads(path.read_text(encoding="utf-8"))
                path.unlink(missing_ok=True)
                if isinstance(data, dict) and data.get("type") in _ALLOWED_INBOX_TYPES:
                    cmds.append(data)
            except Exception:
                continue
        return cmds
