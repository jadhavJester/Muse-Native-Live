"""Siri / Apple Intelligence–style top-center overlay positioned below the webcam.

Features:
  - Per-pixel alpha translucent glass pill with glowing iridescent Siri waves & aurora ring
  - Smooth spring-like open/collapse animation (completely hidden when idle)
  - Always-on-top, frameless, click-through, and never steals keyboard focus
  - Displays live user interim transcripts (listening) and progressive Muse reply text (speaking)
  - 60 FPS animation reactive to live mic / TTS audio RMS levels
"""

from __future__ import annotations

import logging
import math
import time

from PyQt6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PyQt6.QtWidgets import QApplication, QWidget

log = logging.getLogger(__name__)


class _OverlayBridge(QObject):
    """Marshals thread-safe updates from the asyncio daemon thread onto the Qt UI thread."""

    state_changed = pyqtSignal(str, str)
    text_changed = pyqtSignal(str)
    level_changed = pyqtSignal(float)
    quit_requested = pyqtSignal()


class SiriOverlayWidget(QWidget):
    """Borderless, click-through, top-center glowing Siri-like assistant pill."""

    # Geometry constants (logical pixels; Qt handles HiDPI scaling automatically)
    TOP_MARGIN = 10
    MIN_W = 240.0
    BASE_W = 480.0
    MAX_W = 580.0
    COMPACT_H = 62.0
    ORB_SIZE = 38.0
    PAD_X = 20.0
    PAD_Y = 12.0
    TEXT_GAP = 14.0
    GLOW_MARGIN = 26.0  # Extra transparent space around pill for soft outer bloom

    def __init__(self, bridge: _OverlayBridge) -> None:
        super().__init__()
        self._bridge = bridge
        self._state = "idle"
        self._text = ""
        self._target_level = 0.0
        self._level = 0.0
        self._visibility = 0.0  # 0.0 hidden -> 1.0 fully shown
        self._target_visibility = 0.0
        self._phase = 0.0
        self._last_tick = time.monotonic()

        # Smooth window-size targets
        self._curr_w = self.MIN_W
        self._curr_h = self.COMPACT_H
        self._target_w = self.MIN_W
        self._target_h = self.COMPACT_H

        # Progressive caption scrolling for long Muse replies during speech
        self._speech_start_time = 0.0
        self._speech_full_text = ""
        self._speech_duration_est = 4.0

        self._title_font = QFont("Segoe UI", 8, QFont.Weight.DemiBold)
        self._title_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.3)
        self._body_font = QFont("Segoe UI", 11, QFont.Weight.Normal)

        self._setup_window()
        self._connect_signals()

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._on_tick)
        self._timer.start(16)  # ~60 FPS

        self._reposition()
        self.hide()

    def _setup_window(self) -> None:
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        # Ensure full click-through & no-activate extended styles on Windows
        try:
            import ctypes

            hwnd = int(self.winId())
            GWL_EXSTYLE = -20
            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_LAYERED = 0x00080000
            WS_EX_NOACTIVATE = 0x08000000
            WS_EX_TOOLWINDOW = 0x00000080
            user32 = ctypes.windll.user32
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(
                hwnd,
                GWL_EXSTYLE,
                style | WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW,
            )
        except Exception as exc:  # pragma: no cover - platform specific
            log.debug("Could not set Win32 extended styles: %s", exc)

    def _connect_signals(self) -> None:
        self._bridge.state_changed.connect(self._apply_state)
        self._bridge.text_changed.connect(self._apply_text)
        self._bridge.level_changed.connect(self._apply_level)
        self._bridge.quit_requested.connect(self._quit)

    def _quit(self) -> None:
        self._timer.stop()
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _apply_state(self, state: str, text: str) -> None:
        state = state.lower().strip()
        self._state = state

        if state == "idle":
            self._target_visibility = 0.0
            self._target_level = 0.0
            return

        if text:
            self._text = text
        elif state == "listening":
            self._text = "Listening..."
        elif state == "thinking":
            self._text = "Asking Muse..."
        elif state == "error":
            self._text = "Something went wrong."

        if state == "speaking" and text:
            self._speech_full_text = text.strip()
            self._speech_start_time = time.monotonic()
            # Rough natural speaking pace (~14 chars/sec) for progressive scroll
            self._speech_duration_est = max(2.2, len(self._speech_full_text) / 14.0)
        else:
            self._speech_full_text = ""

        self._target_visibility = 1.0
        self._update_target_size()
        if not self.isVisible():
            self._reposition()
            self.show()

    def _apply_text(self, text: str) -> None:
        if not text:
            return
        self._text = text
        if self._state == "speaking":
            self._speech_full_text = text.strip()
            self._speech_start_time = time.monotonic()
            self._speech_duration_est = max(2.2, len(self._speech_full_text) / 14.0)
        self._update_target_size()

    def _apply_level(self, level: float) -> None:
        self._target_level = max(0.0, min(1.0, float(level)))

    def _display_text(self) -> str:
        """Return the active text slice to show (tracks spoken progress for long replies)."""
        raw = self._speech_full_text or self._text
        if not raw:
            return ""
        words = raw.split()
        if self._state == "speaking" and len(words) > 26:
            elapsed = max(0.0, time.monotonic() - self._speech_start_time)
            progress = min(1.0, elapsed / self._speech_duration_est)
            # Show a rolling ~22-word window centered near what Jarvis is currently saying
            win = 22
            approx_idx = int(progress * max(0, len(words) - 6))
            start = max(0, min(len(words) - win, approx_idx - 4))
            end = min(len(words), start + win)
            snippet = " ".join(words[start:end])
            if start > 0:
                snippet = "… " + snippet
            if end < len(words):
                snippet = snippet + " …"
            return snippet
        return raw

    def _update_target_size(self) -> None:
        text = self._display_text()
        fm = QFontMetrics(self._body_font)
        text_area_w = self.MAX_W - self.PAD_X * 2 - self.ORB_SIZE - self.TEXT_GAP
        max_text_w = int(text_area_w)

        if not text:
            self._target_w = self.MIN_W
            self._target_h = self.COMPACT_H
            return

        rect = fm.boundingRect(
            0,
            0,
            max_text_w,
            1000,
            int(Qt.TextFlag.TextWordWrap),
            text,
        )
        content_w = min(max_text_w, max(180, rect.width() + 12))
        desired_w = self.PAD_X * 2 + self.ORB_SIZE + self.TEXT_GAP + content_w
        # Clamp height smoothly (up to 4 readable lines + small state header)
        desired_h = max(self.COMPACT_H, min(148.0, rect.height() + self.PAD_Y * 2 + 20.0))
        self._target_w = max(self.BASE_W if len(text) > 24 else self.MIN_W + 40, min(self.MAX_W, desired_w))
        self._target_h = desired_h

    def _reposition(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        win_w = int(math.ceil(self._curr_w + self.GLOW_MARGIN * 2))
        win_h = int(math.ceil(self._curr_h + self.GLOW_MARGIN * 2))
        x = geo.x() + (geo.width() - win_w) // 2
        # Subtle slide-down motion from under the camera bezel
        slide_offset = (1.0 - self._visibility) * -14.0
        y = int(geo.y() + self.TOP_MARGIN - self.GLOW_MARGIN + slide_offset)
        self.setGeometry(x, y, win_w, win_h)

    def _on_tick(self) -> None:
        now = time.monotonic()
        dt = min(0.05, max(0.001, now - self._last_tick))
        self._last_tick = now

        # Smooth spring-like interpolation
        vis_speed = 9.5 if self._target_visibility > self._visibility else 7.0
        self._visibility += (self._target_visibility - self._visibility) * min(1.0, dt * vis_speed)

        if self._state == "speaking" and self._speech_full_text:
            self._update_target_size()

        size_speed = 10.0
        self._curr_w += (self._target_w - self._curr_w) * min(1.0, dt * size_speed)
        self._curr_h += (self._target_h - self._curr_h) * min(1.0, dt * size_speed)

        # Smooth audio energy smoothing (fast attack, gentle decay)
        if self._target_level > self._level:
            self._level += (self._target_level - self._level) * min(1.0, dt * 18.0)
        else:
            self._level += (self._target_level - self._level) * min(1.0, dt * 7.5)
        self._target_level *= math.pow(0.2, dt)  # gentle decay if no new sample arrived

        # Advance wave phase based on state
        phase_rates = {
            "listening": 3.4 + self._level * 4.0,
            "thinking": 5.2,
            "speaking": 4.2 + self._level * 6.5,
            "error": 2.4,
            "idle": 1.2,
        }
        self._phase += dt * phase_rates.get(self._state, 2.0)

        if self._target_visibility == 0.0 and self._visibility < 0.015:
            self._visibility = 0.0
            if self.isVisible():
                self.hide()
            return

        self._reposition()
        self.update()

    def _palette_colors(self) -> list[QColor]:
        if self._state == "thinking":
            return [
                QColor(99, 102, 241),   # indigo
                QColor(168, 85, 247),   # violet
                QColor(56, 189, 248),   # sky
                QColor(236, 72, 153),   # pink
            ]
        if self._state == "speaking":
            return [
                QColor(56, 189, 248),   # bright cyan
                QColor(129, 140, 248),  # periwinkle
                QColor(192, 132, 252),  # orchid
                QColor(244, 114, 182),  # magenta
            ]
        if self._state == "error":
            return [
                QColor(248, 113, 113),  # red
                QColor(251, 146, 60),   # amber
                QColor(244, 63, 94),    # rose
                QColor(251, 191, 36),   # gold
            ]
        # Default / listening
        return [
            QColor(34, 211, 238),   # cyan
            QColor(96, 165, 250),   # blue
            QColor(167, 139, 250),  # purple
            QColor(244, 114, 182),  # pink
        ]

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt override
        if self._visibility <= 0.01:
            return

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        alpha = max(0.0, min(1.0, self._visibility))
        p.setOpacity(alpha)

        pill_rect = QRectF(
            self.GLOW_MARGIN,
            self.GLOW_MARGIN,
            self._curr_w,
            self._curr_h,
        )
        radius = min(31.0, pill_rect.height() / 2.0)
        colors = self._palette_colors()

        # 1. Soft outer ambient aurora halo (Siri / Apple Intelligence glow)
        halo_intensity = 0.28 + self._level * 0.32
        if self._state == "thinking":
            halo_intensity += 0.10 * (0.5 + 0.5 * math.sin(self._phase * 1.4))
        for i, spread in enumerate((18.0, 10.0, 4.0)):
            glow_rect = pill_rect.adjusted(-spread, -spread, spread, spread)
            grad = QLinearGradient(glow_rect.topLeft(), glow_rect.bottomRight())
            c1 = QColor(colors[0])
            c2 = QColor(colors[2])
            c3 = QColor(colors[3])
            c1.setAlphaF(halo_intensity * (0.14 / (i + 1)))
            c2.setAlphaF(halo_intensity * (0.18 / (i + 1)))
            c3.setAlphaF(halo_intensity * (0.14 / (i + 1)))
            shift = 0.5 + 0.35 * math.sin(self._phase * 0.6 + i)
            grad.setColorAt(0.0, c1)
            grad.setColorAt(shift, c2)
            grad.setColorAt(1.0, c3)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(grad)
            p.drawRoundedRect(glow_rect, radius + spread, radius + spread)

        # 2. Translucent obsidian glass body
        pill_path = QPainterPath()
        pill_path.addRoundedRect(pill_rect, radius, radius)
        bg = QLinearGradient(pill_rect.topLeft(), pill_rect.bottomLeft())
        bg.setColorAt(0.0, QColor(14, 16, 24, 236))
        bg.setColorAt(1.0, QColor(8, 10, 16, 242))
        p.fillPath(pill_path, bg)

        # 3. Animated iridescent Siri border stroke
        border_grad = QLinearGradient(pill_rect.topLeft(), pill_rect.bottomRight())
        b_alpha = 140 + int(95 * min(1.0, self._level + (0.35 if self._state == "thinking" else 0.0)))
        for idx, pos in enumerate((0.0, 0.35, 0.68, 1.0)):
            c = QColor(colors[(idx + int(self._phase * 0.5)) % len(colors)])
            c.setAlpha(b_alpha)
            # Subtle rotating position offset
            p_pos = (pos + 0.15 * math.sin(self._phase * 0.45 + idx)) % 1.0
            border_grad.setColorAt(max(0.0, min(1.0, p_pos)), c)
        border_pen = QPen(border_grad, 1.6)
        p.setPen(border_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(pill_rect.adjusted(0.8, 0.8, -0.8, -0.8), radius - 0.8, radius - 0.8)

        # 4. Clip inner Siri orb & ribbons
        orb_cx = pill_rect.left() + self.PAD_X + self.ORB_SIZE / 2.0
        orb_cy = pill_rect.center().y()
        self._draw_siri_orb(p, QPointF(orb_cx, orb_cy), self.ORB_SIZE / 2.0, colors)

        # 5. State header + live transcript / reply caption
        text_left = pill_rect.left() + self.PAD_X + self.ORB_SIZE + self.TEXT_GAP
        text_w = max(80.0, pill_rect.right() - self.PAD_X - text_left)

        labels = {
            "listening": "LISTENING",
            "thinking": "MUSE IS THINKING",
            "speaking": "JARVIS",
            "error": "CONNECTION ISSUE",
        }
        label_text = labels.get(self._state, "JARVIS")
        label_color = QColor(colors[0])
        label_color.setAlpha(210)
        p.setFont(self._title_font)
        p.setPen(label_color)
        label_rect = QRectF(text_left, pill_rect.top() + self.PAD_Y - 1.0, text_w, 16.0)
        p.drawText(label_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), label_text)

        display_text = self._display_text()
        p.setFont(self._body_font)
        p.setPen(QColor(244, 246, 255, 242))
        body_rect = QRectF(
            text_left,
            label_rect.bottom() + 1.0,
            text_w,
            max(22.0, pill_rect.bottom() - self.PAD_Y - label_rect.bottom()),
        )
        p.drawText(
            body_rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap),
            display_text,
        )

        p.end()

    def _draw_siri_orb(
        self,
        p: QPainter,
        center: QPointF,
        base_r: float,
        colors: list[QColor],
    ) -> None:
        """Render the swirling glowing Siri orb with additive layered light ribbons."""
        energy = 0.22 + self._level * 0.78
        if self._state == "thinking":
            energy = 0.55 + 0.25 * math.sin(self._phase * 1.3)
        elif self._state == "listening":
            energy = max(0.32, energy)

        p.save()
        # Outer radial halo inside the pill
        outer_r = base_r * (1.28 + 0.16 * energy)
        halo = QRadialGradient(center, outer_r)
        hc = QColor(colors[1])
        hc.setAlphaF(0.38 * energy)
        halo.setColorAt(0.0, hc)
        hc2 = QColor(colors[3])
        hc2.setAlphaF(0.14 * energy)
        halo.setColorAt(0.55, hc2)
        halo.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo)
        p.drawEllipse(center, outer_r, outer_r)

        # Clip to circular orb aperture
        clip_r = base_r * (0.98 + 0.08 * energy)
        orb_path = QPainterPath()
        orb_path.addEllipse(center, clip_r, clip_r)
        p.setClipPath(orb_path)

        # Dark glass sphere interior
        core_bg = QRadialGradient(center, clip_r)
        core_bg.setColorAt(0.0, QColor(24, 28, 48, 255))
        core_bg.setColorAt(1.0, QColor(8, 10, 18, 255))
        p.fillPath(orb_path, core_bg)

        # Additive glowing color petals/ribbons orbiting inside the sphere
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        for idx, color in enumerate(colors):
            angle = self._phase * (0.9 + idx * 0.23) + idx * (math.pi * 0.5)
            orbit_r = clip_r * (0.28 + 0.12 * math.sin(self._phase * 1.1 + idx))
            bx = center.x() + math.cos(angle) * orbit_r
            by = center.y() + math.sin(angle * 1.15) * orbit_r * 0.85
            blob_r = clip_r * (0.68 + 0.22 * energy)

            grad = QRadialGradient(QPointF(bx, by), blob_r)
            c_mid = QColor(color)
            c_mid.setAlphaF(0.72 * (0.6 + 0.4 * energy))
            grad.setColorAt(0.0, c_mid)
            grad.setColorAt(0.55, QColor(color.red(), color.green(), color.blue(), int(70 * energy)))
            grad.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.setBrush(grad)
            p.drawEllipse(QPointF(bx, by), blob_r, blob_r)

        # Internal horizontal Siri sine ribbon sweeping through the orb
        ribbon_pen_w = 2.0 + 1.2 * energy
        for r_idx in range(2):
            wave_path = QPainterPath()
            steps = 28
            for s in range(steps + 1):
                t = s / steps
                x = center.x() - clip_r + t * (clip_r * 2.0)
                envelope = math.sin(t * math.pi)
                amp = clip_r * (0.34 + 0.36 * energy) * envelope
                freq = 2.6 + r_idx * 1.3
                phase_off = self._phase * (2.6 + r_idx * 0.8) + r_idx * 1.9
                y = center.y() + math.sin(t * math.pi * freq + phase_off) * amp
                if s == 0:
                    wave_path.moveTo(x, y)
                else:
                    wave_path.lineTo(x, y)
            rc = QColor(255, 255, 255, 165 if r_idx == 0 else 110)
            p.setPen(QPen(rc, ribbon_pen_w if r_idx == 0 else 1.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(wave_path)

        p.restore()


class SiriOverlayController:
    """Thread-safe handle passed to JarvisDaemon while Qt owns the main thread."""

    def __init__(self) -> None:
        self._app = QApplication.instance() or QApplication([])
        self._bridge = _OverlayBridge()
        self._widget = SiriOverlayWidget(self._bridge)

    def set_state(self, state: str, text: str = "") -> None:
        self._bridge.state_changed.emit(state, text)

    def set_text(self, text: str) -> None:
        self._bridge.text_changed.emit(text)

    def set_level(self, level: float) -> None:
        self._bridge.level_changed.emit(level)

    def quit(self) -> None:
        self._bridge.quit_requested.emit()

    def exec(self) -> int:
        return self._app.exec()
