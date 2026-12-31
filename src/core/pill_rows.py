"""The rows of a list of pages, commands and the like: a label, and a dim note
at the right."""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter
from PySide6.QtWidgets import QStyle, QStyledItemDelegate

ROLE_PAYLOAD = Qt.ItemDataRole.UserRole  # (kind, value)
ROLE_LABEL = Qt.ItemDataRole.UserRole + 1
ROLE_NOTE = Qt.ItemDataRole.UserRole + 2

ROW_H = 34
ROW_PAD_X = 13.0


class RowDelegate(QStyledItemDelegate):
    """One line: label on the left, a dim note right-aligned.

    Shared by the connections picker, the command palette and the list of
    pages that @ opens in a text box.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._text = QColor("#e8e5dc")
        self._muted = QColor("#9a978d")
        # Room a subclass has taken on the left, for a glyph of its own.
        self.indent = 0.0

    def set_colors(self, text: QColor, muted: QColor) -> None:
        self._text, self._muted = QColor(text), QColor(muted)

    def sizeHint(self, option, index) -> QSize:
        return QSize(0, ROW_H)

    def paint(self, painter: QPainter, option, index) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        rect = QRectF(option.rect)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)

        note = str(index.data(ROLE_NOTE) or "")
        note_font = QFont(option.font)
        note_font.setPointSizeF(max(1.0, option.font.pointSizeF() * 0.88))
        note_w = 0.0
        if note:
            note_w = QFontMetricsF(note_font).horizontalAdvance(note) + 12.0
            painter.setFont(note_font)
            painter.setPen(self._muted)
            painter.drawText(
                QRectF(rect.right() - ROW_PAD_X - note_w + 12.0, rect.top(),
                       note_w - 12.0, rect.height()),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                note,
            )

        label_font = QFont(option.font)
        label_font.setWeight(
            QFont.Weight.DemiBold if selected else QFont.Weight.Normal
        )
        painter.setFont(label_font)
        painter.setPen(self._text)
        label_rect = QRectF(
            rect.left() + ROW_PAD_X + self.indent,
            rect.top(),
            rect.width() - 2 * ROW_PAD_X - self.indent - note_w,
            rect.height(),
        )
        metrics = QFontMetricsF(label_font)
        painter.drawText(
            label_rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            metrics.elidedText(
                str(index.data(ROLE_LABEL) or ""),
                Qt.TextElideMode.ElideRight,
                int(label_rect.width()),
            ),
        )
        painter.restore()
