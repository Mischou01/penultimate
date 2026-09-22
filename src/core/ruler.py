"""The ruler: a straight edge laid on the page for the pen to follow.

Where it lies is page state (``ruler_style``, ``ruler_angle_deg``,
``ruler_center_x``/``_y``). This module derives everything else from that: the
edge, the two grab handles, snapping a point onto the edge, and the drawing.
The scene keeps the handles' hover and press state and the change signals, and
hands the rest to these functions.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF

from ..model.page import Page, RulerStyle

SNAP_DISTANCE = 18.0
HALF_LENGTH = 480.0
# In screen pixels: the view's grab tolerance is a pixel radius too
# (CanvasView._RULER_GRAB_PX_*), so a handle only matches the target it
# advertises if it holds its size across the zoom range.
GRAB_RADIUS = 9.0

# Each handle's fill when idle, hovered and pressed; its white rim firms up
# along with it.
_CENTER_FILLS = ((30, 64, 175, 145), (59, 130, 246, 185), (37, 99, 235, 220))
_ROTATION_FILLS = ((5, 150, 105, 145), (52, 211, 153, 185), (16, 185, 129, 220))
_RIM_ALPHAS = (200, 220, 230)


@dataclass
class Handles:
    """Hover and press state of the ruler's two grab handles."""

    center_hovered: bool = False
    center_active: bool = False
    rotation_hovered: bool = False
    rotation_active: bool = False


def edge_line(page: Page | None) -> QLineF | None:
    if page is None or page.ruler_style == RulerStyle.OFF:
        return None
    angle_rad = math.radians(page.ruler_angle_deg)
    dx = math.cos(angle_rad)
    dy = math.sin(angle_rad)
    center = QPointF(page.ruler_center_x, page.ruler_center_y)
    p1 = QPointF(center.x() - dx * HALF_LENGTH, center.y() - dy * HALF_LENGTH)
    p2 = QPointF(center.x() + dx * HALF_LENGTH, center.y() + dy * HALF_LENGTH)
    return QLineF(p1, p2)


def center_point(page: Page | None) -> QPointF | None:
    if page is None:
        return None
    return QPointF(page.ruler_center_x, page.ruler_center_y)


def rotation_handle_point(page: Page | None) -> QPointF | None:
    """The turning handle: out along the edge, 70% of the way to one end."""
    if page is None or page.ruler_style == RulerStyle.OFF:
        return None
    angle_rad = math.radians(page.ruler_angle_deg)
    offset = HALF_LENGTH * 0.7
    return QPointF(
        page.ruler_center_x + math.cos(angle_rad) * offset,
        page.ruler_center_y + math.sin(angle_rad) * offset,
    )


def is_near_center(page: Page | None, point: QPointF, tolerance: float) -> bool:
    if page is None or page.ruler_style == RulerStyle.OFF:
        return False
    return _within(point, QPointF(page.ruler_center_x, page.ruler_center_y), tolerance)


def is_near_rotation_handle(
    page: Page | None, point: QPointF, tolerance: float
) -> bool:
    handle = rotation_handle_point(page)
    return handle is not None and _within(point, handle, tolerance)


def project_to_edge(page: Page | None, point: QPointF) -> QPointF | None:
    """The nearest point on the ruler's edge (never past its ends)."""
    edge = edge_line(page)
    if edge is None:
        return None
    x1 = edge.x1()
    y1 = edge.y1()
    x2 = edge.x2()
    y2 = edge.y2()
    dx = x2 - x1
    dy = y2 - y1
    denom = dx * dx + dy * dy
    if denom <= 1e-6:
        return None
    t = ((point.x() - x1) * dx + (point.y() - y1) * dy) / denom
    t = max(0.0, min(1.0, t))
    return QPointF(x1 + t * dx, y1 + t * dy)


def snap_to_edge(
    page: Page | None, point: QPointF, threshold: float = SNAP_DISTANCE
) -> QPointF | None:
    """*point* moved onto the edge, if it is within *threshold* of it."""
    projected = project_to_edge(page, point)
    if projected is None:
        return None
    if math.hypot(projected.x() - point.x(), projected.y() - point.y()) > threshold:
        return None
    return projected


