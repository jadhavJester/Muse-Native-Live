"""Global Windows hotkey listener using native Win32 RegisterHotKey (zero extra deps)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import logging
import threading
from typing import Callable

log = logging.getLogger(__name__)

_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_SHIFT = 0x0004
_MOD_WIN = 0x0008
_MOD_NOREPEAT = 0x4000
_WM_HOTKEY = 0x0312
_WM_QUIT = 0x0012

_SPECIAL_KEYS: dict[str, int] = {
    "space": 0x20,
    "esc": 0x1B,
    "escape": 0x1B,
    "tab": 0x09,
    "enter": 0x0D,
    "backspace": 0x08,
    "pause": 0x13,
    "insert": 0x2D,
    "delete": 0x2E,
    "home": 0x24,
    "end": 0x23,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
}


def parse_hotkey(spec: str) -> tuple[int, int]:
    """Parse a hotkey string like 'ctrl+shift+x' into (win32_modifiers, vk_code)."""
    parts = [p.strip().lower() for p in (spec or "").split("+") if p.strip()]
    if not parts:
        raise ValueError("Hotkey specification cannot be empty")

    mods = 0
    key_token: str | None = None
    for part in parts:
        if part in {"ctrl", "control"}:
            mods |= _MOD_CONTROL
        elif part == "shift":
            mods |= _MOD_SHIFT
        elif part == "alt":
            mods |= _MOD_ALT
        elif part in {"win", "super", "meta"}:
            mods |= _MOD_WIN
        else:
            if key_token is not None:
                raise ValueError(f"Multiple main keys in hotkey: {spec!r}")
            key_token = part

    if key_token is None:
        raise ValueError(f"No main key found in hotkey: {spec!r}")

    if key_token in _SPECIAL_KEYS:
        vk = _SPECIAL_KEYS[key_token]
    elif len(key_token) == 1 and key_token.isalnum():
        vk = ord(key_token.upper())
    else:
        raise ValueError(f"Unsupported key {key_token!r} in hotkey {spec!r}")

    return mods | _MOD_NOREPEAT, vk


class GlobalHotkeyListener:
    """Listens globally for a single Win32 hotkey and invokes `on_trigger`."""

    def __init__(
        self,
        hotkey_spec: str,
        on_trigger: Callable[[], None],
        fallback_candidates: bool = True,
    ) -> None:
        self.hotkey_spec = hotkey_spec.strip()
        self.on_trigger = on_trigger
        self.fallback_candidates = fallback_candidates
        self._thread: threading.Thread | None = None
        self._thread_id: int = 0
        self._ready = threading.Event()

    def start(self) -> None:
        if not self.hotkey_spec:
            return
        self._mods, self._vk = parse_hotkey(self.hotkey_spec)
        self._ready.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="jarvis-global-hotkey",
            daemon=True,
        )
        self._thread.start()
        self._ready.wait(timeout=2.0)

    def stop(self) -> None:
        if self._thread_id:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._thread_id, _WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = int(kernel32.GetCurrentThreadId())
        hotkey_id = 1

        candidates = (
            [self.hotkey_spec, "ctrl+alt+x", "ctrl+shift+q", "alt+shift+x", "f9"]
            if self.fallback_candidates
            else [self.hotkey_spec]
        )
        registered_spec: str | None = None
        for spec in candidates:
            try:
                mods, vk = parse_hotkey(spec)
            except ValueError:
                continue
            if user32.RegisterHotKey(None, hotkey_id, mods, vk):
                registered_spec = spec
                break

        if registered_spec is None:
            log.warning("Could not register hotkey '%s'.", self.hotkey_spec)
            self._ready.set()
            return

        log.info("Global stop hotkey active: %s", registered_spec.upper())
        self._ready.set()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == _WM_HOTKEY and msg.wParam == hotkey_id:
                    try:
                        self.on_trigger()
                    except Exception:
                        log.exception("Hotkey callback failed")
        finally:
            user32.UnregisterHotKey(None, hotkey_id)
