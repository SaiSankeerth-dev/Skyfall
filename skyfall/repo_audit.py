"""Read-only GitHub & local repository security inspector (never executes scanned code)."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlparse
import urllib.request

from .injection_guard import scan_untrusted_text
from .safety import SECRET_RE, redact_secrets

_MAX_FILES = 60
_MAX_FILE_BYTES = 120_000
_MAX_FINDINGS = 40
_GITHUB_HOST_RE = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?(?:/tree/([A-Za-z0-9_./-]+))?/?$", re.I)

_SCAN_EXTS = {
    ".py", ".js", ".ts", ".mjs", ".cjs", ".jsx", ".tsx",
    ".ps1", ".psm1", ".bat", ".cmd", ".sh", ".bash",
    ".json", ".toml", ".yml", ".yaml", ".md", ".txt",
}

_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".deps", "dist", "build", ".next"}

_MALWARE_RULES: list[tuple[str, str, str, re.Pattern[str]]] = [
    ("ps_encoded_exec", "critical", "Encoded PowerShell payload execution",
     re.compile(r"(?:powershell|pwsh).*?(?:-enc(?:odedcommand)?\b|frombase64string)", re.I)),
    ("ps_download_exec", "critical", "Remote PowerShell download-and-execute",
     re.compile(r"\b(?:iex|invoke-expression)\s*\(?.*?(?:iwr|invoke-webrequest|downloadstring|net\.webclient)", re.I)),
    ("curl_pipe_shell", "critical", "Pipe remote script straight to shell",
     re.compile(r"\b(?:curl|wget)\b[^\n|]{0,160}\|\s*(?:sh|bash|zsh|pwsh|powershell)", re.I)),
    ("certutil_download", "high", "certutil remote payload download",
     re.compile(r"certutil\b.*?-urlcache", re.I)),
    ("py_b64_exec", "high", "Decoded payload passed to exec/eval",
     re.compile(r"\b(?:exec|eval)\s*\([^)]{0,120}(?:b64decode|zlib\.decompress|codecs\.decode|bytes\.fromhex)", re.I)),
    ("cred_steal_paths", "critical", "References browser cookies, SSH keys, or wallet files",
     re.compile(r"(?:login data|web data|cookies\.sqlite|\.ssh[\\/]id_|metamask|exodus[\\/]wallet|discord[\\/]local storage)", re.I)),
    ("webhook_exfil", "high", "Hardcoded Discord/Telegram exfiltration webhook",
     re.compile(r"(?:discord(?:app)?\.com/api/webhooks/|api\.telegram\.org/bot)", re.I)),
    ("win_persistence", "high", "Windows startup/scheduled-task persistence modification",
     re.compile(r"(?:currentversion\\run|schtasks\s+/create|new-scheduledtask|reg\s+add\s+.*\\run)", re.I)),
    ("destructive_delete", "high", "Broad recursive force deletion",
     re.compile(r"(?:\brm\s+-rf\s+[/~]|\bremove-item\b[^\n]*-recurse[^\n]*-force)", re.I)),
    ("npm_lifecycle_hook", "medium", "Package lifecycle hook executes automatically on install",
     re.compile(r'"(?:preinstall|postinstall|install|prepare)"\s*:\s*"(?![^"]*(?:echo\s|exit\s+0))[^"]+"', re.I)),
    ("subprocess_shell", "medium", "Dynamic shell execution inside code",
     re.compile(r"(?:subprocess\.(?:run|popen|call)\([^)]*shell\s*=\s*true|\bos\.system\s*\()", re.I)),
    ("env_file_read", "medium", "Reads .env or secret environment files directly",
     re.compile(r"(?:open\([^)]*\.env|read_text\([^)]*\.env|get-content[^\n]*\.env)", re.I)),
]


def scan_file_content(rel_path: str, content: str) -> list[dict[str, Any]]:
    """Pure read-only static scan of one file's text."""
    findings: list[dict[str, Any]] = []
    if not content:
        return findings
    low_p = rel_path.lower()
    is_doc = low_p.endswith((".md", ".txt"))
    is_pkg = low_p.endswith("package.json")
    is_setup = low_p.endswith("setup.py")

    lines = content.splitlines()
    for rule_id, severity, desc, rx in _MALWARE_RULES:
        if rule_id == "npm_lifecycle_hook" and not is_pkg:
            continue
        if rule_id == "subprocess_shell" and is_doc:
            continue
        if rule_id == "env_file_read" and is_doc:
            continue
        for idx, line in enumerate(lines, start=1):
            if rx.search(line):
                sev = "high" if (rule_id == "subprocess_shell" and is_setup) else severity
                findings.append({
                    "file": rel_path[:120],
                    "line": idx,
                    "rule": rule_id,
                    "severity": sev,
                    "reason": desc,
                    "snippet": redact_secrets(line.strip())[:140],
                })
                if len(findings) >= 8:
                    break
        if len(findings) >= 8:
            break

    # Secret count only (never emit raw secret text)
    sec_hits = len(SECRET_RE.findall(content))
    if sec_hits:
        findings.append({
            "file": rel_path[:120],
            "line": 0,
            "rule": "hardcoded_secret_pattern",
            "severity": "medium",
            "reason": f"Matched {sec_hits} potential secret/token pattern(s) (redacted).",
            "snippet": "[REDACTED]",
        })

    # Prompt injection check inside README / SKILL.md / docs
    if is_doc:
        inj = scan_untrusted_text(content[:8000])
        if inj.get("flagged"):
            findings.append({
                "file": rel_path[:120],
                "line": 0,
                "rule": "prompt_injection_doc",
                "severity": "high",
                "reason": inj.get("warning") or "Prompt-injection phrasing found inside documentation.",
                "snippet": ", ".join(str(m) for m in (inj.get("matches") or [])[:4])[:120],
            })
    return findings