def draw(
    painter: QPainter,
    page: Page | None,
    handles: Handles,
    text_color: QColor,
    per_px: float,
) -> None:
    """The ruler and its handles, in scene units; *per_px* is one screen pixel.

    *text_color* is the page's text colour, for the angle readouts.
    """
    edge = edge_line(page)
    if page is None or edge is None:
        return
    if page.ruler_style == RulerStyle.FLAT:
        _draw_flat(painter, edge)
    elif page.ruler_style == RulerStyle.PROTRACTOR:
        _draw_protractor(painter, edge, page.ruler_angle_deg, text_color)
    elif page.ruler_style == RulerStyle.TRIANGLE:
        _draw_triangle(painter, edge)
    _draw_handle(
        painter,
        QPointF(page.ruler_center_x, page.ruler_center_y),
        _CENTER_FILLS,
        _state(handles.center_hovered, handles.center_active),
        per_px,
    )
    rotating = handles.rotation_hovered or handles.rotation_active
    _draw_handle(
        painter,
        rotation_handle_point(page),
        _ROTATION_FILLS,
        _state(handles.rotation_hovered, handles.rotation_active),
        per_px,
        # The angle, beside the handle while it is under the pointer.
        label=(
            (f"{page.ruler_angle_deg:.1f}°", _alpha(text_color, 220))
            if rotating
            else None
        ),
    )


def _within(point: QPointF, target: QPointF, tolerance: float) -> bool:
    return math.hypot(point.x() - target.x(), point.y() - target.y()) <= max(
        tolerance, 0.0
    )


def _state(hovered: bool, active: bool) -> int:
    return 2 if active else 1 if hovered else 0


def _alpha(color: QColor, alpha: int) -> QColor:
    color = QColor(color)
    color.setAlpha(alpha)
    return color


def _draw_handle(
    painter: QPainter,
    pos: QPointF,
    fills: tuple[tuple[int, int, int, int], ...],
    state: int,
    per_px: float,
    label: tuple[str, QColor] | None = None,
) -> None:
    painter.save()
    painter.translate(pos)
    painter.scale(per_px, per_px)
    painter.setPen(QPen(QColor(255, 255, 255, _RIM_ALPHAS[state]), 1.3))
    painter.setBrush(QColor(*fills[state]))
    painter.drawEllipse(
        QRectF(-GRAB_RADIUS, -GRAB_RADIUS, GRAB_RADIUS * 2.0, GRAB_RADIUS * 2.0)
    )
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(255, 255, 255, 220))
    painter.drawEllipse(QRectF(-2.4, -2.4, 4.8, 4.8))
    if label is not None:
        text, color = label
        painter.setPen(QPen(color, 1.0))
        painter.drawText(QPointF(12.0, -12.0), text)
    painter.restore()


def _draw_flat(painter: QPainter, edge: QLineF) -> None:
    painter.setPen(QPen(QColor(37, 99, 235, 170), 1.6, Qt.PenStyle.SolidLine))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawLine(edge)
    painter.setPen(QPen(QColor(30, 64, 175, 120), 1.0, Qt.PenStyle.DashLine))
    normal = edge.normalVector()
    normal.setLength(24.0)
    painter.drawLine(QLineF(edge.p1(), normal.p2()))


def _draw_protractor(
    painter: QPainter, edge: QLineF, angle_deg: float, text_color: QColor
) -> None:
    center = edge.pointAt(0.5)
    radius = 52.0
    arc_rect = QRectF(
        center.x() - radius, center.y() - radius, radius * 2.0, radius * 2.0
    )
    painter.setPen(QPen(QColor(16, 185, 129, 160), 1.4, Qt.PenStyle.SolidLine))
    painter.setBrush(QColor(16, 185, 129, 28))
    painter.drawChord(arc_rect, 0, 180 * 16)
    painter.setPen(QPen(QColor(5, 150, 105, 190), 1.5, Qt.PenStyle.SolidLine))
    painter.drawLine(edge)
    painter.setPen(QPen(_alpha(text_color, 180), 1.0))
    painter.drawText(center + QPointF(10.0, -10.0), f"{angle_deg:.0f}°")


def _draw_triangle(painter: QPainter, edge: QLineF) -> None:
    p1 = edge.p1()
    p2 = edge.p2()
    dx = p2.x() - p1.x()
    dy = p2.y() - p1.y()
    length = math.hypot(dx, dy)
    if length <= 1e-6:
        return
    nx = dy / length
    ny = -dx / length
    mid = edge.pointAt(0.5)
    height = 80.0
    p3 = QPointF(mid.x() + nx * height, mid.y() + ny * height)
    painter.setPen(QPen(QColor(99, 102, 241, 170), 1.4, Qt.PenStyle.SolidLine))
    painter.setBrush(QColor(99, 102, 241, 32))
    painter.drawPolygon(QPolygonF([p1, p2, p3]))
    painter.setPen(QPen(QColor(67, 56, 202, 180), 1.7, Qt.PenStyle.SolidLine))
    painter.drawLine(edge)
