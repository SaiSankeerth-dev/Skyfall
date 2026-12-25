"""Offline Windows wake-word listener ('Skyfall wake up') with local spectral voiceprint gating.

Zero cloud calls and zero extra downloads: uses built-in Windows System.Speech.Recognition for
phrase detection plus an optional NumPy spectral-envelope voiceprint enrolled by the user.
Note: Spectral voiceprints filter out noticeably different voices/background audio, but are NOT
cryptographic biometric anti-spoofing against voice clones or recordings.
"""

from __future__ import annotations

from collections import deque
import json
from pathlib import Path
import subprocess
import threading
import time
from typing import Callable

import numpy as np
import sounddevice as sd


ROOT_DIR = Path(__file__).resolve().parent.parent
VOICE_PROFILE_PATH = ROOT_DIR / "voice_profile.npz"
SAMPLE_RATE = 16000
BLOCK_SAMPLES = 800  # 50 ms blocks
RING_SECONDS = 2.4

_SPEECH_PS_SCRIPT = r"""
Add-Type -AssemblyName System.Speech
$eng = New-Object System.Speech.Recognition.SpeechRecognitionEngine
$choices = New-Object System.Speech.Recognition.Choices
$choices.Add([string[]]@('skyfall wake up', 'wake up skyfall', 'hey skyfall', 'skyfall sleep'))
$gb = New-Object System.Speech.Recognition.GrammarBuilder
$gb.Append($choices)
$eng.LoadGrammar((New-Object System.Speech.Recognition.Grammar $gb))
$eng.SetInputToDefaultAudioDevice()
$eng.RecognizeAsync([System.Speech.Recognition.RecognizeMode]::Multiple)
$eng.add_SpeechRecognized({
    param($sender, $e)
    $t = $e.Result.Text.ToLowerInvariant()
    $c = [math]::Round($e.Result.Confidence, 3)
    [Console]::Out.WriteLine("HEARD|$c|$t")
    [Console]::Out.Flush()
})
[Console]::Out.WriteLine("READY")
[Console]::Out.Flush()
while ($true) {
    $line = [Console]::In.ReadLine()
    if ($line -eq 'QUIT' -or $null -eq $line) { break }
}
$eng.RecognizeAsyncCancel()
$eng.Dispose()
"""


def extract_voice_embedding(pcm_int16: np.ndarray, sample_rate: int = SAMPLE_RATE) -> np.ndarray | None:
    """Compute a normalized spectral + pitch + cadence vector from 16 kHz PCM16 audio."""
    samples = pcm_int16.astype(np.float32).flatten()
    if samples.size < sample_rate // 3:
        return None
    samples = samples / 32768.0
    # Trim silence using RMS energy gate (keep frames >= 20% of peak frame energy).
    frame = 512
    hop = 256
    frames = []
    for start in range(0, samples.size - frame + 1, hop):
        chunk = samples[start : start + frame]
        rms = float(np.sqrt(np.mean(chunk * chunk)))
        frames.append((rms, chunk))
    if not frames:
        return None
    peak_rms = max(r for r, _ in frames)
    if peak_rms < 0.006:
        return None
    voiced = [c for r, c in frames if r >= peak_rms * 0.22]
    if len(voiced) < 4:
        return None

    win = np.hanning(frame).astype(np.float32)
    freqs = np.fft.rfftfreq(frame, d=1.0 / sample_rate)
    # 24 log-spaced energy bands spanning 80 Hz -> 5200 Hz (captures speaker timbre & formants).
    edges = np.geomspace(80.0, 5200.0, 25)
    band_vecs = []
    zcr_vals = []
    pitches = []
    for c in voiced:
        w = c * win
        mag = np.abs(np.fft.rfft(w)) + 1e-7
        log_mag = np.log(mag)
        bands = []
        for i in range(24):
            mask = (freqs >= edges[i]) & (freqs < edges[i + 1])
            bands.append(float(np.mean(log_mag[mask])) if np.any(mask) else 0.0)
        b_arr = np.asarray(bands, dtype=np.float32)
        b_arr -= np.mean(b_arr)  # volume/mic-gain invariant spectral shape
        band_vecs.append(b_arr)
        zcr_vals.append(float(np.mean(np.abs(np.diff(np.signbit(c))))))
        # Coarse F0 autocorrelation estimate between 70 Hz and 340 Hz.
        ac = np.correlate(c, c, mode="full")[frame - 1 :]
        lo, hi = int(sample_rate / 340), min(len(ac) - 1, int(sample_rate / 70))
        if hi > lo and ac[0] > 1e-6:
            lag = lo + int(np.argmax(ac[lo:hi]))
            if ac[lag] / ac[0] > 0.28:
                pitches.append(sample_rate / lag)

    mean_bands = np.mean(np.stack(band_vecs, axis=0), axis=0)
    std_bands = np.std(np.stack(band_vecs, axis=0), axis=0) * 0.35
    f0_norm = (float(np.median(pitches)) - 180.0) / 100.0 if pitches else 0.0
    zcr_norm = (float(np.mean(zcr_vals)) - 0.08) * 10.0
    # Weight pitch gently alongside spectral envelope so different voices separate clearly.
    vec = np.concatenate([mean_bands, std_bands, np.asarray([f0_norm * 1.8, zcr_norm * 0.6], dtype=np.float32)])
    norm = float(np.linalg.norm(vec))
    if norm < 1e-6:
        return None
    return vec / norm


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    na, nb = float(np.linalg.norm(a)), float(np.linalg.norm(b))
    if na < 1e-6 or nb < 1e-6:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def save_voice_profile(embedding: np.ndarray, path: Path = VOICE_PROFILE_PATH) -> None:
    np.savez(path, embedding=embedding.astype(np.float32), created_at=np.array([time.time()]))


