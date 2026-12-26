"""Zero-console Skyfall desktop launcher/toggle (runs under signed pythonw.exe)."""

from __future__ import annotations

import ctypes
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent


def _find_skyfall_pids() -> list[int]:
    try:
        r = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-Command",
                "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe' OR Name='python.exe'\" "
                "| Where-Object { $_.CommandLine -match 'skyfall\\.main' } "
                "| Select-Object -ExpandProperty ProcessId",
            ],
            capture_output=True,
            text=True,
            check=False,
            creationflags=0x08000000,  # CREATE_NO_WINDOW
        )
        return [int(line.strip()) for line in r.stdout.splitlines() if line.strip().isdigit()]
    except Exception:
        return []


def _stop_pids(pids: list[int]) -> None:
    for pid in pids:
        try:
            subprocess.run(
                ["taskkill", "/F", "/PID", str(pid)],
                capture_output=True,
                check=False,
                creationflags=0x08000000,
            )
        except Exception:
            pass


def _pythonw_path() -> str:
    venv_pyw = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    if venv_pyw.is_file():
        return str(venv_pyw)
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        return str(exe)
    sibling = exe.with_name("pythonw.exe")
    if sibling.is_file():
        return str(sibling)
    return str(exe)


def main(argv: list[str]) -> int:
    force_stop = "--stop" in argv
    force_start = "--start" in argv
    pids = _find_skyfall_pids()

    if force_stop:
        _stop_pids(pids)
        return 0

    if pids and not force_start:
        # MB_YESNO (0x4) | MB_ICONQUESTION (0x20) | MB_SETFOREGROUND (0x10000); IDYES = 6
        res = ctypes.windll.user32.MessageBoxW(
            0,
            f"Skyfall is running ({len(pids)} process{'es' if len(pids) != 1 else ''}).\n\nStop Skyfall now?",
            "Skyfall",
            0x00010024,
        )
        if res == 6:
            _stop_pids(pids)
        return 0

    if pids:
        return 0

    subprocess.Popen(
        [_pythonw_path(), "-m", "skyfall.main"],
        cwd=str(ROOT),
        creationflags=0x08000000 | 0x00000008,  # CREATE_NO_WINDOW | DETACHED_PROCESS
        close_fds=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
