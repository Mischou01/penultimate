"""The highlighter: translucent ink, or a highlight laid on typed text."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QTextCursor

from ..pdf_text_overlay import PdfTextOverlayItem, pdf_text_at
from ..qt_compat import is_deleted
from ..restyle import highlight_color, highlight_range
from ..text_box_item import TextBoxItem, text_box_at
from ..hidpi import pixmap_cursor
from .base import KeyboardModifiers, ToolType, text_click_tolerance
from .pen import PenTool

if TYPE_CHECKING:
    from PySide6.QtGui import QCursor

    from ..canvas_scene import CanvasScene


class HighlighterTool(PenTool):
    """Translucent ink — or, in "text" mode, a highlight laid on words.

    Text mode draws nothing: a drag across a text box or a PDF's text marks
    the characters it passed over (a click, the word under it), and marking
    text that already wears this colour takes the highlight off again.
    """

    tool_type = ToolType.HIGHLIGHTER
    MODES = ("freehand", "text")

    def __init__(
        self,
        scene: CanvasScene,
        color: str = "#FFFF00",
        width: float = 14.0,
        line_style: str = "solid",
        shape_recognition_mode: str = "auto",
        stabilization_strength: float = 0.2,
        pressure_smoothing_strength: float = 0.2,
        mode: str = "freehand",
    ):
        super().__init__(
            scene,
            color=color,
            width=width,
            tool_name="highlighter",
            line_style=line_style,
            shape_recognition_mode=shape_recognition_mode,
            stabilization_strength=stabilization_strength,
            pressure_smoothing_strength=pressure_smoothing_strength,
        )
        self.mode = mode if mode in self.MODES else "freehand"
        self._text_box: TextBoxItem | None = None
        self._text_anchor = 0
        self._text_end = 0
        self._text_painted = QRectF()
        self._pdf_text: PdfTextOverlayItem | None = None
        self._pdf_anchor = -1

    # ── Text mode ────────────────────────────────────────────────────

    @staticmethod
    def _text_offset(box: TextBoxItem, pos: QPointF) -> int:
        layout = box.document().documentLayout()
        hit = layout.hitTest(box.mapFromScene(pos), Qt.HitTestAccuracy.FuzzyHit)
        return max(0, hit)

    @staticmethod
    def _range_rects(box: TextBoxItem, start: int, end: int) -> list[QRectF]:
        """Where characters [start, end) sit, one rect per line, in box coords."""
        doc = box.document()
        rects: list[QRectF] = []
        block = doc.findBlock(start)
        while block.isValid() and block.position() < end:
            origin = doc.documentLayout().blockBoundingRect(block).topLeft()
            layout = block.layout()
            lo, hi = start - block.position(), end - block.position()
            for index in range(layout.lineCount()):
                line = layout.lineAt(index)
                a = max(lo, line.textStart())
                b = min(hi, line.textStart() + line.textLength())
                if a >= b:
                    continue
                x1, x2 = line.cursorToX(a)[0], line.cursorToX(b)[0]
                rects.append(
                    QRectF(x1, line.y(), x2 - x1, line.height()).translated(origin)
                )
            block = block.next()
        return rects

    def _text_marked(self) -> tuple[int, int]:
        a, b = self._text_anchor, self._text_end
        return min(a, b), max(a, b)

    def _repaint_text_mark(self) -> None:
        box = self._text_box
        rect = QRectF()
        if box is not None:
            for r in self._range_rects(box, *self._text_marked()):
                rect = rect.united(box.mapRectToScene(r))
        self._repaint_scene_rect(rect.united(self._text_painted))
        self._text_painted = rect

    def get_cursor(self) -> QCursor | Qt.CursorShape | None:
        if self.mode == "text":
            return Qt.CursorShape.IBeamCursor
        return super().get_cursor()

    def requires_live_render(self) -> bool:
        # The mark is chrome painted over a page that is not changing.
        return self.mode != "text" and super().requires_live_render()

    def paint_overlay(self, painter: QPainter, rect: QRectF) -> None:
        box = self._text_box
        if self.mode != "text":
            super().paint_overlay(painter, rect)
            return
        if box is None:
            return
        painter.save()
        painter.setTransform(box.sceneTransform(), True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(highlight_color(self.color))
        for r in self._range_rects(box, *self._text_marked()):
            painter.drawRect(r)
        painter.restore()

    def on_press(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        if self.mode != "text":
            super().on_press(pos, pressure, modifiers)
            return
        box = text_box_at(self.scene, pos, text_click_tolerance(self.scene))
        self._text_box = box
        if box is not None:
            self._text_anchor = self._text_end = self._text_offset(box, pos)
            return
        hit = pdf_text_at(self.scene, pos)
        if hit is not None:
            # The overlay's own selection is the preview, in this ink.
            self._pdf_text, self._pdf_anchor = hit
            self._pdf_text.select_from(self._pdf_anchor, tint=self.color)

    def on_move(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        if self.mode != "text":
            super().on_move(pos, pressure, modifiers)
            return
        if self._text_box is not None:
            self._text_end = self._text_offset(self._text_box, pos)
            self._repaint_text_mark()
        elif self._pdf_alive() is not None:
            self._pdf_text.extend_selection_to(pos)

    def _pdf_alive(self) -> PdfTextOverlayItem | None:
        # A re-render replaces the overlay under a drag.
        if self._pdf_text is not None and is_deleted(self._pdf_text):
            self._pdf_text = None
        return self._pdf_text

    def on_release(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        if self.mode != "text":
            super().on_release(pos, pressure, modifiers)
            return
        box = self._text_box
        overlay, self._pdf_text = self._pdf_alive(), None
        if overlay is not None:
            overlay.extend_selection_to(pos)
            if len(overlay.get_selected_text()) <= 1:  # a click: the word
                overlay.select_word_at(self._pdf_anchor)
            overlay.highlight_selection(self.color)
            return
        if box is None:
            return
        self._text_end = self._text_offset(box, pos)
        start, end = self._text_marked()
        if start == end:
            cursor = QTextCursor(box.document())
            cursor.setPosition(start)
            cursor.select(QTextCursor.SelectionType.WordUnderCursor)
            start, end = cursor.selectionStart(), cursor.selectionEnd()
        self._text_box = None
        self._repaint_text_mark()
        if start < end:
            highlight_range(self.scene, box, start, end, self.color)

    def deactivate(self) -> None:
        if self._text_box is not None:
            self._text_box = None
            self._repaint_text_mark()
        if self._pdf_alive() is not None:
            self._pdf_text.clear_selection()
            self._pdf_text = None
        super().deactivate()

    def _cursor_key(self, dpr: float) -> tuple | None:
        key = super()._cursor_key(dpr)
        return None if key is None else (*key, self.scene.theme_is_dark)

    def _build_cursor(self, dpr: float) -> QCursor:
        from PySide6.QtGui import QPixmap

        size = max(6, min(int(self.width), 24))
        pm_size = size + 2

        pm = QPixmap(round(pm_size * dpr), round(pm_size * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        ink = QColor(self._ink_color())
        fill = QColor(ink)
        # The alpha the stroke lands at, so the dot previews the mark itself.
        fill.setAlpha(90)
        # Pale ink like yellow vanishes on white paper without a firmer edge;
        # on dark paper the ink at full strength already stands out.
        dark = self.scene.theme_is_dark
        rim = QColor(ink) if dark else ink.darker(150)
        rim.setAlpha(220)
        painter.setPen(QPen(rim, 1.0))
        painter.setBrush(fill)
        painter.drawEllipse(QRectF(1, 1, size, size))
        painter.end()
        return pixmap_cursor(pm, pm_size / 2, pm_size / 2)