def load_voice_profile(path: Path = VOICE_PROFILE_PATH) -> np.ndarray | None:
    if not path.is_file():
        return None
    try:
        data = np.load(path)
        vec = data["embedding"].astype(np.float32)
        return vec if vec.ndim == 1 and vec.size > 0 else None
    except Exception:
        return None


def enroll_voice_from_mic(seconds: float = 4.0, path: Path = VOICE_PROFILE_PATH) -> dict:
    """Record the user's voice for ~4s and save a local spectral voiceprint."""
    total = int(SAMPLE_RATE * max(2.0, min(8.0, seconds)))
    rec = sd.rec(total, samplerate=SAMPLE_RATE, channels=1, dtype="int16")
    sd.wait()
    emb = extract_voice_embedding(rec, SAMPLE_RATE)
    if emb is None:
        return {"ok": False, "error": "Voice was too quiet or short. Speak clearly: 'Skyfall, wake up.'"}
    save_voice_profile(emb, path)
    return {"ok": True, "path": str(path), "dim": int(emb.size)}


class WakeWordListener:
    """Runs offline Windows SAPI phrase spotting + optional voiceprint verification when idle."""

    def __init__(
        self,
        on_wake: Callable[[float], None],
        on_sleep: Callable[[], None],
        on_status: Callable[[str], None] | None = None,
        on_rejected: Callable[[float], None] | None = None,
        threshold: float = 0.80,
        min_confidence: float = 0.55,
    ) -> None:
        self.on_wake = on_wake
        self.on_sleep = on_sleep
        self.on_status = on_status
        self.on_rejected = on_rejected
        self.threshold = float(threshold)
        self.min_confidence = float(min_confidence)
        self._enabled = False
        self._paused_for_session = False
        self._proc: subprocess.Popen[str] | None = None
        self._thread: threading.Thread | None = None
        self._stream: sd.InputStream | None = None
        self._ring: deque[np.ndarray] = deque(maxlen=int(RING_SECONDS * SAMPLE_RATE / BLOCK_SAMPLES))
        self._lock = threading.Lock()
        self._profile: np.ndarray | None = load_voice_profile()

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def voice_locked(self) -> bool:
        return self._profile is not None

    def reload_profile(self) -> bool:
        self._profile = load_voice_profile()
        return self._profile is not None

    def _emit_status(self, msg: str) -> None:
        if self.on_status:
            try:
                self.on_status(msg)
            except Exception:
                pass

    def _on_audio(self, indata: np.ndarray, _frames: int, _time: object, _status: object) -> None:
        self._ring.append(indata.copy())

    def _verify_recent_audio(self) -> tuple[bool, float]:
        if self._profile is None:
            return True, 1.0  # No voiceprint enrolled yet -> allow phrase until user enrolls.
        if not self._ring:
            return False, 0.0
        pcm = np.concatenate(list(self._ring), axis=0)
        emb = extract_voice_embedding(pcm, SAMPLE_RATE)
        if emb is None:
            return False, 0.0
        sim = cosine_similarity(emb, self._profile)
        return sim >= self.threshold, sim

    def pause_for_session(self, paused: bool) -> None:
        self._paused_for_session = paused
        if paused:
            self._stop_backends()
        elif self._enabled:
            self._start_backends()

    def start(self) -> None:
        if self._enabled:
            return
        self._enabled = True
        self._profile = load_voice_profile()
        if not self._paused_for_session:
            self._start_backends()

    def stop(self) -> None:
        self._enabled = False
        self._stop_backends()

    def _start_backends(self) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return
            self._ring.clear()
            try:
                self._stream = sd.InputStream(
                    samplerate=SAMPLE_RATE,
                    channels=1,
                    dtype="int16",
                    blocksize=BLOCK_SAMPLES,
                    callback=self._on_audio,
                )
                self._stream.start()
            except Exception:
                self._stream = None
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self._proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", _SPEECH_PS_SCRIPT],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
                creationflags=creation_flags,
            )
            self._thread = threading.Thread(target=self._reader_loop, args=(self._proc,), daemon=True)
            self._thread.start()

    def _stop_backends(self) -> None:
        with self._lock:
            proc, self._proc = self._proc, None
            stream, self._stream = self._stream, None
        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin:
                    proc.stdin.write("QUIT\n")
                    proc.stdin.flush()
            except Exception:
                pass
            try:
                proc.terminate()
            except Exception:
                pass
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass

    def _reader_loop(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            if line == "READY":
                lock_txt = "voice-locked" if self._profile is not None else "any voice — Enroll Voice to lock"
                self._emit_status(f"Wake word ready ({lock_txt}).")
                continue
            if line.startswith("HEARD|"):
                parts = line.split("|", 2)
                if len(parts) != 3:
                    continue
                try:
                    conf = float(parts[1])
                except ValueError:
                    conf = 0.0
                phrase = parts[2].lower().strip()
                if conf < self.min_confidence or self._paused_for_session or not self._enabled:
                    continue
                ok, sim = self._verify_recent_audio()
                if not ok:
                    if self.on_rejected:
                        self.on_rejected(sim)
                    continue
                if "sleep" in phrase:
                    self.on_sleep()
                else:
                    self.on_wake(sim)
