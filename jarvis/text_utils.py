"""Helpers for turning assistant replies into clean, natural spoken text."""

from __future__ import annotations

import re

_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_URL_RE = re.compile(r"https?://\S+")
_HEADER_RE = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)
_BULLET_RE = re.compile(r"^\s*[-*•]\s+", re.MULTILINE)
_BOLD_ITALIC_RE = re.compile(r"(\*{1,3}|_{1,3})(.+?)\1")
_MULTI_SPACE_RE = re.compile(r"\s+")


def clean_for_speech(text: str) -> str:
    """Strip markdown formatting and noisy symbols before sending text to TTS."""
    if not text:
        return ""
    cleaned = _CODE_BLOCK_RE.sub(" I included a code block in your Muse chat. ", text)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _URL_RE.sub("link", cleaned)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = _HEADER_RE.sub("", cleaned)
    cleaned = _BULLET_RE.sub("", cleaned)
    cleaned = _BOLD_ITALIC_RE.sub(r"\2", cleaned)
    cleaned = cleaned.replace("\n", ". ")
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
    # Collapse repeated periods from blank lines
    cleaned = re.sub(r"\.\s*\.", ".", cleaned)
    return cleaned.strip()
