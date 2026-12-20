"""Tests for multilingual stop-intent detection and daemon stop short-circuit."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from jarvis.config import Settings
from jarvis.daemon import JarvisDaemon
from jarvis.stop_intent import fast_match_stop


@pytest.mark.parametrize(
    "phrase",
    [
        "stop",
        "Stop talking",
        "please stop Jarvis",
        "be quiet",
        "shut up",
        "never mind",
        "ruko",
        "band karo",
        "chup ho jao",
        "bas karo",
        "thamba",
        "रुको",
        "बंद करो",
        "थांबा",
        "para",
        "detente",
        "arrête",
        "stopp",
        "basta",
        "стоп",
        "止めて",
        "停止",
        "توقف",
    ],
)
def test_fast_match_stop_multilingual_positives(phrase):
    assert fast_match_stop(phrase) is True


@pytest.mark.parametrize(
    "phrase",
    [
        "What is the next bus stop?",
        "don't stop working on this",
        "Tell me more about the Bharat Defence Expo",
        "Who are you?",
        "check my calendar",
        "",
    ],
)
def test_fast_match_stop_avoids_false_positives(phrase):
    assert fast_match_stop(phrase) is False


@pytest.mark.asyncio
async def test_daemon_stop_command_skips_muse_and_hides_overlay():
    settings = Settings(play_chimes=False)
    stt = AsyncMock()
    stt.listen_utterance = AsyncMock(return_value="ruko")
    muse = AsyncMock()
    tts = AsyncMock()
    overlay = MagicMock()

    daemon = JarvisDaemon(settings, stt=stt, muse=muse, tts=tts, overlay=overlay)
    had_turn = await daemon.handle_turn(mic=object())

    assert had_turn is False
    muse.send.assert_not_awaited()
    tts.speak.assert_not_awaited()
    states = [call.args[0] for call in overlay.set_state.call_args_list]
    assert states == ["listening", "idle"]
