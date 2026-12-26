"""Read-only per-Windows-user Gmail IMAP checker (never modifies, sends, or deletes mail)."""

from __future__ import annotations

from email import message_from_bytes
from email.header import decode_header, make_header
import imaplib
import json
import os
from pathlib import Path
import re
from typing import Any

from .daily_planner import user_data_dir
from .injection_guard import scan_untrusted_text
from .safety import redact_secrets

_ACTION_RE = re.compile(
    r"\b(deadline|due|submit|meeting|interview|call|schedule|reminder|tomorrow|urgent|action required|invoice|payment|review)\b",
    re.I,
)
_OTP_RE = re.compile(r"\b(?:code|otp|pin|passcode|verification)\b[^\d]{0,18}(\d{4,8})\b", re.I)


def email_config_path(username: str | None = None) -> Path:
    return user_data_dir(username) / "email_config.json"


def _load_gmail_creds(username: str | None = None) -> tuple[str, str, str]:
    """Load (address, app_password, imap_host) from per-user JSON or env vars — never returns secrets to callers."""
    cfg_p = email_config_path(username)
    if cfg_p.is_file():
        try:
            data = json.loads(cfg_p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                addr = str(data.get("address") or "").strip()
                pw = str(data.get("app_password") or "").replace(" ", "").strip()
                host = str(data.get("imap_host") or "imap.gmail.com").strip()
                if addr and pw and host == "imap.gmail.com":
                    return addr, pw, host
        except Exception:
            pass
    addr = (os.getenv("GMAIL_ADDRESS") or "").strip()
    pw = (os.getenv("GMAIL_APP_PASSWORD") or "").replace(" ", "").strip()
    return addr, pw, "imap.gmail.com"


def _decode_hdr(value: Any) -> str:
    try:
        return str(make_header(decode_header(str(value or ""))))
    except Exception:
        return str(value or "")


def _extract_plain_snippet(msg: Any, max_chars: int = 360) -> str:
    chunks: list[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            ctype = (part.get_content_type() or "").lower()
            disp = str(part.get("Content-Disposition") or "").lower()
            if ctype == "text/plain" and "attachment" not in disp:
                raw = part.get_payload(decode=True) or b""
                charset = part.get_content_charset() or "utf-8"
                chunks.append(raw.decode(charset, errors="ignore"))
                if sum(len(c) for c in chunks) >= max_chars * 2:
                    break
    else:
        raw = msg.get_payload(decode=True) or b""
        charset = msg.get_content_charset() or "utf-8"
        chunks.append(raw.decode(charset, errors="ignore"))
    text = re.sub(r"\s+", " ", " ".join(chunks)).strip()
    # Mask verification/OTP codes before leaving this module.
    text = _OTP_RE.sub("[OTP_REDACTED]", text)
    return redact_secrets(text)[:max_chars]


def has_gmail_config(username: str | None = None) -> bool:
    addr, pw, _host = _load_gmail_creds(username)
    return bool(addr and pw)


def parse_raw_email_bytes(raw_bytes: bytes, uid: str = "") -> dict[str, Any]:
    """Parse one RFC822 message into a safe, redacted, injection-scanned summary dict."""
    msg = message_from_bytes(raw_bytes)
    subject = redact_secrets(_decode_hdr(msg.get("Subject", "(no subject)"))).strip()[:160]
    subject = _OTP_RE.sub("[OTP_REDACTED]", subject)
    sender = redact_secrets(_decode_hdr(msg.get("From", ""))).strip()[:120]
    date_hdr = str(msg.get("Date", "")).strip()[:60]
    snippet = _extract_plain_snippet(msg, max_chars=360)
    combined = f"{subject}\n{snippet}"
    inj = scan_untrusted_text(combined)
    actionable = bool(_ACTION_RE.search(combined)) and not inj.get("flagged")
    row: dict[str, Any] = {
        "id": str(uid),
        "from": sender,
        "subject": subject,
        "date": date_hdr,
        "snippet": snippet,
        "actionable": actionable,
    }
    if inj.get("flagged"):
        row["security_warning"] = inj.get("warning") or "Untrusted email contains prompt-injection phrasing."
    return row


def check_gmail_readonly(
    *,
    limit: int = 10,
    unread_only: bool = True,
    username: str | None = None,
    imap_cls: Any | None = None,
) -> dict[str, Any]:
    """Read recent Gmail messages strictly in read-only IMAP mode (never sends, deletes, or marks read)."""
    addr, pw, host = _load_gmail_creds(username)
    if not addr or not pw:
        return {
            "ok": False,
            "configured": False,
            "read_only": True,
            "error": (
                "Gmail is not configured yet. Either (1) create a Google App Password (requires 2FA) and save "
                f'{{"address":"you@gmail.com","app_password":"xxxx xxxx xxxx xxxx"}} in {email_config_path(username)} '
                "(or set GMAIL_ADDRESS + GMAIL_APP_PASSWORD in local .env — NEVER your real Gmail password!), "
                "or (2) open Gmail in Chrome/Edge and ask Skyfall to read the active tab."
            ),
        }

    lim = max(1, min(20, int(limit or 10)))
    factory = imap_cls or imaplib.IMAP4_SSL
    conn = None
    try:
        conn = factory(host, 993)
        conn.login(addr, pw)
        # readonly=True guarantees IMAP cannot change \Seen flags, archive, or delete messages.
        conn.select("INBOX", readonly=True)
        criterion = "UNSEEN" if unread_only else "ALL"
        typ, data = conn.search(None, criterion)
        if typ != "OK":
            return {"ok": False, "read_only": True, "error": "Could not search Gmail INBOX."}
        ids = (data[0] or b"").split()
        recent_ids = list(reversed(ids[-lim:]))
        emails: list[dict[str, Any]] = []
        action_items: list[str] = []
        flagged_count = 0
        for eid in recent_ids:
            ftyp, fdata = conn.fetch(eid, "(BODY.PEEK[])")
            if ftyp != "OK" or not fdata:
                continue
            raw_bytes = b""
            for part in fdata:
                if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], (bytes, bytearray)):
                    raw_bytes = bytes(part[1])
                    break
            if not raw_bytes:
                continue
            row = parse_raw_email_bytes(raw_bytes, uid=eid.decode("ascii", errors="ignore"))
            emails.append(row)
            if row.get("security_warning"):
                flagged_count += 1
            elif row.get("actionable"):
                action_items.append(f"{row['subject']} (from {row['from'][:40]})")
        return {
            "ok": True,
            "configured": True,
            "read_only": True,
            "unread_only": unread_only,
            "count": len(emails),
            "flagged_injection": flagged_count,
            "action_items": action_items[:8],
            "emails": emails,
            "summary": (
                f"Checked {len(emails)} {'unread ' if unread_only else ''}Gmail message(s) read-only: "
                f"{len(action_items)} actionable, {flagged_count} injection-flagged."
            ),
        }
    except Exception as exc:
        return {"ok": False, "configured": True, "read_only": True, "error": redact_secrets(f"Gmail IMAP read failed: {type(exc).__name__}: {str(exc)[:140]}")}
    finally:
        if conn is not None:
            try:
                conn.logout()
            except Exception:
                pass
