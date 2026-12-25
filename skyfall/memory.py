"""Local SQLite + FTS5 persistent memory index for Skyfall (secrets automatically redacted)."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any

from .safety import redact_secrets


DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "skyfall_memory.db"

BUILTIN_MEMORIES: tuple[tuple[str, str, str], ...] = (
    ("emergency_stop", "Press Esc twice (or Ctrl+Shift+X) anytime to stop Skyfall and revoke control instantly.", "safety,shortcuts"),
    ("pause_shortcut", "Press Ctrl+Shift+Space to pause or resume desktop control.", "safety,shortcuts"),
    ("wake_phrase", "Say 'Wake up Skyfall' to wake from hidden mode, or 'Skyfall sleep' to hide again.", "voice,wake"),
    ("browser_companion", "Load the unpacked extension folder once in Chrome/Edge so Skyfall can control signed-in tabs without port 9222.", "browser,setup"),
    ("smart_click_tip", "Use smart_click or Activity everyday actions for faster, more reliable clicks than raw pixels.", "tips,speed"),
    ("dry_run_tip", "Turn on Dry-Run in Safety to highlight targets before Skyfall clicks or types.", "safety,tips"),
)


class MemoryStore:
    """Thread-safe local memory store with instant full-text search across sessions."""

    def __init__(self, db_path: Path = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self._lock = threading.Lock()
        self._fts_enabled = False
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, closing(self._connect()) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    key TEXT PRIMARY KEY,
                    content TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL
                )
                """
            )
            try:
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts
                    USING fts5(key, content, tags, tokenize='porter')
                    """
                )
                self._fts_enabled = True
            except sqlite3.OperationalError:
                self._fts_enabled = False
            conn.commit()

    def save(self, key: str, content: str, tags: str = "") -> dict[str, Any]:
        clean_key = redact_secrets(str(key).strip())[:100]
        clean_content = redact_secrets(str(content).strip())[:4000]
        clean_tags = redact_secrets(str(tags).strip())[:200]
        if not clean_key or not clean_content:
            return {"ok": False, "error": "Memory key and content are required."}
        now = time.time()
        with self._lock, closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT INTO memories(key, content, tags, updated_at)
                VALUES(?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET content=excluded.content, tags=excluded.tags, updated_at=excluded.updated_at
                """,
                (clean_key, clean_content, clean_tags, now),
            )
            if self._fts_enabled:
                conn.execute("DELETE FROM memories_fts WHERE key = ?", (clean_key,))
                conn.execute(
                    "INSERT INTO memories_fts(key, content, tags) VALUES(?, ?, ?)",
                    (clean_key, clean_content, clean_tags),
                )
            conn.commit()
        return {"ok": True, "key": clean_key, "chars": len(clean_content)}

    def search(self, query: str, limit: int = 6) -> dict[str, Any]:
        q = str(query).strip()
        lim = max(1, min(20, int(limit)))
        if not q:
            return self.list_recent(lim)
        with self._lock, closing(self._connect()) as conn:
            rows: list[sqlite3.Row] = []
            if self._fts_enabled:
                safe_tokens = ["".join(ch for ch in tok if ch.isalnum()) for tok in q.split()]
                fts_q = " OR ".join(f"{t}*" for t in safe_tokens if t)
                if fts_q:
                    try:
                        rows = conn.execute(
                            """
                            SELECT m.key, m.content, m.tags, m.updated_at
                            FROM memories_fts f
                            JOIN memories m ON m.key = f.key
                            WHERE memories_fts MATCH ?
                            ORDER BY bm25(memories_fts), m.updated_at DESC
                            LIMIT ?
                            """,
                            (fts_q, lim),
                        ).fetchall()
                    except sqlite3.OperationalError:
                        rows = []
            if not rows:
                pat = f"%{q}%"
                rows = conn.execute(
                    """
                    SELECT key, content, tags, updated_at
                    FROM memories
                    WHERE key LIKE ? OR content LIKE ? OR tags LIKE ?
                    ORDER BY updated_at DESC
                    LIMIT ?
                    """,
                    (pat, pat, pat, lim),
                ).fetchall()
        results = [
            {"key": r["key"], "content": r["content"][:500], "tags": r["tags"], "updated_at": round(r["updated_at"], 1)}
            for r in rows
        ]
        return {"ok": True, "count": len(results), "results": results, "fts": self._fts_enabled}

    def list_recent(self, limit: int = 6) -> dict[str, Any]:
        lim = max(1, min(20, int(limit)))
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT key, content, tags, updated_at FROM memories ORDER BY updated_at DESC LIMIT ?",
                (lim,),
            ).fetchall()
        results = [
            {"key": r["key"], "content": r["content"][:300], "tags": r["tags"], "updated_at": round(r["updated_at"], 1)}
            for r in rows
        ]
        return {"ok": True, "count": len(results), "results": results, "fts": self._fts_enabled}

    def delete(self, key: str) -> dict[str, Any]:
        k = str(key).strip()
        with self._lock, closing(self._connect()) as conn:
            conn.execute("DELETE FROM memories WHERE key = ?", (k,))
            if self._fts_enabled:
                conn.execute("DELETE FROM memories_fts WHERE key = ?", (k,))
            conn.commit()
        return {"ok": True, "deleted": k}

    def seed_builtin_memories(self) -> int:
        """Seed helpful starter memories when store is empty (respects deletions later)."""
        with self._lock, closing(self._connect()) as conn:
            cnt = int(conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0])
            if cnt > 0:
                return 0
        for k, content, tags in BUILTIN_MEMORIES:
            self.save(k, content, tags)
        return len(BUILTIN_MEMORIES)
