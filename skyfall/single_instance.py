"""Windows single-instance named mutex lock preventing duplicate Skyfall launches."""

from __future__ import annotations

import ctypes


ERROR_ALREADY_EXISTS = 183
_k32 = ctypes.windll.kernel32
_k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
_k32.CreateMutexW.restype = ctypes.c_void_p
_k32.CloseHandle.argtypes = [ctypes.c_void_p]
_k32.CloseHandle.restype = ctypes.c_bool


class SingleInstanceLock:
    """Acquires a per-user Windows named mutex cleanly without admin rights."""

    def __init__(self, name: str = r"Local\SkyfallDesktopAgentMutex") -> None:
        self.name = name
        self._handle: int | None = None
        self.already_running = False

    def acquire(self) -> bool:
        handle = _k32.CreateMutexW(None, False, self.name)
        if not handle:
            return True  # fail open only if OS mutex unavailable
        last_err = _k32.GetLastError()
        if last_err == ERROR_ALREADY_EXISTS:
            _k32.CloseHandle(handle)
            self.already_running = True
            return False
        self._handle = handle
        self.already_running = False
        return True

    def release(self) -> None:
        if self._handle is not None:
            try:
                _k32.CloseHandle(self._handle)
            except Exception:
                pass
            self._handle = None
