"""Direct local file, CSV, ZIP, and optional PDF extraction tools (safe path-scoped)."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any
import zipfile

from .injection_guard import scan_untrusted_text
from .safety import ROOT_DIR, redact_secrets


_ALLOWED_ROOTS = (
    Path.home().resolve(),
    ROOT_DIR.resolve(),
)
_TEXT_EXTS = frozenset({".txt", ".md", ".json", ".csv", ".log", ".py", ".js", ".html", ".xml", ".yaml", ".yml", ".ini", ".cfg"})
_DENIED_DIR_NAMES = frozenset({
    ".ssh", ".aws", ".docker", ".gnupg", ".kube", ".azure", ".gcloud", ".git",
    "appdata", ".chrome-profile", "bridge",
})
_DENIED_FILE_NAMES = frozenset({
    ".env", ".npmrc", ".pypirc", "id_rsa", "id_ed25519", "id_dsa", "id_ecdsa",
    "credentials", "credentials.json", "cookies", "login data", "web data",
    "skyfall_actions.log", "skyfall_memory.db", "voice_profile.npz", "pairing.json",
})
_DENIED_EXTS = frozenset({".pem", ".key", ".pfx", ".p12", ".kdbx", ".db", ".sqlite", ".sqlite3", ".npz"})


def _is_sensitive_path(p: Path) -> bool:
    name_low = p.name.lower()
    if name_low in _DENIED_FILE_NAMES or name_low.startswith(".env."):
        return True
    if p.suffix.lower() in _DENIED_EXTS:
        return True
    for part in p.parts:
        if part.lower() in _DENIED_DIR_NAMES:
            return True
    return False


def _safe_user_path(raw: str) -> Path | None:
    try:
        p = Path(str(raw)).expanduser().resolve()
    except Exception:
        return None
    if _is_sensitive_path(p):
        return None
    for root in _ALLOWED_ROOTS:
        try:
            p.relative_to(root)
            return p
        except ValueError:
            continue
    return None


def list_recent_downloads(limit: int = 12, suffix: str = "") -> dict[str, Any]:
    """List newest files in ~/Downloads safely (read-only)."""
    dl = Path.home() / "Downloads"
    if not dl.is_dir():
        return {"ok": False, "error": "Downloads folder not found."}
    sfx = suffix.strip().lower()
    files = []
    for p in dl.iterdir():
        if not p.is_file():
            continue
        if sfx and not p.name.lower().endswith(sfx):
            continue
        try:
            st = p.stat()
            files.append({"name": p.name, "path": str(p), "size_kb": round(st.st_size / 1024.0, 1), "mtime": int(st.st_mtime)})
        except OSError:
            continue
    files.sort(key=lambda x: x["mtime"], reverse=True)
    return {"ok": True, "count": len(files[:limit]), "files": files[: max(1, min(40, int(limit)))]}


def read_csv_preview(path: str, max_rows: int = 20) -> dict[str, Any]:
    """Parse a user-scoped CSV file into structured rows without opening Excel."""
    p = _safe_user_path(path)
    if p is None or not p.is_file():
        return {"ok": False, "error": f"CSV path missing, sensitive, or outside user folder: {path!r}"}
    if p.suffix.lower() != ".csv":
        return {"ok": False, "error": "read_csv_preview only allows .csv files."}
    cap = max(1, min(80, int(max_rows)))
    rows: list[list[str]] = []
    try:
        with p.open("r", encoding="utf-8", errors="replace", newline="") as fh:
            reader = csv.reader(fh)
            for row in reader:
                rows.append([redact_secrets(c)[:160] for c in row[:20]])
                if len(rows) >= cap:
                    break
        joined = "\n".join(",".join(r) for r in rows)
        inj = scan_untrusted_text(joined)
        out: dict[str, Any] = {"ok": True, "path": str(p), "rows": rows, "row_count": len(rows)}
        if inj["flagged"]:
            out["security_warning"] = inj["warning"]
            out["injection_matches"] = inj["matches"]
        return out
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def extract_file_text(path: str, max_chars: int = 4000) -> dict[str, Any]:
    """Read text from user-scoped text/code/zip/PDF files with prompt-injection scanning."""
    p = _safe_user_path(path)
    if p is None or not p.is_file():
        return {"ok": False, "error": f"File missing or outside user folder: {path!r}"}
    cap = max(200, min(12000, int(max_chars)))
    ext = p.suffix.lower()
    try:
        if ext == ".zip":
            with zipfile.ZipFile(p, "r") as zf:
                names = zf.namelist()[:120]
            text = "\n".join(names)[:cap]
            return {"ok": True, "kind": "zip_listing", "path": str(p), "entries": len(names), "text": text}
        if ext == ".pdf":
            try:
                import pypdf
                reader = pypdf.PdfReader(str(p))
                chunks = [(pg.extract_text() or "") for pg in reader.pages[:15]]
                text = redact_secrets("\n".join(chunks))[:cap]
            except ImportError:
                return {"ok": False, "error": "PDF text extraction needs optional package 'pypdf' (not installed)."}
        elif ext in _TEXT_EXTS:
            text = redact_secrets(p.read_text(encoding="utf-8", errors="replace"))[:cap]
        else:
            return {"ok": False, "error": f"Unsupported file type {ext!r} (supports text/code/csv/json/zip/pdf)."}
        inj = scan_untrusted_text(text)
        out: dict[str, Any] = {"ok": True, "kind": ext.lstrip("."), "path": str(p), "chars": len(text), "text": text}
        if inj["flagged"]:
            out["security_warning"] = inj["warning"]
            out["injection_matches"] = inj["matches"]
        return out
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
