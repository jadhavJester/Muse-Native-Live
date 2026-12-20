"""Low-latency streaming Text-to-Speech bridge.

Primary  : Configured Gemini TTS model (default: gemini-3.8-flash-lite-tts)
Fallback1: Other Gemini TTS models on 429 quota exhaustion (separate free-tier buckets)
Fallback2: Free unlimited Microsoft Neural TTS via edge-tts (decoded to 24 kHz PCM)
"""

from __future__ import annotations

import asyncio
import base64
import logging
import re
import time
from typing import Callable

from google import genai
from google.genai import types

from jarvis.audio import PCMPlayer
from jarvis.config import Settings
from jarvis.text_utils import clean_for_speech

log = logging.getLogger(__name__)

_GEMINI_TTS_FALLBACKS = (
    "gemini-3.8-flash-lite-tts",
    "gemini-3.8-flash-tts",
    "gemini-3.1-flash-tts-preview",
    "gemini-2.5-flash-preview-tts",
    "gemini-2.5-pro-preview-tts",
)

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_DEFAULT_EDGE_VOICE_EN = "en-GB-RyanNeural"
_DEFAULT_EDGE_VOICE_HI = "hi-IN-MadhurNeural"


def _strip_wav_header(data: bytes, first_chunk: bool) -> bytes:
    """If the API sends a WAV container instead of raw PCM, skip the header."""
    if first_chunk and len(data) > 44 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        idx = data.find(b"data")
        if idx != -1 and idx + 8 <= len(data):
            return data[idx + 8 :]
        return data[44:]
    return data


def _coerce_audio_bytes(data: object) -> bytes:
    if isinstance(data, (bytes, bytearray)):
        return bytes(data)
    if isinstance(data, str):
        return base64.b64decode(data)
    return b""


def _is_quota_error(exc: Exception) -> bool:
    msg = str(exc)
    return "429" in msg or "RESOURCE_EXHAUSTED" in msg or "quota" in msg.lower()


def _pick_edge_voice(text: str) -> str:
    if _DEVANAGARI_RE.search(text):
        return _DEFAULT_EDGE_VOICE_HI
    return _DEFAULT_EDGE_VOICE_EN


def _split_sentences(text: str) -> list[str]:
    """Split text into natural speakable chunks so TTS starts speaking immediately."""
    parts = [p.strip() for p in re.split(r"(?<=[.!?।])\s+", text.strip()) if p.strip()]
    if not parts:
        return []
    # Merge tiny fragments (<35 chars) with the next sentence for natural cadence
    merged: list[str] = []
    buf = ""
    for p in parts:
        buf = f"{buf} {p}".strip() if buf else p
        if len(buf) >= 35:
            merged.append(buf)
            buf = ""
    if buf:
        if merged:
            merged[-1] = f"{merged[-1]} {buf}"
        else:
            merged.append(buf)
    return merged


async def _watch_cancel(player: PCMPlayer, cancel_event: asyncio.Event | None) -> None:
    """Immediately stop PCM playback the moment `cancel_event` is set."""
    if cancel_event is None:
        return
    await cancel_event.wait()
    player.stop_now()


