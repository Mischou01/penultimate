"""Rendering of a single stroke as a QGraphicsItem.

This is the most performance-critical piece.  Each stroke is drawn as
a filled polygon whose width varies with pressure, giving a natural
"calligraphy" feel.  Smoothing is applied via Catmull-Rom splines.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
)
from PyQt6.QtWidgets import QGraphicsItem, QStyle, QStyleOptionGraphicsItem, QWidget

if TYPE_CHECKING:
    from ..model.stroke import Stroke


def _catmull_rom(
    p0: QPointF, p1: QPointF, p2: QPointF, p3: QPointF, t: float
) -> QPointF:
    """Evaluate a Catmull-Rom spline at parameter *t* ∈ [0, 1]."""
    t2 = t * t
    t3 = t2 * t
    x = 0.5 * (
        (2.0 * p1.x())
        + (-p0.x() + p2.x()) * t
        + (2.0 * p0.x() - 5.0 * p1.x() + 4.0 * p2.x() - p3.x()) * t2
        + (-p0.x() + 3.0 * p1.x() - 3.0 * p2.x() + p3.x()) * t3
    )
    y = 0.5 * (
        (2.0 * p1.y())
        + (-p0.y() + p2.y()) * t
        + (2.0 * p0.y() - 5.0 * p1.y() + 4.0 * p2.y() - p3.y()) * t2
        + (-p0.y() + 3.0 * p1.y() - 3.0 * p2.y() + p3.y()) * t3
    )
    return QPointF(x, y)


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


class StrokeItem(QGraphicsItem):
    """Renders a model Stroke as a variable-width filled path.

    The stroke is drawn as a filled polygon formed by two "edges"
    offset perpendicular to the stroke direction, with the offset
    distance controlled by pressure.
    """

    def __init__(self, stroke: Stroke, parent: QGraphicsItem | None = None):
        super().__init__(parent)
        self.stroke = stroke
        self._path: QPainterPath | None = None
        self._center_path: QPainterPath | None = None
        self._rect: QRectF = QRectF()
        self._color = QColor(stroke.color)
        if stroke.tool == "highlighter":
            self._color.setAlpha(90)
        self._line_style = (
            stroke.line_style
            if stroke.line_style in {"solid", "dashed", "dotted"}
            else "solid"
        )
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
        self._rebuild()

    # ── Path construction ────────────────────────────────────────────

    def _rebuild(self, *, preview: bool = False) -> None:
        """Rebuild the QPainterPath from the stroke's point list."""
        pts = self.stroke.points
        if len(pts) < 2:
            self._path = None
            self._center_path = None
            self._rect = QRectF()
            return

        base_w = self.stroke.base_width

        if self.stroke.shape in {"line", "rectangle", "ellipse", "triangle"}:
            center_path = QPainterPath()
            if self.stroke.shape == "line":
                p0 = QPointF(pts[0].x, pts[0].y)
                p1 = QPointF(pts[-1].x, pts[-1].y)
                center_path.moveTo(p0)
                center_path.lineTo(p1)
            elif self.stroke.shape in {"triangle", "rectangle", "ellipse"}:
                p0 = QPointF(pts[0].x, pts[0].y)
                center_path.moveTo(p0)
                for point in pts[1:]:
                    center_path.lineTo(QPointF(point.x, point.y))
                center_path.closeSubpath()

            self._center_path = center_path

            avg_pressure = sum(p.pressure for p in pts) / len(pts) if pts else 1.0
            shape_width = max(base_w * avg_pressure, 0.4)

            stroker = QPainterPathStroker()
            stroker.setWidth(shape_width)
            stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
            stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            self._path = stroker.createStroke(center_path)
            self._rect = self._path.boundingRect().adjusted(-2, -2, 2, 2)
            return

        # Build smoothed center-line + pressures via Catmull-Rom
        centers: list[QPointF] = []
        pressures: list[float] = []

        qpts = [QPointF(p.x, p.y) for p in pts]
        raw_pr = [p.pressure for p in pts]

        # Preview updates favor responsiveness; final rebuild keeps full quality.
        if preview:
            subdiv = 2 if len(pts) < 140 else 1
        else:
            subdiv = 4 if len(pts) < 500 else 2

        for i in range(len(qpts) - 1):
            p0 = qpts[max(i - 1, 0)]
            p1 = qpts[i]
            p2 = qpts[min(i + 1, len(qpts) - 1)]
            p3 = qpts[min(i + 2, len(qpts) - 1)]
            pr1 = raw_pr[i]
            pr2 = raw_pr[min(i + 1, len(raw_pr) - 1)]
            for s in range(subdiv):
                t = s / subdiv
                centers.append(_catmull_rom(p0, p1, p2, p3, t))
                pressures.append(_lerp(pr1, pr2, t))
        # Append last point
        centers.append(qpts[-1])
        pressures.append(raw_pr[-1])

        # Build left/right edge polygons
        left_edge: list[QPointF] = []
        right_edge: list[QPointF] = []

        for i in range(len(centers)):
            c = centers[i]
            w = max(base_w * pressures[i], 0.4)  # minimum visible width

            # Compute tangent direction
            if i == 0:
                dx = centers[1].x() - c.x()
                dy = centers[1].y() - c.y()
            elif i == len(centers) - 1:
                dx = c.x() - centers[-2].x()
                dy = c.y() - centers[-2].y()
            else:
                dx = centers[i + 1].x() - centers[i - 1].x()
                dy = centers[i + 1].y() - centers[i - 1].y()

            length = math.hypot(dx, dy)
            if length < 1e-6:
                nx, ny = 0.0, 1.0
            else:
                nx, ny = -dy / length, dx / length

            half = w / 2.0
            left_edge.append(QPointF(c.x() + nx * half, c.y() + ny * half))
            right_edge.append(QPointF(c.x() - nx * half, c.y() - ny * half))

        # Combine into a closed polygon path
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.WindingFill)
        path.moveTo(left_edge[0])
        for p in left_edge[1:]:
            path.lineTo(p)
        for p in reversed(right_edge):
            path.lineTo(p)
        path.closeSubpath()

        self._path = path

        center_path = QPainterPath()
        center_path.moveTo(centers[0])
        for p in centers[1:]:
            center_path.lineTo(p)
        self._center_path = center_path

        self._rect = path.boundingRect().adjusted(-2, -2, 2, 2)

    def update_path(self, *, preview: bool = False) -> None:
        """Call after mutating ``self.stroke.points`` to refresh visuals."""
        self.prepareGeometryChange()
        self._rebuild(preview=preview)
        self.update()

    # ── QGraphicsItem interface ──────────────────────────────────────

    def boundingRect(self) -> QRectF:
        return self._rect

    def shape(self) -> QPainterPath:
        if self._path is None:
            return QPainterPath()
        if self._line_style == "solid":
            return self._path
        center = self._center_path
        if center is None:
            return self._path
        stroker = QPainterPathStroker()
        stroker.setWidth(max(self.stroke.base_width, 1.0) + 4.0)
        stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
        stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        return stroker.createStroke(center)

    def paint(
        self,
        painter: QPainter | None,
        option: QStyleOptionGraphicsItem | None,
        widget: QWidget | None = None,
    ) -> None:
        if painter is None or self._path is None:
            return
        # Suppress Qt's default selection indicator
        if option is not None:
            option.state &= ~QStyle.StateFlag.State_Selected
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self._line_style == "solid":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(self._color))
            painter.drawPath(self._path)
        else:
            center = self._center_path
            if center is None:
                return

            pts = self.stroke.points
            avg_pressure = sum(p.pressure for p in pts) / len(pts) if pts else 1.0
            shape_width = max(self.stroke.base_width * avg_pressure, 0.4)

            pen = QPen(self._color, shape_width)
            if self._line_style == "dashed":
                pen.setStyle(Qt.PenStyle.DashLine)
                pen.setDashPattern([6.0, 4.0])
            else:
                pen.setStyle(Qt.PenStyle.DotLine)
                pen.setDashPattern([1.2, 3.2])
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(center)

        # Selection highlight
        if self.isSelected():
            scene = self.scene()
            sel_color = QColor(0, 120, 215, 220)
            if scene is not None:
                scene_obj: Any = scene
                sel_color = QColor(
                    getattr(scene_obj, "selection_outline_color", sel_color)
                )
            sel_pen = QPen(sel_color, 1.4, Qt.PenStyle.DashLine)
            painter.setPen(sel_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(self._rect)

    def translate_by(self, dx: float, dy: float) -> None:
        if abs(dx) < 1e-6 and abs(dy) < 1e-6:
            return
        for point in self.stroke.points:
            point.x += dx
            point.y += dy
        self.update_path()

    def replace_points(self, points: list[QPointF]) -> None:
        if len(points) != len(self.stroke.points):
            return
        for model_point, point in zip(self.stroke.points, points):
            model_point.x = point.x()
            model_point.y = point.y()
        self.update_path()

    def set_color(self, color: str) -> None:
        self.stroke.color = color
        self._color = QColor(color)
        if self.stroke.tool == "highlighter":
            self._color.setAlpha(90)
        self.update()
