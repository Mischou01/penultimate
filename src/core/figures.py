"""Ready-made figures for the Insert menu: placing and painting them.

What each one is made of is in model/figure.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSizeF, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QStyleOptionGraphicsItem

from ..model import figure
from ..model.figure import KEEPS_PROPORTIONS
from ..model.stroke import Stroke
from .stroke_item import StrokeItem

# kind: (name in the menu, size when placed with a tap)
FIGURES = {kind: (name, QSizeF(*size)) for kind, (name, size) in figure.FIGURES.items()}
# The menu draws a line before each of these.
GROUP_STARTS = {"rectangle", "cube"}
_MIN_SIDE = 12.0


def figure_stroke(kind: str, rect: QRectF, **style) -> Stroke:
    """*kind* filling *rect*; *style* is the stroke's colour, width and line."""
    return figure.figure_stroke(kind, *rect.getRect(), **style)


def dragged_rect(
    kind: str, start: QPointF, end: QPointF, keep_proportions: bool
) -> QRectF:
    """The box a drag from *start* to *end* gives *kind*, *start* at a corner."""
    dx, dy = end.x() - start.x(), end.y() - start.y()
    w, h = max(abs(dx), _MIN_SIDE), max(abs(dy), _MIN_SIDE)
    if keep_proportions or kind in KEEPS_PROPORTIONS:
        natural = FIGURES[kind][1]
        scale = max(w / natural.width(), h / natural.height())
        w, h = natural.width() * scale, natural.height() * scale
    x = start.x() - (w if dx < 0 else 0.0)
    y = start.y() - (h if dy < 0 else 0.0)
    return QRectF(x, y, w, h)


def paint_figure(
    painter: QPainter, kind: str, rect: QRectF, *, dark: bool = False, **style
) -> None:
    """Draw *kind* in *rect* without putting it in a scene."""
    item = StrokeItem(figure_stroke(kind, rect, **style))
    item.set_theme_mode(dark)
    option = QStyleOptionGraphicsItem()
    option.exposedRect = item.boundingRect()
    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    item.paint(painter, option, None)
    painter.restore()
