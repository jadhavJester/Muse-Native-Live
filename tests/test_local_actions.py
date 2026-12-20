"""Tests for Alexa-style local Windows actions and timers."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from jarvis.config import Settings
from jarvis.daemon import JarvisDaemon
from jarvis.local_actions import LocalActionRouter, TimerManager, _parse_duration_seconds


@pytest.mark.parametrize(
    ("phrase", "expected_secs"),
    [
        ("5 minutes", 300),
        ("30 seconds", 30),
        ("1 hour 15 minutes", 4500),
        ("no numbers here", None),
    ],
)
def test_parse_duration_seconds(phrase, expected_secs):
    parsed = _parse_duration_seconds(phrase)
    if expected_secs is None:
        assert parsed is None
    else:
        assert parsed is not None
        assert parsed[0] == expected_secs


@pytest.mark.asyncio
async def test_local_actions_play_youtube():
    router = LocalActionRouter(Settings())
    with (
        patch("jarvis.local_actions._find_youtube_video_url", new=AsyncMock(return_value="https://www.youtube.com/watch?v=abc123def45&autoplay=1")),
        patch("jarvis.local_actions._open_target") as open_mock,
    ):
        res = await router.try_handle("play Believer on YouTube")
    assert res.handled is True
    assert "YouTube" in res.reply
    open_mock.assert_called_once_with("https://www.youtube.com/watch?v=abc123def45&autoplay=1")


@pytest.mark.asyncio
async def test_local_actions_open_app_and_volume():
    router = LocalActionRouter(Settings())
    with (
        patch("jarvis.local_actions._open_target") as open_mock,
        patch("jarvis.local_actions._set_volume_percent") as vol_mock,
    ):
        r1 = await router.try_handle("open vs code")
        r2 = await router.try_handle("set volume to 40%")
    assert r1.handled is True and "vs code" in r1.reply.lower()
    open_mock.assert_called_once_with("code")
    assert r2.handled is True and "40" in r2.reply
    vol_mock.assert_called_once_with(40)


@pytest.mark.asyncio
async def test_local_actions_time_and_timer():
    fired = []

    async def _on_fire(msg: str) -> None:
        fired.append(msg)

    timers = TimerManager(on_fire=_on_fire)
    router = LocalActionRouter(Settings(), timers=timers)

    time_res = await router.try_handle("what time is it?")
    assert time_res.handled is True and "It's" in time_res.reply

    timer_res = await router.try_handle("set a timer for 10 seconds")
    assert timer_res.handled is True
    assert timers.active_count() == 1
    assert timers.cancel_all() == 1


@pytest.mark.asyncio
async def test_local_actions_forwards_muse_queries():
    router = LocalActionRouter(Settings())
    res = await router.try_handle("Check my Gmail for any recruiter emails")
    assert res.handled is False


@pytest.mark.asyncio
async def test_daemon_handles_local_action_without_calling_muse():
    settings = Settings(play_chimes=False, followup_window_seconds=0.0)
    stt = AsyncMock()
    stt.listen_utterance = AsyncMock(return_value="what time is it?")
    muse = AsyncMock()
    tts = AsyncMock()
    overlay = MagicMock()

    daemon = JarvisDaemon(settings, stt=stt, muse=muse, tts=tts, overlay=overlay)
    had_turn = await daemon.handle_turn(mic=object())

    assert had_turn is True
    muse.send.assert_not_awaited()
    tts.speak.assert_awaited_once()
