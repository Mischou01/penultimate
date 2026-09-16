"""Graphics item for the dedicated page header/title."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QKeyEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsItem, QGraphicsTextItem


class PageHeaderItem(QGraphicsTextItem):
    """Editable, non-selectable page title with underline styling."""

    # Fallback wrap width for layouts with no fixed page width (infinite
    # canvases). Fixed/template pages override this to their sheet width.
    DEFAULT_MAX_WIDTH = 760.0

    def __init__(self, title: str, parent: QGraphicsItem | None = None):
        super().__init__(parent)
        self._editing = False
        self._before_edit_text = title
        self._line_color = QColor("#000000")
        self._centered = True

        font = QFont(self.font())
        font.setPointSizeF(max(font.pointSizeF(), 18.0))
        font.setWeight(QFont.Weight.DemiBold)
        self.setFont(font)
        self.setPlainText(title)

        self.setZValue(8_000)
        self.setTabChangesFocus(False)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, False)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsFocusable, True)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)
        self.setAcceptHoverEvents(True)

        # Capped width + center alignment: a long title wraps and grows
        # downward instead of running off the sides of the page.
        self.setTextWidth(self.DEFAULT_MAX_WIDTH)
        from PySide6.QtGui import QTextOption
        opt = self.document().defaultTextOption()
        opt.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.document().setDefaultTextOption(opt)

        self.document().contentsChanged.connect(self._on_contents_changed)

    def set_max_width(self, width: float) -> None:
        """Cap the wrap width so the title can't extend past the page sides."""
        width = max(160.0, float(width))
        if abs(self.textWidth() - width) > 0.5:
            self.setTextWidth(width)

    def set_alignment(self, centered: bool) -> None:
        """Centre the title in its box, or run it from the box's left edge.

        The box is as wide as the page, so alignment has to follow the axis the
        page lays its content out against (``Page.content_anchor_x``). On a
        Semi-Infinite page that axis is the left edge: a centred title floated
        half a box away from the connections row anchored underneath it, and
        took its underline and its clickable band with it.
        """
        if self._centered == centered:
            return
        self._centered = centered
        option = self.document().defaultTextOption()
        option.setAlignment(
            Qt.AlignmentFlag.AlignCenter if centered else Qt.AlignmentFlag.AlignLeft
        )
        self.document().setDefaultTextOption(option)
        self.update()

    def _text_x_offset(self, box_width: float, text_width: float) -> float:
        """Where the laid-out text starts inside the box it is aligned in."""
        return (box_width - text_width) / 2.0 if self._centered else 0.0

    def hoverEnterEvent(self, event) -> None:  # noqa: N802 (Qt override)
        # Written on the way in rather than at load: "Edited" moves while the
        # page is open, and "Today" goes stale overnight.
        page = getattr(self.scene(), "current_page", None)
        if page is not None and not self._editing:
            from .page_dates import dates_tooltip

            self.setToolTip(dates_tooltip(page))
        else:
            self.setToolTip("")
        super().hoverEnterEvent(event)

    def _on_contents_changed(self) -> None:
        # Keep the chip row below the title tracking its height as it wraps
        # onto more lines mid-edit.
        scene_obj: Any = self.scene()
        reflow = getattr(scene_obj, "reflow_page_header", None)
        if callable(reflow):
            reflow()

    def apply_theme_text_color(self, color: str) -> None:
        qcolor = QColor(color)
        if not qcolor.isValid():
            return
        self.setDefaultTextColor(qcolor)
        self._line_color = QColor(qcolor)
        self._line_color.setAlpha(170)
        self.update()

    def begin_editing(self) -> None:
        if self._editing:
            return
        self._editing = True
        self._before_edit_text = self.toPlainText()
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextEditorInteraction)
        self.setFocus(Qt.FocusReason.MouseFocusReason)

    def is_editing(self) -> bool:
        return self._editing

    def _scene_update_title(self, title: str) -> None:
        scene_obj: Any = self.scene()
        if scene_obj is None:
            return
        updater = getattr(scene_obj, "set_page_header_title", None)
        if callable(updater):
            updater(title, emit_signal=True)

    def _finish_editing(self) -> None:
        cursor = self.textCursor()
        if cursor.hasSelection():
            cursor.clearSelection()
            self.setTextCursor(cursor)
        self._editing = False
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

    def _commit_editing(self) -> None:
        title = self.toPlainText().replace("\n", " ").strip()
        if not title:
            title = "Untitled"
        self.setPlainText(title)
        self._finish_editing()
        self._scene_update_title(title)

    def _revert_editing(self) -> None:
        self.setPlainText(self._before_edit_text)
        self._finish_editing()

    def set_title_from_model(self, title: str) -> None:
        self._before_edit_text = title
        self.setPlainText(title)

    def mouseDoubleClickEvent(self, event) -> None:
        self.begin_editing()
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event) -> None:
        if event is not None:
            event.accept()
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QKeyEvent | None) -> None:
        if event is None:
            return
        if self._editing and event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            self._commit_editing()
            event.accept()
            return
        if self._editing and event.key() == Qt.Key.Key_Escape:
            self._revert_editing()
            event.accept()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        if self._editing:
            self._commit_editing()

    def _natural_text_width(self) -> float:
        """Width of the title as actually laid out, ignoring the wrap cap."""
        doc = self.document()
        width = 0.0
        block = doc.begin()
        while block.isValid():
            bl = block.layout()
            if bl:
                for i in range(bl.lineCount()):
                    width = max(width, bl.lineAt(i).naturalTextWidth())
            block = block.next()
        return width

    # The title is centred inside a box as wide as the page, so most of that
    # box is empty. Left as the hit area it is an invisible full-width strip
    # at z=8000 that swallows clicks meant for whatever sits under it — a text
    # box crossing the title's band went half-uneditable that way. Claim only
    # what is painted (the same extent the underline uses), plus enough slack
    # to stay comfortable to hit.
    _HIT_PAD_X = 12.0

    def shape(self) -> QPainterPath:
        rect = self.boundingRect()
        path = QPainterPath()
        if self._editing:
            # Editing wants the whole field: clicks in the empty space beside
            # the words still have a caret position to land on.
            path.addRect(rect)
            return path
        width = self._natural_text_width()
        if width <= 0.0:
            # An empty title still needs somewhere to click to rename it.
            width = 160.0
        left = rect.left() + self._text_x_offset(rect.width(), width)
        # The slack is added around the words, then held inside the box.
        left = max(rect.left(), left - self._HIT_PAD_X)
        width = min(width + self._HIT_PAD_X * 2.0, rect.right() - left)
        path.addRect(QRectF(left, rect.top(), width, rect.height()))
        return path

    def contains(self, point: QPointF) -> bool:
        # QGraphicsTextItem::contains() tests its cached bounding rect and
        # never consults shape(), so itemAt() would keep hitting the empty
        # strip no matter what shape() says. Route it through the same path.
        return self.shape().contains(point)

    def paint(self, painter: QPainter | None, option, widget=None) -> None:
        if painter is None:
            return
        super().paint(painter, option, widget)
        rect = self.boundingRect()
        if rect.isNull() or rect.isEmpty():
            return

        actual_width = self._natural_text_width()

        painter.save()
        painter.setPen(QPen(self._line_color, 1.6))
        y = rect.bottom() + 2.0
        if actual_width > 0:
            x_start = self._text_x_offset(rect.width(), actual_width)
            painter.drawLine(
                QLineF(QPointF(x_start, y), QPointF(x_start + actual_width, y))
            )
        painter.restore()
