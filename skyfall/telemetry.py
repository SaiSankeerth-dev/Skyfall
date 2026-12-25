"""SQLite action telemetry, tier hit-rate stats, timeline export, and session-to-macro recorder."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any
import uuid

from .memory import DEFAULT_DB_PATH
from .safety import ROOT_DIR, redact_secrets


EXPORTS_DIR = ROOT_DIR / "exports"

# Safe, deterministic action tools suitable for turning a live run into a replayable macro.
_MACRO_ELIGIBLE = frozenset({
    "click", "click_ui_element", "smart_click", "type_in_ui_element",
    "type_text", "paste_text", "press_key", "scroll", "activate_window",
    "browser_navigate", "browser_find_and_click", "browser_scroll", "wait_seconds",
})


def _redact_args(args: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in (args or {}).items():
        if isinstance(v, str):
            out[str(k)] = redact_secrets(v)[:200]
        elif isinstance(v, (int, float, bool)) or v is None:
            out[str(k)] = v
        else:
            out[str(k)] = redact_secrets(str(v))[:160]
    return out


class TelemetryStore:
    """Tracks per-action grounding tier, verification outcomes, latency, and macro candidates."""

    def __init__(self, db_path: Path = DEFAULT_DB_PATH) -> None:
        self.db_path = db_path
        self.session_id = uuid.uuid4().hex[:10]
        self._lock = threading.Lock()
        self._session_actions: list[dict[str, Any]] = []
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(str(self.db_path), timeout=5.0)

    def _init_db(self) -> None:
        try:
            with closing(self._connect()) as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS action_telemetry (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id TEXT NOT NULL,
                        ts TEXT NOT NULL,
                        tool TEXT NOT NULL,
                        tier TEXT,
                        ok INTEGER NOT NULL,
                        verified INTEGER,
                        retried INTEGER NOT NULL DEFAULT 0,
                        latency_ms REAL NOT NULL DEFAULT 0,
                        diff_score REAL,
                        args_json TEXT
                    )
                    """
                )
                conn.commit()
        except Exception:
            pass

    def reset_session(self) -> None:
        with self._lock:
            self.session_id = uuid.uuid4().hex[:10]
            self._session_actions.clear()

    def record(self, tool: str, args: dict[str, Any], result: dict[str, Any], latency_ms: float) -> None:
        ok = 1 if result.get("ok", True) else 0
        tier = str(result.get("tier") or result.get("method") or "")[:24]
        ver_raw = result.get("verified")
        verified = None if ver_raw is None else (1 if ver_raw else 0)
        attempts = result.get("attempts") or []
        retried = 1 if any("no_change" in str(a) for a in attempts) else 0
        diff_val = result.get("diff_score")
        diff_score = float(diff_val) if isinstance(diff_val, (int, float)) else None
        safe_args = _redact_args(args)
        ts = datetime.now(timezone.utc).isoformat(timespec="seconds")

        with self._lock:
            self._session_actions.append({
                "ts": ts,
                "tool": tool,
                "args": safe_args,
                "tier": tier,
                "ok": bool(ok),
                "verified": None if verified is None else bool(verified),
                "retried": bool(retried),
                "latency_ms": round(float(latency_ms), 1),
                "diff_score": diff_score,
            })
            if len(self._session_actions) > 120:
                self._session_actions = self._session_actions[-120:]

        try:
            with closing(self._connect()) as conn:
                conn.execute(
                    """
                    INSERT INTO action_telemetry
                        (session_id, ts, tool, tier, ok, verified, retried, latency_ms, diff_score, args_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self.session_id,
                        ts,
                        str(tool)[:48],
                        tier,
                        ok,
                        verified,
                        retried,
                        round(float(latency_ms), 1),
                        diff_score,
                        json.dumps(safe_args),
                    ),
                )
                conn.commit()
        except Exception:
            pass

    def summary(self) -> dict[str, Any]:
        """Aggregate hit-rate, average latency, and dead-click retry rate from SQLite."""
        try:
            with closing(self._connect()) as conn:
                total, ok_cnt, retry_cnt, avg_ms = conn.execute(
                    "SELECT COUNT(*), COALESCE(SUM(ok),0), COALESCE(SUM(retried),0), COALESCE(AVG(latency_ms),0) FROM action_telemetry"
                ).fetchone()
                tier_rows = conn.execute(
                    """
                    SELECT tier, COUNT(*), COALESCE(SUM(ok),0), COALESCE(AVG(latency_ms),0)
                    FROM action_telemetry
                    WHERE tier != ''
                    GROUP BY tier
                    ORDER BY COUNT(*) DESC
                    """
                ).fetchall()
            tiers = [
                {
                    "tier": r[0],
                    "calls": int(r[1]),
                    "ok_rate": round(100.0 * r[2] / max(1, r[1]), 1),
                    "avg_ms": round(float(r[3]), 1),
                }
                for r in tier_rows
            ]
            return {
                "ok": True,
                "session_id": self.session_id,
                "session_actions": len(self._session_actions),
                "total_actions": int(total or 0),
                "success_rate": round(100.0 * (ok_cnt or 0) / max(1, total or 1), 1) if total else 0.0,
                "retry_rate": round(100.0 * (retry_cnt or 0) / max(1, total or 1), 1) if total else 0.0,
                "avg_latency_ms": round(float(avg_ms or 0.0), 1),
                "tiers": tiers,
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def session_steps_for_macro(self, max_steps: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            steps = [
                {"tool": a["tool"], "args": a["args"]}
                for a in self._session_actions
                if a["ok"] and a["tool"] in _MACRO_ELIGIBLE
            ]
        return steps[-max_steps:]

    def export_timeline(self, out_dir: Path = EXPORTS_DIR) -> dict[str, Any]:
        """Write a redacted JSON timeline of the active session and summary metrics."""
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        out_path = out_dir / f"skyfall_timeline_{stamp}_{self.session_id}.json"
        with self._lock:
            events = list(self._session_actions)
        payload = {
            "session_id": self.session_id,
            "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "summary": self.summary(),
            "events": events,
        }
        out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return {"ok": True, "path": str(out_path), "events": len(events)}
