"""Overlay for interactive native-feeling text selection over PDF media items."""

from __future__ import annotations

import typing

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QApplication, QGraphicsObject, QMenu

if typing.TYPE_CHECKING:
    from PyQt6.QtWidgets import QStyleOptionGraphicsItem, QWidget
    from .media_item_graphics import MediaGraphicsItem


class PdfTextOverlayItem(QGraphicsObject):
    def __init__(
        self,
        media_item_graphics: MediaGraphicsItem,
        pdf_page,
        parent: MediaGraphicsItem | None = None,
    ):
        super().__init__(parent)
        self.media_item_graphics = media_item_graphics
        self.textpage = pdf_page.get_textpage()
        self.char_count = self.textpage.count_chars()

        # Get PDF page dimensions (PDF points)
        self.pdf_width, self.pdf_height = pdf_page.get_size()

        # Extract all character boxes and text to avoid keeping pypdfium2 objects alive
        self._char_boxes = []
        for i in range(self.char_count):
            self._char_boxes.append(self.textpage.get_charbox(i))

        if self.char_count > 0:
            self._full_text = self.textpage.get_text_range(0, self.char_count)
        else:
            self._full_text = ""

        # Now we can safely forget the pypdfium2 objects since the document will be closed
        self.pdf_page = None
        self.textpage = None

        self._selection_start = -1
        self._selection_end = -1
        self._is_selecting = False

        # Enable mouse hover and events
        self.setAcceptHoverEvents(True)
        # We need to accept mouse events to intercept selection
        self.setAcceptedMouseButtons(
            Qt.MouseButton.LeftButton | Qt.MouseButton.RightButton
        )

    def boundingRect(self) -> QRectF:
        """Cover the exact bounding rect of the parent media item."""
        return self.media_item_graphics.boundingRect()

    def _get_scale_factors(self) -> tuple[float, float]:
        rect = self.boundingRect()
        w = max(1.0, rect.width())
        h = max(1.0, rect.height())
        scale_x = w / float(self.pdf_width) if self.pdf_width else 1.0
        scale_y = h / float(self.pdf_height) if self.pdf_height else 1.0
        return scale_x, scale_y

    def _char_index_at_pos(self, pos: QPointF) -> int:
        scale_x, scale_y = self._get_scale_factors()

        # Convert local pos to PDF pos
        pdf_x = pos.x() / scale_x
        pdf_y = self.pdf_height - (pos.y() / scale_y)

        # Search for closest character since get_index is not available without textpage
        best_dist = float("inf")
        best_idx = -1

        for i, box in enumerate(self._char_boxes):
            left, bottom, right, top = box
            # box is (left, bottom, right, top)
            # check if point is inside box (with some tolerance)
            tol = 5.0
            x0, x1 = min(left, right), max(left, right)
            y0, y1 = min(bottom, top), max(bottom, top)
            if x0 - tol <= pdf_x <= x1 + tol and y0 - tol <= pdf_y <= y1 + tol:
                # Calculate distance to center of the box
                cx = (left + right) / 2
                cy = (bottom + top) / 2
                dist = (pdf_x - cx) ** 2 + (pdf_y - cy) ** 2
                if dist < best_dist:
                    best_dist = dist
                    best_idx = i

        return best_idx

    def _get_char_rect(self, index: int, scale_x: float, scale_y: float) -> QRectF:
        left, bottom, right, top = self._char_boxes[index]
        x = left * scale_x
        y = (self.pdf_height - top) * scale_y
        w = (right - left) * scale_x
        h = (top - bottom) * scale_y
        return QRectF(x, y, w, h)

    def paint(
        self,
        painter: QPainter | None,
        option: QStyleOptionGraphicsItem | None,
        widget: QWidget | None = None,
    ) -> None:
        if painter is None:
            return

        if self._selection_start == -1 or self._selection_end == -1:
            return

        start = min(self._selection_start, self._selection_end)
        end = max(self._selection_start, self._selection_end)

        if start > end or start < 0 or end >= self.char_count:
            return

        scale_x, scale_y = self._get_scale_factors()

        painter.setPen(Qt.PenStyle.NoPen)
        # Semi-transparent blue for selection
        painter.setBrush(QColor(0, 120, 215, 100))

        for i in range(start, end + 1):
            rect = self._get_char_rect(i, scale_x, scale_y)
            painter.drawRect(rect)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            idx = self._char_index_at_pos(event.pos())
            if idx != -1:
                self._selection_start = idx
                self._selection_end = idx
                self._is_selecting = True
                self.update()
                event.accept()
                return
        elif event.button() == Qt.MouseButton.RightButton:
            # Check if clicked inside selection
            if self._selection_start != -1 and self._selection_end != -1:
                idx = self._char_index_at_pos(event.pos())
                start = min(self._selection_start, self._selection_end)
                end = max(self._selection_start, self._selection_end)
                if start <= idx <= end:
                    self._show_context_menu(event.screenPos())
                    event.accept()
                    return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._is_selecting:
            idx = self._char_index_at_pos(event.pos())
            if idx != -1:
                self._selection_end = idx
                self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._is_selecting:
            self._is_selecting = False
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _show_context_menu(self, screen_pos):
        menu = QMenu()
        copy_action = menu.addAction("Copy")

        action = menu.exec(screen_pos)
        if action == copy_action:
            self.copy_selection()

    def get_selected_text(self) -> str:
        if self._selection_start == -1 or self._selection_end == -1:
            return ""
        start = min(self._selection_start, self._selection_end)
        end = max(self._selection_start, self._selection_end)

        if start < 0 or end >= self.char_count or start > end:
            return ""

        if hasattr(self, "_full_text"):
            return self._full_text[start : end + 1]
        return ""

    def copy_selection(self):
        text = self.get_selected_text()
        if text:
            QApplication.clipboard().setText(text)

    def clear_selection(self):
        self._selection_start = -1
        self._selection_end = -1
        self._is_selecting = False
        self.update()
