"""Tests for spoken text sanitization."""

from __future__ import annotations

from jarvis.text_utils import clean_for_speech


def test_clean_for_speech_strips_markdown():
    raw = "## Update\n- **Done**: check [docs](https://example.com)\n`ok`"
    assert clean_for_speech(raw) == "Update. Done: check docs. ok"


def test_clean_for_speech_handles_code_blocks():
    raw = "Here it is:\n```python\nprint('hi')\n```"
    result = clean_for_speech(raw)
    assert "print" not in result
    assert "code block" in result
