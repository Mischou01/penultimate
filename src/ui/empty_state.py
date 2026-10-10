"""Animated empty state shown when no page is open.

Six dots fly in, orbit an ellipse, then the orbit flattens and they settle
into the logo's row. That intro plays once; from then on a pulse travels
along the row from left to right, on loop. The intro is ported from the
logo's web prototype (``icons/Penultimate-Logo-animated.html``) so the app
draws it with QPainter instead of pulling in a web engine.
"""

from __future__ import annotations

import math
import random
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..core.theme import Theme


def _clamp(x: float) -> float:
    return 0.0 if x < 0.0 else 1.0 if x > 1.0 else x


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _ease_in_out_sine(x: float) -> float:
    return 0.5 - 0.5 * math.cos(math.pi * _clamp(x))


def _ease_in_out_cubic(x: float) -> float:
    x = _clamp(x)
    if x < 0.5:
        return 4.0 * x * x * x
    return 1.0 - ((-2.0 * x + 2.0) ** 3) / 2.0


class EmptyStateView(QWidget):
    """Flat themed background with the logo animation centred on it."""

    # Logo geometry, in the prototype's 360×300 design box.
    _BOX_W, _BOX_H = 360.0, 300.0
    _CX, _CY = 180.0, 150.0
    _R = 96.0
    _KY = 0.4  # vertical squash — the orbit is an ellipse seen at an angle

    _DOT_PX = (13.0, 16.0, 20.0, 25.0, 44.0, 22.0)
    _RING_BORDER = 3.0  # the last dot is an outline, not a disc
    _ROW_X = (-101.0, -71.5, -38.5, -1.0, 48.5, 96.5)  # resting row offsets
    _RANK = (5, 4, 3, 2, 1, 0)  # dot index -> position in the fly-in order
    _CORE_PX = 16.0

    # Intro: dots fly in, orbit once, then the orbit flattens into the row.
    _ENTRY_DEG = -45.0
    _FLY_MS = 300.0
    _REV_MS = 2000.0
    _LAUNCH_START = 2360.0
    _LAUNCH_STAGGER = 125.0
    _LAUNCH_MS = 900.0

    _STAGGER = _REV_MS / 6.0
    _INTRO_MS = _LAUNCH_START + 5.0 * _LAUNCH_STAGGER + _LAUNCH_MS

    # Idle: a pulse travelling left to right along the settled row, on loop.
    _WAVE_GAP_MS = 700.0  # still row between waves
    _WAVE_STAGGER_MS = 110.0
    _WAVE_PULSE_MS = 520.0  # one dot's grow-and-shrink
    _WAVE_AMPLITUDE = 0.3

    _WAVE_MS = _WAVE_GAP_MS + 5.0 * _WAVE_STAGGER_MS + _WAVE_PULSE_MS
    _WAVE_IDLE_MIN_MS = 8000.0
    _WAVE_IDLE_MAX_MS = 16000.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self._bg = QColor("#ece9df")
        self._ink = QColor("#3d3929")
        self._t0 = time.perf_counter() * 1000.0
        self._next_wave_at = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        # The row sits still for 8-16 s between waves; nothing to draw then.
        self._next_wave = QTimer(self)
        self._next_wave.setSingleShot(True)
        self._next_wave.timeout.connect(self._timer.start)

    # ── Theming ──────────────────────────────────────────────────────

    def set_theme(self, theme: Theme) -> None:
        self._bg = QColor(theme.window)
        self._ink = QColor(theme.text)
        self.update()

    # ── Animation lifecycle ──────────────────────────────────────────

    def showEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().showEvent(a0)
        self._t0 = time.perf_counter() * 1000.0
        self._next_wave_at = 0.0
        self._timer.start()

    def hideEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self._timer.stop()
        self._next_wave.stop()
        super().hideEvent(a0)

    def _tick(self) -> None:
        idle_for = self._next_wave_at - (
            time.perf_counter() * 1000.0 - self._t0 - self._INTRO_MS
        )
        if idle_for > self._timer.interval() and self._next_wave_at > 0.0:
            self._timer.stop()
            self._next_wave.start(int(idle_for))
            return
        self.update(self._logo_rect().toAlignedRect().adjusted(-2, -2, 2, 2))

    # ── Geometry ─────────────────────────────────────────────────────

    def _scale(self) -> float:
        return max(
            0.5, min(1.5, min(self.width() / 720.0, self.height() / 600.0))
        )

    def _logo_rect(self) -> QRectF:
        s = self._scale()
        w, h = self._BOX_W * s, self._BOX_H * s
        return QRectF((self.width() - w) * 0.5, (self.height() - h) * 0.5, w, h)

    def _orbit_point(self, deg: float, ky: float) -> tuple[float, float, float]:
        """Position on the orbit, plus depth (+1 = nearest the viewer)."""
        rad = math.radians(deg)
        return (
            self._CX + self._R * math.sin(rad),
            self._CY + self._R * math.cos(rad) * ky,
            math.cos(rad),
        )

    @staticmethod
    def _scale_for_depth(d: float) -> float:
        return 0.72 + 0.3 * ((d + 1.0) / 2.0)

    @staticmethod
    def _opacity_for_depth(d: float) -> float:
        return 0.5 + 0.5 * ((d + 1.0) / 2.0)

    # ── Painting ─────────────────────────────────────────────────────

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        painter = QPainter(self)
        painter.fillRect(a0.rect() if a0 is not None else self.rect(), self._bg)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_logo(painter)
        painter.end()

    def _paint_logo(self, painter: QPainter) -> None:
        painter.save()
        rect = self._logo_rect()
        s = self._scale()
        painter.translate(rect.left(), rect.top())
        painter.scale(s, s)

        now = time.perf_counter() * 1000.0
        t = now - self._t0  # the intro plays once, so this never wraps

        if t < self._INTRO_MS:
            self._paint_core(painter, now, t)
            self._paint_intro_dots(painter, t)
        else:
            self._paint_wave(painter, t - self._INTRO_MS)
        painter.restore()

    def _paint_core(self, painter: QPainter, now: float, t: float) -> None:
        """Pulsing centre dot and orbit outline — both fade out at launch."""
        fade_in = _ease_in_out_sine(_clamp(t / 1400.0))
        span = self._INTRO_MS - self._LAUNCH_START
        fade_out = _ease_in_out_sine(_clamp((t - self._LAUNCH_START) / span))
        v = fade_in * (1.0 - fade_out)
        if v <= 0.0:
            return

        painter.setOpacity(v * 0.26)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(self._ink, 2.0))
        ry = self._R * self._KY
        painter.drawEllipse(QPointF(self._CX, self._CY), self._R, ry)

        # Quantised time makes the pulse step rather than glide, as designed.
        quantised = math.floor(now / 95.0) * 95.0
        cs = 1.0 + 0.14 * (0.5 + 0.5 * math.sin(quantised / 150.0))
        painter.setOpacity(v)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._ink)
        r = self._CORE_PX * cs * 0.5
        painter.drawEllipse(QPointF(self._CX, self._CY), r, r)

    def _paint_intro_dots(self, painter: QPainter, t: float) -> None:
        entry_x, entry_y, _ = self._orbit_point(self._ENTRY_DEG, self._KY)
        start_x, start_y = entry_x - 42.0, entry_y - 34.0

        placed: list[tuple[float, float, float, float, float, int]] = []
        for i, dot_px in enumerate(self._DOT_PX):
            rank = self._RANK[i]
            fly_start = rank * self._STAGGER
            launch_start = self._LAUNCH_START + rank * self._LAUNCH_STAGGER
            deg = self._ENTRY_DEG - 360.0 * ((t - fly_start) / self._REV_MS)
            live_x, live_y, live_d = self._orbit_point(deg, self._KY)

            if t < fly_start:
                x, y, scale, opacity, z = start_x, start_y, 0.5, 0.0, 40
            elif t < fly_start + self._FLY_MS:
                p = _ease_in_out_sine((t - fly_start) / self._FLY_MS)
                x = _lerp(start_x, live_x, p)
                y = _lerp(start_y, live_y, p)
                scale = _lerp(0.5, self._scale_for_depth(live_d), p)
                opacity = _clamp(p * 1.6)
                z = round((live_d + 1.0) * 50.0)
            elif t < launch_start:
                x, y = live_x, live_y
                scale = self._scale_for_depth(live_d)
                opacity = self._opacity_for_depth(live_d)
                z = round((live_d + 1.0) * 50.0)
            else:
                # The orbit flattens (ky -> 0) while the dots slide into the row.
                p = _ease_in_out_cubic((t - launch_start) / self._LAUNCH_MS)
                rad = math.radians(deg)
                _, y, _ = self._orbit_point(deg, self._KY * (1.0 - p))
                d = math.cos(rad)
                x = _lerp(self._CX + self._R * math.sin(rad),
                          self._CX + self._ROW_X[i], p)
                scale = _lerp(self._scale_for_depth(d), 1.0, p)
                opacity = 1.0
                z = 60

            if opacity <= 0.0:
                continue
            placed.append((z, x, y, dot_px * scale, opacity, i))

        placed.sort(key=lambda item: item[0])
        for _z, x, y, size, opacity, i in placed:
            painter.setOpacity(opacity)
            self._draw_dot(painter, i, x, y, size)

    def _paint_wave(self, painter: QPainter, t: float) -> None:
        """The settled row, with a grow-and-shrink travelling left to right."""
        painter.setOpacity(1.0)

        if t < self._next_wave_at:
            for i, dot_px in enumerate(self._DOT_PX):
                self._draw_dot(painter, i, self._CX + self._ROW_X[i], self._CY, dot_px)
            return

        wave_elapsed = t - self._next_wave_at
        if wave_elapsed >= self._WAVE_MS:
            self._next_wave_at = t + random.uniform(
                self._WAVE_IDLE_MIN_MS, self._WAVE_IDLE_MAX_MS
            )
            for i, dot_px in enumerate(self._DOT_PX):
                self._draw_dot(painter, i, self._CX + self._ROW_X[i], self._CY, dot_px)
            return

        for i, dot_px in enumerate(self._DOT_PX):
            local = wave_elapsed - self._WAVE_GAP_MS - i * self._WAVE_STAGGER_MS
            if 0.0 < local < self._WAVE_PULSE_MS:
                bump = math.sin(math.pi * local / self._WAVE_PULSE_MS)
            else:
                bump = 0.0
            size = dot_px * (1.0 + self._WAVE_AMPLITUDE * bump)
            self._draw_dot(painter, i, self._CX + self._ROW_X[i], self._CY, size)

    def _draw_dot(
        self, painter: QPainter, i: int, x: float, y: float, size: float
    ) -> None:
        if i == len(self._DOT_PX) - 1:
            # Outline dot: CSS border-box, so the stroke sits inside.
            width = self._RING_BORDER * (size / self._DOT_PX[i])
            painter.setPen(QPen(self._ink, width))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            r = (size - width) * 0.5
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self._ink)
            r = size * 0.5
        painter.drawEllipse(QPointF(x, y), r, r)
