"""Feynman-inspired interactive CLI setup wizard & diagnostics (`jarvis setup`, `jarvis doctor`)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from dotenv import dotenv_values
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from jarvis.hotkey import parse_hotkey
from jarvis.paths import get_app_dir

console = Console()

_Q_STYLE = None


def _get_q_style():
    global _Q_STYLE
    if _Q_STYLE is None:
        from questionary import Style

        _Q_STYLE = Style(
            [
                ("qmark", "fg:#38bdf8 bold"),
                ("question", "bold"),
                ("answer", "fg:#a78bfa bold"),
                ("pointer", "fg:#38bdf8 bold"),
                ("highlighted", "fg:#38bdf8 bold"),
                ("selected", "fg:#34d399"),
                ("instruction", "fg:#64748b"),
            ]
        )
    return _Q_STYLE


def _rail_step(step_num: int, total: int, title: str) -> None:
    console.print()
    console.print(f"[bold cyan]◇[/]  [bold white]Step {step_num}/{total} — {title}[/]")
    console.print("[dim]│[/]")


def _rail_note(label: str, value: str, ok: bool = True) -> None:
    dot = "[green]●[/]" if ok else "[yellow]●[/]"
    console.print(f"[dim]│[/]  {dot} [dim]{label}:[/] {value}")


def _find_muse_cli() -> str | None:
    found = shutil.which("muse-cli")
    if found:
        return found
    for d in (Path(sys.executable).parent, Path.home() / ".local" / "bin"):
        for candidate in (d / "muse-cli", d / "muse-cli.exe"):
            if candidate.is_file():
                return str(candidate)
    return None


def _is_interactive_tty() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _prompt_mcq(
    label: str,
    choices: list[tuple[str, str]],
    default_value: str | None = None,
    allow_custom: bool = True,
    custom_label: str = "Enter custom value",
) -> str:
    """Feynman/Clack-style arrow-key selector (falls back to numbered input in non-TTY)."""
    default_idx = 0
    if default_value is not None:
        for idx, (val, _) in enumerate(choices):
            if val == default_value:
                default_idx = idx
                break

    if _is_interactive_tty():
        import questionary

        q_choices = [questionary.Choice(title=desc, value=val) for val, desc in choices]
        if allow_custom:
            q_choices.append(questionary.Choice(title="Custom...", value="__CUSTOM__"))

        picked = questionary.select(
            label,
            choices=q_choices,
            default=q_choices[default_idx],
            style=_get_q_style(),
            qmark="◆",
            pointer="❯",
            instruction="(↑/↓ arrows, Enter to select)",
        ).ask()
        if picked is None:
            raise KeyboardInterrupt
        if picked == "__CUSTOM__":
            val = questionary.text(custom_label, style=_get_q_style(), qmark="◆").ask()
            if val is None:
                raise KeyboardInterrupt
            return val.strip() or choices[default_idx][0]
        return picked

    # Non-TTY fallback (used by automated tests or piped stdin)
    print(f"  {label}:")
    for idx, (_, desc) in enumerate(choices, start=1):
        marker = "*" if (idx - 1) == default_idx else " "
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
                val = input(f"  {custom_label}: ").strip()
                if val:
                    return val
        print(f"  Please enter a number from 1 to {custom_num if allow_custom else len(choices)}.")


def _prompt_bool(label: str, default: bool = True) -> bool:
    if _is_interactive_tty():
        import questionary

        ans = questionary.confirm(label, default=default, style=_get_q_style(), qmark="◆").ask()
        if ans is None:
            raise KeyboardInterrupt
        return bool(ans)
    hint = "Y/n" if default else "y/N"
    raw = input(f"{label} [{hint}]: ").strip().lower()
    if not raw:
        return default
    return raw in {"y", "yes", "1", "true", "on"}


def _prompt_secret(label: str, default: str = "") -> str:
    if _is_interactive_tty():
        import questionary

        hint = f" (press Enter to keep ****{default[-4:]})" if len(default) > 6 else ""
        val = questionary.password(f"{label}{hint}", style=_get_q_style(), qmark="◆").ask()
        if val is None:
            raise KeyboardInterrupt
        return val.strip() or default
    suffix = f" [****{default[-4:]}]" if len(default) > 6 else ""
    raw = input(f"{label}{suffix}: ").strip()
    return raw or default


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
            console.print(f"[red]  Invalid hotkey ({exc}). Try again.[/]")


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
    uv = shutil.which("uv")
    cmd = [uv, "tool", "install", "muse-cli"] if uv else [sys.executable, "-m", "pip", "install", "muse-cli"]
    with console.status("[cyan]Installing muse-cli...[/]", spinner="dots"):
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if res.returncode != 0:
        console.print(f"[red]{res.stdout}[/]")
    return res.returncode == 0


def _link_muse_account(muse_bin: str) -> None:
    console.print("[cyan]│[/]  Extracting browser session (`muse-cli auth export`)...")
    res = subprocess.run([muse_bin, "auth", "export"])
    if res.returncode != 0:
        console.print(
            f"[yellow]│  Auto-export didn't complete. Sign into muse.ai in Chrome/Edge and run `{muse_bin} auth export` later.[/]"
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
    """Run the Feynman-style interactive CLI setup wizard and save `.env`."""
    app_dir = get_app_dir()
    target_env = env_path or (app_dir / ".env")
    existing = {k: (v or "") for k, v in dotenv_values(target_env).items()} if target_env.exists() else {}

    title = Text("JARVIS SETUP", style="bold white")
    subtitle = Text(f"Muse-Native-Live  ·  Config: {target_env}", style="dim")
    console.print()
    console.print(Panel.fit(Text.assemble(title, "\n", subtitle), border_style="bright_cyan", padding=(0, 2)))

    # Step 1: Environment & Muse.ai
    _rail_step(1, 5, "Environment & Muse.ai Account")
    inp_info, out_info = _detect_audio_summary()
    _rail_note("Python", sys.version.split()[0])
    _rail_note("Microphone", inp_info)
    _rail_note("Speaker", out_info)

    muse_bin = _find_muse_cli()
    if muse_bin:
        _rail_note("muse-cli", muse_bin, ok=True)
    else:
        _rail_note("muse-cli", "not found", ok=False)
        if _prompt_bool("Install muse-cli now (connects your personal muse.ai account)?", True):
            if _install_muse_cli():
                muse_bin = _find_muse_cli()
                _rail_note("muse-cli", f"installed ({muse_bin})", ok=True)
            else:
                _rail_note("muse-cli", "install failed (can install manually later)", ok=False)

    if muse_bin and _prompt_bool("Link/refresh your muse.ai browser login now (`muse-cli auth export`)?", False):
        _link_muse_account(muse_bin)

    muse_backend = existing.get("MUSE_BACKEND", "muse_cli" if muse_bin else "echo")
    if not muse_bin and muse_backend == "muse_cli":
        muse_backend = "echo"

    # Step 2: Wake Word
    _rail_step(2, 5, "Wake Word")
    raw_engine = existing.get("WAKE_WORD_ENGINE", "vosk").lower()
    default_engine = raw_engine if raw_engine in {"vosk", "openwakeword"} else "vosk"
    wake_engine = _prompt_mcq(
        "Select wake-word engine",
        [
            ("vosk", "Vosk (Recommended — 100% offline, supports any single word like 'jarvis')"),
            ("openwakeword", "openWakeWord (pre-trained 'hey_jarvis', 'alexa', 'hey_mycroft')"),
        ],
        default_value=default_engine,
        allow_custom=False,
    )
    if wake_engine == "vosk":
        wake_model = _prompt_mcq(
            "Select wake word",
            [
                ("jarvis", "jarvis (Recommended)"),
                ("alfred", "alfred"),
                ("friday", "friday"),
                ("nova", "nova"),
                ("computer", "computer"),
            ],
            default_value=existing.get("WAKE_WORD_MODEL", "jarvis").lower(),
            allow_custom=True,
            custom_label="Enter custom wake word",
        ).lower()
        try:
            from jarvis.wake_word import VoskWakeWordDetector

            with console.status(f"[cyan]Preparing offline Vosk model for '{wake_model}'...[/]", spinner="dots"):
                VoskWakeWordDetector(phrase=wake_model).load()
            _rail_note("Wake model", f"ready ('{wake_model}')")
        except Exception as exc:
            _rail_note("Wake model", f"will download on first run ({exc})", ok=False)
    else:
        wake_model = _prompt_mcq(
            "Select openWakeWord model",
            [
                ("hey_jarvis", "hey_jarvis (Recommended)"),
                ("alexa", "alexa"),
                ("hey_mycroft", "hey_mycroft"),
            ],
            default_value=existing.get("WAKE_WORD_MODEL", "hey_jarvis").lower(),
            allow_custom=True,
            custom_label="Enter custom openWakeWord model",
        ).lower()

    # Step 3: Gemini Live STT & TTS
    _rail_step(3, 5, "Gemini Live STT & TTS")
    cur_key = existing.get("GEMINI_API_KEY", os.getenv("GEMINI_API_KEY", ""))
    if cur_key == "your_gemini_api_key_here":
        cur_key = ""
    while True:
        gemini_key = _prompt_secret("GEMINI_API_KEY (from https://aistudio.google.com/apikey)", cur_key)
        if not gemini_key:
            _rail_note("GEMINI_API_KEY", "skipped (add to .env before running)", ok=False)
            break
        if _prompt_bool("Verify GEMINI_API_KEY live?", True):
            with console.status("[cyan]Verifying Gemini API key...[/]", spinner="dots"):
                ok, msg = _validate_gemini_key(gemini_key)
            if ok:
                _rail_note("GEMINI_API_KEY", msg, ok=True)
                break
            _rail_note("GEMINI_API_KEY", f"failed ({msg})", ok=False)
            if not _prompt_bool("Re-enter GEMINI_API_KEY?", True):
                break
            cur_key = ""
        else:
            break

    raw_voice = existing.get("GEMINI_TTS_VOICE", "Fenrir")
    default_voice = raw_voice if raw_voice in {"Fenrir", "Charon", "Puck", "Kore", "Aoede"} else "Fenrir"
    tts_voice = _prompt_mcq(
        "Select Gemini TTS voice",
        [
            ("Fenrir", "Fenrir (Recommended — deep, crisp Jarvis-style male)"),
            ("Charon", "Charon (calm, informative male)"),
            ("Puck", "Puck (upbeat, energetic)"),
            ("Kore", "Kore (clear, natural female)"),
            ("Aoede", "Aoede (warm, conversational female)"),
        ],
        default_value=default_voice,
        allow_custom=True,
        custom_label="Enter Gemini voice name",
    )
    stt_langs = _prompt_mcq(
        "Select speech recognition languages",
        [
            ("", "Auto-detect 85+ languages (Recommended — English, Hindi, Hinglish, etc.)"),
            ("en-US", "English only (en-US)"),
            ("en-US,hi-IN", "English + Hindi (en-US,hi-IN)"),
        ],
        default_value=existing.get("GEMINI_STT_LANGUAGES", ""),
        allow_custom=True,
        custom_label="Comma-separated BCP-47 codes (e.g. en-US,es-ES)",
    )

    # Step 4: Custom Hotkeys
    _rail_step(4, 5, "Custom Hotkeys")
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

    # Step 5: Overlay & Behavior
    _rail_step(5, 5, "Overlay, Follow-Up & Startup")
    if _is_interactive_tty():
        import questionary

        selected_toggles = questionary.checkbox(
            "Select desktop experience options",
            choices=[
                questionary.Choice(
                    "Siri-style top-center overlay below camera (Recommended)",
                    value="overlay",
                    checked=existing.get("ENABLE_OVERLAY", "true").lower() != "false",
                ),
                questionary.Choice(
                    "Wake / acknowledge chimes (Recommended)",
                    value="chimes",
                    checked=existing.get("PLAY_CHIMES", "true").lower() != "false",
                ),
            ],
            style=_get_q_style(),
            qmark="◆",
        ).ask()
        if selected_toggles is None:
            raise KeyboardInterrupt
        enable_overlay = "overlay" in selected_toggles
        play_chimes = "chimes" in selected_toggles
    else:
        enable_overlay = _prompt_bool(
            "Enable Siri-style top-center overlay below camera?",
            existing.get("ENABLE_OVERLAY", "true").lower() != "false",
        )
        play_chimes = _prompt_bool(
            "Enable wake/acknowledge chimes?",
            existing.get("PLAY_CHIMES", "true").lower() != "false",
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
        "PLAY_CHIMES": "true" if play_chimes else "false",
        "STOP_HOTKEY": stop_hotkey,
        "FINISH_HOTKEY": finish_hotkey,
    }
    write_env_file(target_env, updates)

    summary = Table(show_header=False, box=None, padding=(0, 2))
    summary.add_row("[dim]Config file[/]", str(target_env))
    summary.add_row("[dim]Wake word[/]", f"{wake_model} ({wake_engine})")
    summary.add_row("[dim]Voice[/]", tts_voice)
    summary.add_row("[dim]Stop / Send[/]", f"{stop_hotkey or 'off'} / {finish_hotkey or 'off'}")
    summary.add_row("[dim]Muse backend[/]", muse_backend)
    console.print()
    console.print(Panel(summary, title="[bold green]Setup Saved[/]", border_style="green"))

    if sys.platform == "win32":
        from jarvis.service import register_task, start_background

        if _prompt_bool("Enable auto-start when Windows logs in?", True):
            ok, msg = register_task(app_dir)
            _rail_note("Auto-start", msg, ok=ok)
        if _prompt_bool("Start Jarvis now (runs in background even if you close this terminal)?", True):
            with console.status("[cyan]Starting Jarvis background service...[/]", spinner="dots"):
                ok, msg = start_background(app_dir, restart=True)
            _rail_note("Service", msg, ok=ok)
            if ok:
                console.print(f"[dim]   Logs: {app_dir / 'jarvis.log'}[/]")
                console.print("[dim]   You can safely close this terminal — Jarvis stays running in the background.[/]")
                console.print("[dim]   Manage anytime with: `jarvis status` · `jarvis stop` · `jarvis background`[/]")

    console.print(f"\n[bold green]└  Ready![/] Say [bold]'{wake_model.title()}'[/] anytime.\n")
    return 0


def run_doctor() -> int:
    """Feynman-style `jarvis doctor` diagnostics table."""
    from jarvis.config import Settings

    app_dir = get_app_dir()
    env_path = app_dir / ".env"
    settings = Settings.from_env(env_path if env_path.exists() else None)

    table = Table(title="Jarvis Doctor", border_style="cyan")
    table.add_column("Check", style="bold")
    table.add_column("Status")
    table.add_column("Details", style="dim")

    all_ok = True

    def _row(name: str, ok: bool, detail: str) -> None:
        nonlocal all_ok
        if not ok:
            all_ok = False
        badge = "[green]PASS[/]" if ok else "[red]FAIL[/]"
        table.add_row(name, badge, detail)

    _row("Config (.env)", env_path.exists(), str(env_path))

    inp_info, out_info = _detect_audio_summary()
    _row("Audio I/O", "error" not in inp_info, f"in={inp_info} | out={out_info}")

    with console.status("[cyan]Checking Gemini API & Muse.ai...[/]", spinner="dots"):
        key_ok, key_msg = _validate_gemini_key(settings.gemini_api_key)
        _row("Gemini API Key", key_ok, key_msg)

        muse_bin = _find_muse_cli()
        if settings.muse_backend == "muse_cli":
            if muse_bin:
                env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
                kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
                res = subprocess.run(
                    [muse_bin, "status"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=15,
                    env=env,
                    **kwargs,
                )
                _row("Muse.ai Account", res.returncode == 0, "Connected via muse-cli" if res.returncode == 0 else (res.stderr.strip() or "Run `muse-cli auth export`"))
            else:
                _row("Muse.ai Account", False, "muse-cli not installed")
        else:
            _row("Muse Backend", True, settings.muse_backend)

    vosk_dir = app_dir / "models" / "vosk-model-small-en-us-0.15"
    if settings.wake_word_engine == "vosk":
        _row("Wake Word", vosk_dir.is_dir(), f"'{settings.wake_word_model}' (vosk {'cached' if vosk_dir.is_dir() else 'downloads on first run'})")
    else:
        _row("Wake Word", True, f"'{settings.wake_word_model}' ({settings.wake_word_engine})")

    try:
        if settings.stop_hotkey:
            parse_hotkey(settings.stop_hotkey)
        if settings.finish_hotkey:
            parse_hotkey(settings.finish_hotkey)
        _row("Hotkeys", True, f"stop={settings.stop_hotkey or 'off'}, send={settings.finish_hotkey or 'off'}")
    except ValueError as exc:
        _row("Hotkeys", False, str(exc))

    if sys.platform == "win32":
        from jarvis.service import get_status

        pid, task_state = get_status(app_dir)
        _row(
            "Background Service",
            True,
            f"{'RUNNING (PID=' + str(pid) + ')' if pid else 'STOPPED'} | Auto-start: {task_state}",
        )

    console.print()
    console.print(table)
    console.print()
    return 0 if all_ok else 1
