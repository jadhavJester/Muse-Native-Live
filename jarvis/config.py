"""Environment-driven configuration for Jarvis."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

from jarvis.paths import get_app_dir


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_list(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def _parse_optional_int(value: str | None) -> int | None:
    if value is None or value.strip() == "":
        return None
    return int(value.strip())


@dataclass(frozen=True)
class Settings:
    # Gemini (STT & TTS only)
    gemini_api_key: str = ""
    gemini_stt_model: str = "gemini-3.5-transcribe-live"
    gemini_stt_mode: str = "SMART"
    gemini_stt_languages: list[str] = field(default_factory=list)
    gemini_stt_vocabulary: list[str] = field(default_factory=lambda: ["Jarvis", "Muse"])
    gemini_tts_model: str = "gemini-3.8-flash-lite-tts"
    gemini_tts_voice: str = "Fenrir"
    gemini_tts_style: str = "calm, crisp, helpful AI assistant"
    gemini_intent_model: str = "gemini-3.5-flash-lite"

    # Muse bridge
    muse_backend: str = "muse_cli"
    muse_cli_path: str = "muse-cli"
    muse_session_id: str = ""
    muse_timeout_seconds: int = 120
    muse_webhook_url: str = ""
    muse_webhook_token: str = ""
    model_api_key: str = ""
    muse_api_base_url: str = "https://api.meta.ai/v1"
    muse_api_model: str = "muse-spark-1.3"

    # Wake word & audio
    wake_word_engine: str = "vosk"
    wake_word_model: str = "jarvis"
    wake_word_threshold: float = 0.55
    wake_word_cooldown_seconds: float = 1.5
    followup_window_seconds: float = 5.0
    silence_timeout_seconds: float = 1.8
    max_utterance_seconds: float = 25.0
    speech_rms_threshold: float = 300.0
    barge_in_rms_threshold: float = 520.0
    input_sample_rate: int = 16000
    output_sample_rate: int = 24000
    audio_input_device: int | None = None
    audio_output_device: int | None = None
    play_chimes: bool = True
    enable_overlay: bool = True
    stop_hotkey: str = "ctrl+alt+x"
    finish_hotkey: str = "enter"
    log_level: str = "INFO"

    @classmethod
    def from_env(cls, env_path: str | Path | None = None) -> "Settings":
        if env_path is not None:
            load_dotenv(env_path, override=False)
        else:
            default_env = get_app_dir() / ".env"
            if default_env.exists():
                load_dotenv(default_env, override=False)
            else:
                load_dotenv(override=False)

        return cls(
            gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
            gemini_stt_model=os.getenv("GEMINI_STT_MODEL", "gemini-3.5-transcribe-live").strip(),
            gemini_stt_mode=os.getenv("GEMINI_STT_MODE", "SMART").strip().upper(),
            gemini_stt_languages=_parse_list(os.getenv("GEMINI_STT_LANGUAGES", "")),
            gemini_stt_vocabulary=_parse_list(os.getenv("GEMINI_STT_VOCABULARY", "Jarvis,Muse")),
            gemini_tts_model=os.getenv("GEMINI_TTS_MODEL", "gemini-3.8-flash-lite-tts").strip(),
            gemini_tts_voice=os.getenv("GEMINI_TTS_VOICE", "Fenrir").strip(),
            gemini_tts_style=os.getenv(
                "GEMINI_TTS_STYLE", "calm, crisp, helpful AI assistant"
            ).strip(),
            gemini_intent_model=os.getenv("GEMINI_INTENT_MODEL", "gemini-3.5-flash-lite").strip(),
            muse_backend=os.getenv("MUSE_BACKEND", "muse_cli").strip().lower(),
            muse_cli_path=os.getenv("MUSE_CLI_PATH", "muse-cli").strip(),
            muse_session_id=os.getenv("MUSE_SESSION_ID", "").strip(),
            muse_timeout_seconds=int(os.getenv("MUSE_TIMEOUT_SECONDS", "120")),
            muse_webhook_url=os.getenv("MUSE_WEBHOOK_URL", "").strip(),
            muse_webhook_token=os.getenv("MUSE_WEBHOOK_TOKEN", "").strip(),
            model_api_key=os.getenv("MODEL_API_KEY", "").strip(),
            muse_api_base_url=os.getenv("MUSE_API_BASE_URL", "https://api.meta.ai/v1").strip(),
            muse_api_model=os.getenv("MUSE_API_MODEL", "muse-spark-1.3").strip(),
            wake_word_engine=os.getenv("WAKE_WORD_ENGINE", "vosk").strip().lower(),
            wake_word_model=os.getenv("WAKE_WORD_MODEL", "jarvis").strip(),
            wake_word_threshold=float(os.getenv("WAKE_WORD_THRESHOLD", "0.55")),
            wake_word_cooldown_seconds=float(os.getenv("WAKE_WORD_COOLDOWN_SECONDS", "1.5")),
            followup_window_seconds=float(os.getenv("FOLLOWUP_WINDOW_SECONDS", "5.0")),
            silence_timeout_seconds=float(os.getenv("SILENCE_TIMEOUT_SECONDS", "1.8")),
            max_utterance_seconds=float(os.getenv("MAX_UTTERANCE_SECONDS", "25.0")),
            speech_rms_threshold=float(os.getenv("SPEECH_RMS_THRESHOLD", "300")),
            barge_in_rms_threshold=float(os.getenv("BARGE_IN_RMS_THRESHOLD", "520")),
            audio_input_device=_parse_optional_int(os.getenv("AUDIO_INPUT_DEVICE")),
            audio_output_device=_parse_optional_int(os.getenv("AUDIO_OUTPUT_DEVICE")),
            play_chimes=_parse_bool(os.getenv("PLAY_CHIMES"), True),
            enable_overlay=_parse_bool(os.getenv("ENABLE_OVERLAY"), True),
            stop_hotkey=os.getenv("STOP_HOTKEY", "ctrl+alt+x").strip(),
            finish_hotkey=os.getenv("FINISH_HOTKEY", "enter").strip(),
            log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper(),
        )
