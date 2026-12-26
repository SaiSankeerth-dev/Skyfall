"""Local calendar automation: natural-time parsing, RFC 5545 .ics export with VALARM, and Google Calendar links."""

from __future__ import annotations

from datetime import datetime, timedelta
import os
from pathlib import Path
import re
from typing import Any
from urllib.parse import quote_plus
import uuid
import webbrowser

from .safety import ROOT_DIR, SafetyGuard, redact_secrets

CALENDAR_DIR = ROOT_DIR / "exports" / "calendar"

_WEEKDAYS = {
    "monday": 0, "mon": 0,
    "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3,
    "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
}

_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6,
    "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}

_IN_REL_RE = re.compile(r"^in\s+(\d+(?:\.\d+)?)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)$", re.I)
_TIME_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", re.I)
_ISO_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[T\s]+(\d{1,2}):(\d{2}))?$")
_DMY_RE = re.compile(r"\b(\d{1,2})\s+([a-z]{3,9})(?:\s+(\d{4}))?", re.I)


def _extract_time(text: str, default_hour: int = 9, default_minute: int = 0) -> tuple[int, int, bool]:
    """Parse HH:MM [am/pm] or H am/pm; ignores standalone 4-digit years."""
    cleaned = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", " ", text)
    cleaned = re.sub(r"\b\d{4}\b", " ", cleaned)
    for m in _TIME_RE.finditer(cleaned):
        h = int(m.group(1))
        mi = int(m.group(2) or 0)
        ampm = (m.group(3) or "").lower()
        if not ampm and m.group(2) is None:
            continue  # Skip bare day numbers like "27 dec".
        if mi > 59:
            continue
        if ampm == "pm" and h < 12:
            h += 12
        elif ampm == "am" and h == 12:
            h = 0
        if 0 <= h <= 23:
            return h, mi, True
    return default_hour, default_minute, False


def parse_when(expr: str, now: datetime | None = None) -> datetime:
    """Parse natural local date/time strings into a naive local datetime."""
    base = now or datetime.now()
    raw = str(expr or "").strip()
    if not raw:
        raise ValueError("Please provide a date/time (e.g. 'tomorrow 5pm' or 'in 30 minutes').")
    low = re.sub(r"\s+", " ", raw.lower()).strip()

    m_rel = _IN_REL_RE.match(low)
    if m_rel:
        val = float(m_rel.group(1))
        unit = m_rel.group(2)[0]
        if unit == "s":
            return base + timedelta(seconds=val)
        if unit == "m":
            return base + timedelta(minutes=val)
        if unit == "h":
            return base + timedelta(hours=val)
        return base + timedelta(days=val)

    m_iso = _ISO_RE.match(low)
    if m_iso:
        y, mo, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        h = int(m_iso.group(4)) if m_iso.group(4) is not None else 9
        mi = int(m_iso.group(5)) if m_iso.group(5) is not None else 0
        return datetime(y, mo, d, h, mi)

    if "tomorrow" in low:
        h, mi, _ = _extract_time(low, 9, 0)
        d = base + timedelta(days=1)
        return datetime(d.year, d.month, d.day, h, mi)

    if "today" in low:
        h, mi, found = _extract_time(low, base.hour + 1 if base.hour < 23 else 23, 0)
        dt = datetime(base.year, base.month, base.day, h, mi)
        if found and dt <= base:
            dt = dt + timedelta(days=1)
        return dt

    m_dmy = _DMY_RE.search(low)
    if m_dmy and m_dmy.group(2) in _MONTHS:
        day = int(m_dmy.group(1))
        mon = _MONTHS[m_dmy.group(2)]
        yr = int(m_dmy.group(3)) if m_dmy.group(3) else base.year
        h, mi, _ = _extract_time(low, 9, 0)
        dt = datetime(yr, mon, day, h, mi)
        if not m_dmy.group(3) and dt <= base:
            dt = datetime(yr + 1, mon, day, h, mi)
        return dt

    for name, wday in _WEEKDAYS.items():
        if re.search(rf"\b{name}\b", low):
            h, mi, _ = _extract_time(low, 9, 0)
            days_ahead = (wday - base.weekday()) % 7
            if "next " in low and days_ahead == 0:
                days_ahead = 7
            elif days_ahead == 0:
                cand = datetime(base.year, base.month, base.day, h, mi)
                if cand <= base:
                    days_ahead = 7
            d = base + timedelta(days=days_ahead)
            return datetime(d.year, d.month, d.day, h, mi)

    h, mi, found = _extract_time(low, 0, 0)
    if found:
        dt = datetime(base.year, base.month, base.day, h, mi)
        if dt <= base:
            dt += timedelta(days=1)
        return dt

    raise ValueError(f"Could not understand date/time '{raw}'. Try 'tomorrow 5pm', 'in 30 minutes', or '2026-12-27 14:30'.")


def _ics_escape(val: str) -> str:
    return (
        redact_secrets(str(val or ""))
        .replace("\\", "\\\\")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace(";", "\\;")
        .replace(",", "\\,")
    )


