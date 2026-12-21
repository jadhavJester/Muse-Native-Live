"""Interactive CLI setup wizard for Jarvis (auto-detect, muse-cli, wake word, keys, hotkeys)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from colorama import Fore, Style, init as colorama_init
from dotenv import dotenv_values

from jarvis.hotkey import parse_hotkey
from jarvis.paths import get_app_dir


def _find_muse_cli() -> str | None:
    found = shutil.which("muse-cli")
    if found:
        return found
    for d in (Path(sys.executable).parent, Path.home() / ".local" / "bin"):
        for candidate in (d / "muse-cli", d / "muse-cli.exe"):
            if candidate.is_file():
                return str(candidate)
    return None


def _prompt(label: str, default: str = "", secret: bool = False) -> str:
    suffix = f" [{('****' + default[-4:]) if (secret and len(default) > 6) else default}]" if default else ""
    raw = input(f"{Fore.CYAN}{label}{Style.RESET_ALL}{suffix}: ").strip()
    return raw if raw else default


def _prompt_bool(label: str, default: bool = True) -> bool:
    hint = "Y/n" if default else "y/N"
    raw = input(f"{Fore.CYAN}{label}{Style.RESET_ALL} [{hint}]: ").strip().lower()
    if not raw:
        return default
    return raw in {"y", "yes", "1", "true", "on"}


def _prompt_mcq(
    label: str,
    choices: list[tuple[str, str]],
    default_value: str | None = None,
    allow_custom: bool = True,
    custom_label: str = "Enter custom value",
) -> str:
    """Display a numbered MCQ menu with (Recommended) default and optional custom entry."""
    default_idx = 0
    if default_value is not None:
        for idx, (val, _) in enumerate(choices):
            if val == default_value:
                default_idx = idx
                break

    print(f"  {Fore.CYAN}{label}:{Style.RESET_ALL}")
    for idx, (_, desc) in enumerate(choices, start=1):
        marker = f"{Fore.GREEN}*{Style.RESET_ALL}" if (idx - 1) == default_idx else " "
        print(f"   {marker} {idx}) {desc}")
    custom_num = len(choices) + 1
    if allow_custom:
        print(f"     {custom_num}) Custom...")

    while True:
        raw = input(f"  Choose [1-{custom_num if allow_custom else len(choices)}] (default {default_idx + 1}): ").strip()
        if not raw:
            return choices[default_idx][0]
        if raw.isdigit():
            pick = int(raw)
            if 1 <= pick <= len(choices):
                return choices[pick - 1][0]
            if allow_custom and pick == custom_num:
                val = input(f"  {Fore.CYAN}{custom_label}{Style.RESET_ALL}: ").strip()
                if val:
                    return val
        print(f"  {Fore.RED}Please enter a number from 1 to {custom_num if allow_custom else len(choices)}.{Style.RESET_ALL}")


def _prompt_hotkey_mcq(label: str, choices: list[tuple[str, str]], default_value: str) -> str:
    while True:
        picked = _prompt_mcq(
            label,
            [*choices, ("", "Disable")],
            default_value=default_value,
            allow_custom=True,
            custom_label="Custom hotkey (e.g. ctrl+alt+x, alt+s, f9)",
        )
        if picked == "":
            return ""
        try:
            parse_hotkey(picked)
            return picked.lower()
        except ValueError as exc:
            print(f"  {Fore.RED}Invalid hotkey ({exc}). Try again.{Style.RESET_ALL}")


def _validate_gemini_key(api_key: str) -> tuple[bool, str]:
    if not api_key or api_key == "your_gemini_api_key_here":
        return False, "Key is empty or placeholder."
    try:
        from google import genai

        client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
        models = list(client.models.list())
        return True, f"Valid key ({len(models)} models accessible)"
    except Exception as exc:
        return False, str(exc)


def _install_muse_cli() -> bool:
    print(f"{Fore.YELLOW}Installing muse-cli...{Style.RESET_ALL}")
    uv = shutil.which("uv")
    cmd = [uv, "tool", "install", "muse-cli"] if uv else [sys.executable, "-m", "pip", "install", "muse-cli"]
    res = subprocess.run(cmd)
    return res.returncode == 0


def _link_muse_account(muse_bin: str) -> None:
    print(f"{Fore.YELLOW}Linking your personal muse.ai account (reading browser session)...{Style.RESET_ALL}")
    res = subprocess.run([muse_bin, "auth", "export"])
    if res.returncode != 0:
        print(
            f"{Fore.YELLOW}Auto-export didn't complete. You can run `{muse_bin} auth export` "
            f"or `{muse_bin} auth import` later after signing into muse.ai in Chrome/Edge.{Style.RESET_ALL}"
        )


def write_env_file(env_path: Path, updates: dict[str, str]) -> None:
    """Write or update key=value pairs in `.env` while preserving comments/unknown keys."""
    existing_lines: list[str] = []
    if env_path.exists():
        existing_lines = env_path.read_text(encoding="utf-8").splitlines()

    seen: set[str] = set()
    out_lines: list[str] = []
    for line in existing_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            out_lines.append(line)
            continue
        key = line.split("=", 1)[0].strip()
        if key in updates:
            out_lines.append(f"{key}={updates[key]}")
            seen.add(key)
        else:
            out_lines.append(line)

    for key, val in updates.items():
        if key not in seen:
            out_lines.append(f"{key}={val}")

    env_path.parent.mkdir(parents=True, exist_ok=True)
    env_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")


def _detect_audio_summary() -> tuple[str, str]:
    try:
        import sounddevice as sd

        devs = sd.query_devices()
        inp_idx, out_idx = sd.default.device
        inp_name = devs[inp_idx]["name"] if inp_idx is not None and inp_idx >= 0 else "None"
        out_name = devs[out_idx]["name"] if out_idx is not None and out_idx >= 0 else "None"
        return f"{inp_idx} ({inp_name})", f"{out_idx} ({out_name})"
    except Exception as exc:
        return f"error ({exc})", "error"


def run_setup_wizard(env_path: Path | None = None) -> int:
    """Run the interactive CLI setup wizard and save `.env`."""
    colorama_init(autoreset=True)
    app_dir = get_app_dir()
    target_env = env_path or (app_dir / ".env")
    existing = {k: (v or "") for k, v in dotenv_values(target_env).items()} if target_env.exists() else {}

    print()
    print(f"{Fore.MAGENTA}{Style.BRIGHT}=============================================={Style.RESET_ALL}")
    print(f"{Fore.MAGENTA}{Style.BRIGHT}   Jarvis (Muse-Native-Live) Setup Wizard     {Style.RESET_ALL}")
    print(f"{Fore.MAGENTA}{Style.BRIGHT}=============================================={Style.RESET_ALL}")
    print(f"Config location: {target_env}\n")

    # 1. Auto-detection
    print(f"{Fore.CYAN}[1/5] Auto-detecting environment...{Style.RESET_ALL}")
    inp_info, out_info = _detect_audio_summary()
    print(f"  Python      : {sys.version.split()[0]}")
    print(f"  Mic (in)    : {inp_info}")
    print(f"  Speaker(out): {out_info}")

    muse_bin = _find_muse_cli()
    if muse_bin:
        print(f"  {Fore.GREEN}muse-cli    : Found at {muse_bin}{Style.RESET_ALL}")
    else:
        print(f"  {Fore.YELLOW}muse-cli    : Not found{Style.RESET_ALL}")
        if _prompt_bool("  Install muse-cli now (to connect your personal muse.ai account)?", True):
            if _install_muse_cli():
                muse_bin = _find_muse_cli()
                print(f"  {Fore.GREEN}muse-cli installed!{Style.RESET_ALL}")
            else:
                print(f"  {Fore.RED}muse-cli install failed; you can install it manually later.{Style.RESET_ALL}")

    if muse_bin and _prompt_bool("  Link/refresh your muse.ai browser login now (`muse-cli auth export`)?", False):
        _link_muse_account(muse_bin)

    muse_backend = existing.get("MUSE_BACKEND", "muse_cli" if muse_bin else "echo")
    if not muse_bin and muse_backend == "muse_cli":
        muse_backend = "echo"

    # 2. Custom wake word
    print(f"\n{Fore.CYAN}[2/5] Wake Word{Style.RESET_ALL}")
    raw_engine = existing.get("WAKE_WORD_ENGINE", "vosk").lower()
    default_engine = raw_engine if raw_engine in {"vosk", "openwakeword"} else "vosk"
    wake_engine = _prompt_mcq(
        "Wake-word engine",
        [
            ("vosk", "Vosk (Recommended — 100% offline, supports any single word like 'jarvis')"),
            ("openwakeword", "openWakeWord (pre-trained 'hey_jarvis', 'alexa', 'hey_mycroft')"),
        ],
        default_value=default_engine,
        allow_custom=False,
    )
    if wake_engine == "vosk":
        wake_model = _prompt_mcq(
            "Wake word",
            [
                ("jarvis", "jarvis (Recommended)"),
                ("friday", "friday"),
                ("nova", "nova"),
                ("computer", "computer"),
            ],
            default_value=existing.get("WAKE_WORD_MODEL", "jarvis").lower(),
            allow_custom=True,
            custom_label="Enter custom wake word",
        ).lower()
    else:
        wake_model = _prompt_mcq(
            "Wake-word model",
            [
                ("hey_jarvis", "hey_jarvis (Recommended)"),
                ("alexa", "alexa"),
                ("hey_mycroft", "hey_mycroft"),
            ],
            default_value=existing.get("WAKE_WORD_MODEL", "hey_jarvis").lower(),
            allow_custom=True,
            custom_label="Enter custom openWakeWord model",
        ).lower()

    if wake_engine == "vosk":
        try:
            from jarvis.wake_word import VoskWakeWordDetector

            print("  Ensuring offline Vosk wake-word model is downloaded...")
            VoskWakeWordDetector(phrase=wake_model).load()
            print(f"  {Fore.GREEN}Wake word '{wake_model}' ready!{Style.RESET_ALL}")
        except Exception as exc:
            print(f"  {Fore.YELLOW}Could not preload Vosk model now ({exc}); it will download on first run.{Style.RESET_ALL}")

    # 3. Gemini API key & voice
    print(f"\n{Fore.CYAN}[3/5] Gemini Live STT & TTS{Style.RESET_ALL}")
    cur_key = existing.get("GEMINI_API_KEY", os.getenv("GEMINI_API_KEY", ""))
    if cur_key == "your_gemini_api_key_here":
        cur_key = ""
    while True:
        gemini_key = _prompt("  GEMINI_API_KEY (from https://aistudio.google.com/apikey)", cur_key, secret=True)
        if not gemini_key:
            print(f"  {Fore.YELLOW}Skipped validation (add GEMINI_API_KEY to .env before running).{Style.RESET_ALL}")
            break
        if _prompt_bool("  Verify GEMINI_API_KEY now?", True):
            ok, msg = _validate_gemini_key(gemini_key)
            if ok:
                print(f"  {Fore.GREEN}{msg}{Style.RESET_ALL}")
                break
            print(f"  {Fore.RED}Validation failed: {msg}{Style.RESET_ALL}")
            if not _prompt_bool("  Re-enter GEMINI_API_KEY?", True):
                break
            cur_key = ""
        else:
            break

    tts_voice = _prompt_mcq(
        "Gemini TTS voice",
        [
            ("Fenrir", "Fenrir (Recommended — deep, crisp Jarvis-style male)"),
            ("Charon", "Charon (calm, informative male)"),
            ("Puck", "Puck (upbeat, energetic)"),
            ("Kore", "Kore (clear, natural female)"),
            ("Aoede", "Aoede (warm, conversational female)"),
        ],
        default_value=existing.get("GEMINI_TTS_VOICE", "Fenrir"),
        allow_custom=True,
        custom_label="Enter Gemini voice name",
    )
    stt_langs = _prompt_mcq(
        "Speech recognition languages",
        [
            ("", "Auto-detect 85+ languages (Recommended — English, Hindi, Hinglish, etc.)"),
            ("en-US", "English only (en-US)"),
            ("en-US,hi-IN", "English + Hindi (en-US,hi-IN)"),
        ],
        default_value=existing.get("GEMINI_STT_LANGUAGES", ""),
        allow_custom=True,
        custom_label="Comma-separated BCP-47 codes (e.g. en-US,es-ES)",
    )

    # 4. Custom hotkeys
    print(f"\n{Fore.CYAN}[4/5] Custom Hotkeys{Style.RESET_ALL}")
    stop_hotkey = _prompt_hotkey_mcq(
        "Global STOP hotkey (cancels listening, thinking, or TTS anytime)",
        [
            ("ctrl+alt+x", "Ctrl + Alt + X (Recommended — avoids app conflicts)"),
            ("ctrl+shift+q", "Ctrl + Shift + Q"),
            ("alt+shift+x", "Alt + Shift + X"),
            ("f9", "F9"),
        ],
        default_value=existing.get("STOP_HOTKEY", "ctrl+alt+x"),
    )
    finish_hotkey = _prompt_hotkey_mcq(
        "Quick-SEND hotkey (active only while listening to send immediately)",
        [
            ("enter", "Enter (Recommended — ignore background voices & send now)"),
            ("space", "Space"),
        ],
        default_value=existing.get("FINISH_HOTKEY", "enter"),
    )

    # 5. Overlay & auto-start
    print(f"\n{Fore.CYAN}[5/5] Overlay & Startup{Style.RESET_ALL}")
    enable_overlay = _prompt_bool(
        "  Enable Siri-style top-center overlay below camera?",
        existing.get("ENABLE_OVERLAY", "true").lower() != "false",
    )
    followup = _prompt_mcq(
        "Follow-up listening window after Jarvis replies",
        [
            ("4.0", "4.0 seconds (Recommended — natural follow-ups without repeating wake word)"),
            ("0.0", "0 seconds (hide immediately after every reply)"),
            ("6.0", "6.0 seconds"),
        ],
        default_value=existing.get("FOLLOWUP_WINDOW_SECONDS", "4.0"),
        allow_custom=True,
        custom_label="Follow-up window in seconds",
    )

    updates = {
        "GEMINI_API_KEY": gemini_key or "your_gemini_api_key_here",
        "GEMINI_STT_MODEL": existing.get("GEMINI_STT_MODEL", "gemini-3.5-transcribe-live"),
        "GEMINI_STT_MODE": existing.get("GEMINI_STT_MODE", "SMART"),
        "GEMINI_STT_LANGUAGES": stt_langs,
        "GEMINI_STT_VOCABULARY": existing.get("GEMINI_STT_VOCABULARY", f"{wake_model.title()},Muse"),
        "GEMINI_TTS_MODEL": existing.get("GEMINI_TTS_MODEL", "gemini-3.8-flash-lite-tts"),
        "GEMINI_TTS_VOICE": tts_voice,
        "GEMINI_INTENT_MODEL": existing.get("GEMINI_INTENT_MODEL", "gemini-3.5-flash-lite"),
        "MUSE_BACKEND": muse_backend,
        "MUSE_CLI_PATH": existing.get("MUSE_CLI_PATH", "muse-cli"),
        "WAKE_WORD_ENGINE": wake_engine,
        "WAKE_WORD_MODEL": wake_model,
        "FOLLOWUP_WINDOW_SECONDS": followup,
        "ENABLE_OVERLAY": "true" if enable_overlay else "false",
        "STOP_HOTKEY": stop_hotkey,
        "FINISH_HOTKEY": finish_hotkey,
    }
    write_env_file(target_env, updates)
    print(f"\n{Fore.GREEN}Saved configuration to {target_env}{Style.RESET_ALL}")

    if sys.platform == "win32":
        ps_script = app_dir / "start_jarvis.ps1"
        if ps_script.exists() and _prompt_bool("Enable auto-start when Windows logs in?", False):
            subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_script), "-InstallStartup"]
            )
        if _prompt_bool("Start Jarvis now?", True):
            if ps_script.exists():
                subprocess.run(
                    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_script), "-Background"]
                )
            else:
                print("Run `jarvis` anytime to start!")

    print(f"\n{Fore.GREEN}Setup complete! Say '{wake_model.title()}' anytime.{Style.RESET_ALL}\n")
    return 0
