"""Offline wake-word detectors: Vosk (supports standalone 'jarvis') and openWakeWord."""

from __future__ import annotations

import json
import logging
import re
import time
import urllib.request
import zipfile
from pathlib import Path

import numpy as np

from jarvis.config import Settings
from jarvis.paths import get_app_dir

log = logging.getLogger(__name__)

VOSK_SMALL_MODEL_NAME = "vosk-model-small-en-us-0.15"
VOSK_SMALL_MODEL_URL = f"https://alphacephei.com/vosk/models/{VOSK_SMALL_MODEL_NAME}.zip"
DEFAULT_MODELS_DIR = get_app_dir() / "models"


def _ensure_vosk_model(model_dir: Path = DEFAULT_MODELS_DIR, model_name: str = VOSK_SMALL_MODEL_NAME) -> Path:
    """Download and extract the tiny ~40 MB offline Vosk English model if missing."""
    target = model_dir / model_name
    if target.is_dir():
        return target

    model_dir.mkdir(parents=True, exist_ok=True)
    zip_path = model_dir / f"{model_name}.zip"
    log.info("Downloading offline Vosk wake-word model '%s' (~40 MB, one-time)...", model_name)
    urllib.request.urlretrieve(VOSK_SMALL_MODEL_URL, zip_path)
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(model_dir)
    try:
        zip_path.unlink()
    except OSError:
        pass
    if not target.is_dir():
        raise RuntimeError(f"Expected extracted Vosk model at {target}")
    log.info("Vosk model ready at %s", target)
    return target


class VoskWakeWordDetector:
    """Offline wake-word detector using Vosk — handles standalone single words like 'jarvis'."""

    def __init__(
        self,
        phrase: str = "jarvis",
        sample_rate: int = 16000,
        cooldown_seconds: float = 1.5,
        model_path: str | None = None,
    ) -> None:
        self.model_name = phrase.strip().lower()
        self.sample_rate = sample_rate
        self.cooldown_seconds = cooldown_seconds
        self.model_path = model_path
        self._last_trigger = 0.0
        self._model = None
        self._recognizer = None
        self._pattern = re.compile(rf"\b{re.escape(self.model_name)}\b", re.IGNORECASE)

    def load(self) -> None:
        from vosk import KaldiRecognizer, Model, SetLogLevel

        SetLogLevel(-1)
        path = Path(self.model_path) if self.model_path else _ensure_vosk_model()
        log.info("Loading Vosk wake-word detector for '%s' from %s...", self.model_name, path.name)
        self._model = Model(str(path))
        # Full small-vocabulary decoding dramatically reduces false positives vs 1-word grammar
        self._recognizer = KaldiRecognizer(self._model, self.sample_rate)
        self._recognizer.SetWords(False)
        log.info("Wake-word detector ready: say '%s'", self.model_name.title())

    def reset(self) -> None:
        if self._recognizer is not None:
            self._recognizer.Reset()

    def create_stop_recognizer(self):
        """Return a separate KaldiRecognizer sharing the loaded model (for mid-TTS stop check)."""
        if self._model is None:
            return None
        from vosk import KaldiRecognizer

        rec = KaldiRecognizer(self._model, self.sample_rate)
        rec.SetWords(False)
        return rec

    def _matches(self, text: str) -> bool:
        if not text:
            return False
        return bool(self._pattern.search(text))

    def process(self, pcm_int16_bytes: bytes) -> tuple[bool, float]:
        """Feed one 16 kHz mono int16 chunk; returns (triggered, score)."""
        if self._recognizer is None:
            raise RuntimeError("VoskWakeWordDetector.load() must be called before process()")

        now = time.monotonic()
        if self._recognizer.AcceptWaveform(pcm_int16_bytes):
            payload = json.loads(self._recognizer.Result())
            text = payload.get("text", "").strip()
        else:
            payload = json.loads(self._recognizer.PartialResult())
            text = payload.get("partial", "").strip()

        if self._matches(text):
            if (now - self._last_trigger) >= self.cooldown_seconds:
                self._last_trigger = now
                self._recognizer.Reset()
                return True, 1.0
            self._recognizer.Reset()
        return False, 0.0


class WakeWordDetector:
    """Wraps openWakeWord's pre-trained wake-word model (e.g., 'hey_jarvis')."""

    def __init__(
        self,
        model_name: str = "hey_jarvis",
        threshold: float = 0.55,
        cooldown_seconds: float = 1.5,
    ) -> None:
        self.model_name = model_name
        self.threshold = threshold
        self.cooldown_seconds = cooldown_seconds
        self._last_trigger = 0.0
        self._model = None

    def load(self) -> None:
        """Download default models if needed and initialize the ONNX wake-word detector."""
        import openwakeword
        from openwakeword.model import Model

        log.info("Loading wake-word model '%s' (threshold=%.2f)...", self.model_name, self.threshold)
        try:
            self._model = Model(wakeword_models=[self.model_name], inference_framework="onnx")
        except Exception:
            log.info("Downloading openWakeWord models (one-time setup)...")
            openwakeword.utils.download_models([self.model_name])
            self._model = Model(wakeword_models=[self.model_name], inference_framework="onnx")
        log.info("Wake-word detector ready: say '%s'", self.model_name.replace("_", " ").title())

    def reset(self) -> None:
        if self._model is not None:
            self._model.reset()

    def process(self, pcm_int16_bytes: bytes) -> tuple[bool, float]:
        """Feed one 16 kHz mono int16 chunk; returns (triggered, score)."""
        if self._model is None:
            raise RuntimeError("WakeWordDetector.load() must be called before process()")
        samples = np.frombuffer(pcm_int16_bytes, dtype=np.int16)
        scores = self._model.predict(samples)

        best_score = 0.0
        for label, value in scores.items():
            if self.model_name in label or len(scores) == 1:
                best_score = max(best_score, float(value))

        now = time.monotonic()
        if best_score >= self.threshold and (now - self._last_trigger) >= self.cooldown_seconds:
            self._last_trigger = now
            self._model.reset()
            return True, best_score
        return False, best_score


def create_wake_detector(settings: Settings) -> VoskWakeWordDetector | WakeWordDetector:
    """Create the configured offline wake-word detector."""
    engine = settings.wake_word_engine.strip().lower()
    if engine == "openwakeword":
        return WakeWordDetector(
            model_name=settings.wake_word_model,
            threshold=settings.wake_word_threshold,
            cooldown_seconds=settings.wake_word_cooldown_seconds,
        )
    if engine != "vosk":
        log.warning(
            "Unknown WAKE_WORD_ENGINE=%r; falling back to 'vosk' with phrase %r.",
            settings.wake_word_engine,
            settings.wake_word_model,
        )
    return VoskWakeWordDetector(
        phrase=settings.wake_word_model.replace("_", " "),
        sample_rate=settings.input_sample_rate,
        cooldown_seconds=settings.wake_word_cooldown_seconds,
    )
