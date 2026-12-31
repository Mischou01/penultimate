"""What the app opens on right after setup: an empty window, the logo's dots
finding their places, a few words, and then the first page showing through.

A child of the main window, over everything in it. A press or a key goes
straight on to the page.
"""

from __future__ import annotations

import time

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QWidget

from ..core.theme import SANS
from .empty_state import EmptyStateView, _clamp, _ease_in_out_sine

_BLANK_MS = 450  # the empty window, before the first dot
_WORDS_MS = 700.0
_READ_MS = 1500.0
_LEAVE_MS = 1300.0


class WelcomeView(EmptyStateView):
    finished = Signal()

    def __init__(self, parent: QWidget, words: str) -> None:
        super().__init__(parent)
        self._words = words
        self._playing = False
        self._leaving_at: float | None = None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def play(self) -> None:
        """Start, once the window behind has settled."""
        self.raise_()
        self.setFocus()
        QTimer.singleShot(_BLANK_MS, self, self._begin)

    def _begin(self) -> None:
        self._t0 = self._now()
        self._playing = True
        self._timer.start()

    @staticmethod
    def _now() -> float:
        return time.perf_counter() * 1000.0

    def skip(self) -> None:
        if self._leaving_at is None:
            self._leaving_at = self._now()
            # What is behind has to be drawn again from here on.
            self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
            self._timer.start()

    def showEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().showEvent(a0)
        if not self._playing:
            self._timer.stop()

    def _tick(self) -> None:
        now = self._now()
        if self._leaving_at is None:
            if now - self._t0 >= self._INTRO_MS + _WORDS_MS + _READ_MS:
                self.skip()
        elif now - self._leaving_at >= _LEAVE_MS:
            self._timer.stop()
            self.hide()
            self.finished.emit()
            return
        self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        now = self._now()
        gone = 0.0 if self._leaving_at is None else _clamp((now - self._leaving_at) / _LEAVE_MS)
        # The dots go first, then the page comes up through the empty window.
        back = QColor(self._bg)
        back.setAlphaF(1.0 - _ease_in_out_sine((gone - 0.25) / 0.75))
        p.fillRect(self.rect(), back)
        front = 1.0 - _ease_in_out_sine(gone / 0.45)
        if not self._playing or front <= 0.0:
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if gone > 0.0:
            # The dots set their own opacity, so they are faded by their colour.
            ink = QColor(self._ink)
            self._ink = QColor(ink)
            self._ink.setAlphaF(front)
            self._paint_logo(p)
            self._ink = ink
        else:
            self._paint_logo(p)
        shown = _ease_in_out_sine((now - self._t0 - self._INTRO_MS) / _WORDS_MS) * front
        if shown > 0.0:
            font = QFont(SANS)
            font.setPixelSize(round(17 * self._scale()) + 3)
            p.setFont(font)
            p.setOpacity(shown)
            p.setPen(self._ink)
            logo = self._logo_rect()
            line = QRectF(0, logo.center().y() + 52 * self._scale(), self.width(), 40)
            p.drawText(line, Qt.AlignmentFlag.AlignCenter, self._words)

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        event.accept()
        self.skip()

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        event.accept()
        self.skip()
