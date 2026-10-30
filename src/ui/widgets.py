"""Small widgets shared by the settings window and the AI Studio."""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPoint, QRect, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QLayout, QLayoutItem, QWidget

from ..core import motion


class Switch(QAbstractButton):
    """An on/off switch, so a setting no longer looks like a button that does
    something. The knob slides; its position is the only state it shows."""

    W, H = 38, 22

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(self.W, self.H)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pos = 0.0
        self._anim = QVariantAnimation(self)
        motion.timed(self._anim, 160)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_frame)
        self._off = QColor(128, 128, 128, 90)
        self._on = QColor("#d97757")
        self._knob = QColor("white")

    def set_colors(self, off: QColor, on: QColor, knob: QColor) -> None:
        self._off, self._on, self._knob = QColor(off), QColor(on), QColor(knob)
        self.update()

    # Both ways a switch changes — a click, or a setter under a signal
    # blocker — pass through one of these, so the knob follows either.
    def nextCheckState(self) -> None:  # noqa: N802 (Qt override)
        super().nextCheckState()
        self._retarget()

    def checkStateSet(self) -> None:  # noqa: N802 (Qt override)
        super().checkStateSet()
        self._retarget()

    def _retarget(self) -> None:
        target = 1.0 if self.isChecked() else 0.0
        self._anim.stop()
        if not self.isVisible():
            self._pos = target
            self.update()
            return
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(target)
        self._anim.start()

    def _on_frame(self, value) -> None:
        self._pos = float(value)
        self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = QRectF(0.5, 0.5, self.W - 1, self.H - 1)
        colour = QColor(self._off)
        on = self._on
        t = self._pos
        colour.setRgbF(
            colour.redF() + (on.redF() - colour.redF()) * t,
            colour.greenF() + (on.greenF() - colour.greenF()) * t,
            colour.blueF() + (on.blueF() - colour.blueF()) * t,
            colour.alphaF() + (on.alphaF() - colour.alphaF()) * t,
        )
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(colour)
        radius = track.height() / 2
        p.drawRoundedRect(track, radius, radius)
        d = self.H - 6
        x = 3 + (self.W - 6 - d) * t
        p.setBrush(self._knob)
        p.setPen(QPen(QColor(0, 0, 0, 35), 0.8))
        p.drawEllipse(QRectF(x, 3, d, d))


class FlowLayout(QLayout):
    """Left to right, wrapping onto the next line when the width runs out."""

    def __init__(self, parent: QWidget | None = None, spacing: int = 6) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(spacing)

    def addItem(self, item: QLayoutItem) -> None:  # noqa: N802 (Qt override)
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:  # noqa: N802
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:  # noqa: N802
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._arrange(QRect(0, 0, width, 0), move=False)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._arrange(rect, move=True)

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802
        size = QSize()
        for item in self._items:
            if not item.isEmpty():
                size = size.expandedTo(item.minimumSize())
        return size

    def _arrange(self, rect: QRect, move: bool) -> int:
        x, y, line = rect.x(), rect.y(), 0
        gap = self.spacing()
        for item in self._items:
            if item.isEmpty():
                continue
            hint = item.sizeHint()
            if x > rect.x() and x + hint.width() > rect.right() + 1:
                x, y, line = rect.x(), y + line + gap, 0
            if move:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + gap
            line = max(line, hint.height())
        return y + line - rect.y()