def build_ics_content(
    title: str,
    start_dt: datetime,
    duration_min: int = 30,
    description: str = "",
    reminder_min: int = 10,
) -> str:
    dur = max(5, min(720, int(duration_min)))
    rem = max(0, min(10080, int(reminder_min)))
    end_dt = start_dt + timedelta(minutes=dur)
    stamp = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    uid = f"{uuid.uuid4().hex}@skyfall.local"
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Skyfall//Desktop Assistant//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{stamp}",
        f"DTSTART:{start_dt.strftime('%Y%m%dT%H%M%S')}",
        f"DTEND:{end_dt.strftime('%Y%m%dT%H%M%S')}",
        f"SUMMARY:{_ics_escape(title)[:160]}",
        f"DESCRIPTION:{_ics_escape(description)[:600]}",
    ]
    if rem > 0:
        lines.extend([
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            f"DESCRIPTION:{_ics_escape(title)[:120]}",
            f"TRIGGER:-PT{rem}M",
            "END:VALARM",
        ])
    lines.extend(["END:VEVENT", "END:VCALENDAR", ""])
    return "\r\n".join(lines)


def google_calendar_url(
    title: str,
    start_dt: datetime,
    duration_min: int = 30,
    description: str = "",
) -> str:
    dur = max(5, min(720, int(duration_min)))
    end_dt = start_dt + timedelta(minutes=dur)
    dates = f"{start_dt.strftime('%Y%m%dT%H%M%S')}/{end_dt.strftime('%Y%m%dT%H%M%S')}"
    return (
        "https://calendar.google.com/calendar/render?action=TEMPLATE"
        f"&text={quote_plus(redact_secrets(title)[:140])}"
        f"&dates={dates}"
        f"&details={quote_plus(redact_secrets(description)[:400])}"
    )


def add_calendar_event(
    title: str,
    when: str,
    duration_min: int = 30,
    description: str = "",
    reminder_min: int = 10,
    target: str = "ics",
    *,
    guard: SafetyGuard | None = None,
    reminder_mgr: Any | None = None,
    cal_dir: Path | None = None,
    open_app: bool = True,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Create a calendar event (.ics for Windows Calendar/Outlook or Google Calendar link) + local reminder."""
    clean_title = redact_secrets(str(title or "").strip())[:140]
    if not clean_title:
        return {"ok": False, "error": "Event title is required."}
    try:
        start_dt = parse_when(when, now=now)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    tgt = str(target or "ics").strip().lower()
    if tgt not in ("ics", "google"):
        tgt = "ics"
    if guard is not None:
        guard.check_allowed("calendar_add", f"{clean_title} @ {start_dt.strftime('%Y-%m-%d %H:%M')} ({tgt})")

    out_dir = cal_dir or CALENDAR_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "_", clean_title.lower()).strip("_")[:36] or "event"
    ics_path = out_dir / f"{start_dt.strftime('%Y%m%d_%H%M')}_{slug}.ics"
    ics_path.write_text(
        build_ics_content(clean_title, start_dt, duration_min, description, reminder_min),
        encoding="utf-8",
    )

    g_url = google_calendar_url(clean_title, start_dt, duration_min, description)
    opened = False
    if open_app:
        try:
            if tgt == "google":
                webbrowser.open(g_url)
            else:
                os.startfile(str(ics_path))
            opened = True
        except Exception:
            opened = False

    local_reminder_id = None
    ref_now = now or datetime.now()
    delay_s = (start_dt - ref_now).total_seconds()
    alert_s = delay_s - max(0, int(reminder_min)) * 60.0
    if reminder_mgr is not None and 1.0 <= delay_s <= 86400.0:
        fire_in = alert_s if alert_s >= 1.0 else delay_s
        r = reminder_mgr.add(f"{clean_title} ({start_dt.strftime('%H:%M')})", fire_in)
        local_reminder_id = r.get("id")

    return {
        "ok": True,
        "title": clean_title,
        "start": start_dt.strftime("%Y-%m-%d %H:%M"),
        "duration_min": max(5, min(720, int(duration_min))),
        "reminder_min": max(0, min(10080, int(reminder_min))),
        "ics_path": str(ics_path),
        "google_url": g_url,
        "target": tgt,
        "opened": opened,
        "local_reminder_id": local_reminder_id,
    }


def list_calendar_events(limit: int = 15, cal_dir: Path | None = None) -> dict[str, Any]:
    """List saved local .ics calendar events created by Skyfall."""
    out_dir = cal_dir or CALENDAR_DIR
    if not out_dir.is_dir():
        return {"ok": True, "count": 0, "events": []}
    rows: list[dict[str, str]] = []
    for p in sorted(out_dir.glob("*.ics"), reverse=False):
        try:
            txt = p.read_text(encoding="utf-8", errors="ignore")
            sm = re.search(r"^SUMMARY:(.*)$", txt, re.M)
            dm = re.search(r"^DTSTART:(\d{8}T\d{6})", txt, re.M)
            if not sm:
                continue
            dt_str = ""
            if dm:
                dt = datetime.strptime(dm.group(1), "%Y%m%dT%H%M%S")
                dt_str = dt.strftime("%Y-%m-%d %H:%M")
            rows.append({
                "title": redact_secrets(sm.group(1).strip().replace("\\,", ",").replace("\\;", ";"))[:140],
                "start": dt_str,
                "file": p.name,
            })
        except Exception:
            continue
    rows.sort(key=lambda r: r.get("start", ""))
    rows = rows[: max(1, min(50, int(limit)))]
    return {"ok": True, "count": len(rows), "events": rows}
