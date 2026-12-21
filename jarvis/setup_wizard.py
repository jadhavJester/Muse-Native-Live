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


def _prompt_hotkey(label: str, default: str) -> str:
    while True:
        val = _prompt(label, default=default)
        if val.lower() in {"none", "off", "disable"}:
            return ""
        try:
            parse_hotkey(val)
            return val.lower()
        except ValueError as exc:
            print(f"{Fore.RED}Invalid hotkey ({exc}). Example: ctrl+alt+x, alt+s, enter, f9{Style.RESET_ALL}")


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
    print("  Use any word/phrase with Vosk (e.g. 'jarvis', 'friday', 'computer', 'nova')")
    wake_engine = _prompt("  Wake-word engine (vosk / openwakeword)", existing.get("WAKE_WORD_ENGINE", "vosk")).lower()
    default_phrase = existing.get("WAKE_WORD_MODEL", "jarvis" if wake_engine == "vosk" else "hey_jarvis")
    wake_model = _prompt("  Custom wake word", default_phrase).lower()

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

    tts_voice = _prompt("  Gemini TTS voice (Fenrir / Kore / Aoede / Puck)", existing.get("GEMINI_TTS_VOICE", "Fenrir"))
    stt_langs = _prompt(
        "  STT languages (leave blank for 85+ auto-detect, or e.g. en-US)",
        existing.get("GEMINI_STT_LANGUAGES", ""),
    )

    # 4. Custom hotkeys
    print(f"\n{Fore.CYAN}[4/5] Custom Hotkeys{Style.RESET_ALL}")
    stop_hotkey = _prompt_hotkey(
        "  Global STOP hotkey (cancels listening/thinking/TTS, or 'off')",
        existing.get("STOP_HOTKEY", "ctrl+alt+x"),
    )
    finish_hotkey = _prompt_hotkey(
        "  Quick-SEND hotkey while listening (or 'off')",
        existing.get("FINISH_HOTKEY", "enter"),
    )

    # 5. Overlay & auto-start
    print(f"\n{Fore.CYAN}[5/5] Overlay & Startup{Style.RESET_ALL}")
    enable_overlay = _prompt_bool(
        "  Enable Siri-style top-center overlay below camera?",
        existing.get("ENABLE_OVERLAY", "true").lower() != "false",
    )
    followup = _prompt(
        "  Follow-up listening window in seconds (0 to disable)",
        existing.get("FOLLOWUP_WINDOW_SECONDS", "4.0"),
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
