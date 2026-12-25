"""Local pre-commit / CI secret scanner for Skyfall (never prints raw secret values)."""

from __future__ import annotations

import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKIP_DIRS = {".deps", ".venv", ".chrome-profile", "bridge", "brag-output", "exports", "__pycache__", ".git"}
SKIP_FILES = {".env.example", "check_secrets.py"}
SKIP_EXTS = {".mp4", ".jpg", ".jpeg", ".png", ".ogg", ".mp3", ".db", ".sqlite", ".npz", ".pyc"}

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z\-_]{20,}")),
    ("gemini_aq_key", re.compile(r"AQ\.[A-Za-z0-9_\-]{12,}")),
    ("openai_or_anthropic_sk", re.compile(r"sk-[A-Za-z0-9_\-]{20,}")),
    ("github_token", re.compile(r"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("aws_access_key", re.compile(r"(?:AKIA|ASIA)[0-9A-Z]{16}")),
    ("nvidia_key", re.compile(r"nvapi-[A-Za-z0-9_\-]{16,}")),
    ("groq_key", re.compile(r"gsk_[A-Za-z0-9]{16,}")),
    ("hf_token", re.compile(r"hf_[A-Za-z0-9]{20,}")),
    ("replicate_token", re.compile(r"r8_[A-Za-z0-9]{20,}")),
    ("google_oauth", re.compile(r"ya29\.[A-Za-z0-9_\-]{16,}")),
    ("slack_token", re.compile(r"xox[baprs]-[A-Za-z0-9\-]{10,}")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)


def _candidate_files(staged_only: bool) -> list[pathlib.Path]:
    if staged_only and (ROOT / ".git").is_dir():
        res = subprocess.run(
            ["git", "-C", str(ROOT), "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
            capture_output=True,
            text=True,
            check=False,
        )
        return [ROOT / ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
    out: list[pathlib.Path] = []
    for p in sorted(ROOT.rglob("*")):
        if not p.is_file():
            continue
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        if p.name == ".env" or p.name.startswith(".env.") and p.name != ".env.example":
            continue
        if not staged_only and p.name == "pairing.json":
            continue
        if p.name in SKIP_FILES or p.suffix.lower() in SKIP_EXTS:
            continue
        out.append(p)
    return out


def main() -> int:
    staged = "--staged" in sys.argv
    findings: list[tuple[str, int, str]] = []
    for p in _candidate_files(staged):
        if p.name == ".env" or (p.name.startswith(".env.") and p.name != ".env.example"):
            findings.append((str(p.relative_to(ROOT)), 0, "forbidden_env_file"))
            continue
        if p.name == "pairing.json":
            findings.append((str(p.relative_to(ROOT)), 0, "forbidden_pairing_file"))
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for label, rx in SECRET_PATTERNS:
                if rx.search(line):
                    findings.append((str(p.relative_to(ROOT)), lineno, label))
    if findings:
        print("SECRET_SCAN_FAILED:")
        for rel, ln, label in findings:
            print(f"  {rel}:{ln} [{label}]")
        return 1
    print("SECRET_SCAN_OK (0 leaks)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
