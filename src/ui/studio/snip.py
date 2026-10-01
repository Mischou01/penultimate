"""Snip: drag a rectangle over the canvas to send that area as a screenshot.

A child of the viewport covering all of it, so the canvas's own gate
(CanvasView._overlay_under) keeps the pen from inking underneath while it is
up, and a pen press arrives here as the mouse press Qt synthesises.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

_MIN_PX = 12


class SnipOverlay(QWidget):
    snipped = Signal(QRect)  # in viewport coordinates
    cancelled = Signal()

    def __init__(self, viewport: QWidget, accent: QColor) -> None:
        super().__init__(viewport)
        self._accent = QColor(accent)
        self._origin: QPoint | None = None
        self._rect = QRect()
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setGeometry(viewport.rect())
        viewport.installEventFilter(self)
        self.show()
        self.raise_()
        self.setFocus()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt override)
        if obj is self.parentWidget() and event.type() == event.Type.Resize:
            self.setGeometry(obj.rect())
        return False

    def _finish(self, rect: QRect | None) -> None:
        parent = self.parentWidget()
        if parent is not None:
            parent.removeEventFilter(self)
        self.hide()
        self.deleteLater()
        if rect is None:
            self.cancelled.emit()
        else:
            self.snipped.emit(rect)

    def keyPressEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if e.key() == Qt.Key.Key_Escape:
            self._finish(None)
        else:
            super().keyPressEvent(e)

    def mousePressEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if e.button() == Qt.MouseButton.RightButton:
            self._finish(None)
            return
        self._origin = e.position().toPoint()
        self._rect = QRect(self._origin, self._origin)
        self.update()

    def mouseMoveEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if self._origin is not None:
            self._rect = QRect(self._origin, e.position().toPoint()).normalized()
            self.update()

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if self._origin is None:
            return
        self._origin = None
        rect = self._rect.normalized()
        if rect.width() < _MIN_PX or rect.height() < _MIN_PX:
            self._rect = QRect()
            self.update()
            return  # a tap, not a drag: stay up for the real one
        self._finish(rect)

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        shade = QPainterPath()
        shade.addRect(QRectF(self.rect()))
        if not self._rect.isEmpty():
            hole = QPainterPath()
            hole.addRoundedRect(QRectF(self._rect), 6, 6)
            shade = shade.subtracted(hole)
        p.fillPath(shade, QColor(20, 18, 14, 70))
        if not self._rect.isEmpty():
            p.setPen(QPen(self._accent, 2))
            p.drawRoundedRect(QRectF(self._rect).adjusted(1, 1, -1, -1), 6, 6)
        hint = "Drag over what you want to ask about  ·  Esc to cancel"
        font = QFont(self.font())
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.DemiBold)
        p.setFont(font)
        box = p.fontMetrics().boundingRect(hint).adjusted(-14, -8, 14, 8)
        box.moveCenter(QPoint(self.width() // 2, 34))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(30, 28, 24, 215))
        p.drawRoundedRect(QRectF(box), box.height() / 2, box.height() / 2)
        p.setPen(QColor(245, 243, 236))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, hint)
        p.end()
