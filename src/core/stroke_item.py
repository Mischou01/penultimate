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


def _build_polygon_from_centers(
    centers: list[QPointF], pressures: list[float], base_width: float
) -> tuple[QPainterPath, QPainterPath]:
    """Build (filled polygon path, center line path) from pre-computed center points."""
    n = len(centers)
    if n < 2:
        return QPainterPath(), QPainterPath()

    left_edge: list[QPointF] = []
    right_edge: list[QPointF] = []

    for i in range(n):
        c = centers[i]
        w = max(base_width * pressures[i], 0.4)

        if i == 0:
            dx = centers[1].x() - c.x()
            dy = centers[1].y() - c.y()
        elif i == n - 1:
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

    poly = QPainterPath()
    poly.setFillRule(Qt.FillRule.WindingFill)
    poly.moveTo(left_edge[0])
    for p in left_edge[1:]:
        poly.lineTo(p)
    for p in reversed(right_edge):
        poly.lineTo(p)
    poly.closeSubpath()

    center = QPainterPath()
    center.moveTo(centers[0])
    for p in centers[1:]:
        center.lineTo(p)

    return poly, center


class StrokeItem(QGraphicsItem):
    """Renders a model Stroke as a variable-width filled path.

    The stroke is drawn as a filled polygon formed by two "edges"
    offset perpendicular to the stroke direction, with the offset
    distance controlled by pressure.
    """

    # During live drawing, only the last _TAIL_POINTS raw input points are
    # rebuilt each preview update (constant cost).  Older points are committed
    # to _path as small overlapping segments every _COMMIT_INTERVAL new points.
    _TAIL_POINTS = 80
    _COMMIT_INTERVAL = 50

    def __init__(self, stroke: Stroke, parent: QGraphicsItem | None = None):
        super().__init__(parent)
        self.stroke = stroke
        self._path: QPainterPath | None = None
        self._tail_path: QPainterPath | None = None
        self._center_path: QPainterPath | None = None
        self._rect: QRectF = QRectF()
        self._committed_count: int = 0
        self._rect_expanded_upto: int = 0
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
            self._tail_path = None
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

        if preview and self._line_style == "solid":
            n = len(pts)

            # Rebuild only the live tail (constant cost regardless of stroke length).
            tail_start = max(0, n - self._TAIL_POINTS)
            # Overlap with committed prefix to hide the seam.
            if self._committed_count > 0:
                tail_start = min(tail_start, max(0, self._committed_count - 2))
            tail_pts = pts[tail_start:]
            if len(tail_pts) >= 2:
                tail_centers = [QPointF(p.x, p.y) for p in tail_pts]
                tail_pr = [p.pressure for p in tail_pts]
                self._tail_path, self._center_path = _build_polygon_from_centers(
                    tail_centers, tail_pr, base_w
                )

            # Append a new segment to the committed prefix every _COMMIT_INTERVAL points.
            if n - self._committed_count >= self._COMMIT_INTERVAL:
                new_commit_end = n - self._TAIL_POINTS // 2
                if new_commit_end > self._committed_count + 2:
                    seg_start = max(0, self._committed_count - 2)
                    seg_pts = pts[seg_start:new_commit_end]
                    if len(seg_pts) >= 2:
                        seg_centers = [QPointF(p.x, p.y) for p in seg_pts]
                        seg_pr = [p.pressure for p in seg_pts]
                        seg_poly, _ = _build_polygon_from_centers(seg_centers, seg_pr, base_w)
                        if self._path is None:
                            self._path = QPainterPath()
                        self._path.addPath(seg_poly)
                        self._committed_count = new_commit_end

            # Expand bounding rect incrementally (it only grows during drawing).
            margin = max(base_w, 0.4) / 2.0 + 2.0
            for p in pts[self._rect_expanded_upto:]:
                pt_r = QRectF(p.x - margin, p.y - margin, margin * 2.0, margin * 2.0)
                if self._rect.isNull():
                    self._rect = pt_r
                else:
                    self._rect = self._rect.united(pt_r)
            self._rect_expanded_upto = n
            return

        # Full rebuild: Catmull-Rom smoothing (stroke release, non-solid during drawing).
        self._tail_path = None
        self._committed_count = 0
        self._rect_expanded_upto = 0

        qpts = [QPointF(p.x, p.y) for p in pts]
        raw_pr = [p.pressure for p in pts]

        if preview:
            # Non-solid stroke during drawing: raw points, no interpolation.
            centers: list[QPointF] = qpts
            pressures: list[float] = raw_pr
        else:
            centers = []
            pressures = []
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
            centers.append(qpts[-1])
            pressures.append(raw_pr[-1])

        self._path, self._center_path = _build_polygon_from_centers(centers, pressures, base_w)
        self._rect = self._path.boundingRect().adjusted(-2, -2, 2, 2)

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
        if painter is None or (self._path is None and self._tail_path is None):
            return
        # Suppress Qt's default selection indicator
        if option is not None:
            option.state &= ~QStyle.StateFlag.State_Selected
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self._line_style == "solid":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(self._color))
            if self._tail_path is not None:
                # Live drawing: committed prefix segments + live tail.
                if self._path is not None:
                    painter.drawPath(self._path)
                painter.drawPath(self._tail_path)
            elif self._path is not None:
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

    def translate_by(self, dx: float, dy: float) -> None:
        if abs(dx) < 1e-6 and abs(dy) < 1e-6:
            return
        for point in self.stroke.points:
            point.x += dx
            point.y += dy
        self.update_path()

    def replace_points(self, points: list[QPointF]) -> None:
        """Replace model points. Input points are in SCENE coordinates."""
        if len(points) != len(self.stroke.points):
            return
        for model_point, point in zip(self.stroke.points, points):
            local_pt = self.mapFromScene(point)
            model_point.x = local_pt.x()
            model_point.y = local_pt.y()
        self.update_path()

    def set_color(self, color: str) -> None:
        self.stroke.color = color
        self._color = QColor(color)
        if self.stroke.tool == "highlighter":
            self._color.setAlpha(90)
        self.update()

    # Strokes drawn with the default pen colour (pure black/white) follow the
    # theme; explicitly coloured strokes are left untouched.
    _DEFAULT_INK = {"#000000", "#ffffff"}

    def set_theme_mode(self, dark: bool) -> None:
        base = QColor(self.stroke.color)
        if base.name().lower() in self._DEFAULT_INK:
            base = QColor("#ffffff" if dark else "#000000")
        self._color = base
        if self.stroke.tool == "highlighter":
            self._color.setAlpha(90)
        self.update()
