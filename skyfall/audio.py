"""Bidirectional 16kHz/24kHz PCM16 audio engine plus soft synthesized WAV UI chimes."""

from __future__ import annotations

import io
import math
import queue
import subprocess
import struct
import threading
import time
from typing import Callable
import wave
import winsound

import numpy as np
import sounddevice as sd


INPUT_RATE = 16_000
OUTPUT_RATE = 24_000
BLOCK_SAMPLES_IN = 800  # 50 ms @ 16 kHz for lower voice latency


def _synth_chime(notes: tuple[tuple[float, float], ...], sr: int = 24_000, vol: float = 0.16) -> bytes:
    """Synthesize a soft, copyrighted-free in-memory WAV chime with smooth fade envelope."""
    samples: list[int] = []
    for freq, dur_s in notes:
        total = max(1, int(sr * dur_s))
        fade = max(1, min(total // 3, int(sr * 0.025)))
        for i in range(total):
            env = 1.0
            if i < fade:
                env = i / fade
            elif i > total - fade:
                env = (total - i) / fade
            val = vol * env * math.sin(2.0 * math.pi * freq * (i / sr))
            samples.append(max(-32767, min(32767, int(val * 32767))))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buf.getvalue()


_CHIMES: dict[str, bytes] = {
    "start": _synth_chime(((523.25, 0.09), (659.25, 0.09), (783.99, 0.14))),
    "stop": _synth_chime(((587.33, 0.10), (392.00, 0.16))),
    "pause": _synth_chime(((440.00, 0.10),)),
    "resume": _synth_chime(((659.25, 0.09), (783.99, 0.10))),
    "blocked": _synth_chime(((311.13, 0.12), (246.94, 0.16)), vol=0.22),
    "action": _synth_chime(((987.77, 0.045),), vol=0.10),
}


def play_cue(kind: str) -> None:
    """Play a soft synthesized WAV cue without blocking the UI or agent loop."""
    wav_data = _CHIMES.get(kind)
    if not wav_data:
        return

    def _run() -> None:
        try:
            winsound.PlaySound(wav_data, winsound.SND_MEMORY | winsound.SND_NODEFAULT)
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()


_last_tts_lock = threading.Lock()
_last_tts_at: float = 0.0
_last_tts_key: str = ""
_tts_speaking: bool = False
_tts_proc: subprocess.Popen | None = None


def _normalize_tts_key(text: str) -> str:
    """Collapse numbers/extra whitespace so repeated variants of the same error dedupe cleanly."""
    import re
    s = re.sub(r"\d+", "#", text.lower())
    return " ".join(s.split())[:80]


def stop_speech() -> None:
    """Immediately stop any active SAPI spoken message."""
    global _tts_proc, _tts_speaking
    with _last_tts_lock:
        proc = _tts_proc
        _tts_proc = None
        _tts_speaking = False
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
        except Exception:
            pass


def _humanize_error(text: str) -> str:
    """Convert raw technical error strings into one short, plain-English spoken sentence."""
    low = text.lower()
    if "1008" in low or "session not found" in low or "expired" in low:
        return "The live session expired. Reconnecting."
    if "429" in low or "resource_exhausted" in low or "quota" in low:
        return "API rate limit hit. Waiting briefly."
    if "timed out" in low or "timeout" in low:
        return "The request timed out."
    if "port 9222" in low or "not ready" in low:
        return "Debug Chrome is not open."
    if "no visible window matched" in low:
        return "I could not find that window."
    if "not found in" in low and "ui element" in low:
        return "I could not find that button on screen."
    if "paused by user" in low:
        return "Skyfall is paused."
    if "corner failsafe" in low:
        return "Corner safety stop triggered."
    if "blocked by user safety" in low or "blocked by safety" in low:
        return "That action was blocked for safety."
    if "no microphone" in low:
        return "No microphone found. Using text mode."
    if "connection dropped" in low or "closed" in low or "1006" in low:
        return "The connection dropped. Reconnecting."
    if "apierror" in low or "session error" in low:
        return "A connection error occurred."
    # Strip class prefixes like "Tool Error (foo): RuntimeError:"
    import re
    cleaned = re.sub(r"^(?:tool error \([^)]+\)|session error|error)[:.\s-]*", "", text, flags=re.I)
    cleaned = re.sub(r"\b[A-Za-z]+Error:\s*", "", cleaned)
    cleaned = re.sub(r"https?://\S+", "", cleaned)
    cleaned = " ".join(cleaned.split()).split(". ", 1)[0].strip()
    return cleaned[:90] or "Something went wrong."


def speak_error(message: str, cooldown_s: float = 15.0) -> None:
    """Speak one concise plain-English message ONCE via Windows SAPI — never overlaps or repeats."""
    global _last_tts_at, _last_tts_key, _tts_speaking, _tts_proc
    clean = _humanize_error(" ".join(str(message).replace("\n", " ").split()))
    if not clean:
        return
    key = _normalize_tts_key(clean)
    now = time.monotonic()
    with _last_tts_lock:
        # Never overlap: if a message is currently being spoken, drop overlapping calls.
        if _tts_speaking:
            return
        # Never repeat the same error within cooldown_s (default 15s).
        if key == _last_tts_key and (now - _last_tts_at) < cooldown_s:
            return
        # Brief minimum gap between different spoken errors prevents back-to-back chatter.
        if (now - _last_tts_at) < 4.0:
            return
        _last_tts_at = now
        _last_tts_key = key
        _tts_speaking = True

    def _speak() -> None:
        global _tts_proc, _tts_speaking
        import os
        cmd = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.Rate = 1; "
            "$s.Speak($env:SKYFALL_TTS_TEXT)"
        )
        env = os.environ.copy()
        env["SKYFALL_TTS_TEXT"] = clean
        proc = None
        try:
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", cmd],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creation_flags,
            )
            with _last_tts_lock:
                _tts_proc = proc
            proc.wait(timeout=10)
        except Exception:
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
        finally:
            with _last_tts_lock:
                if _tts_proc is proc:
                    _tts_proc = None
                _tts_speaking = False

    threading.Thread(target=_speak, daemon=True).start()


