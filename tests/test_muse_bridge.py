"""Tests for Muse bridge payload parsing and adapters."""

from __future__ import annotations

import pytest

from jarvis.config import Settings
from jarvis.muse_bridge import (
    EchoMuseBridge,
    MuseCliBridge,
    create_muse_bridge,
    extract_reply_text,
    is_muse_pending_reply,
)


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ("hello world", "hello world"),
        ({"reply": "Done!"}, "Done!"),
        ({"response": "All set."}, "All set."),
        ({"text": "Reminder added."}, "Reminder added."),
        ({"data": {"message": {"content": "Turning on lights."}}}, "Turning on lights."),
        (
            {"choices": [{"message": {"role": "assistant", "content": "Hi sir."}}]},
            "Hi sir.",
        ),
        ({"messages": [{"content": "First"}, {"content": "Second"}]}, "First\nSecond"),
        ({}, ""),
    ],
)
def test_extract_reply_text(payload, expected):
    assert extract_reply_text(payload) == expected


@pytest.mark.asyncio
async def test_echo_bridge():
    bridge = EchoMuseBridge()
    assert await bridge.send("turn on desk lamp") == "I heard you say: turn on desk lamp"


def test_create_muse_bridge_backends():
    assert isinstance(create_muse_bridge(Settings(muse_backend="muse_cli")), MuseCliBridge)
    assert isinstance(create_muse_bridge(Settings(muse_backend="echo")), EchoMuseBridge)
    with pytest.raises(ValueError, match="Unknown MUSE_BACKEND"):
        create_muse_bridge(Settings(muse_backend="invalid"))


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ("Checking Openbenchmarks' LinkedIn posts now, sir.", True),
        ("On it, sir — checking your Gmail.", True),
        ("Working on that script now.", True),
        ("Standing by, sir.", False),
        ("Here are the recent posts:\n- Post 1\n- Post 2", False),
    ],
)
def test_is_muse_pending_reply(reply, expected):
    assert is_muse_pending_reply(reply) is expected
