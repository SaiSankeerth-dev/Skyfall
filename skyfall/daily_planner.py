"""Persistent daily task manager, reminder sync, and conflict-free day planner."""

from __future__ import annotations

from datetime import datetime, timedelta
import getpass
import os
from pathlib import Path
import re
import sqlite3
import threading
from typing import Any
import uuid

from .calendar_tools import list_calendar_events, parse_when
from .safety import redact_secrets


def user_data_dir(username: str | None = None) -> Path:
    """Return a per-OS-user local data folder so Skyfall tasks never mix across user accounts."""
    raw = str(username or getpass.getuser() or "default").lower()
    safe = re.sub(r"[^a-z0-9_-]+", "_", raw).strip("_")[:40] or "default"
    base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    return base / "Skyfall" / "users" / safe


TASKS_DB_PATH = user_data_dir() / "daily_tasks.db"

_PRIORITY_RANK = {"high": 0, "medium": 1, "low": 2}


def _parse_hhmm(value: str, fallback: tuple[int, int]) -> tuple[int, int]:
    try:
        parts = str(value or "").strip().split(":")
        h, m = int(parts[0]), int(parts[1])
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h, m
    except Exception:
        pass
    return fallback


class DailyPlanner:
    """SQLite-backed task list with auto-reminders and calendar-aware daily time blocking."""

    def __init__(self, db_path: Path | None = None, reminder_mgr: Any | None = None, *, username: str | None = None) -> None:
        self.db_path = Path(db_path) if db_path else (user_data_dir(username) / "daily_tasks.db")
        self.reminder_mgr = reminder_mgr
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    priority TEXT NOT NULL DEFAULT 'medium',
                    due_iso TEXT NOT NULL DEFAULT '',
                    duration_min INTEGER NOT NULL DEFAULT 30,
                    notes TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'todo',
                    reminder_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    completed_at TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.commit()

    def _maybe_arm_reminder(self, title: str, due_dt: datetime | None, now: datetime | None = None) -> str:
        if due_dt is None or self.reminder_mgr is None:
            return ""
        ref = now or datetime.now()
        delta_s = (due_dt - ref).total_seconds()
        if 1.0 <= delta_s <= 86400.0:
            try:
                r = self.reminder_mgr.add(f"Task due: {title[:70]}", delta_s)
                if r.get("ok"):
                    return str(r.get("id", ""))
            except Exception:
                pass
        return ""

    def add_task(
        self,
        title: str,
        *,
        due: str = "",
        priority: str = "medium",
        duration_min: int = 30,
        notes: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        clean_title = redact_secrets(str(title or "").strip())[:140]
        if not clean_title:
            return {"ok": False, "error": "Task title is required."}
        prio = str(priority or "medium").strip().lower()
        if prio not in _PRIORITY_RANK:
            prio = "medium"
        dur = max(5, min(480, int(duration_min or 30)))
        clean_notes = redact_secrets(str(notes or "").strip())[:320]
        ref = now or datetime.now()
        due_dt: datetime | None = None
        due_iso = ""
        if str(due or "").strip():
            due_dt = parse_when(str(due).strip(), now=ref)
            due_iso = due_dt.strftime("%Y-%m-%d %H:%M")

        tid = uuid.uuid4().hex[:8]
        rem_id = self._maybe_arm_reminder(clean_title, due_dt, now=ref)
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO tasks (id, title, priority, due_iso, duration_min, notes, status, reminder_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'todo', ?, ?)",
                (tid, clean_title, prio, due_iso, dur, clean_notes, rem_id, ref.strftime("%Y-%m-%d %H:%M")),
            )
            conn.commit()
        return {
            "ok": True,
            "id": tid,
            "title": clean_title,
            "priority": prio,
            "due": due_iso,
            "duration_min": dur,
            "notes": clean_notes,
            "reminder_armed": bool(rem_id),
            "reminder_id": rem_id,
        }

    def list_tasks(self, status: str = "todo", limit: int = 40) -> dict[str, Any]:
        st = str(status or "todo").strip().lower()
        lim = max(1, min(100, int(limit or 40)))
        with self._lock, self._connect() as conn:
            if st in ("todo", "done"):
                rows = conn.execute(
                    "SELECT * FROM tasks WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (st, lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM tasks ORDER BY status DESC, created_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
        items = [dict(r) for r in rows]
        items.sort(key=lambda x: (0 if x["status"] == "todo" else 1, _PRIORITY_RANK.get(x["priority"], 1), x["due_iso"] or "9999"))
        return {"ok": True, "count": len(items), "tasks": items}

    def complete_task(self, task_id: str, *, now: datetime | None = None) -> dict[str, Any]:
        needle = str(task_id or "").strip().lower()
        if not needle:
            return {"ok": False, "error": "task_id or matching title is required."}
        ref = now or datetime.now()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (needle,)).fetchone()
            if row is None:
                row = conn.execute(
                    "SELECT * FROM tasks WHERE status = 'todo' AND LOWER(title) LIKE ? ORDER BY created_at DESC LIMIT 1",
                    (f"%{needle}%",),
                ).fetchone()
            if row is None:
                return {"ok": False, "error": f"No task matching {task_id!r}."}
            conn.execute(
                "UPDATE tasks SET status = 'done', completed_at = ? WHERE id = ?",
                (ref.strftime("%Y-%m-%d %H:%M"), row["id"]),
            )
            conn.commit()
        return {"ok": True, "id": row["id"], "title": row["title"], "status": "done"}

    def delete_task(self, task_id: str) -> dict[str, Any]:
        tid = str(task_id or "").strip()
        if not tid:
            return {"ok": False, "error": "task_id is required."}
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM tasks WHERE id = ?", (tid,))
            conn.commit()
            if cur.rowcount == 0:
                return {"ok": False, "error": f"Task {tid!r} not found."}
        return {"ok": True, "deleted": tid}

    def restore_upcoming_reminders(self, *, now: datetime | None = None) -> int:
        """Re-arm local voice/toast reminders for pending tasks due in the next 24h after restart."""
        if self.reminder_mgr is None:
            return 0
        ref = now or datetime.now()
        armed = 0
        todo = self.list_tasks("todo", limit=60).get("tasks") or []
        for t in todo:
            due_iso = str(t.get("due_iso") or "").strip()
            if not due_iso:
                continue
            try:
                due_dt = datetime.strptime(due_iso, "%Y-%m-%d %H:%M")
            except ValueError:
                continue
            rid = self._maybe_arm_reminder(t["title"], due_dt, now=ref)
            if rid:
                armed += 1
        return armed

    def plan_day(
        self,
        *,
        date: str = "",
        work_start: str = "09:00",
        work_end: str = "18:00",
        cal_dir: Path | None = None,
        include_signals: bool = False,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Build a conflict-free time-blocked daily schedule combining calendar events + pending tasks."""
        ref = now or datetime.now()
        target_day = ref.date()
        if str(date or "").strip():
            try:
                target_day = datetime.strptime(date.strip()[:10], "%Y-%m-%d").date()
            except ValueError:
                target_day = parse_when(date.strip(), now=ref).date()

        sh, sm = _parse_hhmm(work_start, (9, 0))
        eh, em = _parse_hhmm(work_end, (18, 0))
        day_start = datetime(target_day.year, target_day.month, target_day.day, sh, sm)
        day_end = datetime(target_day.year, target_day.month, target_day.day, eh, em)
        if day_end <= day_start:
            day_end = day_start + timedelta(hours=8)

        # If planning today after work_start, begin from next rounded 5-minute mark.
        cursor = day_start
        if target_day == ref.date() and ref > day_start:
            mins = ((ref.minute + 4) // 5) * 5
            rounded = ref.replace(second=0, microsecond=0, minute=0) + timedelta(minutes=mins)
            cursor = max(day_start, rounded)

        # Fixed anchors from saved .ics calendar events on target_day
        busy: list[tuple[datetime, datetime, str]] = []
        ev_res = list_calendar_events(limit=30, cal_dir=cal_dir)
        for ev in (ev_res.get("events") or []):
            st_raw = str(ev.get("start") or "").strip()
            if not st_raw.startswith(target_day.strftime("%Y-%m-%d")):
                continue
            try:
                est = datetime.strptime(st_raw[:16], "%Y-%m-%d %H:%M")
                eend = est + timedelta(minutes=30)
                busy.append((est, eend, str(ev.get("title") or "Calendar event")))
            except ValueError:
                continue
        busy.sort(key=lambda b: b[0])

        blocks: list[dict[str, Any]] = []
        for est, eend, etitle in busy:
            blocks.append({
                "kind": "event",
                "start": est.strftime("%H:%M"),
                "end": eend.strftime("%H:%M"),
                "title": etitle,
                "priority": "fixed",
                "id": "",
            })

        # Slot open tasks around fixed calendar events with 10-minute breathing buffers
        tasks = [
            t for t in (self.list_tasks("todo", limit=60).get("tasks") or [])
            if (not t.get("due_iso")) or (t["due_iso"][:10] <= target_day.strftime("%Y-%m-%d"))
        ]
        tasks.sort(key=lambda x: (_PRIORITY_RANK.get(x["priority"], 1), x["due_iso"] or "9999"))

        overflow: list[dict[str, Any]] = []
        buffer_td = timedelta(minutes=10)
        for t in tasks:
            dur_td = timedelta(minutes=max(5, int(t.get("duration_min") or 30)))
            placed = False
            probe = cursor
            while probe + dur_td <= day_end:
                cand_end = probe + dur_td
                hit = next((b for b in busy if probe < b[1] and cand_end > b[0]), None)
                if hit is None:
                    blocks.append({
                        "kind": "task",
                        "id": t["id"],
                        "start": probe.strftime("%H:%M"),
                        "end": cand_end.strftime("%H:%M"),
                        "title": t["title"],
                        "priority": t["priority"],
                        "due": t["due_iso"],
                    })
                    busy.append((probe, cand_end, t["title"]))
                    busy.sort(key=lambda b: b[0])
                    cursor = cand_end + buffer_td
                    placed = True
                    break
                probe = hit[1] + buffer_td
            if not placed:
                overflow.append({"id": t["id"], "title": t["title"], "priority": t["priority"], "duration_min": t["duration_min"]})

        signals: dict[str, Any] = {"gmail_configured": False}
        if include_signals:
            try:
                from .email_reader import check_gmail_readonly, has_gmail_config
                if has_gmail_config():
                    signals["gmail_configured"] = True
                    em = check_gmail_readonly(limit=6, unread_only=True)
                    if em.get("ok"):
                        signals["email_action_items"] = list(em.get("action_items") or [])[:5]
                        signals["email_flagged"] = int(em.get("flagged_injection") or 0)
            except Exception:
                pass
            try:
                from .file_tools import list_recent_downloads
                dl = list_recent_downloads(limit=4)
                if dl.get("ok") and dl.get("files"):
                    signals["recent_downloads"] = [str(f.get("name", ""))[:36] for f in dl["files"][:3]]
            except Exception:
                pass
            if self.reminder_mgr is not None:
                try:
                    pend = self.reminder_mgr.list_pending()
                    signals["active_reminders"] = int(pend.get("count") or 0)
                except Exception:
                    pass

        extra_bits = []
        if signals.get("email_action_items"):
            extra_bits.append(f"{len(signals['email_action_items'])} email item(s)")
        if signals.get("recent_downloads"):
            extra_bits.append(f"{len(signals['recent_downloads'])} recent download(s)")
        if signals.get("active_reminders"):
            extra_bits.append(f"{signals['active_reminders']} active reminder(s)")
        sig_note = (" | Also noticed: " + ", ".join(extra_bits)) if extra_bits else ""

        blocks.sort(key=lambda b: b["start"])
        task_count = sum(1 for b in blocks if b["kind"] == "task")
        ev_count = sum(1 for b in blocks if b["kind"] == "event")
        top = next((b["title"] for b in blocks if b["kind"] == "task"), "")
        briefing = (
            f"{target_day.strftime('%a %b %d')}: {ev_count} event(s), {task_count} task(s) scheduled"
            + (f", {len(overflow)} overflow" if overflow else "")
            + (f". Start with '{top}'." if top else ". Schedule is clear.")
            + sig_note
        )
        return {
            "ok": True,
            "date": target_day.strftime("%Y-%m-%d"),
            "window": f"{work_start}-{work_end}",
            "events_count": ev_count,
            "tasks_scheduled": task_count,
            "overflow_count": len(overflow),
            "blocks": blocks,
            "overflow": overflow,
            "signals": signals,
            "briefing": briefing,
        }
