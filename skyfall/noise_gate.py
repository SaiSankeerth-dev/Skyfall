"""Adaptive ambient noise gate & mic floor calibrator for cleaner speech and lower token waste."""

from __future__ import annotations

import threading
import time
import numpy as np


class AdaptiveNoiseGate:
    """Tracks background room noise RMS and gates fan hum / keyboard clacks with smooth hang-time."""

    def __init__(self, initial_floor: float = 0.0004, multiplier: float = 2.0, hang_chunks: int = 12, enabled: bool = False) -> None:
        self._floor = max(0.0002, float(initial_floor))
        self._mult = max(1.3, float(multiplier))
        self._hang_max = max(2, int(hang_chunks))
        self._hang_left = 0
        self.enabled = bool(enabled)
        self._lock = threading.Lock()
        self.gated_chunks = 0
        self.passed_chunks = 0

    @property
    def noise_floor(self) -> float:
        with self._lock:
            return round(self._floor, 5)

    @property
    def threshold(self) -> float:
        with self._lock:
            return round(max(0.0008, min(0.04, self._floor * self._mult)), 5)

    def set_noise_floor(self, rms: float) -> float:
        with self._lock:
            self._floor = max(0.0002, min(0.025, float(rms)))
            self.enabled = True
            return self.threshold

    def allow_chunk(self, pcm_bytes: bytes) -> bool:
        """Return True to stream mic audio; passes all speech by default (opt-in via Calibrate Mic)."""
        if not pcm_bytes:
            return False
        if not self.enabled:
            with self._lock:
                self.passed_chunks += 1
            return True
        arr = np.frombuffer(pcm_bytes, dtype=np.int16)
        if arr.size == 0:
            return False
        rms = float(np.sqrt(np.mean(arr.astype(np.float32) ** 2))) / 32768.0
        with self._lock:
            thr = max(0.0008, min(0.04, self._floor * self._mult))
            if rms >= thr:
                self._hang_left = self._hang_max
                self.passed_chunks += 1
                return True
            # Slowly adapt ambient floor downward/upward only during quiet frames.
            self._floor = max(0.0002, min(0.025, self._floor * 0.96 + rms * 0.04))
            if self._hang_left > 0:
                self._hang_left -= 1
                self.passed_chunks += 1
                return True
            self.gated_chunks += 1
            return False


def calibrate_noise_floor_from_mic(gate: AdaptiveNoiseGate, seconds: float = 1.5, samplerate: int = 16000) -> dict:
    """Measure ambient room noise (keep quiet for ~1.5s) and update the adaptive gate."""
    try:
        import sounddevice as sd
        n = max(1600, int(samplerate * max(0.5, min(3.0, seconds))))
        rec = sd.rec(n, samplerate=samplerate, channels=1, dtype="int16")
        sd.wait()
        arr = rec.reshape(-1).astype(np.float32) / 32768.0
        # Use 60th percentile frame energy so a single bump doesn't skew floor high.
        chunk = max(160, samplerate // 20)
        energies = [
            float(np.sqrt(np.mean(arr[i : i + chunk] ** 2)))
            for i in range(0, len(arr) - chunk + 1, chunk)
        ]
        if not energies:
            return {"ok": False, "error": "No audio samples recorded."}
        energies.sort()
        floor = energies[min(len(energies) - 1, int(len(energies) * 0.6))]
        thr = gate.set_noise_floor(floor)
        return {"ok": True, "noise_floor": round(floor, 5), "threshold": thr, "seconds": round(seconds, 1)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
