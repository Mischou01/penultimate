"""The labels on the example pages: what to try, and where.

They are painted over the page and never saved with it, so the pages stay
ordinary ink and text (see io/example_pages) and another device shows them
without the labels. What is left to try is a preference on this one. A label
goes away once the page shows that its part was done: the check reads the page
rather than following each tool, so any way of doing it counts.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, replace

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsObject

from ..model.page import Page
from . import motion
from .accent import accent as accent_color
from .canvas_of import canvas_of
from .preferences import get_pref, set_pref

HEIGHT = 30.0
_PAD_X = 13.0
_FONT_PX = 14
_FADE_MS = 300

_LABELS = {
    "write": "Write on the line with the pen",
    "type": "Type in the box with the text tool",
    "rub": "Rub out the scribble with the eraser",
    "undo": "Press undo to bring it back",
    "shape": "Draw the last box and hold still at the end",
    "sum": "Type 12 * 4 = and press Tab",
    "formula": "Click the formula with the text tool",
    "latex": "Press Ctrl+L in the formula to type it as LaTeX",
    "picture": "Drag the picture with the select tool",
    "lines": "The lines help you align things. Turn them off in Settings ▸ Canvas",
    "link": "Type @ and pick a page",
    "guide": "Open the ≡ menu, then Guide…",
    "own": "Open Page 1 in the sidebar",
    "add": "This page is yours. + Page adds another one after it.",
}
_RESULT = re.compile(r"=\s*[-−]?\d")


@dataclass(frozen=True)
class Tip:
    kind: str
    page: str  # uid
    x: float
    y: float
    area: tuple[float, float, float, float] | None = None  # outlined, and where it is done
    ref: str = ""  # the stroke, text box or picture it is about
    home: tuple[float, float] | None = None  # where the picture starts

    @property
    def label(self) -> str:
        return _LABELS[self.kind]


# ── What is left to try ──────────────────────────────────────────────


def load() -> list[Tip]:
    try:
        raw = json.loads(str(get_pref("example_tips")) or "[]")
        return [
            Tip(**{k: tuple(v) if isinstance(v, list) else v for k, v in tip.items()})
            for tip in raw
            if tip["kind"] in _LABELS
        ]
    except (ValueError, TypeError, KeyError):
        return []


def save(tips: list[Tip]) -> None:
    set_pref("example_tips", json.dumps([asdict(tip) for tip in tips]) if tips else "")


def after(tip: Tip, page: Page) -> Tip | None:
    """*tip* as *page* leaves it: the same, its next half, or None once done."""
    if tip.kind == "rub":
        there = any(stroke.uid == tip.ref for stroke in page.strokes)
        return tip if there else replace(tip, kind="undo")
    if tip.kind == "undo":
        there = any(stroke.uid == tip.ref for stroke in page.strokes)
        return None if there else tip
    if tip.kind == "picture" and _done(tip, page):
        there = any(media.uid == tip.ref for media in page.media_items)
        return replace(tip, kind="lines") if there and get_pref("alignment_guides") else None
    return None if _done(tip, page) else tip


def _done(tip: Tip, page: Page) -> bool:
    if tip.kind == "picture":
        media = next((m for m in page.media_items if m.uid == tip.ref), None)
        return media is None or (media.x, media.y) != tip.home
    if tip.kind == "add":
        return bool(page.strokes or page.text_boxes or page.media_items)
    # The page came with none of its own dates, so a dated one is the user's.
    boxes = [
        box for box in page.text_boxes
        if box.uid == tip.ref or (box.created_at and _inside(tip, box.x, box.y))
    ]
    if tip.kind == "sum":
        return any(_RESULT.search(box.plain_text()) for box in boxes)
    if tip.kind == "link":
        return any('href="page:' in box.html for box in boxes)
    if tip.kind == "type":
        return any(box.plain_text().strip() for box in boxes)
    if tip.kind in ("write", "shape"):
        strokes = [
            stroke for stroke in page.strokes
            if stroke.created_at and _inside(tip, *QRectF(*stroke.bounding_rect()).center().toTuple())
        ]
        if tip.kind == "shape":
            return any(stroke.shape not in (None, "line", "arrow", "curve") for stroke in strokes)
        return bool(strokes)
    return False  # the rest are the window's to end (ui/window/examples)


def _inside(tip: Tip, x: float, y: float) -> bool:
    return tip.area is not None and QRectF(*tip.area).adjusted(-30, -30, 30, 30).contains(x, y)


# ── On the page ──────────────────────────────────────────────────────


class TipItem(QGraphicsObject):
    """One label, with the dashed line or box it is about."""

    def __init__(self, tip: Tip) -> None:
        super().__init__()
        self.tip = tip
        self._font = QFont()
        self._font.setPixelSize(_FONT_PX)
        self._font.setWeight(QFont.Weight.Medium)
        width = QFontMetricsF(self._font).horizontalAdvance(tip.label) + 2 * _PAD_X
        x = tip.x - width / 2 if tip.kind == "add" else tip.x
        self.label_rect = QRectF(x, tip.y, width, HEIGHT)
        self.setZValue(7_900)  # over the ink, under the title row
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)  # the view presses it
        self._fade: QPropertyAnimation | None = None

    @property
    def leaving(self) -> bool:
        return self._fade is not None

    def boundingRect(self) -> QRectF:  # noqa: N802 (Qt override)
        rect = self.label_rect
        if self.tip.area is not None:
            rect = rect.united(QRectF(*self.tip.area))
        return rect.adjusted(-2, -2, 2, 2)

    def shape(self) -> QPainterPath:
        # Only the label: the outline must not come between a tool and the page.
        path = QPainterPath()
        path.addRect(self.label_rect)
        return path

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: N802
        canvas = canvas_of(self)
        if canvas is None or canvas._is_offscreen_render_target:
            return
        accent = QColor(accent_color("border"))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self.tip.area is not None:
            area = QRectF(*self.tip.area)
            pen = QPen(accent, 1.8, Qt.PenStyle.CustomDashLine, Qt.PenCapStyle.RoundCap)
            pen.setDashPattern([1.6, 4.0])
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if self.tip.kind == "write":
                painter.drawLine(area.bottomLeft(), area.bottomRight())
            else:
                painter.drawRoundedRect(area, 4, 4)
        fill = QColor(canvas.paper_regions(self.label_rect)[2])
        edge = QColor(accent)
        edge.setAlpha(130)
        painter.setPen(QPen(edge, 1.0))
        painter.setBrush(fill)
        painter.drawRoundedRect(self.label_rect, HEIGHT / 2, HEIGHT / 2)
        wash = QColor(accent)
        wash.setAlpha(34)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(wash)
        painter.drawRoundedRect(self.label_rect, HEIGHT / 2, HEIGHT / 2)
        painter.setPen(QColor(accent_color("text")))
        painter.setFont(self._font)
        painter.drawText(self.label_rect, int(Qt.AlignmentFlag.AlignCenter), self.tip.label)

    def leave(self) -> None:
        """Fade out, then go."""
        self._fade = QPropertyAnimation(self, b"opacity", self)
        motion.timed(self._fade, _FADE_MS)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade.setEndValue(0.0)
        self._fade.finished.connect(self._remove)
        self._fade.start()

    def _remove(self) -> None:
        scene = self.scene()
        if scene is not None:
            scene.removeItem(self)


__all__ = ["HEIGHT", "Tip", "TipItem", "after", "load", "save"]
