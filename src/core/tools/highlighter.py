"""The highlighter: translucent ink that snaps to typed text."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QTextCursor

from ..pdf_text_overlay import PdfTextOverlayItem, pdf_text_at
from .. import feature_use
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
    """Translucent ink that snaps to typed text.

    A stroke that starts on the words of a text box or a PDF marks the
    characters it passes over instead of laying ink (a tap marks the word), and
    marking text that already wears this colour takes the highlight off. Started
    anywhere else, or leaving the text it started on, it is ordinary ink.
    """

    tool_type = ToolType.HIGHLIGHTER
    # How far past its starting line, as a share of the line's height, a stroke
    # may wander both above and below before it reads as a circle or a scribble
    # rather than a line of text being marked.
    _WANDER = 0.5

    def __init__(
        self,
        scene: CanvasScene,
        color: str = "#FFFF00",
        width: float = 14.0,
        line_style: str = "solid",
        shape_recognition_mode: str = "auto",
        stabilization_strength: float = 0.2,
        pressure_smoothing_strength: float = 0.2,
        snap_to_text: bool = True,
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
        self.snap_to_text = snap_to_text
        self._text_box: TextBoxItem | None = None
        self._text_anchor = 0
        self._text_end = 0
        self._text_painted = QRectF()
        self._pdf_text: PdfTextOverlayItem | None = None
        self._pdf_anchor = -1
        # The stroke so far, kept while it marks text so that leaving the text
        # can lay it down as ink from where it began.
        self._samples: list[tuple[QPointF, float, KeyboardModifiers]] = []
        self._band = (0.0, 0.0)
        self._above = self._below = False

    @property
    def marking_text(self) -> bool:
        """True while the stroke in progress is marking text, not inking."""
        return self._text_box is not None or self._pdf_text is not None

    # ── Snapping to text ─────────────────────────────────────────────

    @staticmethod
    def _text_offset(box: TextBoxItem, pos: QPointF) -> int:
        layout = box.document().documentLayout()
        hit = layout.hitTest(box.mapFromScene(pos), Qt.HitTestAccuracy.FuzzyHit)
        return max(0, hit)

    @staticmethod
    def _line_on_words(box: TextBoxItem, pos: QPointF) -> QRectF | None:
        """The line of words under *pos*, in scene coordinates.

        On the words themselves, not just inside the box: its margins and the
        paper after a short line are where a freehand stroke starts.
        """
        local = box.mapFromScene(pos)
        doc = box.document()
        slack = 2.0
        block = doc.begin()
        while block.isValid():
            origin = doc.documentLayout().blockBoundingRect(block).topLeft()
            layout = block.layout()
            for index in range(layout.lineCount()):
                line = layout.lineAt(index)
                if line.naturalTextWidth() <= 0:
                    continue
                rect = QRectF(
                    line.x(), line.y(), line.naturalTextWidth(), line.height()
                ).translated(origin)
                if rect.adjusted(-slack, 0, slack, 0).contains(local):
                    return box.mapRectToScene(rect)
            block = block.next()
        return None

    def _start_marking(self, pos: QPointF) -> bool:
        if not self.snap_to_text:
            return False
        box = text_box_at(self.scene, pos, text_click_tolerance(self.scene))
        if box is not None:
            line = self._line_on_words(box, pos)
            if line is None:
                return False
            self._text_box = box
            self._text_anchor = self._text_end = self._text_offset(box, pos)
            self._band = (line.top(), line.bottom())
            return True
        hit = pdf_text_at(self.scene, pos)
        if hit is None:
            return False
        overlay, index = hit
        feature_use.mark("pdf_highlight")
        glyph = overlay.mapRectToScene(overlay.char_rect(index))
        self._pdf_text, self._pdf_anchor = overlay, index
        self._band = (glyph.top(), glyph.bottom())
        # The overlay's own selection is the preview, in this ink.
        overlay.select_from(index, tint=self.color)
        return True

    def _left_the_text(self, pos: QPointF) -> bool:
        top, bottom = self._band
        reach = (bottom - top) * self._WANDER
        self._above = self._above or pos.y() < top - reach
        self._below = self._below or pos.y() > bottom + reach
        if self._above and self._below:
            return True  # round a word, or a scribble: drawn, not marked
        source = self._text_box if self._text_box is not None else self._pdf_text
        if source is None:
            return False
        area = source.sceneBoundingRect()
        line = bottom - top
        return not area.adjusted(-line, -line, line, line).contains(pos)

    def _drop_mark(self) -> None:
        if self._text_box is not None:
            self._text_box = None
            self._repaint_text_mark()
        overlay, self._pdf_text = self._pdf_alive(), None
        if overlay is not None:
            overlay.clear_selection()

    def _become_ink(self) -> None:
        """Lay the stroke down as ink after all, from its first sample."""
        self._drop_mark()
        samples, self._samples = self._samples, []
        (first, pressure, mods), rest = samples[0], samples[1:]
        super().on_press(first, pressure, mods)
        for pos, pressure, mods in rest:
            super().on_move(pos, pressure, mods)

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

    def requires_live_render(self) -> bool:
        # A mark is chrome painted over a page that is not changing.
        return not self.marking_text and super().requires_live_render()

    def paint_overlay(self, painter: QPainter, rect: QRectF) -> None:
        box = self._text_box
        if box is None:
            super().paint_overlay(painter, rect)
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
        self._drop_mark()
        self._above = self._below = False
        if self._start_marking(pos):
            self._samples = [(QPointF(pos), pressure, modifiers)]
            return
        self._samples = []
        super().on_press(pos, pressure, modifiers)

    def on_move(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        if not self.marking_text:
            super().on_move(pos, pressure, modifiers)
            return
        self._samples.append((QPointF(pos), pressure, modifiers))
        if self._left_the_text(pos):
            self._become_ink()
            return
        if self._text_box is not None:
            self._text_end = self._text_offset(self._text_box, pos)
            self._repaint_text_mark()
        elif self._pdf_alive() is not None:
            self._pdf_text.extend_selection_to(pos)
        else:
            self._become_ink()  # a re-render took the PDF text away

    def _pdf_alive(self) -> PdfTextOverlayItem | None:
        # A re-render replaces the overlay under a drag.
        if self._pdf_text is not None and is_deleted(self._pdf_text):
            self._pdf_text = None
        return self._pdf_text

    def on_release(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        if not self.marking_text:
            super().on_release(pos, pressure, modifiers)
            return
        self._samples = []
        box = self._text_box
        overlay, self._pdf_text = self._pdf_alive(), None
        if overlay is not None:
            overlay.extend_selection_to(pos)
            if len(overlay.get_selected_text()) <= 1:  # a tap: the word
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
        self._samples = []
        self._drop_mark()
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