class AudioEngine:
    """Streams microphone PCM16 chunks and plays back 24kHz PCM16 voice replies."""

    def __init__(self, on_mic_chunk: Callable[[bytes], None]) -> None:
        self._on_mic_chunk = on_mic_chunk
        self._mic_muted = False
        self._in_stream: sd.InputStream | None = None
        self._out_stream: sd.OutputStream | None = None
        self._play_queue: queue.Queue[bytes] = queue.Queue(maxsize=200)
        self._play_buf = bytearray()
        self._buf_lock = threading.Lock()
        self._running = False
        self._speaking_until: float = 0.0
        self.mic_level: float = 0.0
        self.mic_available = True
        self.speaker_available = True

    @property
    def is_speaking(self) -> bool:
        return time.monotonic() < self._speaking_until

    def set_muted(self, muted: bool) -> None:
        self._mic_muted = muted

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._start_output()
        self._start_input()

    def _start_output(self) -> None:
        try:
            def out_callback(outdata, frames, _time_info, _status) -> None:
                needed = frames * 2
                with self._buf_lock:
                    while len(self._play_buf) < needed:
                        try:
                            self._play_buf.extend(self._play_queue.get_nowait())
                        except queue.Empty:
                            break
                    take = min(needed, len(self._play_buf))
                    chunk = bytes(self._play_buf[:take])
                    del self._play_buf[:take]
                if take > 0:
                    # Half-duplex echo guard tail prevents laptop speakers from interrupting Skyfall mid-sentence.
                    self._speaking_until = time.monotonic() + 0.18
                if take < needed:
                    chunk += b"\x00" * (needed - take)
                outdata[:, 0] = np.frombuffer(chunk, dtype=np.int16)

            self._out_stream = sd.OutputStream(
                samplerate=OUTPUT_RATE, channels=1, dtype="int16", blocksize=1200, callback=out_callback
            )
            self._out_stream.start()
            self.speaker_available = True
        except Exception:
            self.speaker_available = False
            self._out_stream = None

    def _start_input(self) -> None:
        try:
            def in_callback(indata, _frames, _time_info, _status) -> None:
                if not self._running or self._mic_muted:
                    self.mic_level *= 0.7
                    return
                if self.is_speaking:
                    self.mic_level *= 0.7
                    return
                samples = np.asarray(indata[:, 0], dtype=np.int16)
                rms = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2))) / 32768.0 if samples.size else 0.0
                level = max(0.0, min(1.0, rms * 14.0))
                self.mic_level = max(level, self.mic_level * 0.75)
                self._on_mic_chunk(samples.tobytes())

            self._in_stream = sd.InputStream(
                samplerate=INPUT_RATE, channels=1, dtype="int16", blocksize=BLOCK_SAMPLES_IN, callback=in_callback
            )
            self._in_stream.start()
            self.mic_available = True
        except Exception:
            self.mic_available = False
            self._in_stream = None

    def push_playback(self, pcm24k: bytes) -> None:
        if not self._running or not self.speaker_available or not pcm24k:
            return
        try:
            self._play_queue.put_nowait(pcm24k)
        except queue.Full:
            pass

    def clear_playback(self) -> None:
        with self._buf_lock:
            self._play_buf.clear()
        while True:
            try:
                self._play_queue.get_nowait()
            except queue.Empty:
                break

    def stop(self) -> None:
        self._running = False
        self.clear_playback()
        for stream in (self._in_stream, self._out_stream):
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
        self._in_stream = None
        self._out_stream = None
