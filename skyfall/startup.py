"""Windows Startup folder installer for silent background Skyfall Orb launch."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys


STARTUP_DIR = Path(os.getenv("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
LAUNCHER_PATH = STARTUP_DIR / "Skyfall.vbs"
ROOT_DIR = Path(__file__).resolve().parent.parent
MAIN_PY = ROOT_DIR / "skyfall" / "main.py"


def _find_pythonw() -> str:
    cur = Path(sys.executable)
    cand = cur.with_name("pythonw.exe")
    if cand.is_file():
        return str(cand)
    found = shutil.which("pythonw") or shutil.which("pythonw.exe")
    if found:
        return found
    local_py = Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / "Python" / "Python313" / "pythonw.exe"
    if local_py.is_file():
        return str(local_py)
    return "pythonw.exe"


def is_autostart_enabled() -> bool:
    return LAUNCHER_PATH.is_file()


def enable_autostart(wake: bool = True, hidden: bool = True) -> dict:
    if not STARTUP_DIR.is_dir():
        return {"ok": False, "error": f"Startup directory not found: {STARTUP_DIR}"}
    exe = _find_pythonw()
    if hidden and wake:
        args = "--hidden --wake"
    elif wake:
        args = "--orb --wake"
    else:
        args = "--orb"
    def _vbs_q(val: str) -> str:
        return val.replace('"', '""')

    cmd = f'""{_vbs_q(exe)}"" ""{_vbs_q(str(MAIN_PY))}"" {args}'
    vbs = (
        'Set sh = CreateObject("WScript.Shell")\n'
        f'sh.CurrentDirectory = "{_vbs_q(str(ROOT_DIR))}"\n'
        f'sh.Run "{cmd}", 0, False\n'
    )
    LAUNCHER_PATH.write_text(vbs, encoding="utf-8")
    return {"ok": True, "path": str(LAUNCHER_PATH), "args": args}


def disable_autostart() -> dict:
    if LAUNCHER_PATH.is_file():
        LAUNCHER_PATH.unlink()
    return {"ok": True, "enabled": False}
