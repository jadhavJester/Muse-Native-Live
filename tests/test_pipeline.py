"""Tests for Gemini STT/TTS config builders and daemon turn orchestration."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from jarvis.config import Settings
from jarvis.daemon import JarvisDaemon
from jarvis.gemini_stt import GeminiLiveSTT
from jarvis.gemini_tts import GeminiTTS, _strip_wav_header


def test_stt_config_is_text_only_with_vocab_bias():
    settings = Settings(
        gemini_api_key="test",
        gemini_stt_mode="SMART",
        gemini_stt_languages=["en-US"],
        gemini_stt_vocabulary=["Jarvis", "Muse"],
    )
    cfg = GeminiLiveSTT(settings).build_config()
    assert [m.value for m in cfg.response_modalities] == ["TEXT"]
    assert cfg.input_audio_transcription.mode.value == "SMART"
    assert cfg.input_audio_transcription.language_codes == ["en-US"]
    assert cfg.input_audio_transcription.custom_vocabulary == ["Jarvis", "Muse"]


def test_tts_config_is_audio_with_prebuilt_voice():
    settings = Settings(gemini_api_key="test", gemini_tts_voice="Fenrir")
    tts = GeminiTTS(settings)
    cfg = tts.build_config()
    assert [str(m) for m in cfg.response_modalities] == ["AUDIO"]
    assert cfg.speech_config.voice_config.prebuilt_voice_config.voice_name == "Fenrir"
    assert tts._candidate_models() == [
        "gemini-3.8-flash-lite-tts",
        "gemini-3.8-flash-tts",
        "gemini-3.1-flash-tts-preview",
        "gemini-2.5-flash-preview-tts",
        "gemini-2.5-pro-preview-tts",
    ]


def test_strip_wav_header():
    wav_bytes = b"RIFF\x24\x00\x00\x00WAVEfmt " + (b"\x00" * 20) + b"data\x04\x00\x00\x00\x01\x02\x03\x04"
    assert _strip_wav_header(wav_bytes, first_chunk=True) == b"\x01\x02\x03\x04"
    raw_pcm = b"\x01\x02\x03\x04"
    assert _strip_wav_header(raw_pcm, first_chunk=True) == raw_pcm


@pytest.mark.asyncio
async def test_daemon_handle_turn_wires_stt_muse_tts():
    from unittest.mock import MagicMock

    settings = Settings(play_chimes=False, followup_window_seconds=0.0)
    stt = AsyncMock()
    stt.listen_utterance = AsyncMock(return_value="turn on the desk lamp")
    muse = AsyncMock()
    muse.send = AsyncMock(return_value="Desk lamp is now on.")
    tts = AsyncMock()
    tts.speak = AsyncMock()
    overlay = MagicMock()

    daemon = JarvisDaemon(settings, stt=stt, muse=muse, tts=tts, overlay=overlay)
    had_turn = await daemon.handle_turn(mic=object())

    assert had_turn is True
    stt.listen_utterance.assert_awaited_once()
    muse.send.assert_awaited_once_with("turn on the desk lamp")
    tts.speak.assert_awaited_once()
    assert tts.speak.call_args.args[0] == "Desk lamp is now on."
    states = [call.args[0] for call in overlay.set_state.call_args_list]
    assert states == ["listening", "thinking", "speaking", "idle"]


@pytest.mark.asyncio
async def test_daemon_handle_turn_silence_skips_muse_and_tts():
    from unittest.mock import MagicMock

    settings = Settings(play_chimes=False, followup_window_seconds=0.0)
    stt = AsyncMock()
    stt.listen_utterance = AsyncMock(return_value="")
    muse = AsyncMock()
    tts = AsyncMock()
    overlay = MagicMock()

    daemon = JarvisDaemon(settings, stt=stt, muse=muse, tts=tts, overlay=overlay)
    had_turn = await daemon.handle_turn(mic=object(), show_listening_immediately=False)

    assert had_turn is False
    muse.send.assert_not_awaited()
    tts.speak.assert_not_awaited()
    states = [call.args[0] for call in overlay.set_state.call_args_list]
    assert states == ["idle"]


def test_vosk_wake_word_matches_standalone_jarvis():
    from jarvis.wake_word import VoskWakeWordDetector, create_wake_detector

    det = create_wake_detector(Settings(wake_word_engine="vosk", wake_word_model="jarvis"))
    assert isinstance(det, VoskWakeWordDetector)
    assert det._matches("jarvis") is True
    assert det._matches("hey jarvis") is True
    assert det._matches("ok jarvis open mail") is True
    assert det._matches("javascript") is False
    assert det._matches("hello world") is False


@pytest.mark.asyncio
async def test_daemon_awaits_muse_followup_when_pending_ack_received():
    from unittest.mock import patch
    from jarvis.muse_bridge import MuseCliBridge

    settings = Settings(play_chimes=False, followup_window_seconds=0.0)
    stt = AsyncMock()
    stt.listen_utterance = AsyncMock(return_value="give me recent LinkedIn posts")
    muse = MuseCliBridge()
    muse.send_with_meta = AsyncMock(return_value=("Checking LinkedIn now, sir.", 100))
    muse.fetch_messages_after = AsyncMock(
        return_value=[
            {"seq": 101, "role": "assistant", "message_id": "browser-task:1", "text": "Opening feed"},
            {"seq": 102, "role": "assistant", "message_id": "assistant-msg-2", "text": "Here are the 3 posts."},
        ]
    )
    tts = AsyncMock()
    overlay = MagicMock()

    daemon = JarvisDaemon(settings, stt=stt, muse=muse, tts=tts, overlay=overlay)
    with patch("jarvis.daemon.asyncio.sleep", new=AsyncMock()):
        had_turn = await daemon.handle_turn(mic=object())

    assert had_turn is True
    assert tts.speak.await_count == 2
    assert tts.speak.call_args_list[0].args[0] == "Checking LinkedIn now, sir."
    assert tts.speak.call_args_list[1].args[0] == "Here are the 3 posts."
    overlay_calls = [call.args for call in overlay.set_state.call_args_list]
    assert ("thinking", "Opening feed") in overlay_calls
    assert ("speaking", "Here are the 3 posts.") in overlay_calls
    assert overlay_calls[-1] == ("idle",)
