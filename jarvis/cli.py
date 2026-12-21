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
        "  jarvis background   Start Jarvis silently in background (survives closing terminal)\n"
        "  jarvis status       Check running status & auto-start\n"
        "  jarvis stop         Stop background Jarvis\n"
        "  jarvis autostart    Enable Windows login auto-start\n"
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

    if cmd in {"background", "status", "stop", "autostart", "uninstall-autostart"}:
        from jarvis.service import get_status, register_task, start_background, stop_background, unregister_task

        if cmd == "background":
            ok, msg = start_background(app_dir, restart=True)
            print(msg)
            return 0 if ok else 1
        if cmd == "stop":
            ok, msg = stop_background(app_dir)
            print(msg)
            return 0 if ok else 1
        if cmd == "autostart":
            ok, msg = register_task(app_dir)
            print(msg)
            return 0 if ok else 1
        if cmd == "uninstall-autostart":
            ok, msg = unregister_task()
            print(msg)
            return 0 if ok else 1
        pid, task_state = get_status(app_dir)
        print(f"Status    : {'RUNNING (PID=' + str(pid) + ')' if pid else 'STOPPED'}")
        print(f"Auto-start: {task_state}")
        print(f"Config dir: {app_dir}")
        return 0

    # Forward remaining commands to main.py logic
    import main as app_main

    fwd_map = {
        "check": ["--check"],
        "demo": ["--demo-overlay"],
        "devices": ["--list-devices"],
        "start": [],
        "": [],
    }
    sys.argv = ["jarvis", *(fwd_map[cmd] + args[1:] if cmd in fwd_map else args)]
    return app_main.main()


if __name__ == "__main__":
    raise SystemExit(main())
