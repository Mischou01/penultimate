"""The Start page's card for templates that have come due: "Homework from
4 Jan", waiting to be started or skipped. Nothing is made until one is."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..core.glass_popup import radius_for
from ..core.theme import Theme
from .template_style import card_css

_HEAD_H = 40.0
_ROW_H = 50.0
_FOOT = 8.0


@dataclass(frozen=True)
class ReadyItem:
    uid: str  # the rule's
    title: str
    detail: str
    verb: str  # "Start" or "Add"


class ReadyCard(QWidget):
    start_requested = Signal(str)
    skip_requested = Signal(str)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.items: list[ReadyItem] = []
        self._theme: Theme | None = None
        column = QVBoxLayout(self)
        column.setContentsMargins(16, 0, 12, round(_FOOT))
        column.setSpacing(0)
        head = QLabel("Ready to start")
        head.setObjectName("tpName")
        head.setFixedHeight(round(_HEAD_H))
        column.addWidget(head)
        self._rows = QVBoxLayout()
        self._rows.setSpacing(0)
        column.addLayout(self._rows)
        column.addStretch()

    def wanted_height(self) -> float:
        return _HEAD_H + _ROW_H * len(self.items) + _FOOT

    def set_items(self, items: list[ReadyItem]) -> None:
        self.items = items
        while self._rows.count():
            old = self._rows.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        for item in items:
            self._rows.addWidget(self._row(item))

    def _row(self, item: ReadyItem) -> QWidget:
        row = QWidget()
        row.setObjectName("tpContent")
        row.setFixedHeight(round(_ROW_H))
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(6)
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addStretch()
        for text, name in ((item.title, ""), (item.detail, "tpMuted")):
            label = _Elided(text)
            label.setObjectName(name)
            words.addWidget(label)
        words.addStretch()
        line.addLayout(words, 1)
        skip = QPushButton("Skip")
        skip.clicked.connect(lambda _c=False: self.skip_requested.emit(item.uid))
        go = QPushButton(item.verb)
        go.setObjectName("tpPrimary")
        go.clicked.connect(lambda _c=False: self.start_requested.emit(item.uid))
        for button in (skip, go):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            line.addWidget(button)
        return row

    def set_theme(self, theme: Theme) -> None:
        self._theme = theme
        self.setStyleSheet(card_css(theme))
        self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        t = self._theme
        if t is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(t.chip_edge, 1.0))
        p.setBrush(t.row_fill)
        radius = radius_for(18.0)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
        p.end()


class _Elided(QLabel):
    def __init__(self, text: str) -> None:
        super().__init__()
        self._words = text
        self.setToolTip(text)
        self.setMinimumWidth(40)

    def resizeEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(a0)
        self.setText(
            self.fontMetrics().elidedText(self._words, Qt.TextElideMode.ElideRight, self.width())
        )

    def sizeHint(self):  # noqa: N802 (Qt override)
        hint = super().sizeHint()
        hint.setWidth(40)
        hint.setHeight(self.fontMetrics().height() + 2)
        return hint
