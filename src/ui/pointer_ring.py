"""A glowing ring that pulses around a button to show where it is.

It takes no presses and dims nothing. The target is asked for on every tick, so
the ring follows a window being resized or a list being scrolled, and hides
while there is nothing to point at.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable

from PySide6.QtCore import QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from ..core import motion

_TICK_MS = 33
_PERIOD_S = 1.7
_ROOM = 14  # how far the pulse travels outwards
_GAP = 3
_LINE = 2.5


class PointerRing(QWidget):
    """Around whatever rect, in *parent*'s coordinates, *target* returns."""

    def __init__(self, parent: QWidget, target: Callable[[], QRect | None]) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hide()
        self._target = target
        self._colour = QColor("#c96442")
        self._timer = QTimer(self)
        self._timer.setInterval(_TICK_MS)
        self._timer.timeout.connect(self._follow)

    def set_colour(self, colour: str) -> None:
        self._colour = QColor(colour)
        self.update()

    def start(self) -> None:
        self._timer.start()
        self._follow()

    def stop(self) -> None:
        self._timer.stop()
        self.hide()

    def is_running(self) -> bool:
        return self._timer.isActive()

    def _follow(self) -> None:
        rect = self._target()
        if rect is None or rect.isEmpty():
            self.hide()
            return
        room = _ROOM + _GAP + 2
        wanted = rect.adjusted(-room, -room, room, room)
        if wanted != self.geometry():
            self.setGeometry(wanted)
        if self.isHidden():
            self.show()
            self.raise_()
        if motion.factor() > 0.0:
            self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        room = _ROOM + 2
        ring = QRectF(self.rect()).adjusted(room, room, -room, -room)
        # Round around a round button, rounded like the button elsewhere.
        square = abs(ring.width() - ring.height()) < 6
        radius = ring.height() / 2 if square else min(12.0, ring.height() / 2)
        breath = 0.5 - 0.5 * math.cos(time.monotonic() * math.tau / _PERIOD_S)
        strength = 0.6 + 0.4 * breath if motion.factor() > 0.0 else 0.8
        p.setPen(Qt.PenStyle.NoPen)
        glow = QColor(self._colour)
        glow.setAlphaF(0.075 * strength)
        inside = QPainterPath()
        inside.addRoundedRect(ring, radius, radius)
        for out in range(_ROOM, 0, -2):  # they add up towards the button, and stop there
            halo = QPainterPath()
            halo.addRoundedRect(ring.adjusted(-out, -out, out, out), radius + out, radius + out)
            p.fillPath(halo.subtracted(inside), glow)
        p.fillPath(inside, glow)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(self._colour, _LINE))
        p.drawRoundedRect(ring, radius, radius)
        if motion.factor() <= 0.0:
            return
        out = min(1.0, (time.monotonic() % _PERIOD_S) / _PERIOD_S / 0.75)
        faded = QColor(self._colour)
        faded.setAlphaF(0.75 * (1.0 - out))
        grow = _ROOM * (1.0 - (1.0 - out) ** 2)
        p.setPen(QPen(faded, _LINE))
        p.drawRoundedRect(ring.adjusted(-grow, -grow, grow, grow), radius + grow, radius + grow)
