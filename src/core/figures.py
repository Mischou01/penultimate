"""Ready-made figures for the Insert menu.

Each is one ordinary stroke of a kind both apps already draw: "axes", or the
closed polygon "triangle" stands for. So a figure erases, fills, recolours and
syncs like ink that snapped to a shape.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSizeF, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QStyleOptionGraphicsItem

from ..model.stroke import Point, Stroke
from .stroke_item import StrokeItem

# kind: (name in the menu, size when placed with a tap)
FIGURES: dict[str, tuple[str, QSizeF]] = {
    "axes_3d": ("3D axes", QSizeF(260.0, 260.0)),
    "axes_2d": ("2D axes", QSizeF(260.0, 260.0)),
    "trapezoid": ("Trapezoid", QSizeF(200.0, 120.0)),
    "parallelogram": ("Parallelogram", QSizeF(220.0, 120.0)),
    "pentagon": ("Pentagon", QSizeF(152.2, 144.7)),
    "hexagon": ("Hexagon", QSizeF(160.0, 138.6)),
}
# Stretching one of these would stop it being regular.
_REGULAR = {"pentagon": 5, "hexagon": 6}
_AXES = {"axes_3d", "axes_2d"}
_MIN_SIDE = 12.0


def _corners(kind: str, w: float, h: float) -> list[tuple[float, float]]:
    if kind == "axes_3d":
        # The axis coming forward keeps its 45° whatever the proportions.
        d = 0.3 * min(w, h)
        return [(d, 0.0), (d, h - d), (w, h - d), (0.0, h)]
    if kind == "axes_2d":
        # Up and right come first: they get the arrowheads.
        x, y = w / 2, h / 2
        return [(x, 0.0), (x, y), (w, y), (x, h), (0.0, y)]
    if kind == "trapezoid":
        return [(0.22 * w, 0.0), (0.78 * w, 0.0), (w, h), (0.0, h)]
    if kind == "parallelogram":
        return [(0.25 * w, 0.0), (w, 0.0), (0.75 * w, h), (0.0, h)]
    n = _REGULAR[kind]
    first = -90.0 if n % 2 else -90.0 - 180.0 / n  # a side on the ground
    ring = [math.radians(first + 360.0 * i / n) for i in range(n)]
    xs, ys = [math.cos(a) for a in ring], [math.sin(a) for a in ring]
    sx, sy = w / (max(xs) - min(xs)), h / (max(ys) - min(ys))
    return [((x - min(xs)) * sx, (y - min(ys)) * sy) for x, y in zip(xs, ys)]


def figure_stroke(kind: str, rect: QRectF, **style) -> Stroke:
    """*kind* filling *rect*; *style* is the stroke's colour, width and line."""
    corners = _corners(kind, rect.width(), rect.height())
    if kind not in _AXES:
        corners.append(corners[0])
    points = [Point(rect.x() + x, rect.y() + y) for x, y in corners]
    shape = "axes" if kind in _AXES else "triangle"
    return Stroke(points=points, shape=shape, **style)


def dragged_rect(
    kind: str, start: QPointF, end: QPointF, keep_proportions: bool
) -> QRectF:
    """The box a drag from *start* to *end* gives *kind*, *start* at a corner."""
    dx, dy = end.x() - start.x(), end.y() - start.y()
    w, h = max(abs(dx), _MIN_SIDE), max(abs(dy), _MIN_SIDE)
    if keep_proportions or kind in _REGULAR:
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