def _summarize(target: str, source_kind: str, files_scanned: int, skipped: int, findings: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {"critical": 0, "high": 0, "medium": 0}
    for f in findings:
        s = str(f.get("severity", "medium")).lower()
        if s in counts:
            counts[s] += 1
    if counts["critical"] > 0 or counts["high"] > 0:
        verdict = "blocked_high_risk"
        summary = f"BLOCKED — {counts['critical']} critical, {counts['high']} high, {counts['medium']} medium risk indicator(s) across {files_scanned} file(s). Do NOT install until reviewed."
    elif counts["medium"] > 0:
        verdict = "caution"
        summary = f"CAUTION — {counts['medium']} medium indicator(s) across {files_scanned} file(s). Inspect findings before installing."
    else:
        verdict = "safe_to_review"
        summary = f"Clean static read-only scan across {files_scanned} file(s) (0 malware/injection/hook flags). Still confirm before installing."
    return {
        "ok": True,
        "read_only": True,
        "executed_code": False,
        "source": source_kind,
        "target": redact_secrets(target)[:180],
        "files_scanned": files_scanned,
        "files_skipped": skipped,
        "counts": counts,
        "verdict": verdict,
        "requires_user_approval": True,
        "findings": findings[:_MAX_FINDINGS],
        "summary": summary,
    }


def _http_get_text(url: str, max_bytes: int = _MAX_FILE_BYTES, timeout: float = 8.0) -> str:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ("api.github.com", "raw.githubusercontent.com"):
        raise ValueError(f"Blocked non-GitHub URL: {parsed.hostname}")
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Skyfall-ReadOnlyAudit/1.0", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(max_bytes).decode("utf-8", errors="ignore")


def _audit_github_url(url: str) -> dict[str, Any]:
    m = _GITHUB_HOST_RE.match(url.strip())
    if not m:
        return {"ok": False, "error": "Only public https://github.com/<owner>/<repo> URLs or local folder paths are supported."}
    owner, repo, branch = m.group(1), m.group(2), m.group(3) or "HEAD"
    try:
        meta_raw = _http_get_text(f"https://api.github.com/repos/{owner}/{repo}", max_bytes=64_000)
        meta = json.loads(meta_raw)
        if branch == "HEAD":
            branch = str(meta.get("default_branch") or "main")
        tree_raw = _http_get_text(f"https://api.github.com/repos/{owner}/{repo}/git/trees/{branch}?recursive=1", max_bytes=400_000)
        tree = json.loads(tree_raw)
    except Exception as exc:
        return {"ok": False, "read_only": True, "error": redact_secrets(f"GitHub read-only fetch failed: {type(exc).__name__}: {str(exc)[:140]}")}

    blobs = [
        item for item in (tree.get("tree") or [])
        if item.get("type") == "blob"
        and int(item.get("size") or 0) <= _MAX_FILE_BYTES
        and _should_scan_path(str(item.get("path", "")))
    ]
    # Prioritize entrypoints, install scripts, manifests, and SKILL/README docs first.
    blobs.sort(key=lambda b: _priority_rank(str(b.get("path", ""))))
    to_scan = blobs[:_MAX_FILES]
    skipped = max(0, len(blobs) - len(to_scan))
    findings: list[dict[str, Any]] = []
    scanned = 0
    for item in to_scan:
        rel = str(item.get("path", "")).lstrip("/")
        if ".." in Path(rel).parts:
            continue
        raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{rel}"
        try:
            txt = _http_get_text(raw_url, max_bytes=_MAX_FILE_BYTES)
            scanned += 1
            findings.extend(scan_file_content(rel, txt))
        except Exception:
            skipped += 1
        if len(findings) >= _MAX_FINDINGS:
            break
    return _summarize(f"https://github.com/{owner}/{repo}@{branch}", "github_api_readonly", scanned, skipped, findings)


def _should_scan_path(rel_path: str) -> bool:
    p = Path(rel_path)
    if any(part in _SKIP_DIRS for part in p.parts):
        return False
    nm = p.name.lower()
    if nm in ("package.json", "setup.py", "pyproject.toml", "skill.md", "install.ps1", "install.sh", "dockerfile", "makefile"):
        return True
    return p.suffix.lower() in _SCAN_EXTS


def _priority_rank(rel_path: str) -> int:
    nm = Path(rel_path).name.lower()
    if nm in ("install.ps1", "install.sh", "setup.py", "package.json", "pyproject.toml"):
        return 0
    if nm in ("skill.md", "readme.md"):
        return 1
    if nm.endswith((".ps1", ".bat", ".cmd", ".sh")):
        return 2
    if nm.endswith((".py", ".js", ".ts")):
        return 3
    return 4


def _audit_local_dir(path_str: str) -> dict[str, Any]:
    root = Path(path_str).expanduser().resolve()
    if not root.exists():
        return {"ok": False, "read_only": True, "error": f"Path not found: {root}"}
    if root.is_file():
        try:
            txt = root.read_text(encoding="utf-8", errors="ignore")[:_MAX_FILE_BYTES]
        except Exception as exc:
            return {"ok": False, "read_only": True, "error": str(exc)[:140]}
        return _summarize(str(root), "local_readonly", 1, 0, scan_file_content(root.name, txt))

    candidates: list[Path] = []
    for p in root.rglob("*"):
        if not p.is_file() or p.is_symlink():
            continue
        rel = p.relative_to(root).as_posix()
        if not _should_scan_path(rel):
            continue
        candidates.append(p)
    candidates.sort(key=lambda p: _priority_rank(p.relative_to(root).as_posix()))
    to_scan = candidates[:_MAX_FILES]
    skipped = max(0, len(candidates) - len(to_scan))
    findings: list[dict[str, Any]] = []
    scanned = 0
    for p in to_scan:
        try:
            resolved = p.resolve()
            resolved.relative_to(root)  # prevent escape outside root
            if p.stat().st_size > _MAX_FILE_BYTES:
                skipped += 1
                continue
            txt = p.read_text(encoding="utf-8", errors="ignore")
            scanned += 1
            findings.extend(scan_file_content(p.relative_to(root).as_posix(), txt))
        except Exception:
            skipped += 1
        if len(findings) >= _MAX_FINDINGS:
            break
    return _summarize(str(root), "local_readonly", scanned, skipped, findings)


def audit_repo_readonly(target: str) -> dict[str, Any]:
    """Run a strict read-only static malware/supply-chain audit on a GitHub URL or local folder."""
    clean = str(target or "").strip()
    if not clean:
        return {"ok": False, "read_only": True, "error": "Provide a https://github.com/<owner>/<repo> URL or local folder path."}
    if clean.lower().startswith(("http://", "https://")):
        return _audit_github_url(clean)
    return _audit_local_dir(clean)
