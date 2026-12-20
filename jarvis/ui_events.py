"""Thread-safe state/event contract between the voice daemon and the Siri overlay."""

from __future__ import annotations

from typing import Protocol


class OverlayListener(Protocol):
    """Receives live state, audio energy, and transcript updates from the daemon."""

    def set_state(self, state: str, text: str = "") -> None:
        """Update visual state: idle | listening | thinking | speaking | error."""

    def set_text(self, text: str) -> None:
        """Update live displayed caption without changing animation state."""

    def set_level(self, level: float) -> None:
        """Update normalized audio energy level in [0.0, 1.0]."""


class NullOverlay:
    """No-op overlay used in headless mode and unit tests."""

    def set_state(self, state: str, text: str = "") -> None:
        pass

    def set_text(self, text: str) -> None:
        pass

    def set_level(self, level: float) -> None:
        pass
