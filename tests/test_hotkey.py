"""Tests for global stop hotkey parsing and mid-turn cancellation."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from jarvis.config import Settings
from jarvis.daemon import JarvisDaemon
from jarvis.hotkey import parse_hotkey


def test_parse_hotkey_valid():
    mods, vk = parse_hotkey("ctrl+shift+x")
    assert mods & 0x0002  # MOD_CONTROL
    assert mods & 0x0004  # MOD_SHIFT
    assert mods & 0x4000  # MOD_NOREPEAT
    assert vk == ord("X")

    mods2, vk2 = parse_hotkey("alt+f9")
    assert mods2 & 0x0001  # MOD_ALT
    assert vk2 == 0x78     # VK_F9


def test_parse_hotkey_invalid():
    with pytest.raises(ValueError):
        parse_hotkey("")
    with pytest.raises(ValueError):
        parse_hotkey("ctrl+shift")
    with pytest.raises(ValueError):
        parse_hotkey("ctrl+unknownkey")


@pytest.mark.asyncio
async def test_cancel_active_turn_aborts_stt_and_hides_overlay():
    settings = Settings(play_chimes=False)
    stt = AsyncMock()

    async def _fake_listen(mic, **kwargs):
        cancel_ev = kwargs["cancel_event"]
        daemon.cancel_active_turn()
        assert cancel_ev.is_set() is True
        return "ignored partial"

    stt.listen_utterance = AsyncMock(side_effect=_fake_listen)
    muse = AsyncMock()
    tts = AsyncMock()
    overlay = MagicMock()

    daemon = JarvisDaemon(settings, stt=stt, muse=muse, tts=tts, overlay=overlay)
    had_turn = await daemon.handle_turn(mic=object())

    assert had_turn is False
    muse.send.assert_not_awaited()
    tts.speak.assert_not_awaited()
    assert overlay.set_state.call_args_list[-1].args == ("idle",)


@pytest.mark.asyncio
async def test_watch_cancel_stops_player_immediately():
    import asyncio
    from jarvis.gemini_tts import _watch_cancel

    player = MagicMock()
    cancel_ev = asyncio.Event()
    task = asyncio.create_task(_watch_cancel(player, cancel_ev))
    await asyncio.sleep(0.01)
    player.stop_now.assert_not_called()
    cancel_ev.set()
    await task
    player.stop_now.assert_called_once()


@pytest.mark.asyncio
async def test_finish_listening_now_sends_transcript_without_cancelling():
    settings = Settings(play_chimes=False, followup_window_seconds=0.0)
    stt = AsyncMock()

    async def _fake_listen(mic, **kwargs):
        finish_ev = kwargs["finish_event"]
        daemon.finish_listening_now()
        assert finish_ev.is_set() is True
        assert kwargs["cancel_event"].is_set() is False
        return "check my gmail"

    stt.listen_utterance = AsyncMock(side_effect=_fake_listen)
    muse = AsyncMock()
    muse.send = AsyncMock(return_value="Inbox is clear.")
    tts = AsyncMock()
    overlay = MagicMock()

    daemon = JarvisDaemon(settings, stt=stt, muse=muse, tts=tts, overlay=overlay)
    had_turn = await daemon.handle_turn(mic=object())

    assert had_turn is True
    muse.send.assert_awaited_once_with("check my gmail")
    tts.speak.assert_awaited_once()