class GeminiTTS:
    """Synthesizes Muse's reply text into streaming 24 kHz 16-bit mono PCM audio."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client: genai.Client | None = None
        # model_name -> monotonic timestamp when we can retry it after a 429
        self._cooldown_until: dict[str, float] = {}
        self._discovered_models: list[str] = []
        self._discovery_attempted: bool = False

    def _get_client(self) -> genai.Client:
        if not self.settings.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY is not set in your environment or .env file.")
        if self._client is None:
            self._client = genai.Client(
                api_key=self.settings.gemini_api_key,
                http_options={"api_version": "v1beta"},
            )
        return self._client

    def build_config(self) -> types.GenerateContentConfig:
        return types.GenerateContentConfig(
            response_modalities=[types.Modality.AUDIO],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=self.settings.gemini_tts_voice
                    )
                )
            ),
        )

    def _candidate_models(self) -> list[str]:
        now = time.monotonic()
        ordered: list[str] = []
        for m in (self.settings.gemini_tts_model, *_GEMINI_TTS_FALLBACKS, *self._discovered_models):
            if m and m not in ordered and now >= self._cooldown_until.get(m, 0.0):
                ordered.append(m)
        return ordered

    async def _discover_extra_tts_models(self) -> list[str]:
        if self._discovery_attempted:
            return []
        self._discovery_attempted = True
        try:
            client = self._get_client()
            models = await asyncio.to_thread(lambda: list(client.models.list()))
            known = {self.settings.gemini_tts_model, *_GEMINI_TTS_FALLBACKS}
            found: list[str] = []
            for m in models:
                name = getattr(m, "name", "") or ""
                short = name.removeprefix("models/")
                if "tts" in short.lower() and short not in known:
                    found.append(short)
            self._discovered_models = sorted(found)
            if self._discovered_models:
                log.info("Discovered extra Gemini TTS models: %s", self._discovered_models)
            return self._discovered_models
        except Exception as exc:
            log.debug("Gemini TTS model discovery skipped: %s", exc)
            return []

    async def speak(
        self,
        text: str,
        cancel_event: asyncio.Event | None = None,
        on_level: Callable[[float], None] | None = None,
    ) -> None:
        """Stream synthesized speech for `text` directly to the default/configured speaker."""
        spoken = clean_for_speech(text)
        if not spoken:
            return

        # 1. Try all known Gemini TTS models (primary + separate free-tier quota buckets)
        candidates = self._candidate_models()
        if not candidates and not self._discovery_attempted:
            await self._discover_extra_tts_models()
            candidates = self._candidate_models()

        for model in candidates:
            if cancel_event is not None and cancel_event.is_set():
                return
            try:
                ok = await self._speak_gemini(
                    model=model,
                    spoken=spoken,
                    cancel_event=cancel_event,
                    on_level=on_level,
                )
                if ok:
                    return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if _is_quota_error(exc):
                    log.warning(
                        "Gemini TTS quota exhausted on '%s' — cooling down 30m and trying fallback.",
                        model,
                    )
                    self._cooldown_until[model] = time.monotonic() + 1800.0
                    continue
                log.warning("Gemini TTS failed on '%s' (%s) — trying fallback.", model, exc)
                continue

        # 1b. If all known models were exhausted, check once for any newly released Gemini TTS models
        if not self._discovery_attempted and (cancel_event is None or not cancel_event.is_set()):
            extra = await self._discover_extra_tts_models()
            for model in extra:
                if cancel_event is not None and cancel_event.is_set():
                    return
                try:
                    if await self._speak_gemini(model=model, spoken=spoken, cancel_event=cancel_event, on_level=on_level):
                        return
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    if _is_quota_error(exc):
                        self._cooldown_until[model] = time.monotonic() + 1800.0
                    continue

        # 2. Free unlimited Microsoft Neural fallback (edge-tts -> miniaudio -> PCMPlayer)
        if cancel_event is not None and cancel_event.is_set():
            return
        log.info("Using edge-tts fallback voice.")
        await self._speak_edge_tts(
            spoken=spoken,
            cancel_event=cancel_event,
            on_level=on_level,
        )

    async def _speak_gemini(
        self,
        model: str,
        spoken: str,
        cancel_event: asyncio.Event | None,
        on_level: Callable[[float], None] | None,
    ) -> bool:
        client = self._get_client()
        config = self.build_config()
        player = PCMPlayer(
            sample_rate=self.settings.output_sample_rate,
            device=self.settings.audio_output_device,
            on_level=on_level,
        )
        player.start()
        first_chunk = True
        got_audio = False

        stop_watcher = asyncio.create_task(_watch_cancel(player, cancel_event))
        try:
            stream = await client.aio.models.generate_content_stream(
                model=model,
                contents=spoken,
                config=config,
            )
            async for chunk in stream:
                if cancel_event is not None and cancel_event.is_set():
                    player.stop_now()
                    return True

                candidates = getattr(chunk, "candidates", None) or []
                for cand in candidates:
                    content = getattr(cand, "content", None)
                    parts = getattr(content, "parts", None) or []
                    for part in parts:
                        inline = getattr(part, "inline_data", None)
                        raw = _coerce_audio_bytes(getattr(inline, "data", None)) if inline else b""
                        if not raw:
                            continue
                        raw = _strip_wav_header(raw, first_chunk=first_chunk)
                        first_chunk = False
                        got_audio = True
                        player.write(raw)

            if got_audio:
                await asyncio.to_thread(player.finish)
                return True
            player.stop_now()
            log.warning("Gemini TTS '%s' returned no audio bytes.", model)
            return False
        except asyncio.CancelledError:
            player.stop_now()
            raise
        except Exception:
            player.stop_now()
            raise
        finally:
            stop_watcher.cancel()
            try:
                await stop_watcher
            except asyncio.CancelledError:
                pass

    async def _fetch_edge_pcm(
        self,
        sentence: str,
        cancel_event: asyncio.Event | None,
    ) -> bytes:
        import edge_tts
        import miniaudio

        voice = _pick_edge_voice(sentence)
        communicate = edge_tts.Communicate(sentence, voice)
        mp3_buf = bytearray()
        async for chunk in communicate.stream():
            if cancel_event is not None and cancel_event.is_set():
                return b""
            if chunk.get("type") == "audio":
                mp3_buf.extend(chunk["data"])

        if not mp3_buf or (cancel_event is not None and cancel_event.is_set()):
            return b""

        decoded = await asyncio.to_thread(
            miniaudio.decode,
            bytes(mp3_buf),
            output_format=miniaudio.SampleFormat.SIGNED16,
            nchannels=1,
            sample_rate=self.settings.output_sample_rate,
        )
        return bytes(decoded.samples)

    async def _speak_edge_tts(
        self,
        spoken: str,
        cancel_event: asyncio.Event | None,
        on_level: Callable[[float], None] | None,
    ) -> None:
        sentences = _split_sentences(spoken)
        if not sentences:
            return

        # Pipeline: synthesize sentence N+1 while sentence N is playing
        next_task: asyncio.Task[bytes] | None = asyncio.create_task(
            self._fetch_edge_pcm(sentences[0], cancel_event)
        )
        frame_bytes = int(self.settings.output_sample_rate * 2 * 0.08)

        for idx in range(len(sentences)):
            if cancel_event is not None and cancel_event.is_set():
                if next_task is not None and not next_task.done():
                    next_task.cancel()
                return

            pcm_bytes = await next_task if next_task is not None else b""
            next_task = None
            if idx + 1 < len(sentences) and (cancel_event is None or not cancel_event.is_set()):
                next_task = asyncio.create_task(
                    self._fetch_edge_pcm(sentences[idx + 1], cancel_event)
                )

            if not pcm_bytes or (cancel_event is not None and cancel_event.is_set()):
                continue

            player = PCMPlayer(
                sample_rate=self.settings.output_sample_rate,
                device=self.settings.audio_output_device,
                on_level=on_level,
            )
            player.start()
            stop_watcher = asyncio.create_task(_watch_cancel(player, cancel_event))
            try:
                for pos in range(0, len(pcm_bytes), frame_bytes):
                    if cancel_event is not None and cancel_event.is_set():
                        player.stop_now()
                        return
                    player.write(pcm_bytes[pos : pos + frame_bytes])
                    if cancel_event is not None:
                        try:
                            await asyncio.wait_for(cancel_event.wait(), timeout=0.06)
                            player.stop_now()
                            return
                        except asyncio.TimeoutError:
                            pass
                await asyncio.to_thread(player.finish)
            except asyncio.CancelledError:
                player.stop_now()
                raise
            except Exception:
                player.stop_now()
                raise
            finally:
                stop_watcher.cancel()
                try:
                    await stop_watcher
                except asyncio.CancelledError:
                    pass
                if cancel_event is not None and cancel_event.is_set() and next_task is not None:
                    next_task.cancel()
