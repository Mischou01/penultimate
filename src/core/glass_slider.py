"""A liquid-glass slider: a lens-like knob riding a recessed accent track.

The knob is not a flat disc but a small lens: the track is repainted
magnified and clipped inside it, so the accent colour appears to bend
through the glass — the same refraction trick as the panels' rim, but
self-contained (no backdrop snapshot needed). While held, the lens swells
slightly and springs back on release.

Drop-in for ``QSlider`` (same signals and range API); it paints itself, so
app-wide ``QSlider`` stylesheet rules don't reach it — which also means the
plain interface style has to reach it here rather than through a stylesheet.
"""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSlider

from . import motion
from .glass_popup import is_plain, plain_edge, radius_for
from .sliding_pill import spring_curve

_TRACK_H = 5.0
_LENS_W, _LENS_H = 23.0, 17.0  # resting size; swells while held
_SWELL = 0.18
_MAGNIFY = 1.45  # refraction strength inside the lens
_PRESS_MS, _RELEASE_MS = 120, 320


class GlassSlider(QSlider):
    """QSlider wearing the app's glass material."""

    def __init__(self, orientation=Qt.Orientation.Horizontal, parent=None) -> None:
        super().__init__(orientation, parent)
        self._track_color = QColor("#dad9d4")
        self._fill_color = QColor("#c96442")
        self._dark = False
        self._press = 0.0
        self._press_anim = QVariantAnimation(self)
        self._press_anim.valueChanged.connect(self._on_press_frame)
        self.setMinimumHeight(round(_LENS_H * (1 + _SWELL)) + 6)

    def set_theme(self, track: QColor, fill: QColor, dark: bool) -> None:
        self._track_color = QColor(track)
        self._fill_color = QColor(fill)
        self._dark = dark
        self.update()

    # ── interaction ──────────────────────────────────────────────────
    # Absolute positioning: a press jumps the knob to the cursor, like the
    # touch sliders this look comes from — no page-step crawling.
    def mousePressEvent(self, ev) -> None:  # noqa: N802 (Qt override)
        if ev.button() == Qt.MouseButton.LeftButton:
            self.setSliderDown(True)
            self._apply_x(ev.position().x())
            self._spring_press(1.0)
            ev.accept()
            return
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev) -> None:  # noqa: N802 (Qt override)
        if self.isSliderDown():
            self._apply_x(ev.position().x())
            ev.accept()
            return
        super().mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802 (Qt override)
        if ev.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            self.setSliderDown(False)
            self._spring_press(0.0)
            ev.accept()
            return
        super().mouseReleaseEvent(ev)

    def _apply_x(self, x: float) -> None:
        track = self._track_rect()
        if track.width() <= 0:
            return
        t = min(1.0, max(0.0, (x - track.left()) / track.width()))
        if self.invertedAppearance():
            t = 1.0 - t
        lo, hi = self.minimum(), self.maximum()
        self.setSliderPosition(round(lo + t * (hi - lo)))

    def _spring_press(self, to: float) -> None:
        anim = self._press_anim
        anim.stop()
        anim.setStartValue(self._press)
        anim.setEndValue(to)
        if to > self._press:  # press: quick and direct
            motion.timed(anim, _PRESS_MS)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        else:  # release: settle back with the shared spring
            motion.timed(anim, _RELEASE_MS)
            anim.setEasingCurve(spring_curve())
        anim.start()

    def _on_press_frame(self, value) -> None:
        self._press = float(value)
        self.update()

    # ── painting ─────────────────────────────────────────────────────
    def _track_rect(self) -> QRectF:
        pad = _LENS_W * (1 + _SWELL) / 2 + 1  # the lens must never clip
        cy = self.height() / 2.0
        return QRectF(pad, cy - _TRACK_H / 2, self.width() - 2 * pad, _TRACK_H)

    def _fraction(self) -> float:
        lo, hi = self.minimum(), self.maximum()
        if hi <= lo:
            return 0.0
        t = (self.sliderPosition() - lo) / (hi - lo)
        return 1.0 - t if self.invertedAppearance() else t

    def _draw_track(self, p: QPainter, track: QRectF, knob_x: float) -> None:
        r = track.height() / 2.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._track_color)
        p.drawRoundedRect(track, r, r)
        # Recessed: a whisper of shadow along the groove's top lip.
        lip = QLinearGradient(track.topLeft(), track.bottomLeft())
        lip.setColorAt(0.0, QColor(0, 0, 0, 34))
        lip.setColorAt(0.7, QColor(0, 0, 0, 0))
        p.setBrush(lip)
        p.drawRoundedRect(track, r, r)

        filled = QRectF(track)
        filled.setWidth(max(2 * r, knob_x - track.left()))
        body = QLinearGradient(filled.topLeft(), filled.bottomLeft())
        body.setColorAt(0.0, self._fill_color.lighter(115))
        body.setColorAt(1.0, self._fill_color)
        p.setBrush(body)
        p.drawRoundedRect(filled, r, r)

    def _lens_rect(self, knob_x: float) -> QRectF:
        lw = _LENS_W * (1.0 + _SWELL * self._press)
        lh = _LENS_H * (1.0 + 0.5 * _SWELL * self._press)  # stretches, liquid-like
        return QRectF(knob_x - lw / 2, self.height() / 2.0 - lh / 2, lw, lh)

    def _paint_plain(self, p: QPainter, track: QRectF, knob_x: float) -> None:
        """Flat groove, flat fill, a solid knob with the shared hairline.

        No refraction and no rim: with nothing bending through it, the knob has
        to be told apart from the accent it sits on by its edge alone, which is
        why it keeps one where the glass lens never had a dark outline.
        """
        r = radius_for(track.height() / 2.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._track_color)
        p.drawRoundedRect(track, r, r)
        filled = QRectF(track)
        filled.setWidth(max(2 * r, knob_x - track.left()))
        p.setBrush(self._fill_color)
        p.drawRoundedRect(filled, r, r)

        knob = self._lens_rect(knob_x).adjusted(0.5, 0.5, -0.5, -0.5)
        solid = QColor(self._fill_color)
        solid.setAlpha(255)
        p.setBrush(solid)
        p.setPen(QPen(plain_edge(solid, self._dark), 1.0))
        radius = radius_for(knob.height() / 2.0)
        p.drawRoundedRect(knob, radius, radius)

    def paintEvent(self, ev) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.45)

        track = self._track_rect()
        knob_x = track.left() + self._fraction() * track.width()
        if is_plain():
            self._paint_plain(p, track, knob_x)
            p.end()
            return

        self._draw_track(p, track, knob_x)

        lens = self._lens_rect(knob_x)
        radius = lens.height() / 2.0
        path = QPainterPath()
        path.addRoundedRect(lens, radius, radius)

        # Soft shadow so the lens reads as floating over the track.
        p.setBrush(Qt.BrushStyle.NoBrush)
        for i in range(3, 0, -1):
            alpha = 30 * (1.0 - i / 4.0) ** 2
            p.setPen(QPen(QColor(0, 0, 0, round(alpha)), 1.0))
            p.drawRoundedRect(
                lens.adjusted(-i, -i + 1.0, i, i + 1.0), radius + i, radius + i
            )

        # Refraction: the track again, magnified around the lens centre.
        p.save()
        p.setClipPath(path)
        cx, cy = lens.center().x(), lens.center().y()
        p.translate(cx, cy)
        p.scale(_MAGNIFY, _MAGNIFY)
        p.translate(-cx, -cy)
        self._draw_track(p, track, knob_x)
        p.restore()

        # Frosted body, then the bright specular rim (bright at both ends,
        # like the panels' edge — never a dark outline).
        if self._dark:
            body_top, body_bottom = QColor(255, 255, 255, 64), QColor(255, 255, 255, 22)
            rim_top, rim_bottom = QColor(255, 255, 255, 190), QColor(255, 255, 255, 70)
        else:
            body_top, body_bottom = QColor(255, 255, 255, 150), QColor(255, 255, 255, 60)
            rim_top, rim_bottom = QColor(255, 255, 255, 235), QColor(255, 255, 255, 130)
        body = QLinearGradient(lens.topLeft(), lens.bottomLeft())
        body.setColorAt(0.0, body_top)
        body.setColorAt(1.0, body_bottom)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(body)
        p.drawPath(path)

        rim = QLinearGradient(lens.topLeft(), lens.bottomLeft())
        rim.setColorAt(0.0, rim_top)
        rim.setColorAt(1.0, rim_bottom)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(rim, 1.4))
        p.drawRoundedRect(lens.adjusted(0.7, 0.7, -0.7, -0.7), radius, radius)
        p.end()
