"""The list of pages that typing @ in a text box opens under the caret."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QFrame, QListWidgetItem

from .glass_popup import GlassPopup
from .pill_rows import ROLE_LABEL, ROLE_NOTE, ROLE_PAYLOAD, ROW_H, RowDelegate
from .sliding_pill import PillListWidget
from .theme import Theme

_WIDTH = 320


class LinkPicker:
    """Rows of ``(payload, label, note)`` on glass, a child of the canvas.

    Never takes the focus: the box goes on being typed in, and passes it the
    arrow keys and Enter.
    """

    def __init__(self, chosen: Callable[[], None], alive: Callable[[], bool]) -> None:
        rows = self.rows = PillListWidget(radius=8.0)
        rows.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        rows.setFrameShape(QFrame.Shape.NoFrame)
        rows.viewport().setAutoFillBackground(False)
        rows.setStyleSheet(
            "QListWidget { background: transparent; border: none; outline: none; }"
            "QListWidget::item { background: transparent; }"
        )
        self._delegate = RowDelegate(rows)
        rows.setItemDelegate(self._delegate)
        rows.itemClicked.connect(lambda _item: chosen())
        self.glass = GlassPopup()
        self.glass.set_content(rows)
        self.glass.keep_while(alive)

    def is_open(self) -> bool:
        return self.glass.isVisible()

    def set_theme(self, theme: Theme) -> None:
        self.glass.set_theme(theme.dark)
        self._delegate.set_colors(QColor(theme.text), QColor(theme.muted))
        self.rows.set_pill_colors(
            theme.pill_fill, theme.pill_edge, theme.hover_fill, theme.hover_edge
        )

    def fill(self, choices: Sequence[tuple[object, str, str]], *, pick_first: bool) -> None:
        self.rows.clear()
        for payload, label, note in choices:
            row = QListWidgetItem()
            row.setData(ROLE_PAYLOAD, payload)
            row.setData(ROLE_LABEL, label)
            row.setData(ROLE_NOTE, note)
            self.rows.addItem(row)
        self.rows.setCurrentRow(0 if pick_first else -1)
        self.rows.setFixedSize(_WIDTH, len(choices) * ROW_H + 4)
        margin = 2 * GlassPopup.MARGIN
        self.glass.setFixedSize(self.rows.width() + margin, self.rows.height() + margin)

    def seat(self, viewport, below: QPoint, above: QPoint) -> None:
        """Under *below*, the caret's foot, or over *above* where there is no room."""
        if self.glass.parentWidget() is not viewport:
            self.glass.setParent(viewport)
        margin = GlassPopup.MARGIN
        x = max(0, min(below.x() - margin, viewport.width() - self.glass.width()))
        y = below.y() + 4
        if y + self.glass.height() > viewport.height():
            over = above.y() - self.glass.height() - 4
            y = over if over >= 0 else y
        self.glass.move(x, y)
        self.glass.raise_()

    def step(self, by: int) -> None:
        self.rows.setCurrentRow(
            max(0, min(self.rows.count() - 1, self.rows.currentRow() + by))
        )

    def current(self) -> object | None:
        row = self.rows.currentItem()
        return None if row is None else row.data(ROLE_PAYLOAD)

    def hide(self) -> None:
        self.glass.hide()
