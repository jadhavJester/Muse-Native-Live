"""Always-on background voice daemon (Alexa-style wake word -> STT -> Muse -> TTS)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import signal
from collections import deque

from jarvis.audio import MicStream, play_chime, rms_int16
from jarvis.config import Settings
from jarvis.gemini_stt import GeminiLiveSTT
from jarvis.gemini_tts import GeminiTTS
from jarvis.hotkey import GlobalHotkeyListener
from jarvis.local_actions import LocalActionRouter, TimerManager
from jarvis.muse_bridge import (
    MuseBridge,
    MuseBridgeError,
    MuseCliBridge,
    create_muse_bridge,
    is_muse_pending_reply,
)
from jarvis.stop_intent import INSTANT_VOSK_STOP_WORDS, StopIntentDetector
from jarvis.text_utils import clean_for_speech
from jarvis.ui_events import NullOverlay, OverlayListener
from jarvis.wake_word import VoskWakeWordDetector, WakeWordDetector, create_wake_detector

log = logging.getLogger(__name__)


class JarvisDaemon:
    """Orchestrates: offline wake word -> Gemini STT -> Muse.ai -> Gemini TTS."""

    def __init__(
        self,
        settings: Settings,
        wake_detector: WakeWordDetector | VoskWakeWordDetector | None = None,
        stt: GeminiLiveSTT | None = None,
        muse: MuseBridge | None = None,
        tts: GeminiTTS | None = None,
        overlay: OverlayListener | None = None,
        stop_detector: StopIntentDetector | None = None,
        local_actions: LocalActionRouter | None = None,
    ) -> None:
        self.settings = settings
        self.wake = wake_detector or create_wake_detector(settings)
        self.stt = stt or GeminiLiveSTT(settings)
        self.muse = muse or create_muse_bridge(settings)
        self.tts = tts or GeminiTTS(settings)
        self.overlay: OverlayListener = overlay or NullOverlay()
        self.stop_detector = stop_detector or StopIntentDetector(settings)
        self.timers = TimerManager(on_fire=self._on_timer_fire)
        self.local_actions = local_actions or LocalActionRouter(settings, timers=self.timers)
        self._stop_event = asyncio.Event()
        self._turn_cancel = asyncio.Event()
        self._turn_finish = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None

    def cancel_active_turn(self) -> None:
        """Immediately abort active listening, Muse wait, or TTS and hide overlay."""
        if not self._turn_cancel.is_set():
            log.info("Turn cancelled via stop hotkey.")
            self._turn_cancel.set()
            self.overlay.set_state("idle")

    def finish_listening_now(self) -> None:
        """Stop capturing more mic audio and send the current utterance immediately."""
        if not self._turn_finish.is_set():
            log.info("Finish-listening hotkey pressed — sending transcript now.")
            self._turn_finish.set()

    def _on_hotkey_pressed(self) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self.cancel_active_turn)

    def _on_finish_hotkey_pressed(self) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self.finish_listening_now)

    async def _on_timer_fire(self, message: str) -> None:
        log.info("Timer fired: %s", message)
        await self._chime("wake", blocking=False)
        self.overlay.set_state("speaking", message)
        await self._safe_speak(message, mic=None, spoken_text=message)
        self.overlay.set_state("idle")

    def request_stop(self) -> None:
        self._stop_event.set()

    async def _chime(self, kind: str, blocking: bool = True) -> float:
        return await asyncio.to_thread(
            play_chime,
            kind,
            self.settings.audio_output_device,
            self.settings.play_chimes,
            blocking,
        )

    async def handle_turn(
        self,
        mic: MicStream,
        initial_wait_seconds: float = 6.0,
        show_listening_immediately: bool = True,
    ) -> bool:
        """Execute one STT -> Muse.ai -> TTS conversational turn.

        Returns True if a real utterance was processed (so a follow-up window can open).
        """
        self._turn_cancel.clear()
        self._turn_finish.clear()
        if show_listening_immediately:
            self.overlay.set_state("listening", "Listening...")

        def _on_interim(txt: str) -> None:
            if self._turn_cancel.is_set():
                return
            if not show_listening_immediately:
                self.overlay.set_state("listening", txt)
            else:
                self.overlay.set_text(txt)

        finish_hotkey_listener: GlobalHotkeyListener | None = None
        if self.settings.finish_hotkey and isinstance(mic, MicStream):
            self._loop = self._loop or asyncio.get_running_loop()
            finish_hotkey_listener = GlobalHotkeyListener(
                self.settings.finish_hotkey,
                self._on_finish_hotkey_pressed,
                fallback_candidates=False,
            )
            finish_hotkey_listener.start()

        try:
            transcript = await self.stt.listen_utterance(
                mic,
                initial_wait_seconds=initial_wait_seconds,
                on_interim=_on_interim,
                on_level=lambda lvl: self.overlay.set_level(lvl) if show_listening_immediately else None,
                cancel_event=self._turn_cancel,
                finish_event=self._turn_finish,
            )
        finally:
            if finish_hotkey_listener is not None:
                finish_hotkey_listener.stop()
        if self._turn_cancel.is_set():
            await self._chime("ack")
            self.overlay.set_state("idle")
            return False
        if not transcript:
            log.debug("No speech detected during turn.")
            self.overlay.set_state("idle")
            return False

        log.info("You: %s", transcript)
        if await self.stop_detector.is_stop(transcript):
            log.info("Stop command detected (%r) — returning to wake-word listening.", transcript)
            await self._chime("ack")
            self.overlay.set_state("idle")
            return False

        local_res = await self.local_actions.try_handle(transcript)
        if local_res.handled:
            log.info("Local action: %s", local_res.reply)
            if local_res.reply:
                self.overlay.set_state("speaking", local_res.reply)
                await self._safe_speak(local_res.reply, mic=mic, spoken_text=local_res.reply)
            if self.settings.followup_window_seconds <= 0:
                self.overlay.set_state("idle")
            return True

        self.overlay.set_state("thinking", f"“{transcript}”")
        await self._chime("ack")

        try:
            reply, last_seq, aborted = await self._call_muse_interruptible(transcript, mic)
        except MuseBridgeError as exc:
            log.error("Muse bridge error: %s", exc)
            self.overlay.set_state("error", "Couldn't reach Muse right now.")
            await self._chime("error")
            await self._safe_speak("Sorry, I couldn't reach your Muse account right now.", mic=None)
            self.overlay.set_state("idle")
            return False
        except Exception as exc:
            log.exception("Unexpected error calling Muse: %s", exc)
            self.overlay.set_state("error", "Something went wrong.")
            await self._chime("error")
            await self._safe_speak("Sorry, something went wrong while talking to Muse.", mic=None)
            self.overlay.set_state("idle")
            return False

        if aborted:
            log.info("Cancelled while waiting for Muse — returning to wake-word listening.")
            await self._chime("ack")
            self.overlay.set_state("idle")
            return False

        if not reply:
            log.warning("Muse returned an empty reply.")
            self.overlay.set_state("idle")
            return False

        log.info("Muse: %s", reply)
        spoken = clean_for_speech(reply)
        self.overlay.set_state("speaking", spoken)
        interrupted = await self._safe_speak(reply, mic=mic, spoken_text=spoken)
        if interrupted:
            self.overlay.set_state("idle")
            await self._chime("ack")
            return False

        # If Muse replied with an "I'm checking / on it" ack, stay alive and wait for
        # Muse's follow-up message(s) in the same thread, then speak & display them too.
        if last_seq > 0 and is_muse_pending_reply(reply):
            interrupted = await self._await_muse_followups(mic=mic, after_seq=last_seq)
            if interrupted:
                self.overlay.set_state("idle")
                await self._chime("ack")
                return False

        if self.settings.followup_window_seconds <= 0:
            self.overlay.set_state("idle")
        return True

    async def _await_muse_followups(
        self,
        mic: MicStream | None,
        after_seq: int,
        max_wait_seconds: float = 95.0,
    ) -> bool:
        """Keep Siri pill alive in THINKING state while Muse finishes an async task."""
        log.info("Muse sent an in-progress ack (seq=%d); waiting for final reply...", after_seq)
        self.overlay.set_state("thinking", "Muse is working on it...")
        deadline = asyncio.get_running_loop().time() + max_wait_seconds
        seen_seq = after_seq

        while (
            asyncio.get_running_loop().time() < deadline
            and not self._stop_event.is_set()
            and not self._turn_cancel.is_set()
        ):
            for _ in range(10):
                if self._stop_event.is_set() or self._turn_cancel.is_set():
                    return True
                await asyncio.sleep(0.25)

            newer = await self.muse.fetch_messages_after(seen_seq)
            for msg in newer:
                seq = int(msg["seq"])
                seen_seq = max(seen_seq, seq)
                msg_id = str(msg.get("message_id") or "")
                text = str(msg.get("text") or "").strip()
                if not text:
                    continue

                if msg_id.startswith("browser-task:"):
                    log.info("Muse progress: %s", text)
                    self.overlay.set_state("thinking", text)
                    continue

                log.info("Muse follow-up (seq=%d): %s", seq, text)
                spoken = clean_for_speech(text)
                self.overlay.set_state("speaking", spoken)
                interrupted = await self._safe_speak(text, mic=mic, spoken_text=spoken)
                if interrupted:
                    return True

                if is_muse_pending_reply(text):
                    self.overlay.set_state("thinking", "Muse is working on it...")
                    continue
                return False

        log.info("Timed out waiting for Muse follow-up after %.0fs.", max_wait_seconds)
        return False

    async def _call_muse_interruptible(
        self,
        transcript: str,
        mic: MicStream | None,
    ) -> tuple[str, int, bool]:
        async def _send() -> tuple[str, int]:
            if isinstance(self.muse, MuseCliBridge):
                return await self.muse.send_with_meta(transcript)
            return await self.muse.send(transcript), 0

        if not isinstance(mic, MicStream):
            reply, seq = await _send()
            return reply, seq, False

        cancel_event = asyncio.Event()
        muse_task = asyncio.create_task(_send())
        watch_task = asyncio.create_task(
            self._watch_for_stop(mic, cancel_event, grace_seconds=0.3, spoken_text="")
        )
        async def _combined_cancel_watcher() -> None:
            while (
                not cancel_event.is_set()
                and not self._stop_event.is_set()
                and not self._turn_cancel.is_set()
            ):
                await asyncio.sleep(0.05)
            cancel_event.set()

        cancel_bridge = asyncio.create_task(_combined_cancel_watcher())
        try:
            done, pending = await asyncio.wait(
                {muse_task, watch_task, cancel_bridge},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if cancel_event.is_set():
                muse_task.cancel()
                try:
                    await muse_task
                except asyncio.CancelledError:
                    pass
                return "", 0, True
            reply, seq = await muse_task
            return reply, seq, False
        finally:
            cancel_event.set()
            cancel_bridge.cancel()
            try:
                await cancel_bridge
            except asyncio.CancelledError:
                pass
            if not watch_task.done():
                watch_task.cancel()
                try:
                    await watch_task
                except asyncio.CancelledError:
                    pass

    async def _watch_for_stop(
        self,
        mic: MicStream,
        cancel_event: asyncio.Event,
        grace_seconds: float = 0.45,
        spoken_text: str = "",
    ) -> None:
        """Listen on `mic` for a stop command in ANY language while thinking or speaking."""
        stop_rec = (
            self.wake.create_stop_recognizer()
            if isinstance(self.wake, VoskWakeWordDetector)
            else None
        )
        spoken_lower = spoken_text.lower()
        ring: deque[bytes] = deque(maxlen=6)
        loud_frames = 0
        next_gemini_check = 0.0
        loop = asyncio.get_running_loop()

        if grace_seconds > 0:
            await asyncio.sleep(grace_seconds)
        mic.drain()

        while not cancel_event.is_set() and not self._stop_event.is_set():
            try:
                chunk = await mic.read(timeout=0.2)
            except asyncio.TimeoutError:
                continue

            ring.append(chunk)
            energy = rms_int16(chunk)

            # Path A: instant offline Vosk stop-word detection (requires mic louder than floor)
            if stop_rec is not None and energy >= self.settings.speech_rms_threshold:
                try:
                    if stop_rec.AcceptWaveform(chunk):
                        txt = json.loads(stop_rec.Result()).get("text", "").strip().lower()
                    else:
                        txt = json.loads(stop_rec.PartialResult()).get("partial", "").strip().lower()
                except Exception:
                    txt = ""

                if txt:
                    for word in INSTANT_VOSK_STOP_WORDS:
                        # Whole-word check + echo guard against words Jarvis himself is saying
                        if re.search(rf"\b{re.escape(word)}\b", txt) and (
                            not spoken_lower or not re.search(rf"\b{re.escape(word)}\b", spoken_lower)
                        ):
                            log.info("Instant stop detected mid-conversation (%r)", txt)
                            cancel_event.set()
                            return

            # Path B: ANY language Gemini understands — triggered on clear user barge-in over TTS
            now = loop.time()
            if energy >= self.settings.barge_in_rms_threshold:
                loud_frames += 1
            else:
                loud_frames = 0

            if loud_frames >= 2 and now >= next_gemini_check:
                loud_frames = 0
                next_gemini_check = now + 1.2
                try:
                    snippet = await self.stt.transcribe_snippet(
                        mic,
                        list(ring),
                        max_seconds=1.8,
                        cancel_event=cancel_event,
                    )
                except Exception as exc:
                    log.debug("Mid-TTS multilingual STT check failed: %s", exc)
                    continue

                if snippet:
                    log.debug("Mid-TTS barge-in heard: %r", snippet)
                    if await self.stop_detector.is_stop(snippet):
                        log.info("Multilingual stop detected mid-conversation (%r)", snippet)
                        cancel_event.set()
                        return

    async def _safe_speak(
        self,
        text: str,
        mic: MicStream | None = None,
        spoken_text: str = "",
    ) -> bool:
        """Speak `text` with optional mid-TTS multilingual stop monitoring.

        Returns True if stopped early by the user.
        """
        tts_cancel = asyncio.Event()
        watch_task: asyncio.Task[None] | None = None

        async def _combined_cancel_watcher() -> None:
            while (
                not tts_cancel.is_set()
                and not self._stop_event.is_set()
                and not self._turn_cancel.is_set()
            ):
                await asyncio.sleep(0.05)
            tts_cancel.set()

        stop_bridge = asyncio.create_task(_combined_cancel_watcher())
        if isinstance(mic, MicStream):
            watch_task = asyncio.create_task(
                self._watch_for_stop(
                    mic,
                    tts_cancel,
                    grace_seconds=0.45,
                    spoken_text=spoken_text,
                )
            )
        try:
            await self.tts.speak(
                text,
                cancel_event=tts_cancel,
                on_level=lambda lvl: self.overlay.set_level(lvl),
            )
            return tts_cancel.is_set() and not self._stop_event.is_set()
        except Exception as exc:
            log.exception("TTS playback failed: %s", exc)
            return False
        finally:
            tts_cancel.set()
            stop_bridge.cancel()
            try:
                await stop_bridge
            except asyncio.CancelledError:
                pass
            if watch_task is not None and not watch_task.done():
                watch_task.cancel()
                try:
                    await watch_task
                except asyncio.CancelledError:
                    pass

    async def run_once(self) -> None:
        """Skip wake word and run a single immediate voice turn (handy for testing)."""
        with MicStream(
            sample_rate=self.settings.input_sample_rate,
            device=self.settings.audio_input_device,
        ) as mic:
            await self._chime("wake")
            mic.drain()
            await self.handle_turn(mic, initial_wait_seconds=8.0)

    async def run_forever(self) -> None:
        """Keep listening in the background for the wake word until stopped."""
        # Load local wake-word model immediately; wake remote Muse VM in the background
        # so the microphone starts listening without waiting on network latency.
        warm_task = asyncio.create_task(self.muse.warm_up())
        await asyncio.to_thread(self.wake.load)
        ok, msg = await self.muse.health_check()
        if ok:
            log.info("Muse bridge: %s", msg)
        else:
            log.warning("Muse bridge warning: %s", msg)

        if not self.settings.gemini_api_key or self.settings.gemini_api_key == "your_gemini_api_key_here":
            log.warning("GEMINI_API_KEY is missing or placeholder! Update .env before speaking.")

        loop = asyncio.get_running_loop()
        self._loop = loop
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self.request_stop)
            except (NotImplementedError, ValueError):
                # Windows event loops and worker threads do not support add_signal_handler
                pass

        hotkey_listener: GlobalHotkeyListener | None = None
        if self.settings.stop_hotkey:
            hotkey_listener = GlobalHotkeyListener(
                self.settings.stop_hotkey,
                self._on_hotkey_pressed,
            )
            hotkey_listener.start()

        phrase = self.settings.wake_word_model.replace("_", " ").title()
        await self._chime("ready")
        log.info(
            "Jarvis is running in the background. Say '%s' anytime (Ctrl+C to quit).",
            phrase,
        )

        try:
            while not self._stop_event.is_set():
                try:
                    with MicStream(
                        sample_rate=self.settings.input_sample_rate,
                        device=self.settings.audio_input_device,
                    ) as mic:
                        log.info(
                            "Microphone stream active (device=%s, rate=%d Hz).",
                            self.settings.audio_input_device or "default",
                            self.settings.input_sample_rate,
                        )
                        stalled_reads = 0
                        while not self._stop_event.is_set():
                            try:
                                chunk = await mic.read(timeout=0.3)
                                stalled_reads = 0
                            except asyncio.TimeoutError:
                                stalled_reads += 1
                                if stalled_reads >= 10:
                                    log.warning("Microphone stalled (e.g. sleep/device change); reopening...")
                                    break
                                continue

                            triggered, score = self.wake.process(chunk)
                            if not triggered:
                                if score >= 0.25:
                                    log.info("Wake near-miss (score=%.2f < threshold=%.2f)", score, self.settings.wake_word_threshold)
                                continue

                            log.info("Wake word detected ('%s', score=%.2f)!", phrase, score)
                            try:
                                self._turn_cancel.clear()
                                # Start the 'drrrrrn' wake chime immediately, then pop the Siri
                                # animation ~70 ms later so the pill blooms right with the sound.
                                dur = await self._chime("wake", blocking=False)
                                await asyncio.sleep(0.07)
                                if not self._turn_cancel.is_set():
                                    self.overlay.set_state("listening", "Listening...")
                                if dur > 0.07 and not self._turn_cancel.is_set():
                                    await asyncio.sleep(min(0.28, dur - 0.07))
                                mic.drain()

                                # First turn right after wake word
                                had_turn = False
                                if not self._turn_cancel.is_set():
                                    had_turn = await self.handle_turn(mic, initial_wait_seconds=6.5)

                                # Keep listening briefly for a follow-up; if silent, disappear and wait for wake word.
                                if had_turn and self.settings.followup_window_seconds > 0:
                                    while not self._stop_event.is_set() and not self._turn_cancel.is_set():
                                        mic.drain()
                                        log.debug(
                                            "Follow-up window open (%.1fs)...",
                                            self.settings.followup_window_seconds,
                                        )
                                        follow_ok = await self.handle_turn(
                                            mic,
                                            initial_wait_seconds=self.settings.followup_window_seconds,
                                            show_listening_immediately=True,
                                        )
                                        if not follow_ok:
                                            break
                            except Exception as exc:
                                log.exception("Turn failed (continuing background loop): %s", exc)
                                await self._chime("error")
                            finally:
                                # Hide overlay smoothly and settle so speaker tail audio never retriggers wake word
                                self._turn_cancel.clear()
                                self.overlay.set_state("idle")
                                await asyncio.sleep(0.25)
                                mic.drain()
                                self.wake.reset()
                                log.info("Listening for '%s'...", phrase)
                except Exception as exc:
                    if self._stop_event.is_set():
                        break
                    log.error("Audio stream error (%s); retrying in 2s...", exc)
                    await asyncio.sleep(2.0)
        finally:
            if hotkey_listener is not None:
                hotkey_listener.stop()
