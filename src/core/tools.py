"""Canvas tools — Pen, Eraser, Lasso Select.

Each tool is a strategy object that receives input events forwarded
from the CanvasView and manipulates the CanvasScene accordingly.
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from enum import Enum, auto
from typing import Any, TYPE_CHECKING, TypeAlias

from PyQt6.QtCore import QPointF, QRectF, QTimer, Qt
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen, QTransform
from PyQt6.QtWidgets import (
    QGraphicsItem,
    QGraphicsSceneMouseEvent,
    QGraphicsPathItem,
    QStyleOptionGraphicsItem,
    QWidget,
)

from .media_item_graphics import MediaGraphicsItem
from .text_box_item import TextBoxItem
from ..model.stroke import Point, Stroke
from .stroke_item import StrokeItem

if TYPE_CHECKING:
    from .canvas_scene import CanvasScene


KeyboardModifiers: TypeAlias = Qt.KeyboardModifier


class ToolType(Enum):
    PEN = auto()
    HIGHLIGHTER = auto()
    ERASER = auto()
    SELECT = auto()
    TEXT = auto()


# ─── Base class ──────────────────────────────────────────────────────


class CanvasTool(ABC):
    """Abstract base for all canvas tools."""

    tool_type: ToolType

    def __init__(self, scene: CanvasScene):
        self.scene = scene

    def deactivate(self) -> None:
        return

    def get_cursor(self) -> QCursor | Qt.CursorShape | None:
        return None

    @abstractmethod
    def on_press(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None: ...

    @abstractmethod
    def on_move(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None: ...

    @abstractmethod
    def on_release(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None: ...


# ─── Pen Tool ────────────────────────────────────────────────────────


class PenTool(CanvasTool):
    tool_type = ToolType.PEN
    _HOLD_RECOGNITION_SECONDS = 0.45
    _HOLD_RECOGNITION_MSEC = 450

    def __init__(
        self,
        scene: CanvasScene,
        color: str = "#000000",
        width: float = 2.5,
        tool_name: str = "pen",
        line_style: str = "solid",
        shape_recognition_mode: str = "auto",
        stabilization_strength: float = 0.2,
        pressure_smoothing_strength: float = 0.2,
    ):
        super().__init__(scene)
        self.color = color
        self.width = width
        self.tool_name = tool_name
        self.line_style = (
            line_style if line_style in {"solid", "dashed", "dotted"} else "solid"
        )
        self.shape_recognition_mode = (
            shape_recognition_mode
            if shape_recognition_mode in {"off", "shift", "auto"}
            else "auto"
        )
        self._current_stroke: Stroke | None = None
        self._current_item: StrokeItem | None = None
        self._shape_recognition_active = False
        self._last_input_pos: QPointF | None = None
        self._ruler_snap_active = False
        self._stabilization_strength = self._clamp_smoothing_strength(
            stabilization_strength
        )
        self._pressure_smoothing_strength = self._clamp_smoothing_strength(
            pressure_smoothing_strength
        )
        self._smoothed_pos: QPointF | None = None
        self._smoothed_pressure: float | None = None
        self._min_move_distance = max(2.5, self.width * 0.14)
        self._live_update_distance_threshold = max(1.2, self.width * 0.3)
        self._live_update_threshold_growth_points = 120.0
        self._live_update_threshold_max_scale = 5.0
        self._live_update_distance_accum = 0.0
        self._hold_shape_points: list[Point] | None = None
        self._hold_shape_center: QPointF | None = None
        self._hold_reference_vector: QPointF | None = None
        self._hold_initial_pos: QPointF | None = None
        self._hold_shape_recognized = False
        self._hold_shape_disabled = False
        self._hold_timer = QTimer()
        self._hold_timer.setSingleShot(True)
        self._hold_timer.timeout.connect(self._on_hold_recognition_timeout)

    def deactivate(self) -> None:
        self._clear_hold_state()

    def get_cursor(self) -> QCursor | Qt.CursorShape | None:
        size = max(2, min(int(self.width), 16))
        pix = QPainterPath()
        # draw on pixmap
        from PyQt6.QtGui import QPixmap, QCursor

        pm = QPixmap(size + 2, size + 2)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self.color))
        painter.drawEllipse(1, 1, size, size)
        painter.end()
        return QCursor(pm, (size + 2) // 2, (size + 2) // 2)

    def _clear_hold_state(self) -> None:
        self._hold_timer.stop()
        self._hold_shape_points = None
        self._hold_shape_center = None
        self._hold_reference_vector = None
        self._hold_initial_pos = None
        self._hold_shape_recognized = False
        self._hold_shape_disabled = False

    def _arm_hold_timer(self) -> None:
        if (
            self._shape_recognition_active
            and not self._hold_shape_recognized
            and not self._hold_shape_disabled
        ):
            self._hold_timer.start(self._HOLD_RECOGNITION_MSEC)
        else:
            self._hold_timer.stop()

    def _stop_hold_timer(self) -> None:
        self._hold_timer.stop()

    def _disable_hold_shape_for_stroke(self) -> None:
        self._hold_shape_disabled = True
        self._hold_timer.stop()

    def _ensure_scene_rect_for_point(self, pos: QPointF) -> None:
        ensure = getattr(self.scene, "ensure_scene_rect_covers_point", None)
        if callable(ensure):
            ensure(pos)

    @staticmethod
    def _points_close(a: QPointF, b: QPointF, eps: float = 0.4) -> bool:
        return math.hypot(a.x() - b.x(), a.y() - b.y()) <= eps

    @staticmethod
    def _distance(a: QPointF, b: QPointF) -> float:
        return math.hypot(a.x() - b.x(), a.y() - b.y())

    @staticmethod
    def _clamp_smoothing_strength(value: float) -> float:
        return max(0.0, min(float(value), 0.85))

    @staticmethod
    def _clamp_pressure(pressure: float) -> float:
        return max(0.0, min(float(pressure), 1.0))

    def _effective_stabilization_strength(self, distance: float) -> float:
        base = self._stabilization_strength
        if base <= 1e-6:
            return 0.0
        bonus_ratio = max(0.0, min(1.0, 1.0 - (distance / 6.0)))
        return self._clamp_smoothing_strength(base + 0.18 * bonus_ratio)

    def _smooth_position(self, pos: QPointF) -> QPointF:
        prev = self._smoothed_pos
        if prev is None:
            self._smoothed_pos = QPointF(pos)
            return QPointF(pos)
        distance = self._distance(prev, pos)
        strength = self._effective_stabilization_strength(distance)
        if strength <= 1e-6:
            self._smoothed_pos = QPointF(pos)
            return QPointF(pos)
        alpha = 1.0 - strength
        smoothed = QPointF(
            prev.x() + (pos.x() - prev.x()) * alpha,
            prev.y() + (pos.y() - prev.y()) * alpha,
        )
        self._smoothed_pos = smoothed
        return smoothed

    def _smooth_pressure(self, pressure: float) -> float:
        clamped = self._clamp_pressure(pressure)
        prev = self._smoothed_pressure
        strength = self._pressure_smoothing_strength
        if prev is None or strength <= 1e-6:
            self._smoothed_pressure = clamped
            return clamped
        alpha = 1.0 - strength
        smoothed = prev + (clamped - prev) * alpha
        self._smoothed_pressure = smoothed
        return smoothed

    def _record_live_distance(self, start: QPointF, end: QPointF) -> None:
        item = self._current_item
        stroke = self._current_stroke
        if item is None or stroke is None:
            return
        self._live_update_distance_accum += self._distance(start, end)

        threshold = self._live_update_distance_threshold_for_stroke(len(stroke.points))
        if self._live_update_distance_accum >= threshold:
            item.update_path(preview=True)
            self._live_update_distance_accum -= threshold

    def _live_update_distance_threshold_for_stroke(self, point_count: int) -> float:
        if point_count <= 24:
            return self._live_update_distance_threshold
        growth = (point_count - 24) / self._live_update_threshold_growth_points
        scale = 1.0 + min(max(growth, 0.0), self._live_update_threshold_max_scale)
        return self._live_update_distance_threshold * scale

    def _append_point(self, pos: QPointF, pressure: float) -> None:
        if self._current_stroke is None:
            return
        points = self._current_stroke.points
        if points:
            last = QPointF(points[-1].x, points[-1].y)
            if self._points_close(last, pos):
                points[-1].pressure = pressure
                return
        self._current_stroke.add_point(pos.x(), pos.y(), pressure)

    @staticmethod
    def _point_center(points: list[Point]) -> QPointF:
        if not points:
            return QPointF(0.0, 0.0)
        sx = sum(point.x for point in points)
        sy = sum(point.y for point in points)
        count = float(len(points))
        return QPointF(sx / count, sy / count)

    @staticmethod
    def _copy_points(points: list[Point]) -> list[Point]:
        return [
            Point(point.x, point.y, point.pressure, point.timestamp) for point in points
        ]

    @staticmethod
    def _simplify_points_for_recognition(points: list[Point]) -> list[Point]:
        if len(points) <= 3:
            return points

        min_step = 1.6
        deduped: list[Point] = [points[0]]
        for point in points[1:]:
            last = deduped[-1]
            if math.hypot(point.x - last.x, point.y - last.y) >= min_step:
                deduped.append(point)
            else:
                deduped[-1] = point

        if len(deduped) <= 3:
            return deduped

        max_samples = 128
        if len(deduped) <= max_samples:
            return deduped

        stride = max(1, math.ceil(len(deduped) / max_samples))
        sampled = [deduped[0]]
        for idx in range(stride, len(deduped) - 1, stride):
            sampled.append(deduped[idx])
        sampled.append(deduped[-1])
        return sampled

    @staticmethod
    def _smooth_points_for_recognition(points: list[Point]) -> list[Point]:
        point_count = len(points)
        if point_count < 5:
            return points
        if point_count <= 8:
            return points

        side_weight = 0.25
        if point_count <= 20:
            side_weight = 0.2
        center_weight = 1.0 - (2.0 * side_weight)

        smoothed = [points[0]]
        for idx in range(1, point_count - 1):
            prev = points[idx - 1]
            cur = points[idx]
            nxt = points[idx + 1]
            smoothed.append(
                Point(
                    prev.x * side_weight + cur.x * center_weight + nxt.x * side_weight,
                    prev.y * side_weight + cur.y * center_weight + nxt.y * side_weight,
                    cur.pressure,
                    cur.timestamp,
                )
            )
        smoothed.append(points[-1])
        return smoothed

    @staticmethod
    def _trim_trailing_hook_for_recognition(points: list[Point]) -> list[Point]:
        if len(points) < 10:
            return points

        xs = [point.x for point in points]
        ys = [point.y for point in points]
        diagonal = math.hypot(max(xs) - min(xs), max(ys) - min(ys))
        if diagonal <= 1e-6:
            return points

        start = points[0]
        end = points[-1]
        end_to_start = math.hypot(end.x - start.x, end.y - start.y)
        window = max(6, min(len(points) // 5, 20))
        scan_start = len(points) - window - 1

        best_idx = -1
        best_dist = float("inf")
        for idx in range(scan_start, len(points) - 1):
            point = points[idx]
            dist = math.hypot(point.x - start.x, point.y - start.y)
            if dist < best_dist:
                best_dist = dist
                best_idx = idx

        if best_idx <= 0:
            return points

        hook_path_len = 0.0
        for idx in range(best_idx + 1, len(points)):
            a = points[idx - 1]
            b = points[idx]
            hook_path_len += math.hypot(b.x - a.x, b.y - a.y)

        close_threshold = max(15.0, diagonal * 0.22)
        hook_len_threshold = max(20.0, diagonal * 0.26)
        if (
            best_dist <= close_threshold
            and end_to_start > best_dist * 1.2
            and hook_path_len <= hook_len_threshold
        ):
            return points[: best_idx + 1]

        return points

    def _preprocess_points_for_recognition(self, points: list[Point]) -> list[Point]:
        prepped = self._simplify_points_for_recognition(points)
        if len(prepped) < 3:
            return prepped
        prepped = self._trim_trailing_hook_for_recognition(prepped)
        prepped = self._smooth_points_for_recognition(prepped)
        return prepped

    @staticmethod
    def _rdp_simplify(points: list[Point], epsilon: float) -> list[Point]:
        if len(points) <= 2:
            return points

        def distance_to_segment(point: Point, start: Point, end: Point) -> float:
            dx = end.x - start.x
            dy = end.y - start.y
            denom = dx * dx + dy * dy
            if denom <= 1e-12:
                return math.hypot(point.x - start.x, point.y - start.y)
            t = ((point.x - start.x) * dx + (point.y - start.y) * dy) / denom
            t = max(0.0, min(1.0, t))
            proj_x = start.x + dx * t
            proj_y = start.y + dy * t
            return math.hypot(point.x - proj_x, point.y - proj_y)

        max_dist = 0.0
        max_idx = -1
        for idx in range(1, len(points) - 1):
            dist = distance_to_segment(points[idx], points[0], points[-1])
            if dist > max_dist:
                max_dist = dist
                max_idx = idx

        if max_idx <= 0 or max_dist <= epsilon:
            return [points[0], points[-1]]

        left = PenTool._rdp_simplify(points[: max_idx + 1], epsilon)
        right = PenTool._rdp_simplify(points[max_idx:], epsilon)
        return left[:-1] + right

    @staticmethod
    def _total_abs_turn(points: list[Point], *, closed: bool) -> float:
        if len(points) < 3:
            return 0.0

        vectors: list[tuple[float, float]] = []
        for idx in range(1, len(points)):
            dx = points[idx].x - points[idx - 1].x
            dy = points[idx].y - points[idx - 1].y
            if math.hypot(dx, dy) > 1e-6:
                vectors.append((dx, dy))
        if closed:
            dx = points[0].x - points[-1].x
            dy = points[0].y - points[-1].y
            if math.hypot(dx, dy) > 1e-6:
                vectors.append((dx, dy))

        if len(vectors) < 2:
            return 0.0

        total = 0.0
        count = len(vectors)
        limit = count if closed else count - 1
        for idx in range(limit):
            v1x, v1y = vectors[idx]
            v2x, v2y = vectors[(idx + 1) % count]
            cross = v1x * v2y - v1y * v2x
            dot = v1x * v2x + v1y * v2y
            total += abs(math.atan2(cross, dot))
        return total

    @staticmethod
    def _transform_shape_points(
        points: list[Point],
        center: QPointF,
        from_vector: QPointF,
        to_vector: QPointF,
    ) -> list[Point]:
        from_len = math.hypot(from_vector.x(), from_vector.y())
        to_len = math.hypot(to_vector.x(), to_vector.y())
        if from_len <= 1e-6 or to_len <= 1e-6:
            return PenTool._copy_points(points)

        scale = max(0.15, min(to_len / from_len, 12.0))
        from_angle = math.atan2(from_vector.y(), from_vector.x())
        to_angle = math.atan2(to_vector.y(), to_vector.x())
        angle = to_angle - from_angle
        c = math.cos(angle)
        s = math.sin(angle)

        transformed: list[Point] = []
        cx = center.x()
        cy = center.y()
        for point in points:
            dx = (point.x - cx) * scale
            dy = (point.y - cy) * scale
            transformed.append(
                Point(
                    cx + (dx * c - dy * s),
                    cy + (dx * s + dy * c),
                    point.pressure,
                    point.timestamp,
                )
            )
        return transformed

    def _update_hold_shape_adjustment(self, pos: QPointF) -> bool:
        if (
            self._current_stroke is None
            or self._current_item is None
            or not self._hold_shape_recognized
            or self._hold_shape_points is None
            or self._hold_shape_center is None
            or self._hold_reference_vector is None
        ):
            return False
        to_vector = QPointF(
            pos.x() - self._hold_shape_center.x(),
            pos.y() - self._hold_shape_center.y(),
        )
        if getattr(self, "_hold_initial_pos", None) is not None:
            dist = math.hypot(
                pos.x() - self._hold_initial_pos.x(),
                pos.y() - self._hold_initial_pos.y(),
            )
            if dist < 12.0:
                to_vector = self._hold_reference_vector

        transformed = self._transform_shape_points(
            self._hold_shape_points,
            self._hold_shape_center,
            self._hold_reference_vector,
            to_vector,
        )
        clamp_point = getattr(self.scene, "clamp_point_to_page_bounds", None)
        if callable(clamp_point):
            clamped_points: list[Point] = []
            for point in transformed:
                clamped = clamp_point(QPointF(point.x, point.y))
                clamped_points.append(
                    Point(
                        clamped.x(),
                        clamped.y(),
                        point.pressure,
                        point.timestamp,
                    )
                )
            transformed = clamped_points
        self._current_stroke.points = transformed
        self._current_item.update_path()
        return True

    def _apply_recognized_shape(self, pos: QPointF) -> bool:
        if (
            self._current_stroke is None
            or self._current_item is None
            or not self._shape_recognition_active
            or self._hold_shape_recognized
            or self._hold_shape_disabled
        ):
            return False

        recognized = self._recognized_shape_for_tool(
            self._recognize_shape(self._current_stroke)
        )
        if recognized is None:
            return False

        shape, points = recognized
        if not points:
            return False

        center = self._point_center(points)
        reference_vector = QPointF(pos.x() - center.x(), pos.y() - center.y())
        if math.hypot(reference_vector.x(), reference_vector.y()) <= 1e-3:
            reference_vector = QPointF(1.0, 0.0)

        self._current_stroke.shape = shape
        self._current_stroke.points = self._copy_points(points)
        self._hold_shape_points = self._copy_points(points)
        self._hold_shape_center = center
        self._hold_reference_vector = reference_vector
        self._hold_initial_pos = pos
        self._hold_shape_recognized = True
        self._hold_timer.stop()
        self._current_item.update_path()
        return True

    def _on_hold_recognition_timeout(self) -> None:
        if (
            self._current_stroke is None
            or self._current_item is None
            or self._last_input_pos is None
            or not self._shape_recognition_active
        ):
            return
        self._apply_recognized_shape(self._last_input_pos)

    def _reset_input_state(self) -> None:
        self._current_stroke = None
        self._current_item = None
        self._shape_recognition_active = False
        self._last_input_pos = None
        self._ruler_snap_active = False
        self._smoothed_pos = None
        self._smoothed_pressure = None
        self._live_update_distance_accum = 0.0
        self._clear_hold_state()

    @staticmethod
    def _shift_active(modifiers: KeyboardModifiers) -> bool:
        return bool(modifiers & Qt.KeyboardModifier.ShiftModifier)  # type: ignore[operator]

    def _should_enable_recognition(self, modifiers: KeyboardModifiers) -> bool:
        if self.shape_recognition_mode == "off":
            return False
        if self.shape_recognition_mode == "auto":
            return True
        return self._shift_active(modifiers)

    def _recognized_shape_for_tool(
        self, recognized: tuple[str, list[Point]] | None
    ) -> tuple[str, list[Point]] | None:
        if recognized is None:
            return None
        if self.tool_name == "highlighter" and recognized[0] != "line":
            return None
        return recognized

    def on_press(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        if self.scene.current_page is None:
            self._reset_input_state()
            return
        half_width = max(self.width * 0.5, 0.5)
        if not self.scene.is_inside_page_bounds(pos, margin=half_width):
            self._reset_input_state()
            return
        self._current_stroke = Stroke(
            color=self.color,
            base_width=self.width,
            tool=self.tool_name,
            line_style=self.line_style,
        )
        self._clear_hold_state()
        self._shape_recognition_active = self._should_enable_recognition(modifiers)
        snapped_start = self.scene.snap_point_to_ruler_edge(pos)
        if snapped_start is not None:
            self._ruler_snap_active = True
            pos = snapped_start
        else:
            self._ruler_snap_active = False
        pressure = self._smooth_pressure(pressure)
        pos = self._smooth_position(pos)
        self._ensure_scene_rect_for_point(pos)
        self._append_point(pos, pressure)
        self._last_input_pos = pos
        self._live_update_distance_accum = 0.0
        self._current_item = StrokeItem(self._current_stroke)
        self.scene.addItem(self._current_item)
        self._arm_hold_timer()

    def on_move(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        if self._current_stroke is None or self._last_input_pos is None:
            return
        self._shape_recognition_active = self._should_enable_recognition(modifiers)
        if not self._shape_recognition_active and not self._hold_shape_recognized:
            self._disable_hold_shape_for_stroke()
        if self._ruler_snap_active:
            projected = self.scene.project_point_to_ruler_edge(pos)
            if projected is not None:
                pos = projected
        pos = self._smooth_position(pos)
        pressure = self._smooth_pressure(pressure)
        if self._distance(self._last_input_pos, pos) < self._min_move_distance:
            if self._hold_shape_recognized:
                self._update_hold_shape_adjustment(pos)
            return
        if self._hold_shape_recognized:
            self._last_input_pos = pos
            self._update_hold_shape_adjustment(pos)
            return
        self._arm_hold_timer()
        self._ensure_scene_rect_for_point(pos)
        half_width = max(self.width * 0.5, 0.5)
        clipped = self.scene.clip_segment_to_page_bounds(
            self._last_input_pos, pos, margin=half_width
        )
        self._last_input_pos = pos
        if clipped is None:
            return
        clipped_start, clipped_end = clipped
        self._append_point(clipped_start, pressure)
        self._append_point(clipped_end, pressure)
        self._record_live_distance(clipped_start, clipped_end)

    def on_release(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        if self._current_stroke is None:
            return

        self._shape_recognition_active = self._should_enable_recognition(modifiers)
        if not self._shape_recognition_active and not self._hold_shape_recognized:
            self._disable_hold_shape_for_stroke()
        else:
            self._stop_hold_timer()

        if self._ruler_snap_active:
            projected = self.scene.project_point_to_ruler_edge(pos)
            if projected is not None:
                pos = projected
        pos = self._smooth_position(pos)
        pressure = self._smooth_pressure(pressure)
        self._ensure_scene_rect_for_point(pos)

        if self._last_input_pos is not None:
            half_width = max(self.width * 0.5, 0.5)
            clipped = self.scene.clip_segment_to_page_bounds(
                self._last_input_pos, pos, margin=half_width
            )
            if clipped is not None:
                clipped_start, clipped_end = clipped
                self._append_point(clipped_start, pressure)
                self._append_point(clipped_end, pressure)
        if self._hold_shape_recognized:
            self._update_hold_shape_adjustment(pos)
        else:
            self._current_stroke.shape = None

        item = self._current_item
        if item is None:
            self._reset_input_state()
            return

        item.update_path()

        page = self.scene.current_page
        if page is not None and not self._current_stroke.is_empty():
            from .media_item_graphics import MediaGraphicsItem

            stroke_rect = item.sceneBoundingRect()
            best_media = None
            max_area = 0.0
            scene_items = getattr(self.scene, "items", None)
            if callable(scene_items):
                for media_item in scene_items(stroke_rect):
                    if isinstance(media_item, MediaGraphicsItem):
                        intersect = media_item.sceneBoundingRect().intersected(
                            stroke_rect
                        )
                        area = intersect.width() * intersect.height()
                        if area > max_area:
                            max_area = area
                            best_media = media_item

            stroke_area = stroke_rect.width() * stroke_rect.height()
            if best_media is not None and max_area > stroke_area * 0.5:
                for pt in self._current_stroke.points:
                    local_pt = best_media.mapFromScene(QPointF(pt.x, pt.y))
                    pt.x = local_pt.x()
                    pt.y = local_pt.y()
                self._current_stroke.parent_uid = best_media.media_item.uid
                item.setParentItem(best_media)
                item.update_path()

            page.strokes.append(self._current_stroke)
            self.scene.push_undo("stroke", item)
        else:
            self.scene.removeItem(item)

        self._reset_input_state()

    def _recognize_shape(self, stroke: Stroke) -> tuple[str, list[Point]] | None:
        raw_points = stroke.points
        if len(raw_points) < 3:
            return None

        dense_points = self._preprocess_points_for_recognition(raw_points)
        if len(dense_points) < 3:
            return None

        start = dense_points[0]
        end = dense_points[-1]
        raw_start = raw_points[0]
        raw_end = raw_points[-1]
        chord = math.hypot(end.x - start.x, end.y - start.y)
        path_len = 0.0
        for i in range(1, len(dense_points)):
            dx = dense_points[i].x - dense_points[i - 1].x
            dy = dense_points[i].y - dense_points[i - 1].y
            path_len += math.hypot(dx, dy)

        xs = [p.x for p in dense_points]
        ys = [p.y for p in dense_points]
        x_min, x_max = min(xs), max(xs)
        y_min, y_max = min(ys), max(ys)
        w = x_max - x_min
        h = y_max - y_min
        diagonal = math.hypot(w, h)
        if diagonal < 8.0:
            return None

        close_dist = math.hypot(end.x - start.x, end.y - start.y)
        close_threshold = max(17.0, diagonal * 0.24)
        is_closed = close_dist <= close_threshold
        if not is_closed and chord > 1e-6:
            line_ratio = path_len / chord
            if line_ratio >= 2.0 and close_dist <= max(28.0, diagonal * 0.32):
                is_closed = True

        avg_pressure = sum(p.pressure for p in raw_points) / len(raw_points)
        t0 = raw_points[0].timestamp
        t1 = raw_points[-1].timestamp

        def wrap_distance(a: int, b: int, size: int) -> int:
            d = abs(a - b)
            return min(d, size - d)

        def resample_closed_path(
            poly_points: list[Point], sample_count: int
        ) -> list[tuple[float, float]]:
            if len(poly_points) < 3 or sample_count < 3:
                return []

            vertices = [(point.x, point.y) for point in poly_points]
            if (
                len(vertices) >= 2
                and math.hypot(
                    vertices[0][0] - vertices[-1][0],
                    vertices[0][1] - vertices[-1][1],
                )
                <= 1e-6
            ):
                vertices = vertices[:-1]
            if len(vertices) < 3:
                return []

            segment_lengths: list[float] = []
            cumulative = [0.0]
            for idx in range(len(vertices)):
                x0, y0 = vertices[idx]
                x1, y1 = vertices[(idx + 1) % len(vertices)]
                length = math.hypot(x1 - x0, y1 - y0)
                segment_lengths.append(length)
                cumulative.append(cumulative[-1] + length)
            total_length = cumulative[-1]
            if total_length <= 1e-6:
                return []

            step = total_length / sample_count
            samples: list[tuple[float, float]] = []
            seg_idx = 0
            for k in range(sample_count):
                target = k * step
                while (
                    seg_idx < len(segment_lengths) - 1
                    and cumulative[seg_idx + 1] < target
                ):
                    seg_idx += 1
                seg_len = segment_lengths[seg_idx]
                start_d = cumulative[seg_idx]
                ratio = 0.0 if seg_len <= 1e-12 else (target - start_d) / seg_len
                x0, y0 = vertices[seg_idx]
                x1, y1 = vertices[(seg_idx + 1) % len(vertices)]
                samples.append((x0 + (x1 - x0) * ratio, y0 + (y1 - y0) * ratio))
            return samples

        def circular_smooth(values: list[float], window: int) -> list[float]:
            if not values:
                return []
            radius = max(0, window // 2)
            if radius == 0:
                return values[:]
            size = len(values)
            out: list[float] = []
            for idx in range(size):
                total = 0.0
                count = 0
                for off in range(-radius, radius + 1):
                    total += values[(idx + off) % size]
                    count += 1
                out.append(total / count)
            return out

        def strong_peak_indices(values: list[float]) -> list[int]:
            size = len(values)
            if size < 3:
                return []
            mean_value = sum(values) / size
            std_value = math.sqrt(
                sum((value - mean_value) ** 2 for value in values) / size
            )
            lookaround = max(3, size // 12)
            min_sep = max(6, size // 7)
            prominence_threshold = max(mean_value * 0.08, std_value * 0.8)

            candidates: list[tuple[float, int]] = []
            for idx in range(size):
                prev_v = values[(idx - 1) % size]
                curr_v = values[idx]
                next_v = values[(idx + 1) % size]
                if not (curr_v > prev_v and curr_v >= next_v):
                    continue

                left_min = min(
                    values[(idx - off) % size] for off in range(1, lookaround + 1)
                )
                right_min = min(
                    values[(idx + off) % size] for off in range(1, lookaround + 1)
                )
                prominence = curr_v - max(left_min, right_min)
                if prominence >= prominence_threshold:
                    candidates.append((prominence, idx))

            candidates.sort(reverse=True)
            selected: list[int] = []
            for _, idx in candidates:
                if all(wrap_distance(idx, prev, size) >= min_sep for prev in selected):
                    selected.append(idx)
            selected.sort()
            return selected

        def build_closed_shape_points(
            vertices: list[tuple[float, float]],
        ) -> list[Point]:
            if not vertices:
                return []
            out: list[Point] = []
            count = len(vertices)
            duration = t1 - t0
            for idx, (x, y) in enumerate(vertices):
                out.append(Point(x, y, avg_pressure, t0 + duration * (idx / count)))
            first_x, first_y = vertices[0]
            out.append(Point(first_x, first_y, avg_pressure, t1))
            return out

        closed_path_len = path_len + close_dist

        if not is_closed and chord > 1e-6:
            line_ratio = path_len / chord if chord > 0 else float("inf")
            if line_ratio <= 1.08 and path_len >= 24.0:
                max_dev = 0.0
                for p in dense_points:
                    max_dev = max(max_dev, self._distance_to_line(p, start, end))
                if max_dev <= max(3.2, diagonal * 0.04):
                    return (
                        "line",
                        [
                            Point(
                                raw_start.x,
                                raw_start.y,
                                raw_start.pressure,
                                raw_start.timestamp,
                            ),
                            Point(
                                raw_end.x,
                                raw_end.y,
                                raw_end.pressure,
                                raw_end.timestamp,
                            ),
                        ],
                    )
            return None

        if w < 12.0 or h < 12.0:
            return None

        closed_points = (
            dense_points[:-1]
            if len(dense_points) >= 4 and close_dist <= max(12.0, diagonal * 0.08)
            else dense_points
        )
        if len(closed_points) < 4:
            return None

        axis_bbox_perimeter = 2.0 * (w + h)
        if axis_bbox_perimeter <= 1e-6:
            return None
        if closed_path_len / axis_bbox_perimeter > 2.75:
            return None

        turn_complexity = self._total_abs_turn(closed_points, closed=True) / (
            2.0 * math.pi
        )

        resampled_world = resample_closed_path(closed_points, 64)
        if len(resampled_world) != 64:
            return None

        center_x = sum(x for x, _ in resampled_world) / len(resampled_world)
        center_y = sum(y for _, y in resampled_world) / len(resampled_world)

        cov_xx = 0.0
        cov_xy = 0.0
        cov_yy = 0.0
        for x, y in resampled_world:
            dx = x - center_x
            dy = y - center_y
            cov_xx += dx * dx
            cov_xy += dx * dy
            cov_yy += dy * dy
        inv_n = 1.0 / len(resampled_world)
        cov_xx *= inv_n
        cov_xy *= inv_n
        cov_yy *= inv_n

        trace = cov_xx + cov_yy
        det = cov_xx * cov_yy - cov_xy * cov_xy
        discr = max(0.0, 0.25 * trace * trace - det)
        eig1 = 0.5 * trace + math.sqrt(discr)

        if abs(cov_xy) > 1e-9:
            ux = eig1 - cov_yy
            uy = cov_xy
        elif cov_xx >= cov_yy:
            ux, uy = 1.0, 0.0
        else:
            ux, uy = 0.0, 1.0
        norm_u = math.hypot(ux, uy)
        if norm_u <= 1e-12:
            return None
        ux /= norm_u
        uy /= norm_u
        vx = -uy
        vy = ux

        local_points: list[tuple[float, float]] = []
        extent_x = 0.0
        extent_y = 0.0
        for x, y in resampled_world:
            dx = x - center_x
            dy = y - center_y
            lx = dx * ux + dy * uy
            ly = dx * vx + dy * vy
            local_points.append((lx, ly))
            extent_x = max(extent_x, abs(lx))
            extent_y = max(extent_y, abs(ly))

        if extent_x <= 1e-6 or extent_y <= 1e-6:
            return None

        normalized: list[tuple[float, float]] = [
            (lx / extent_x, ly / extent_y) for lx, ly in local_points
        ]
        radial = [math.hypot(nx, ny) for nx, ny in normalized]
        radial = circular_smooth(radial, 5)
        mean_r = sum(radial) / len(radial)
        if mean_r <= 1e-6:
            return None
        std_r = math.sqrt(sum((r - mean_r) ** 2 for r in radial) / len(radial))
        flatness = std_r / mean_r
        amplitude = (max(radial) - min(radial)) / mean_r

        def from_normalized(nx: float, ny: float) -> tuple[float, float]:
            lx = nx * extent_x
            ly = ny * extent_y
            return (
                center_x + lx * ux + ly * vx,
                center_y + lx * uy + ly * vy,
            )

        peak_indices = strong_peak_indices(radial)

        signed_area = 0.0
        sample_count = len(normalized)
        for idx in range(sample_count):
            x0, y0 = normalized[idx]
            x1, y1 = normalized[(idx + 1) % sample_count]
            signed_area += (x0 * y1) - (x1 * y0)
        normalized_fill_ratio = abs(0.5 * signed_area) / 4.0

        if turn_complexity > 3.4 and not (
            flatness <= 0.11
            and amplitude <= 0.14
            and normalized_fill_ratio >= 0.66
            and len(peak_indices) <= 6
        ):
            return None

        peak_gap_cv: float | None = None
        if len(peak_indices) == 3:
            sorted_peaks = sorted(peak_indices)
            cyclic_gaps = [
                sorted_peaks[1] - sorted_peaks[0],
                sorted_peaks[2] - sorted_peaks[1],
                sample_count - sorted_peaks[2] + sorted_peaks[0],
            ]
            mean_gap = sum(cyclic_gaps) / len(cyclic_gaps)
            if mean_gap > 1e-9:
                std_gap = math.sqrt(
                    sum((gap - mean_gap) ** 2 for gap in cyclic_gaps) / len(cyclic_gaps)
                )
                peak_gap_cv = std_gap / mean_gap

        if len(peak_indices) == 4 and amplitude >= 0.2 and turn_complexity <= 1.9:
            rect_vertices = [
                (x_min, y_min),
                (x_max, y_min),
                (x_max, y_max),
                (x_min, y_max),
            ]
            return ("rectangle", build_closed_shape_points(rect_vertices))

        if (
            len(peak_indices) == 3
            and normalized_fill_ratio >= 0.72
            and turn_complexity <= 1.9
            and amplitude >= 0.18
            and flatness >= 0.15
            and peak_gap_cv is not None
            and peak_gap_cv >= 0.20
        ):
            rect_vertices = [
                (x_min, y_min),
                (x_max, y_min),
                (x_max, y_max),
                (x_min, y_max),
            ]
            return ("rectangle", build_closed_shape_points(rect_vertices))

        if (
            len(peak_indices) == 3
            and amplitude >= 0.24
            and flatness >= 0.14
            and normalized_fill_ratio <= 0.66
            and turn_complexity <= 2.05
            and (peak_gap_cv is None or peak_gap_cv <= 0.35)
        ):
            tri_vertices = [resampled_world[idx] for idx in peak_indices]
            tri_cx = sum(x for x, _ in tri_vertices) / 3.0
            tri_cy = sum(y for _, y in tri_vertices) / 3.0
            tri_vertices.sort(key=lambda p: math.atan2(p[1] - tri_cy, p[0] - tri_cx))
            return ("triangle", build_closed_shape_points(tri_vertices))

        ellipse_primary = (
            flatness <= 0.14
            and amplitude <= 0.33
            and len(peak_indices) <= 4
            and turn_complexity <= 2.55
            and normalized_fill_ratio >= 0.65
        )
        ellipse_fallback = (
            flatness <= 0.25
            and amplitude <= 0.42
            and len(peak_indices) <= 7
            and turn_complexity <= 3.05
            and normalized_fill_ratio >= 0.60
            and not (len(peak_indices) >= 4 and amplitude >= 0.22)
        )
        ellipse_high_turn_smooth = (
            turn_complexity <= 6.2
            and flatness <= 0.035
            and amplitude <= 0.08
            and normalized_fill_ratio >= 0.70
            and len(peak_indices) <= 2
        )

        if ellipse_primary or ellipse_fallback or ellipse_high_turn_smooth:
            diff = abs(extent_x - extent_y)
            max_extent = max(extent_x, extent_y)
            if max_extent > 0 and (diff / max_extent) <= 0.15:
                avg_extent = (extent_x + extent_y) / 2.0
                extent_x = avg_extent
                extent_y = avg_extent

            ellipse_vertices: list[tuple[float, float]] = []
            segments = 64
            for idx in range(segments):
                angle = (2.0 * math.pi * idx) / segments
                ellipse_vertices.append(
                    from_normalized(math.cos(angle), math.sin(angle))
                )
            return ("ellipse", build_closed_shape_points(ellipse_vertices))

        return None

    @staticmethod
    def _distance_to_line(p: Point, a: Point, b: Point) -> float:
        dx = b.x - a.x
        dy = b.y - a.y
        denom = math.hypot(dx, dy)
        if denom <= 1e-6:
            return math.hypot(p.x - a.x, p.y - a.y)
        return abs(dy * p.x - dx * p.y + b.x * a.y - b.y * a.x) / denom


class HighlighterTool(PenTool):
    tool_type = ToolType.HIGHLIGHTER

    def __init__(
        self,
        scene: CanvasScene,
        color: str = "#FFFF00",
        width: float = 14.0,
        line_style: str = "solid",
        shape_recognition_mode: str = "auto",
        stabilization_strength: float = 0.2,
        pressure_smoothing_strength: float = 0.2,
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

    def get_cursor(self) -> QCursor | Qt.CursorShape | None:
        from PyQt6.QtGui import QPixmap, QCursor

        size = max(4, min(int(self.width), 24))
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        c = QColor(self.color)
        c.setAlpha(150)
        painter.setBrush(c)
        painter.drawRect(0, 0, size, size)
        painter.end()
        return QCursor(pm, size // 2, size // 2)


# ─── Eraser Tool ─────────────────────────────────────────────────────


class EraserTool(CanvasTool):
    tool_type = ToolType.ERASER

    def __init__(self, scene: CanvasScene, radius: float = 12.0):
        super().__init__(scene)
        self.radius = radius

    def get_cursor(self) -> QCursor | Qt.CursorShape | None:
        from PyQt6.QtGui import QPixmap, QCursor

        size = max(4, int(self.radius * 2))
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor("#666666"), 1))
        painter.setBrush(QColor(255, 255, 255, 150))
        painter.drawEllipse(1, 1, size - 2, size - 2)
        painter.end()
        return QCursor(pm, size // 2, size // 2)

    def on_press(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        self._erase_at(pos)

    def on_move(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        self._erase_at(pos)

    def on_release(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        pass

    def _erase_at(self, pos: QPointF) -> None:
        """Remove any StrokeItem whose shape intersects the eraser circle."""
        page = self.scene.current_page
        if page is None:
            return
        if not self.scene.is_inside_page_bounds(pos):
            return

        eraser_rect = QRectF(
            pos.x() - self.radius,
            pos.y() - self.radius,
            self.radius * 2,
            self.radius * 2,
        )
        eraser_path = QPainterPath()
        eraser_path.addEllipse(eraser_rect)

        for item in self.scene.items(eraser_rect):
            if isinstance(item, StrokeItem):
                local_path = item.mapFromScene(eraser_path)
                if item.shape().intersects(local_path):
                    payload: StrokeItem | tuple[StrokeItem, int] = item
                    if item.stroke in page.strokes:
                        index = page.strokes.index(item.stroke)
                        page.strokes.pop(index)
                        payload = (item, index)
                    self.scene.removeItem(item)
                    self.scene.push_undo("erase", payload)


# ─── Lasso Select Tool ──────────────────────────────────────────────


class SelectTool(CanvasTool):
    tool_type = ToolType.SELECT

    def __init__(self, scene: CanvasScene, select_style: str = "lasso"):
        super().__init__(scene)
        self._select_style = (
            select_style
            if select_style in {"lasso", "rectangle", "ellipse"}
            else "lasso"
        )
        self._lasso_points: list[QPointF] = []
        self._lasso_visual: QGraphicsPathItem | None = None
        self._overlay: SelectionOverlayItem | None = None
        self._transforming = False
        self._click_tolerance_px = 9.0

    def get_cursor(self) -> QCursor | Qt.CursorShape | None:
        return Qt.CursorShape.ArrowCursor

    def _scene_click_tolerance(self) -> float:
        views = self.scene.views()
        if not views:
            return self._click_tolerance_px
        transform = views[0].transform()
        scale_x = math.hypot(transform.m11(), transform.m12())
        scale_y = math.hypot(transform.m21(), transform.m22())
        scale = (scale_x + scale_y) * 0.5
        if scale <= 1e-6:
            return self._click_tolerance_px
        return self._click_tolerance_px / scale

    def _overlay_alive(self) -> SelectionOverlayItem | None:
        if self._overlay is None:
            return None
        try:
            self._overlay.isVisible()
        except RuntimeError:
            self._overlay = None
            return None
        return self._overlay

    def _remove_lasso_visual(self) -> None:
        if self._lasso_visual is None:
            return
        try:
            self.scene.removeItem(self._lasso_visual)
        except RuntimeError:
            pass
        self._lasso_visual = None

    def _ensure_overlay(self) -> SelectionOverlayItem:
        overlay = self._overlay_alive()
        if overlay is None:
            self._overlay = SelectionOverlayItem()
            self.scene.addItem(self._overlay)
            return self._overlay
        return overlay

    def _sync_overlay(self) -> None:
        selected = [
            item
            for item in self.scene.selectedItems()
            if isinstance(item, StrokeItem | TextBoxItem | MediaGraphicsItem)
        ]
        overlay = self._overlay_alive()
        if not selected:
            if overlay is not None:
                try:
                    overlay.hide()
                except RuntimeError:
                    self._overlay = None
            return
        overlay = self._ensure_overlay()
        overlay.set_targets(selected)
        overlay.show()

    def _clear_selection_visuals(self) -> None:
        self.scene.clearSelection()
        overlay = self._overlay_alive()
        if overlay is not None:
            try:
                overlay.hide()
            except RuntimeError:
                self._overlay = None

    def deactivate(self) -> None:
        self._remove_lasso_visual()
        overlay = self._overlay_alive()
        if overlay is not None:
            try:
                self.scene.removeItem(overlay)
            except RuntimeError:
                pass
            self._overlay = None
        self._lasso_points.clear()
        self._transforming = False

    @staticmethod
    def _selection_path(style: str, points: list[QPointF]) -> QPainterPath:
        path = QPainterPath()
        if not points:
            return path
        if style == "rectangle":
            rect = QRectF(points[0], points[-1]).normalized()
            path.addRect(rect)
            return path
        if style == "ellipse":
            rect = QRectF(points[0], points[-1]).normalized()
            path.addEllipse(rect)
            return path
        path.moveTo(points[0])
        for point in points[1:]:
            path.lineTo(point)
        return path

    @staticmethod
    def _is_click_like(points: list[QPointF], tolerance: float) -> bool:
        if len(points) < 2:
            return True

        min_x = points[0].x()
        max_x = min_x
        min_y = points[0].y()
        max_y = min_y
        travel = 0.0
        prev = points[0]
        for point in points[1:]:
            travel += math.hypot(point.x() - prev.x(), point.y() - prev.y())
            min_x = min(min_x, point.x())
            max_x = max(max_x, point.x())
            min_y = min(min_y, point.y())
            max_y = max(max_y, point.y())
            prev = point

        bbox_diagonal = math.hypot(max_x - min_x, max_y - min_y)
        return travel <= tolerance * 1.5 and bbox_diagonal <= tolerance * 1.5

    def on_press(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        overlay = self._overlay_alive()
        if (
            overlay is not None
            and overlay.isVisible()
            and overlay.start_interaction(pos)
        ):
            self._transforming = True
            self._lasso_points.clear()
            self._remove_lasso_visual()
            return

        hit = self.scene.itemAt(pos, QTransform())
        if type(hit).__name__ == "PdfTextOverlayItem":
            hit = hit.parentItem()
        if isinstance(hit, StrokeItem | TextBoxItem | MediaGraphicsItem):
            if not hit.isSelected():
                self._clear_selection_visuals()
                hit.setSelected(True)
            self._sync_overlay()
            overlay = self._overlay_alive()
            if overlay is not None and overlay.start_interaction(pos):
                self._transforming = True
            self._lasso_points.clear()
            self._remove_lasso_visual()
            return

        self._clear_selection_visuals()
        self._lasso_points = [pos]
        self._lasso_visual = QGraphicsPathItem()
        guide = self.scene.selection_guide_color
        self._lasso_visual.setPen(QPen(guide, 1.5, Qt.PenStyle.DashLine))
        self.scene.addItem(self._lasso_visual)

    def on_move(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        overlay = self._overlay_alive()
        if self._transforming and overlay is not None:
            overlay.update_interaction(pos)
            return
        if not self._lasso_points:
            return
        self._lasso_points.append(pos)
        path = self._selection_path(self._select_style, self._lasso_points)
        if self._lasso_visual is not None:
            self._lasso_visual.setPath(path)

    def on_release(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        overlay = self._overlay_alive()
        if self._transforming and overlay is not None:
            overlay.end_interaction()
            self._transforming = False
            self._sync_overlay()
            return
        if not self._lasso_points:
            self._sync_overlay()
            return
        self._lasso_points.append(pos)
        tolerance = self._scene_click_tolerance()
        if self._is_click_like(self._lasso_points, tolerance):
            self._clear_selection_visuals()
            hit = self._nearest_item_for_click(pos, tolerance)
            if isinstance(hit, StrokeItem | TextBoxItem | MediaGraphicsItem):
                hit.setSelected(True)
            self._remove_lasso_visual()
            self._lasso_points.clear()
            self._sync_overlay()
            return

        select_path = self._selection_path(self._select_style, self._lasso_points)
        if self._select_style == "lasso" and len(self._lasso_points) >= 3:
            select_path.closeSubpath()

        for item in self.scene.items(
            select_path,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            QTransform(),
        ):
            if type(item).__name__ == "PdfTextOverlayItem":
                item = item.parentItem()
            if isinstance(item, StrokeItem | TextBoxItem | MediaGraphicsItem):
                item.setSelected(True)

        # Remove lasso visual
        self._remove_lasso_visual()
        self._lasso_points.clear()
        self._sync_overlay()

    def _nearest_item_for_click(
        self, pos: QPointF, tolerance: float
    ) -> StrokeItem | TextBoxItem | MediaGraphicsItem | None:
        search_rect = QRectF(
            pos.x() - tolerance,
            pos.y() - tolerance,
            tolerance * 2.0,
            tolerance * 2.0,
        )
        for item in self.scene.items(
            search_rect,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            QTransform(),
        ):
            if type(item).__name__ == "PdfTextOverlayItem":
                item = item.parentItem()
            if isinstance(item, StrokeItem | TextBoxItem | MediaGraphicsItem):
                return item

        nearest: StrokeItem | TextBoxItem | MediaGraphicsItem | None = None
        best_distance = float("inf")
        for item in self.scene.items(search_rect):
            if type(item).__name__ == "PdfTextOverlayItem":
                item = item.parentItem()
            if not isinstance(item, StrokeItem | TextBoxItem | MediaGraphicsItem):
                continue
            center = item.sceneBoundingRect().center()
            distance = math.hypot(center.x() - pos.x(), center.y() - pos.y())
            if distance < best_distance:
                best_distance = distance
                nearest = item
        return nearest


class SelectionOverlayItem(QGraphicsPathItem):
    _HANDLE_SIZE = 10.0
    _ROTATE_OFFSET = 26.0
    _DELETE_SIZE = 16.0
    _DELETE_OFFSET = 8.0

    def __init__(self):
        super().__init__()
        self.setZValue(10_000)
        self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, False)
        self._targets: list[StrokeItem | TextBoxItem | MediaGraphicsItem] = []
        self._bounds = QRectF()
        self._handles: dict[str, QRectF] = {}
        self._rotation_handle = QRectF()
        self._mode: str | None = None
        self._start_pos = QPointF()
        self._start_bounds = QRectF()
        self._start_data: list[
            tuple[StrokeItem | TextBoxItem | MediaGraphicsItem, Any]
        ] = []
        self._pivot = QPointF()
        self._base_angle = 0.0
        self._current_angle = 0.0
        self._interacting = False
        self._delete_button = QRectF()

    def boundingRect(self) -> QRectF:
        if self._bounds.isNull():
            return QRectF()
        margin = self._ROTATE_OFFSET + self._HANDLE_SIZE
        return self._bounds.adjusted(-margin, -margin, margin, margin)

    def set_targets(
        self, targets: list[StrokeItem | TextBoxItem | MediaGraphicsItem]
    ) -> None:
        self._targets = targets
        self._rebuild_geometry()

    def _rebuild_geometry(self) -> None:
        self.prepareGeometryChange()
        if not self._targets:
            self._bounds = QRectF()
            self._handles = {}
            self._rotation_handle = QRectF()
            self._delete_button = QRectF()
            self.setPath(QPainterPath())
            return
        bounds = self._targets[0].sceneBoundingRect()
        for target in self._targets[1:]:
            bounds = bounds.united(target.sceneBoundingRect())
        self._bounds = bounds
        hs = self._HANDLE_SIZE
        cx = bounds.center().x()
        cy = bounds.center().y()
        self._handles = {
            "nw": QRectF(bounds.left() - hs / 2, bounds.top() - hs / 2, hs, hs),
            "n": QRectF(cx - hs / 2, bounds.top() - hs / 2, hs, hs),
            "ne": QRectF(bounds.right() - hs / 2, bounds.top() - hs / 2, hs, hs),
            "e": QRectF(bounds.right() - hs / 2, cy - hs / 2, hs, hs),
            "se": QRectF(bounds.right() - hs / 2, bounds.bottom() - hs / 2, hs, hs),
            "s": QRectF(cx - hs / 2, bounds.bottom() - hs / 2, hs, hs),
            "sw": QRectF(bounds.left() - hs / 2, bounds.bottom() - hs / 2, hs, hs),
            "w": QRectF(bounds.left() - hs / 2, cy - hs / 2, hs, hs),
        }
        self._rotation_handle = QRectF(
            cx - hs / 2, bounds.top() - self._ROTATE_OFFSET - hs / 2, hs, hs
        )
        ds = self._DELETE_SIZE
        self._delete_button = QRectF(
            bounds.right() - ds / 2 + self._DELETE_OFFSET,
            bounds.top() - ds / 2 - self._DELETE_OFFSET,
            ds,
            ds,
        )

        path = QPainterPath()
        path.addRect(bounds)
        for handle_rect in self._handles.values():
            path.addRect(handle_rect)
        path.addEllipse(self._rotation_handle)
        path.addEllipse(self._delete_button)
        path.moveTo(QPointF(cx, bounds.top()))
        path.lineTo(QPointF(cx, self._rotation_handle.center().y()))
        self.setPath(path)

    def paint(
        self,
        painter: QPainter | None,
        option: QStyleOptionGraphicsItem | None,
        widget: QWidget | None = None,
    ) -> None:
        if painter is None:
            return
        outline = QColor(0, 120, 215, 220)
        handle_fill = QColor("#ffffff")
        handle_border = QColor(0, 120, 215, 240)
        guide = QColor(0, 120, 215, 200)
        scene = self.scene()
        if scene is not None:
            scene_obj: Any = scene
            outline = QColor(getattr(scene_obj, "selection_outline_color", outline))
            handle_fill = QColor(
                getattr(scene_obj, "selection_handle_fill_color", handle_fill)
            )
            handle_border = QColor(
                getattr(scene_obj, "selection_handle_border_color", handle_border)
            )
            guide = QColor(getattr(scene_obj, "selection_guide_color", guide))

        painter.setPen(QPen(outline, 1.4, Qt.PenStyle.DashLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(self._bounds)

        painter.setPen(QPen(handle_border, 1.1))
        painter.setBrush(handle_fill)
        for handle_rect in self._handles.values():
            painter.drawRect(handle_rect)
        painter.drawEllipse(self._rotation_handle)
        painter.setPen(QPen(guide, 1.0))
        painter.drawLine(
            QPointF(self._bounds.center().x(), self._bounds.top()),
            self._rotation_handle.center(),
        )

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#ef4444"))
        painter.drawEllipse(self._delete_button)
        painter.setPen(
            QPen(QColor("#ffffff"), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        )
        c = self._delete_button.center()
        r = self._delete_button.width() * 0.22
        painter.drawLine(QPointF(c.x() - r, c.y() - r), QPointF(c.x() + r, c.y() + r))
        painter.drawLine(QPointF(c.x() - r, c.y() + r), QPointF(c.x() + r, c.y() - r))

    def _snapshot_points(
        self, item: StrokeItem | TextBoxItem | MediaGraphicsItem
    ) -> list[QPointF] | dict[str, float]:
        if isinstance(item, StrokeItem):
            return [QPointF(point.x, point.y) for point in item.stroke.points]
        if isinstance(item, MediaGraphicsItem):
            return {
                "x": item.media_item.x,
                "y": item.media_item.y,
                "width": item.media_item.width,
                "height": item.media_item.height,
                "rotation": item.media_item.rotation,
            }
        return {
            "x": item.text_box.x,
            "y": item.text_box.y,
            "width": item.text_box.width,
            "height": item.text_box.height,
            "rotation": item.text_box.rotation,
        }

    def _clamp_targets_to_scene_bounds(self) -> None:
        scene_obj = self.scene()
        if scene_obj is None:
            return
        clamp = getattr(scene_obj, "clamp_selection_items_to_page_bounds", None)
        if callable(clamp):
            clamp(list(self._targets))

    def start_interaction(self, pos: QPointF) -> bool:
        self._mode = None
        if self._delete_button.contains(pos):
            scene_obj = self.scene()
            if scene_obj is not None:
                scene_any: Any = scene_obj
                delete_selected = getattr(scene_any, "delete_selected_items", None)
                if callable(delete_selected):
                    delete_selected(list(self._targets))
            self._targets = []
            self.hide()
            self._mode = "delete"
            self._interacting = False
            return True
        for key, rect in self._handles.items():
            if rect.contains(pos):
                self._mode = key
                break
        if self._mode is None and self._rotation_handle.contains(pos):
            self._mode = "rotate"
        if self._mode is None and self._bounds.contains(pos):
            self._mode = "move"
        if self._mode is None:
            return False

        self._start_pos = pos
        self._start_bounds = QRectF(self._bounds)

        # Set pivot to the opposite handle for directional resizing
        if self._mode == "nw":
            self._pivot = self._start_bounds.bottomRight()
        elif self._mode == "n":
            self._pivot = QPointF(
                self._start_bounds.center().x(), self._start_bounds.bottom()
            )
        elif self._mode == "ne":
            self._pivot = self._start_bounds.bottomLeft()
        elif self._mode == "e":
            self._pivot = QPointF(
                self._start_bounds.left(), self._start_bounds.center().y()
            )
        elif self._mode == "se":
            self._pivot = self._start_bounds.topLeft()
        elif self._mode == "s":
            self._pivot = QPointF(
                self._start_bounds.center().x(), self._start_bounds.top()
            )
        elif self._mode == "sw":
            self._pivot = self._start_bounds.topRight()
        elif self._mode == "w":
            self._pivot = QPointF(
                self._start_bounds.right(), self._start_bounds.center().y()
            )
        else:
            self._pivot = self._start_bounds.center()

        self._start_data = [
            (item, self._snapshot_points(item)) for item in self._targets
        ]
        self._base_angle = math.atan2(
            pos.y() - self._pivot.y(), pos.x() - self._pivot.x()
        )
        self._current_angle = 0.0
        self._interacting = True
        return True

    def update_interaction(self, pos: QPointF) -> None:
        if not self._interacting or self._mode is None:
            return
        if self._mode == "move":
            dx = pos.x() - self._start_pos.x()
            dy = pos.y() - self._start_pos.y()

            scene_obj = self.scene()
            if scene_obj is not None:
                page = getattr(scene_obj, "current_page", None)
                if page is not None:
                    group_rect = QRectF(self._start_bounds)
                    group_rect.translate(dx, dy)
                    cx_dx, cx_dy = 0.0, 0.0
                    if page.layout.value in {"SEMI_INFINITE"}:
                        cx_dx = -min(group_rect.left(), 0.0)
                        cx_dy = -min(group_rect.top(), 0.0)
                    elif page.layout.value in {"A4_INFINITE", "A5_INFINITE"}:
                        template_size = getattr(page, "layout_template_size_px", None)
                        if template_size is not None:
                            max_x = float(template_size[0])
                            if group_rect.left() < 0.0:
                                cx_dx = -group_rect.left()
                            elif group_rect.right() > max_x:
                                cx_dx = max_x - group_rect.right()
                    elif page.size_px is not None:
                        bounds = QRectF(
                            0.0, 0.0, float(page.size_px[0]), float(page.size_px[1])
                        )
                        if group_rect.left() < bounds.left():
                            cx_dx = bounds.left() - group_rect.left()
                        elif group_rect.right() > bounds.right():
                            cx_dx = bounds.right() - group_rect.right()
                        if group_rect.top() < bounds.top():
                            cx_dy = bounds.top() - group_rect.top()
                        elif group_rect.bottom() > bounds.bottom():
                            cx_dy = bounds.bottom() - group_rect.bottom()
                    dx += cx_dx
                    dy += cx_dy

            for item, data in self._start_data:
                if isinstance(item, StrokeItem):
                    if isinstance(data, list) and item.parentItem() is None:
                        item.replace_points(
                            [QPointF(p.x() + dx, p.y() + dy) for p in data]
                        )
                elif isinstance(item, TextBoxItem):
                    if isinstance(data, dict):
                        item.setPos(data["x"] + dx, data["y"] + dy)
                        item.sync_to_model()
                elif isinstance(item, MediaGraphicsItem):
                    if isinstance(data, dict):
                        item.setPos(data["x"] + dx, data["y"] + dy)
                        item.sync_to_model()
            self._rebuild_geometry()
            return

        if self._mode == "rotate":
            angle = math.atan2(pos.y() - self._pivot.y(), pos.x() - self._pivot.x())
            self._current_angle = angle - self._base_angle
            self._apply_transform()
            return

        sx, sy = self._scale_factors(pos)
        self._apply_transform(scale_x=sx, scale_y=sy)

    def end_interaction(self) -> None:
        self._clamp_targets_to_scene_bounds()
        self._mode = None
        self._start_data = []
        self._interacting = False
        self._rebuild_geometry()

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent | None) -> None:
        if event is None:
            return
        if not self.start_interaction(event.scenePos()):
            event.ignore()
            return
        event.accept()

    def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent | None) -> None:
        if event is None:
            return
        self.update_interaction(event.scenePos())
        event.accept()

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent | None) -> None:
        self.end_interaction()
        if event is not None:
            event.accept()

    def _scale_factors(self, pos: QPointF) -> tuple[float, float]:
        start = self._start_bounds
        px, py = self._pivot.x(), self._pivot.y()
        sx = 1.0
        sy = 1.0
        if "e" in (self._mode or ""):
            denom = start.right() - px
            if abs(denom) > 1e-6:
                sx = (pos.x() - px) / denom
        elif "w" in (self._mode or ""):
            denom = start.left() - px
            if abs(denom) > 1e-6:
                sx = (pos.x() - px) / denom

        if "s" in (self._mode or ""):
            denom = start.bottom() - py
            if abs(denom) > 1e-6:
                sy = (pos.y() - py) / denom
        elif "n" in (self._mode or ""):
            denom = start.top() - py
            if abs(denom) > 1e-6:
                sy = (pos.y() - py) / denom

        sx = max(0.1, sx)
        sy = max(0.1, sy)

        if self._mode in {"nw", "ne", "sw", "se"}:
            if abs(sx - 1.0) > abs(sy - 1.0):
                scale = sx
            else:
                scale = sy
            sx = scale
            sy = scale

        return (sx, sy)

    def _apply_transform(self, scale_x: float = 1.0, scale_y: float = 1.0) -> None:
        c = math.cos(self._current_angle)
        s = math.sin(self._current_angle)

        for item, data in self._start_data:
            if isinstance(item, StrokeItem):
                if not isinstance(data, list):
                    continue
                points: list[QPointF] = []
                for point in data:
                    dx = (point.x() - self._pivot.x()) * scale_x
                    dy = (point.y() - self._pivot.y()) * scale_y
                    x = self._pivot.x() + (dx * c - dy * s)
                    y = self._pivot.y() + (dx * s + dy * c)
                    points.append(QPointF(x, y))
                item.replace_points(points)
            elif isinstance(item, TextBoxItem):
                if not isinstance(data, dict):
                    continue
                orig_rad = math.radians(data["rotation"])
                orig_cos = math.cos(orig_rad)
                orig_sin = math.sin(orig_rad)
                cx_loc = data["width"] / 2.0
                cy_loc = data["height"] / 2.0
                orig_cx = data["x"] + cx_loc * orig_cos - cy_loc * orig_sin
                orig_cy = data["y"] + cx_loc * orig_sin + cy_loc * orig_cos

                dx = (orig_cx - self._pivot.x()) * scale_x
                dy = (orig_cy - self._pivot.y()) * scale_y
                new_cx = self._pivot.x() + (dx * c - dy * s)
                new_cy = self._pivot.y() + (dx * s + dy * c)

                new_width = max(40.0, data["width"] * scale_x)
                new_height = item.text_box.height  # height is content-driven for text
                item.setTextWidth(new_width)

                new_angle_deg = data["rotation"] + math.degrees(self._current_angle)
                new_rad = math.radians(new_angle_deg)
                new_cos = math.cos(new_rad)
                new_sin = math.sin(new_rad)

                new_cx_loc = new_width / 2.0
                new_cy_loc = new_height / 2.0

                new_pos_x = new_cx - (new_cx_loc * new_cos - new_cy_loc * new_sin)
                new_pos_y = new_cy - (new_cx_loc * new_sin + new_cy_loc * new_cos)

                item.setPos(new_pos_x, new_pos_y)
                item.setRotation(new_angle_deg)
                item.sync_to_model()

            elif isinstance(item, MediaGraphicsItem):
                if not isinstance(data, dict):
                    continue
                orig_rad = math.radians(data["rotation"])
                orig_cos = math.cos(orig_rad)
                orig_sin = math.sin(orig_rad)
                cx_loc = data["width"] / 2.0
                cy_loc = data["height"] / 2.0
                orig_cx = data["x"] + cx_loc * orig_cos - cy_loc * orig_sin
                orig_cy = data["y"] + cx_loc * orig_sin + cy_loc * orig_cos

                dx = (orig_cx - self._pivot.x()) * scale_x
                dy = (orig_cy - self._pivot.y()) * scale_y
                new_cx = self._pivot.x() + (dx * c - dy * s)
                new_cy = self._pivot.y() + (dx * s + dy * c)

                new_width = max(48.0, data["width"] * scale_x)
                new_height = max(48.0, data["height"] * scale_y)
                item.set_display_size(new_width, new_height)

                new_angle_deg = data["rotation"] + math.degrees(self._current_angle)
                new_rad = math.radians(new_angle_deg)
                new_cos = math.cos(new_rad)
                new_sin = math.sin(new_rad)

                new_cx_loc = new_width / 2.0
                new_cy_loc = new_height / 2.0

                new_pos_x = new_cx - (new_cx_loc * new_cos - new_cy_loc * new_sin)
                new_pos_y = new_cy - (new_cx_loc * new_sin + new_cy_loc * new_cos)

                item.setPos(new_pos_x, new_pos_y)
                item.setRotation(new_angle_deg)
                item.sync_to_model()

        self._clamp_targets_to_scene_bounds()
        self._rebuild_geometry()


class TextTool(CanvasTool):
    tool_type = ToolType.TEXT

    def get_cursor(self) -> QCursor | Qt.CursorShape | None:
        return Qt.CursorShape.IBeamCursor

    def on_press(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        self.scene.finalize_active_text_item(clear_selection=True)
        item = self.scene.itemAt(pos, QTransform())
        if isinstance(item, TextBoxItem):
            return
        self.scene.add_text_box(pos)

    def on_move(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        return

    def on_release(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        return
