"""Multilingual stop/cancel intent detection (fast local list + Gemini fallback)."""

from __future__ import annotations

import asyncio
import logging
import re

from google import genai
from google.genai import types

from jarvis.config import Settings

log = logging.getLogger(__name__)

# Fast zero-latency multilingual stop phrases (checked only on short utterances).
# Uses whole-word matching for Latin tokens and substring matching for non-Latin scripts.
_LATIN_STOP_PHRASES = (
    # English
    "stop",
    "stop talking",
    "stop speaking",
    "stop it",
    "stop now",
    "stop please",
    "be quiet",
    "quiet",
    "silence",
    "shut up",
    "hush",
    "cancel",
    "never mind",
    "nevermind",
    "abort",
    "enough",
    "stand by",
    "standby",
    "dismiss",
    "pause",
    "hold on",
    "mute",
    # Hindi / Hinglish / Marathi / Urdu
    "ruko",
    "ruk jao",
    "ruk",
    "band karo",
    "band kar",
    "band kara",
    "band",
    "chup",
    "chup raho",
    "chup ho jao",
    "chup kar",
    "chup chap",
    "bas karo",
    "bas kar",
    "bas",
    "rehne do",
    "rehne de",
    "thamba",
    "thaamb",
    "thamb",
    "gup",
    "gupp",
    "nako",
    "kafi",
    "khamosh",
    "shant",
    "shaant",
    "aawaz band",
    "awaz band",
    # Spanish / Portuguese / Italian / French / German
    "para",
    "parar",
    "detente",
    "basta",
    "callate",
    "cállate",
    "silencio",
    "pare",
    "silêncio",
    "silenzio",
    "fermati",
    "taci",
    "arrête",
    "arrete",
    "tais-toi",
    "stopp",
    "hör auf",
    "hoer auf",
    "ruhig",
    "genug",
    # Turkish / Indonesian / Dutch / Polish
    "dur",
    "durdur",
    "yeter",
    "sus",
    "berhenti",
    "diam",
    "stil",
    "zatrzymaj",
    "cisza",
)

_NON_LATIN_STOP_SUBSTRINGS = (
    # Devanagari (Hindi / Marathi)
    "रुको",
    "रुक जाओ",
    "बंद करो",
    "बंद करा",
    "बंद",
    "चुप",
    "बस करो",
    "बस",
    "रहने दो",
    "थांब",
    "थांबा",
    "शांत",
    "खामोश",
    # Tamil / Telugu / Bengali / Gujarati
    "நிறுத்து",
    "போதும்",
    "ఆపు",
    "చాలు",
    "থামো",
    "বন্ধ করো",
    "ચૂપ",
    "બંધ કરો",
    "થોભો",
    # Arabic / Persian
    "توقف",
    "اسكت",
    "كفى",
    "خلاص",
    "بس",
    "بایست",
    # Russian / Ukrainian
    "стоп",
    "хватит",
    "замолчи",
    "тихо",
    "остановись",
    "зупинись",
    # Japanese / Korean / Chinese / Thai
    "止めて",
    "やめて",
    "黙って",
    "静かに",
    "ストップ",
    "멈춰",
    "그만",
    "조용히",
    "停止",
    "停下",
    "别说了",
    "安静",
    "停",
    "หยุด",
    "เงียบ",
)

# Guard against false positives like "don't stop" or "bus stop"
_NEGATION_RE = re.compile(r"\b(don'?t|do not|never|won'?t|bus|train|next|full|non)\s+stop\b", re.IGNORECASE)
_STRIP_PUNCT_RE = re.compile(r"[.!?,;:।。！？\"'“”‘’()\[\]{}]+")
_LATIN_RE = re.compile(
    r"^(?:hey\s+|ok\s+|okay\s+|please\s+|jarvis\s+)?("
    + "|".join(re.escape(p) for p in sorted(_LATIN_STOP_PHRASES, key=len, reverse=True))
    + r")(?:\s+(?:please|now|jarvis|talking|speaking|it|already|na|yaar|bhai|sir))?$",
    re.IGNORECASE,
)

# Subset of simple single words used for instant offline Vosk mid-TTS interruption
INSTANT_VOSK_STOP_WORDS = frozenset(
    {
        "stop",
        "quiet",
        "silence",
        "cancel",
        "enough",
        "pause",
        "mute",
        "shut up",
        "never mind",
        "stand by",
        "ruko",
        "band",
        "chup",
        "bas",
        "para",
        "basta",
    }
)


def fast_match_stop(text: str) -> bool:
    """Instant zero-cost check for obvious stop commands in many languages."""
    if not text:
        return False
    normalized = _STRIP_PUNCT_RE.sub(" ", text).strip()
    normalized = re.sub(r"\s+", " ", normalized)
    if not normalized:
        return False
    if _NEGATION_RE.search(normalized):
        return False

    words = normalized.split()
    # Non-Latin scripts: match only on short commands (<= 6 words)
    if len(words) <= 6:
        for sub in _NON_LATIN_STOP_SUBSTRINGS:
            if sub in normalized:
                return True

    # Latin scripts: whole-phrase match (handles optional "hey/please/jarvis")
    if len(words) <= 6 and _LATIN_RE.match(normalized):
        return True

    return False


class StopIntentDetector:
    """Detects stop/cancel commands in any language Gemini understands."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client: genai.Client | None = None

    def _get_client(self) -> genai.Client | None:
        if not self.settings.gemini_api_key or self.settings.gemini_api_key == "your_gemini_api_key_here":
            return None
        if self._client is None:
            self._client = genai.Client(
                api_key=self.settings.gemini_api_key,
                http_options={"api_version": "v1beta"},
            )
        return self._client

    def is_fast_stop(self, text: str) -> bool:
        return fast_match_stop(text)

    async def is_stop(self, text: str, use_llm: bool = True) -> bool:
        """Return True if `text` asks Jarvis to stop speaking or cancel (any language)."""
        cleaned = (text or "").strip()
        if not cleaned:
            return False

        if fast_match_stop(cleaned):
            return True

        # Avoid wasting an LLM call on long normal questions/sentences
        if not use_llm or len(cleaned.split()) > 8:
            return False

        client = self._get_client()
        if client is None:
            return False

        try:
            prompt = (
                "The user spoke this phrase to a voice assistant in ANY language (including "
                "code-mixed Hindi/Marathi/English/etc.). Does the user clearly want the assistant "
                "to STOP talking, be quiet, shut up, or cancel right now? "
                "Answer ONLY 'YES' or 'NO'.\n"
                f"Phrase: {cleaned!r}"
            )
            resp = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=self.settings.gemini_intent_model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        temperature=0.0,
                        max_output_tokens=16,
                    ),
                ),
                timeout=3.0,
            )
            answer = (getattr(resp, "text", "") or "").strip().upper()
            is_yes = answer.startswith("YES")
            if is_yes:
                log.info("Gemini detected multilingual stop intent for %r", cleaned)
            return is_yes
        except Exception as exc:
            log.debug("Stop-intent LLM fallback skipped: %s", exc)
            return False
