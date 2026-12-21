"""Console script entrypoint for `jarvis` / `muse-jarvis` when installed via pip/uv."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from jarvis.paths import get_app_dir


def _print_help() -> None:
    print(
        "Jarvis (Muse-Native-Live) CLI\n\n"
        "Usage:\n"
        "  jarvis              Start Jarvis (runs setup wizard on first launch)\n"
        "  jarvis setup        Interactive setup wizard (wake word, API key, hotkeys, muse-cli)\n"
        "  jarvis doctor       Run full Feynman-style diagnostics (API, audio, muse-cli)\n"
        "  jarvis start        Start Jarvis in foreground\n"
        "  jarvis background   Start Jarvis silently in background (Windows Task Scheduler)\n"
        "  jarvis status       Check running status & auto-start\n"
        "  jarvis stop         Stop background Jarvis\n"
        "  jarvis check        Verify keys, audio devices & muse-cli\n"
        "  jarvis demo         Preview the Siri-style top-center overlay\n"
        "  jarvis devices      List audio input/output devices\n"
    )


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    cmd = args[0].lower() if args else ""

    if cmd in {"-h", "--help", "help"}:
        _print_help()
        return 0

    if cmd == "setup":
        from jarvis.setup_wizard import run_setup_wizard

        return run_setup_wizard()

    if cmd == "doctor":
        from jarvis.setup_wizard import run_doctor

        return run_doctor()

    app_dir = get_app_dir()
    env_file = app_dir / ".env"

    # First-run experience: open the interactive setup wizard automatically if .env is missing
    if cmd in {"", "start"} and not env_file.exists():
        print("No .env configuration found — launching interactive setup wizard...\n")
        from jarvis.setup_wizard import run_setup_wizard

        rc = run_setup_wizard(env_file)
        if rc != 0:
            return rc
        if cmd == "":
            return 0

    ps_script = app_dir / "start_jarvis.ps1"
    if cmd in {"background", "status", "stop", "autostart"} and sys.platform == "win32" and ps_script.exists():
        flag_map = {
            "background": "-Background",
            "status": "-Status",
            "stop": "-Stop",
            "autostart": "-InstallStartup",
        }
        return subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_script), flag_map[cmd]]
        ).returncode

    # Forward remaining commands to main.py logic
    import main as app_main

    fwd_map = {
        "check": ["--check"],
        "demo": ["--demo-overlay"],
        "devices": ["--list-devices"],
        "start": [],
        "": [],
    }
    sys.argv = ["jarvis", *(fwd_map[cmd] if cmd in fwd_map else args)]
    return app_main.main()


if __name__ == "__main__":
    raise SystemExit(main())
