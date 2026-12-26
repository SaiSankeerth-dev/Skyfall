"""Offline Windows 11 OCR using built-in Windows.Media.Ocr.OcrEngine (zero downloads)."""

from __future__ import annotations

import atexit
import io
import json
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
from typing import Any

from .desktop import capture_screen_jpeg
from .safety import redact_secrets
from PIL import Image

_OCR_SCRIPT_PATH = Path(__file__).resolve().parent / "_win_ocr.ps1"
_OCR_WORKER_PATH = Path(__file__).resolve().parent / "_win_ocr_worker.ps1"


_OCR_PS_SCRIPT = r"""
param([string]$ImgPath)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Storage.StorageFile, Windows.Foundation, ContentType=WindowsRuntime]

function Await($WinRtTask, $ResultType) {
    $asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    })[0].MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}

$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImgPath)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $engine) { Write-Output '[]'; exit 0 }
$result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])

$lines = @()
foreach ($ln in $result.Lines) {
    $x1 = 1e9; $y1 = 1e9; $x2 = 0.0; $y2 = 0.0
    foreach ($w in $ln.Words) {
        $r = $w.BoundingRect
        if ($r.X -lt $x1) { $x1 = $r.X }
        if ($r.Y -lt $y1) { $y1 = $r.Y }
        if (($r.X + $r.Width) -gt $x2) { $x2 = $r.X + $r.Width }
        if (($r.Y + $r.Height) -gt $y2) { $y2 = $r.Y + $r.Height }
    }
    $cleanTxt = ($ln.Text -replace '[\x00-\x1F]', ' ').Trim()
    $lines += [pscustomobject]@{
        text = $cleanTxt
        x1 = [math]::Round($x1, 1)
        y1 = [math]::Round($y1, 1)
        x2 = [math]::Round($x2, 1)
        y2 = [math]::Round($y2, 1)
    }
}
$stream.Dispose()
$lines | ConvertTo-Json -Compress -Depth 3
"""


class _PersistentOcrWorker:
    """Keeps one hidden WinRT Windows.Media.Ocr PowerShell process warm (~10x faster repeat OCR)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._out_q: queue.Queue[str | None] = queue.Queue()
        self._reader: threading.Thread | None = None

    def _stop_unlocked(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.write("__QUIT__\n")
                    proc.stdin.flush()
            except Exception:
                pass
            try:
                proc.terminate()
                proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            for pipe in (proc.stdin, proc.stdout):
                if pipe is not None:
                    try:
                        pipe.close()
                    except Exception:
                        pass
        while not self._out_q.empty():
            try:
                self._out_q.get_nowait()
            except Exception:
                break

    def _ensure_unlocked(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        if not _OCR_WORKER_PATH.is_file():
            return False
        self._stop_unlocked()
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(_OCR_WORKER_PATH)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creation_flags,
            )
        except Exception:
            return False

        q: queue.Queue[str | None] = queue.Queue()

        def _pump() -> None:
            assert proc.stdout is not None
            try:
                for line in proc.stdout:
                    q.put(line.rstrip("\r\n"))
            except Exception:
                pass
            finally:
                q.put(None)

        th = threading.Thread(target=_pump, daemon=True)
        th.start()
        self._proc = proc
        self._out_q = q
        self._reader = th
        try:
            ready = q.get(timeout=8.0)
        except queue.Empty:
            self._stop_unlocked()
            return False
        if ready is None or ready.strip() != "READY":
            self._stop_unlocked()
            return False
        return True

    def recognize(self, img_path: Path, timeout_s: float = 8.0) -> str | None:
        with self._lock:
            if not self._ensure_unlocked() or self._proc is None or self._proc.stdin is None:
                return None
            # Drain any stale line before sending path.
            while not self._out_q.empty():
                try:
                    self._out_q.get_nowait()
                except Exception:
                    break
            try:
                self._proc.stdin.write(f"{img_path}\n")
                self._proc.stdin.flush()
                line = self._out_q.get(timeout=timeout_s)
            except Exception:
                self._stop_unlocked()
                return None
            if line is None:
                self._stop_unlocked()
                return None
            return line.strip()

    def close(self) -> None:
        with self._lock:
            self._stop_unlocked()


_OCR_WORKER = _PersistentOcrWorker()
atexit.register(_OCR_WORKER.close)


def ocr_image_path(img_path: Path, img_w: int, img_h: int, max_lines: int = 80) -> list[dict[str, Any]]:
    """Run offline Windows.Media.Ocr via persistent warm worker (falls back to bundled one-shot script)."""
    raw = _OCR_WORKER.recognize(img_path)
    if raw is None:
        script_file = _OCR_SCRIPT_PATH
        if not script_file.is_file():
            script_file.write_text(_OCR_PS_SCRIPT, encoding="utf-8")
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script_file), "-ImgPath", str(img_path)],
            capture_output=True,
            text=True,
            timeout=12,
            creationflags=creation_flags,
            check=False,
        )
        raw = (proc.stdout or "").strip()
    if not raw:
        return []
    parsed = json.loads(raw, strict=False)
    if isinstance(parsed, dict):
        parsed = [parsed]
    out: list[dict[str, Any]] = []
    w = max(1, img_w)
    h = max(1, img_h)
    for item in parsed[:max_lines]:
        txt = str(item.get("text", "")).strip()
        if not txt:
            continue
        x1 = float(item.get("x1", 0))
        y1 = float(item.get("y1", 0))
        x2 = float(item.get("x2", 0))
        y2 = float(item.get("y2", 0))
        nx1 = max(0, min(1000, round(x1 * 1000.0 / w)))
        ny1 = max(0, min(1000, round(y1 * 1000.0 / h)))
        nx2 = max(0, min(1000, round(x2 * 1000.0 / w)))
        ny2 = max(0, min(1000, round(y2 * 1000.0 / h)))
        out.append(
            {
                "text": redact_secrets(txt)[:120],
                "center_norm": [(nx1 + nx2) // 2, (ny1 + ny2) // 2],
                "rect_norm": [nx1, ny1, nx2, ny2],
            }
        )
    return out


def ocr_screen(max_width: int = 1440, max_lines: int = 80) -> dict[str, Any]:
    """Capture the primary screen and extract visible text lines + normalized coordinates offline."""
    jpg_bytes, _bounds = capture_screen_jpeg(max_width=max_width, quality=88)
    img = Image.open(io.BytesIO(jpg_bytes))
    img_w, img_h = img.size
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
        tmp_path = Path(tf.name)
    try:
        img.save(tmp_path, format="PNG")
        lines = ocr_image_path(tmp_path, img_w, img_h, max_lines=max_lines)
        text = "\n".join(ln["text"] for ln in lines)[:4000]
        return {"ok": True, "engine": "Windows.Media.Ocr", "count": len(lines), "lines": lines, "text": text}
    except Exception as exc:
        return {"ok": False, "error": f"Local OCR failed: {exc}"}
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass


def find_ocr_match(query: str, lines: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Return best matching OCR line for a button/label query."""
    q = query.strip().lower()
    if not q:
        return None
    best = None
    best_score = 0
    for ln in lines:
        txt = str(ln.get("text", "")).strip().lower()
        score = 0
        if txt == q:
            score = 100
        elif txt.startswith(q):
            score = 85
        elif q in txt:
            score = max(55, 78 - max(0, len(txt) - len(q)) // 3)
        if score > best_score:
            best_score = score
            best = ln
    return best
