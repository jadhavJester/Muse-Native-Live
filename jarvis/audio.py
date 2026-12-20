"""Audio utilities: microphone framing, RMS energy, chimes, and PCM playback."""

from __future__ import annotations

import asyncio
import logging
import queue
import threading
from typing import AsyncIterator, Callable

import numpy as np
import sounddevice as sd

log = logging.getLogger(__name__)

# 80 ms frame at 16 kHz — matches openWakeWord's optimal frame length
WAKE_CHUNK_SAMPLES = 1280


def rms_int16(pcm_bytes: bytes) -> float:
    """Compute root-mean-square amplitude for 16-bit little-endian mono PCM."""
    if not pcm_bytes:
        return 0.0
    samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32)
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(samples * samples)))


def _make_tone(
    freqs: list[tuple[float, float]],
    sample_rate: int = 24000,
    amplitude: float = 0.16,
) -> np.ndarray:
    """Generate a smooth sequence of soft sine-wave chimes."""
    segments: list[np.ndarray] = []
    for freq, duration in freqs:
        n = int(sample_rate * duration)
        t = np.linspace(0.0, duration, n, endpoint=False)
        wave = np.sin(2.0 * np.pi * freq * t)
        # Apply gentle fade-in / fade-out envelope to avoid clicks
        fade = min(n // 4, int(sample_rate * 0.015))
        if fade > 0:
            window = np.ones(n, dtype=np.float32)
            ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
            window[:fade] = ramp
            window[-fade:] = ramp[::-1]
            wave = wave * window
        segments.append((wave * amplitude).astype(np.float32))
    return np.concatenate(segments)


def _make_wake_chime(sample_rate: int = 24000, amplitude: float = 0.22) -> np.ndarray:
    """Synthesize a warm Siri/Google-Dot-style ascending glass-bell 'drrrrrn' wake chime."""
    total_dur = 0.42
    n = int(sample_rate * total_dur)
    t = np.linspace(0.0, total_dur, n, endpoint=False, dtype=np.float32)
    out = np.zeros(n, dtype=np.float32)

    # Rapid soft pickup notes gliding into a resonant major-9th bell chord ("drrrrrn")
    # (start_s, freq_hz, decay_rate, weight)
    partials = [
        (0.000, 392.00, 22.0, 0.38),   # G4 quick pickup
        (0.032, 493.88, 20.0, 0.42),   # B4
        (0.064, 587.33, 10.5, 0.65),   # D5 resonant core
        (0.082, 739.99, 9.5, 0.50),    # F#5 warm shimmer
        (0.095, 880.00, 8.5, 0.55),    # A5
        (0.110, 1174.66, 9.0, 0.35),   # D6 airy glass overtone
    ]
    for start_s, freq, decay, weight in partials:
        mask = t >= start_s
        dt = t[mask] - start_s
        # Soft 8ms attack + smooth exponential bell decay + subtle 2nd harmonic warmth
        attack = np.minimum(1.0, dt / 0.008)
        env = attack * np.exp(-decay * dt)
        tone = np.sin(2.0 * np.pi * freq * dt) + 0.22 * np.sin(2.0 * np.pi * (freq * 2.0) * dt)
        out[mask] += (weight * env * tone).astype(np.float32)

    peak = float(np.max(np.abs(out))) or 1.0
    return (out / peak * amplitude).astype(np.float32)


def play_chime(
    kind: str,
    output_device: int | None = None,
    enabled: bool = True,
    blocking: bool = True,
) -> float:
    """Play a subtle feedback chime (ready, wake, ack, error). Returns duration in seconds."""
    if not enabled:
        return 0.0
    patterns: dict[str, list[tuple[float, float]]] = {
        "ready": [(440.0, 0.06), (554.37, 0.06), (659.25, 0.1)],  # A4 -> C#5 -> E5
        "ack": [(659.25, 0.06)],                                   # E5
        "error": [(330.0, 0.12), (246.94, 0.18)],                  # E4 -> B3
    }
    try:
        if kind == "wake":
            samples = _make_wake_chime(sample_rate=24000)
        else:
            freqs = patterns.get(kind)
            if not freqs:
                return 0.0
            samples = _make_tone(freqs, sample_rate=24000)
        sd.play(samples, samplerate=24000, device=output_device, blocking=blocking)
        return len(samples) / 24000.0
    except Exception as exc:  # pragma: no cover - hardware dependent
        log.debug("Failed to play chime '%s': %s", kind, exc)
        return 0.0


class MicStream:
    """Async iterator yielding 80ms 16-bit mono PCM chunks from the microphone."""

    def __init__(
        self,
        sample_rate: int = 16000,
        chunk_samples: int = WAKE_CHUNK_SAMPLES,
        device: int | None = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.chunk_samples = chunk_samples
        self.device = device
        self._stream: sd.InputStream | None = None
        self._queue: asyncio.Queue[bytes] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def _callback(self, indata: np.ndarray, frames: int, time_info, status) -> None:
        if status:
            log.debug("Mic stream status: %s", status)
        if self._loop is None or self._queue is None:
            return
        chunk = bytes(indata)

        def _push() -> None:
            assert self._queue is not None
            if self._queue.full():
                try:
                    self._queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            self._queue.put_nowait(chunk)

        self._loop.call_soon_threadsafe(_push)

    def __enter__(self) -> "MicStream":
        self._loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue(maxsize=100)
        self._stream = sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="int16",
            blocksize=self.chunk_samples,
            device=self.device,
            callback=self._callback,
        )
        self._stream.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            finally:
                self._stream = None

    def drain(self) -> None:
        """Discard stale buffered audio (e.g., right after TTS finishes)."""
        if self._queue is None:
            return
        while True:
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break

    async def read(self, timeout: float | None = None) -> bytes:
        assert self._queue is not None, "MicStream must be used as a context manager"
        if timeout is None:
            return await self._queue.get()
        return await asyncio.wait_for(self._queue.get(), timeout=timeout)

    async def chunks(self) -> AsyncIterator[bytes]:
        while True:
            yield await self.read()


class PCMPlayer:
    """Thread-safe streaming 16-bit mono PCM player with instant cancellation."""

    def __init__(
        self,
        sample_rate: int = 24000,
        device: int | None = None,
        prebuffer_ms: int = 120,
        on_level: Callable[[float], None] | None = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.device = device
        self.prebuffer_bytes = int(sample_rate * 2 * (prebuffer_ms / 1000.0))
        self.on_level = on_level
        self._queue: queue.Queue[bytes | None] = queue.Queue()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="jarvis-tts-player", daemon=True)
        self._thread.start()

    def write(self, pcm_bytes: bytes) -> None:
        if pcm_bytes and not self._stop_event.is_set():
            self._queue.put(pcm_bytes)

    def finish(self) -> None:
        """Signal end of stream and wait for queued audio to finish playing."""
        self._queue.put(None)
        if self._thread is not None:
            self._thread.join(timeout=60)
            self._thread = None

    def stop_now(self) -> None:
        """Interrupt playback immediately (used for barge-in or Ctrl+C)."""
        self._stop_event.set()
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        self._queue.put(None)
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None

    def _run(self) -> None:
        buffered = bytearray()
        started = False
        try:
            with sd.OutputStream(
                samplerate=self.sample_rate,
                channels=1,
                dtype="int16",
                device=self.device,
            ) as stream:
                while not self._stop_event.is_set():
                    try:
                        chunk = self._queue.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    if chunk is None:
                        if not started and buffered and not self._stop_event.is_set():
                            stream.write(np.frombuffer(bytes(buffered), dtype=np.int16))
                        break
                    if not started:
                        buffered.extend(chunk)
                        if len(buffered) >= self.prebuffer_bytes:
                            stream.write(np.frombuffer(bytes(buffered), dtype=np.int16))
                            buffered.clear()
                            started = True
                    else:
                        # Ensure even byte length for int16 framing
                        if len(chunk) % 2 != 0:
                            chunk = chunk[:-1]
                        if chunk:
                            if self.on_level is not None:
                                self.on_level(min(1.0, rms_int16(chunk) / 6500.0))
                            stream.write(np.frombuffer(chunk, dtype=np.int16))
                if self._stop_event.is_set():
                    stream.abort()
        except Exception as exc:  # pragma: no cover - hardware dependent
            log.error("Audio playback error: %s", exc)
