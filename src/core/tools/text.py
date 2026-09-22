"""The text tool: click a box to type in it, or empty canvas for a new one."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QTransform

from ..page_header_item import PageHeaderItem
from ..text_box_item import text_box_at
from .base import (
    CanvasTool,
    KeyboardModifiers,
    ToolType,
    place_caret_in_text_box,
    text_click_tolerance,
)

if TYPE_CHECKING:
    from PySide6.QtGui import QCursor


class TextTool(CanvasTool):
    tool_type = ToolType.TEXT

    def get_cursor(self) -> QCursor | Qt.CursorShape | None:
        return Qt.CursorShape.IBeamCursor

    def on_press(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        # Containment only: a click that lands beside a box is asking for a
        # new box there, so the slop a double-click gets would be wrong here.
        item = text_box_at(self.scene, pos)
        if item is not None:
            # With the text tool up, one click on a box means "type here" —
            # asking for a second one only to place a caret is the whole
            # reason boxes felt uneditable.
            active = self.scene.active_text_item()
            if active is not None and active is not item:
                self.scene.finalize_active_text_item(clear_selection=True)
            place_caret_in_text_box(item, pos)
            return
        self.scene.finalize_active_text_item(clear_selection=True)
        self.scene.add_text_box(pos)

    def on_double_click(self, pos: QPointF, modifiers: KeyboardModifiers) -> None:
        item = text_box_at(self.scene, pos, text_click_tolerance(self.scene))
        if item is not None:
            place_caret_in_text_box(item, pos)
            return
        header = self.scene.itemAt(pos, QTransform())
        if isinstance(header, PageHeaderItem):
            header.begin_editing()

    def on_move(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        return

    def on_release(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        return
