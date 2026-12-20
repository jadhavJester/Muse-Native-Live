"""Real-time Speech-to-Text bridge using gemini-3.5-transcribe-live (Live API)."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Callable

from google import genai
from google.genai import types

from jarvis.audio import MicStream, rms_int16
from jarvis.config import Settings

log = logging.getLogger(__name__)


class GeminiLiveSTT:
    """Streams live mic PCM to Gemini 3.5 Transcribe Live and returns finalized text.

    Strictly STT-only: Gemini transcribes the user's speech and hands the text
    to the Muse.ai account bridge.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client: genai.Client | None = None

    def _get_client(self) -> genai.Client:
        if not self.settings.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY is not set in your environment or .env file.")
        if self._client is None:
            self._client = genai.Client(
                api_key=self.settings.gemini_api_key,
                http_options={"api_version": "v1beta"},
            )
        return self._client

    def build_config(self) -> types.LiveConnectConfig:
        mode_map = {
            "SMART": types.AudioTranscriptionConfigMode.SMART,
            "VERBATIM": types.AudioTranscriptionConfigMode.VERBATIM,
        }
        mode = mode_map.get(
            self.settings.gemini_stt_mode.upper(),
            types.AudioTranscriptionConfigMode.SMART,
        )
        tx_kwargs: dict = {"mode": mode}
        if self.settings.gemini_stt_languages:
            tx_kwargs["language_codes"] = list(self.settings.gemini_stt_languages)
        if self.settings.gemini_stt_vocabulary:
            tx_kwargs["custom_vocabulary"] = list(self.settings.gemini_stt_vocabulary)

        return types.LiveConnectConfig(
            response_modalities=[types.Modality.TEXT],
            input_audio_transcription=types.AudioTranscriptionConfig(**tx_kwargs),
        )

    async def listen_utterance(
        self,
        mic: MicStream,
        initial_wait_seconds: float = 6.0,
        on_interim: Callable[[str], None] | None = None,
        on_level: Callable[[float], None] | None = None,
        cancel_event: asyncio.Event | None = None,
        finish_event: asyncio.Event | None = None,
    ) -> str:
        """Capture one spoken utterance from `mic` and return its finalized transcript.

        Stops streaming once the user stops speaking for `silence_timeout_seconds`,
        or returns "" if no speech starts within `initial_wait_seconds`.
        """
        client = self._get_client()
        config = self.build_config()
        sample_rate = self.settings.input_sample_rate
        silence_timeout = self.settings.silence_timeout_seconds
        max_duration = self.settings.max_utterance_seconds
        rms_threshold = self.settings.speech_rms_threshold

        final_segments: list[str] = []
        last_interim = ""
        speech_started = asyncio.Event()
        stop_sending = asyncio.Event()
        done_receiving = asyncio.Event()

        start_time = time.monotonic()
        last_voice_time = start_time

        async with client.aio.live.connect(
            model=self.settings.gemini_stt_model,
            config=config,
        ) as session:

            async def _send_loop() -> None:
                nonlocal last_voice_time
                try:
                    while not stop_sending.is_set():
                        if cancel_event is not None and cancel_event.is_set():
                            break
                        if finish_event is not None and finish_event.is_set():
                            break
                        now = time.monotonic()
                        elapsed = now - start_time
                        if elapsed >= max_duration:
                            break
                        if not speech_started.is_set() and elapsed >= initial_wait_seconds:
                            break
                        if (
                            speech_started.is_set()
                            and (now - last_voice_time) >= silence_timeout
                        ):
                            break

                        try:
                            chunk = await mic.read(timeout=0.25)
                        except asyncio.TimeoutError:
                            continue

                        level = rms_int16(chunk)
                        if on_level is not None:
                            # Map typical speech RMS (0..2200) cleanly to [0.0, 1.0]
                            on_level(min(1.0, level / 2200.0))
                        if level >= rms_threshold:
                            if not speech_started.is_set():
                                speech_started.set()
                            last_voice_time = time.monotonic()

                        await session.send_realtime_input(
                            audio=types.Blob(
                                data=chunk,
                                mime_type=f"audio/pcm;rate={sample_rate}",
                            )
                        )
                finally:
                    try:
                        await session.send_realtime_input(audio_stream_end=True)
                    except Exception:
                        pass

            async def _recv_loop() -> None:
                nonlocal last_interim
                try:
                    async for message in session.receive():
                        sc = getattr(message, "server_content", None)
                        if not sc:
                            continue
                        interim = getattr(sc, "interim_input_transcription", None)
                        if interim and getattr(interim, "text", None):
                            last_interim = interim.text.strip()
                            if not speech_started.is_set():
                                speech_started.set()
                            if on_interim is not None:
                                on_interim(last_interim)
                            log.debug("STT interim: %s", last_interim)

                        final = getattr(sc, "input_transcription", None)
                        if final and getattr(final, "text", None):
                            text = final.text.strip()
                            if text:
                                if final_segments and text.lower().startswith(final_segments[-1].lower()):
                                    final_segments[-1] = text
                                elif not final_segments or text.lower() != final_segments[-1].lower():
                                    final_segments.append(text)
                                last_interim = ""
                                if on_interim is not None:
                                    on_interim(" ".join(final_segments).strip())
                                log.debug("STT final segment: %s", text)
                except asyncio.CancelledError:
                    pass
                except Exception as exc:
                    log.debug("STT receive stream ended: %s", exc)
                finally:
                    done_receiving.set()

            send_task = asyncio.create_task(_send_loop())
            recv_task = asyncio.create_task(_recv_loop())

            if cancel_event is not None and cancel_event.is_set():
                return ""
            try:
                await send_task
                # Allow a short grace period for the final transcript flush
                if (speech_started.is_set() or (finish_event is not None and finish_event.is_set())) and not (
                    cancel_event is not None and cancel_event.is_set()
                ):
                    try:
                        await asyncio.wait_for(done_receiving.wait(), timeout=1.5)
                    except asyncio.TimeoutError:
                        pass
            finally:
                stop_sending.set()
                if not recv_task.done():
                    recv_task.cancel()
                    try:
                        await recv_task
                    except asyncio.CancelledError:
                        pass

        if cancel_event is not None and cancel_event.is_set():
            return ""
        transcript = " ".join(final_segments).strip()
        if not transcript and last_interim:
            transcript = last_interim.strip()
        return transcript

    async def transcribe_snippet(
        self,
        mic: MicStream,
        pre_chunks: list[bytes],
        max_seconds: float = 2.0,
        cancel_event: asyncio.Event | None = None,
    ) -> str:
        """Quickly transcribe a short mid-TTS barge-in snippet in any language (auto-detect)."""
        client = self._get_client()
        config = self.build_config()
        sample_rate = self.settings.input_sample_rate
        final_segments: list[str] = []
        last_interim = ""
        got_text = asyncio.Event()
        stop_sending = asyncio.Event()
        start_time = time.monotonic()

        async with client.aio.live.connect(
            model=self.settings.gemini_stt_model,
            config=config,
        ) as session:

            async def _send() -> None:
                try:
                    for pre in pre_chunks:
                        await session.send_realtime_input(
                            audio=types.Blob(data=pre, mime_type=f"audio/pcm;rate={sample_rate}")
                        )
                    while not stop_sending.is_set() and not got_text.is_set():
                        if cancel_event is not None and cancel_event.is_set():
                            break
                        if (time.monotonic() - start_time) >= max_seconds:
                            break
                        try:
                            chunk = await mic.read(timeout=0.2)
                        except asyncio.TimeoutError:
                            continue
                        await session.send_realtime_input(
                            audio=types.Blob(data=chunk, mime_type=f"audio/pcm;rate={sample_rate}")
                        )
                finally:
                    try:
                        await session.send_realtime_input(audio_stream_end=True)
                    except Exception:
                        pass

            async def _recv() -> None:
                nonlocal last_interim
                try:
                    async for message in session.receive():
                        sc = getattr(message, "server_content", None)
                        if not sc:
                            continue
                        interim = getattr(sc, "interim_input_transcription", None)
                        if interim and getattr(interim, "text", None):
                            last_interim = interim.text.strip()
                            if last_interim:
                                got_text.set()
                        final = getattr(sc, "input_transcription", None)
                        if final and getattr(final, "text", None):
                            txt = final.text.strip()
                            if txt:
                                final_segments.append(txt)
                                got_text.set()
                                break
                except asyncio.CancelledError:
                    pass
                except Exception as exc:
                    log.debug("Snippet STT ended: %s", exc)

            send_task = asyncio.create_task(_send())
            recv_task = asyncio.create_task(_recv())
            try:
                await send_task
                try:
                    await asyncio.wait_for(got_text.wait(), timeout=0.9)
                except asyncio.TimeoutError:
                    pass
            finally:
                stop_sending.set()
                if not recv_task.done():
                    recv_task.cancel()
                    try:
                        await recv_task
                    except asyncio.CancelledError:
                        pass

        return (" ".join(final_segments).strip() or last_interim.strip())
