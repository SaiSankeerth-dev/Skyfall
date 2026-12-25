"""Lightweight local SQLite workflow knowledge graph for Skyfall (secrets redacted)."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any

from .safety import redact_secrets


DEFAULT_KG_PATH = Path(__file__).resolve().parent.parent / "skyfall_memory.db"

BUILTIN_EDGES: tuple[tuple[str, str, str, float], ...] = (
    ("browser_click", "fixed_by", "smart_click", 2.0),
    ("pixel_click_miss", "fixed_by", "click_ui_element", 2.0),
    ("image_or_pdf_text", "requires", "ocr_screen", 1.5),
    ("long_task", "followed_by", "plan_steps", 1.5),
    ("smart_click", "followed_by", "read_page_text", 1.5),
    ("closed_tab_mistake", "fixed_by", "reopen_closed_tab", 1.2),
    ("stuck_error", "followed_by", "diagnose_stuck", 1.2),
    ("risky_action", "requires", "dry_run_preview", 1.2),
)


class KnowledgeGraph:
    """Stores directed entity-relation-entity triples and learns workflow transitions & fixes."""

    def __init__(self, db_path: Path = DEFAULT_KG_PATH) -> None:
        self.db_path = Path(db_path)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, closing(self._connect()) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS kg_edges (
                    src TEXT NOT NULL,
                    rel TEXT NOT NULL,
                    dst TEXT NOT NULL,
                    weight REAL NOT NULL DEFAULT 1.0,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (src, rel, dst)
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_kg_src ON kg_edges(src)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_kg_dst ON kg_edges(dst)")
            conn.commit()

    def upsert_edge(self, src: str, rel: str, dst: str, weight_delta: float = 1.0) -> dict[str, Any]:
        s = redact_secrets(str(src).strip().lower())[:120]
        r = redact_secrets(str(rel).strip().lower())[:60]
        d = redact_secrets(str(dst).strip().lower())[:160]
        if not s or not r or not d:
            return {"ok": False, "error": "src, rel, and dst are required."}
        now = time.time()
        with self._lock, closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT INTO kg_edges(src, rel, dst, weight, updated_at)
                VALUES(?, ?, ?, ?, ?)
                ON CONFLICT(src, rel, dst) DO UPDATE SET
                    weight = weight + excluded.weight,
                    updated_at = excluded.updated_at
                """,
                (s, r, d, max(0.1, float(weight_delta)), now),
            )
            conn.commit()
        return {"ok": True, "src": s, "rel": r, "dst": d}

    def query(self, entity: str, limit: int = 10) -> dict[str, Any]:
        e = str(entity).strip().lower()
        lim = max(1, min(30, int(limit)))
        pat = f"%{e}%"
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT src, rel, dst, weight, updated_at
                FROM kg_edges
                WHERE src LIKE ? OR dst LIKE ? OR rel LIKE ?
                ORDER BY weight DESC, updated_at DESC
                LIMIT ?
                """,
                (pat, pat, pat, lim),
            ).fetchall()
        edges = [
            {"src": r["src"], "rel": r["rel"], "dst": r["dst"], "weight": round(float(r["weight"]), 1)}
            for r in rows
        ]
        return {"ok": True, "entity": e, "count": len(edges), "edges": edges}

    def suggest_next(self, current: str, limit: int = 3) -> list[dict[str, Any]]:
        cur = str(current).strip().lower()
        if not cur:
            return []
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT dst, rel, weight
                FROM kg_edges
                WHERE src = ? AND rel IN ('followed_by', 'fixed_by', 'requires')
                ORDER BY weight DESC, updated_at DESC
                LIMIT ?
                """,
                (cur, max(1, min(10, int(limit)))),
            ).fetchall()
        return [{"action": r["dst"], "rel": r["rel"], "weight": round(float(r["weight"]), 1)} for r in rows]

    def summary_top(self, limit: int = 5) -> list[str]:
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT src, rel, dst, weight FROM kg_edges ORDER BY weight DESC, updated_at DESC LIMIT ?",
                (max(1, min(15, int(limit))),),
            ).fetchall()
        return [f"{r['src']} -[{r['rel']}]-> {r['dst']}" for r in rows]

    def seed_builtin_edges(self) -> int:
        """Seed common workflow links when the graph is empty (respects user edits afterwards)."""
        with self._lock, closing(self._connect()) as conn:
            cnt = int(conn.execute("SELECT COUNT(*) FROM kg_edges").fetchone()[0])
            if cnt > 0:
                return 0
        for s, r, d, w in BUILTIN_EDGES:
            self.upsert_edge(s, r, d, w)
        return len(BUILTIN_EDGES)
