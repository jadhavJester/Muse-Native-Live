"""CLI entrypoint for the always-on Jarvis voice bridge."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

import sounddevice as sd

from jarvis.config import Settings
from jarvis.daemon import JarvisDaemon
from jarvis.gemini_tts import GeminiTTS
from jarvis.muse_bridge import create_muse_bridge
from jarvis.paths import get_app_dir


def configure_logging(level: str, log_file: str | None = None) -> None:
    handlers: list[logging.Handler] = []
    if sys.stdout is not None:
        handlers.append(logging.StreamHandler(sys.stdout))
    if log_file:
        handlers.append(
            RotatingFileHandler(log_file, maxBytes=2_000_000, backupCount=2, encoding="utf-8")
        )
    if not handlers:
        handlers.append(logging.NullHandler())
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers,
        force=True,
    )


def list_audio_devices() -> None:
    print(sd.query_devices())
    print("\nDefault (input, output):", sd.default.device)


async def run_check(settings: Settings) -> int:
    print("=== Jarvis Configuration Check ===")
    print(f"STT model   : {settings.gemini_stt_model} (mode={settings.gemini_stt_mode})")
    print(f"TTS model   : {settings.gemini_tts_model} (voice={settings.gemini_tts_voice})")
    print(f"Wake word   : {settings.wake_word_model} (threshold={settings.wake_word_threshold})")
    print(f"Muse backend: {settings.muse_backend}")
    has_valid_key = bool(settings.gemini_api_key) and settings.gemini_api_key != "your_gemini_api_key_here"
    print(f"GEMINI_API_KEY set: {has_valid_key}")

    ok = True
    if not has_valid_key:
        print("  [!] Missing real GEMINI_API_KEY in .env (still empty or placeholder)")
        ok = False

    bridge = create_muse_bridge(settings)
    bridge_ok, bridge_msg = await bridge.health_check()
    tag = "[OK]" if bridge_ok else "[!]"
    print(f"  {tag} Muse bridge: {bridge_msg}")
    ok = ok and bridge_ok

    try:
        inp, out = sd.default.device
        print(f"  [OK] Default audio devices: input={inp}, output={out}")
    except Exception as exc:
        print(f"  [!] Audio device check failed: {exc}")
        ok = False

    return 0 if ok else 1


async def run_text_test(settings: Settings, prompt: str, speak: bool) -> int:
    bridge = create_muse_bridge(settings)
    print(f"You : {prompt}")
    reply = await bridge.send(prompt)
    print(f"Muse: {reply}")
    if speak:
        tts = GeminiTTS(settings)
        await tts.speak(reply)
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Always-on Jarvis voice assistant (Gemini STT/TTS <-> personal muse.ai)."
    )
    parser.add_argument("--env", default=None, help="Path to custom .env file")
    parser.add_argument("--log-file", default=None, help="Write logs to a file (useful in background mode)")
    parser.add_argument("--check", action="store_true", help="Verify keys, Muse bridge, and audio devices")
    parser.add_argument("--list-devices", action="store_true", help="List available audio input/output devices")
    parser.add_argument("--no-wake", action="store_true", help="Run one voice turn immediately without wake word")
    parser.add_argument("--no-overlay", action="store_true", help="Disable the Siri-like top-center visual overlay")
    parser.add_argument("--demo-overlay", action="store_true", help="Preview the Siri-like animation below your camera")
    parser.add_argument("--setup", action="store_true", help="Run the interactive CLI setup wizard")
    parser.add_argument("--text", default=None, help="Send a text prompt to Muse (bypassing wake word & STT)")
    parser.add_argument("--speak", action="store_true", help="Also speak the reply via Gemini TTS (with --text)")
    return parser.parse_args()


PID_FILE = get_app_dir() / "jarvis.pid"


def _is_pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == STILL_ACTIVE
            return True
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        return False


def _already_running() -> int | None:
    try:
        if not PID_FILE.exists():
            return None
        raw = PID_FILE.read_text(encoding="utf-8").strip()
        if not raw.isdigit():
            return None
        pid = int(raw)
        if pid != os.getpid() and _is_pid_running(pid):
            return pid
    except OSError:
        pass
    return None


def _write_pid_file() -> None:
    try:
        PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        pass


def _remove_pid_file() -> None:
    try:
        if PID_FILE.exists() and PID_FILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
            PID_FILE.unlink()
    except OSError:
        pass


def _run_with_overlay(daemon: JarvisDaemon) -> int:
    """Run Qt Siri overlay on the main thread and the asyncio daemon on a worker thread."""
    from jarvis.overlay import SiriOverlayController

    overlay = SiriOverlayController()
    daemon.overlay = overlay

    def _worker() -> None:
        try:
            asyncio.run(daemon.run_forever())
        except Exception:
            logging.getLogger(__name__).exception("Fatal error in Jarvis daemon")
        finally:
            overlay.quit()

    worker = threading.Thread(target=_worker, name="jarvis-daemon", daemon=True)
    worker.start()

    try:
        return overlay.exec()
    except KeyboardInterrupt:
        daemon.request_stop()
        overlay.quit()
        print("\nJarvis stopped.")
        return 0


def _run_overlay_demo() -> int:
    """Preview listening -> thinking -> speaking -> idle animation right below the camera."""
    from jarvis.overlay import SiriOverlayController

    overlay = SiriOverlayController()

    def _script() -> None:
        time.sleep(0.3)
        overlay.set_state("listening", "Listening...")
        for i in range(18):
            overlay.set_level(0.25 + 0.55 * abs((i % 6) - 3) / 3.0)
            if i == 5:
                overlay.set_text("Hey Jarvis, what's on my schedule")
            if i == 11:
                overlay.set_text("Hey Jarvis, what's on my schedule today?")
            time.sleep(0.1)

        overlay.set_state("thinking", "“Hey Jarvis, what's on my schedule today?”")
        time.sleep(1.5)

        reply = "Good afternoon, sir. Your afternoon is clear until your 5 PM automation check with Muse."
        overlay.set_state("speaking", reply)
        for i in range(32):
            overlay.set_level(0.3 + 0.68 * abs((i % 5) - 2) / 2.0)
            time.sleep(0.1)

        overlay.set_state("idle")
        time.sleep(0.8)
        overlay.quit()

    threading.Thread(target=_script, daemon=True).start()
    return overlay.exec()


def main() -> int:
    args = parse_args()
    if args.setup:
        from jarvis.setup_wizard import run_setup_wizard

        return run_setup_wizard(Path(args.env) if args.env else None)

    settings = Settings.from_env(args.env)
    configure_logging(settings.log_level, log_file=args.log_file)

    if args.list_devices:
        list_audio_devices()
        return 0
    if args.check:
        return asyncio.run(run_check(settings))
    if args.demo_overlay:
        return _run_overlay_demo()
    if args.text is not None:
        return asyncio.run(run_text_test(settings, args.text, speak=args.speak))

    daemon = JarvisDaemon(settings)
    if args.no_wake:
        try:
            asyncio.run(daemon.run_once())
        except KeyboardInterrupt:
            print("\nJarvis stopped.")
        return 0

    existing_pid = _already_running()
    if existing_pid is not None:
        logging.getLogger(__name__).info("Jarvis is already running (PID=%d).", existing_pid)
        return 0

    use_overlay = settings.enable_overlay and not args.no_overlay
    _write_pid_file()
    try:
        if use_overlay:
            return _run_with_overlay(daemon)
        asyncio.run(daemon.run_forever())
    except KeyboardInterrupt:
        print("\nJarvis stopped.")
    except Exception:
        logging.getLogger(__name__).exception("Fatal error in Jarvis daemon")
        return 1
    finally:
        _remove_pid_file()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
