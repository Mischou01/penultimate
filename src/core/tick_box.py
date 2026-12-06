"""A tick box that shows a tick.

The glass surfaces style a QCheckBox's indicator by stylesheet, which can fill
it when checked but cannot draw a mark in it, so ticked and unticked differed
only by fill and read as the same box. This draws the tick over the fill.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QCheckBox, QStyle, QStyleOptionButton

from .text_decor import tick_path


class TickBox(QCheckBox):
    def paintEvent(self, e) -> None:  # noqa: N802 (Qt override)
        super().paintEvent(e)
        if not self.isChecked():
            return
        option = QStyleOptionButton()
        self.initStyleOption(option)
        box = QRectF(
            self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, self)
        )
        side = min(box.width(), box.height())
        square = QRectF(0, 0, side, side)
        square.moveCenter(box.center())
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#fffaf6"), max(1.5, side * 0.13))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPath(tick_path(square))
        painter.end()
