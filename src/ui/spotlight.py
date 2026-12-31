"""The window darkened except for one small thing, with a card about it.

For something that has to be seen once and could be missed: it takes every
press until it is answered. Got it, a press on the dark part or Esc ends it.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from PySide6.QtCore import QEasingCurve, QRect, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..core import motion
from ..core.theme import Theme
from .guide_cards import GlassCard, _button, _label
from .pointer_ring import PointerRing

_FADE_MS = 420
_ROOM = 3  # lit around the target, up to the ring
_TOO_SOON_S = 0.8  # a press this early was meant for the page


class _Card(GlassCard):
    CARD_W = 330

    def __init__(self, parent: QWidget, title: str, body: str) -> None:
        super().__init__(parent)
        inset = self.PAD + 18
        root = QVBoxLayout(self)
        root.setContentsMargins(inset, inset - 2, inset, inset - 4)
        root.setSpacing(8)
        root.addWidget(_label(title, self, "title", wrap=True))
        root.addWidget(_label(body, self, "body", wrap=True))
        row = QHBoxLayout()
        row.addStretch()
        self.got_it = _button("Got it", self, primary=True)
        row.addWidget(self.got_it)
        root.addLayout(row)


class Spotlight(QWidget):
    closed = Signal()

    def __init__(
        self, parent: QWidget, target: Callable[[], QRect | None], title: str, body: str,
        theme: Theme,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._target = target
        self._hole = QRect()
        self._opened = 0.0
        self._closing = False
        self._card = _Card(self, title, body)
        self._card.hide()
        self._card.got_it.clicked.connect(self.close_animated)
        # Kept where it was if the target goes while the card is being read.
        self._ring = PointerRing(self, lambda: self._hole)
        self.set_theme(theme)
        self._dim = QVariantAnimation(self)
        motion.timed(self._dim, _FADE_MS)
        self._dim.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._dim.valueChanged.connect(lambda _value: self.update())
        self._dim.finished.connect(self._on_dimmed)
        self._follow = QTimer(self)
        self._follow.setInterval(100)
        self._follow.timeout.connect(self.relayout)

    def set_theme(self, theme: Theme) -> None:
        self._dark = theme.dark
        self._card.set_theme(theme)
        self._ring.set_colour(theme.accent)
        self.update()

    def open(self) -> None:
        self._opened = time.monotonic()
        self.relayout()
        self.show()
        self.raise_()
        self.setFocus()
        self._run(0.0, 1.0)
        self._ring.start()
        self._card.fade_in()
        self._follow.start()

    def is_open(self) -> bool:
        return self.isVisible() and not self._closing

    def close_animated(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._follow.stop()
        self._ring.stop()
        self._card.fade_out()
        self._run(1.0, 0.0)

    def _run(self, start: float, end: float) -> None:
        self._dim.setStartValue(start)
        self._dim.setEndValue(end)
        self._dim.start()

    def _on_dimmed(self) -> None:
        if self._closing:
            self.hide()
            self.closed.emit()

    def relayout(self) -> None:
        """Over the whole window, the card under the target (or over it)."""
        window = self.parentWidget().rect()
        if self.geometry() != window:
            self.setGeometry(window)
        hole = self._target()
        if hole is not None and hole != self._hole:
            self._hole = hole
            self.update()
        size, gap, edge = self._card.card_size(), _ROOM + 24, 16
        x = min(self._hole.center().x() - size.width() // 2, self.width() - size.width() - edge)
        y = self._hole.bottom() + gap
        if y + size.height() > self.height() - edge:
            y = self._hole.top() - gap - size.height()
        self._card.move_card(max(edge, x), max(edge, y))

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        shade = QColor(0, 0, 0, 175) if self._dark else QColor(24, 22, 18, 150)
        shade.setAlphaF(shade.alphaF() * float(self._dim.currentValue() or 0.0))
        dark = QPainterPath()
        dark.addRect(QRectF(self.rect()))
        lit = QPainterPath()
        lit.addRoundedRect(QRectF(self._hole).adjusted(-_ROOM, -_ROOM, _ROOM, _ROOM), 13, 13)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillPath(dark.subtracted(lit), shade)

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        event.accept()
        if time.monotonic() - self._opened > _TOO_SOON_S:
            self.close_animated()

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        event.accept()
        if event.key() in (Qt.Key.Key_Escape, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.close_animated()
