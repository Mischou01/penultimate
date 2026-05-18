"""Tests for pen shape recognition outputs."""

from __future__ import annotations

import math
import unittest

from PyQt6.QtCore import QCoreApplication, QPointF, Qt

from src.core.tools import HighlighterTool, PenTool
from src.model.stroke import Point, Stroke


class _DummyScene:
    def __init__(self) -> None:
        self.current_page = None
        self._added_items = []
        self._removed_items = []
        self._undo_payload = []

        class _Page:
            def __init__(self) -> None:
                self.strokes = []

        self._Page = _Page

    @staticmethod
    def snap_point_to_ruler_edge(pos):
        return None

    @staticmethod
    def project_point_to_ruler_edge(pos):
        return None

    @staticmethod
    def is_inside_page_bounds(pos, margin=0.0):
        return True

    @staticmethod
    def clip_segment_to_page_bounds(start, end, margin=0.0):
        return (start, end)

    @staticmethod
    def ensure_scene_rect_covers_point(pos):
        return True

    def addItem(self, item) -> None:
        self._added_items.append(item)

    def removeItem(self, item) -> None:
        self._removed_items.append(item)

    def push_undo(self, action, payload) -> None:
        self._undo_payload.append((action, payload))


def _sample_segment(
    start: tuple[float, float], end: tuple[float, float], steps: int
) -> list[Point]:
    x0, y0 = start
    x1, y1 = end
    points: list[Point] = []
    for i in range(steps):
        t = i / max(steps - 1, 1)
        points.append(Point(x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, 1.0, t))
    return points


def _rotate_point(
    x: float,
    y: float,
    center_x: float,
    center_y: float,
    angle_rad: float,
) -> tuple[float, float]:
    cos_a = math.cos(angle_rad)
    sin_a = math.sin(angle_rad)
    dx = x - center_x
    dy = y - center_y
    return (
        center_x + dx * cos_a - dy * sin_a,
        center_y + dx * sin_a + dy * cos_a,
    )


class ShapeRecognitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._qt_app = QCoreApplication.instance()
        if cls._qt_app is None:
            cls._qt_app = QCoreApplication([])

    def setUp(self) -> None:
        self.tool = PenTool(_DummyScene())

    def test_triangle_stroke_recognized_as_triangle(self) -> None:
        stroke = Stroke()
        a = (10.0, 110.0)
        b = (110.0, 110.0)
        c = (60.0, 20.0)
        points = _sample_segment(a, b, 10)
        points += _sample_segment(b, c, 10)[1:]
        points += _sample_segment(c, a, 10)[1:]
        stroke.points = points

        recognized = self.tool._recognize_shape(stroke)

        self.assertIsNotNone(recognized)
        if recognized is None:
            return
        shape, out_points = recognized
        self.assertEqual(shape, "triangle")
        self.assertGreaterEqual(len(out_points), 4)
        self.assertAlmostEqual(out_points[0].x, out_points[-1].x, delta=1e-3)
        self.assertAlmostEqual(out_points[0].y, out_points[-1].y, delta=1e-3)

    def test_circle_like_stroke_prefers_ellipse_over_rectangle(self) -> None:
        stroke = Stroke()
        cx = 70.0
        cy = 70.0
        radius = 50.0
        segments = 60
        points: list[Point] = []
        for i in range(segments + 1):
            a = (2.0 * math.pi * i) / segments
            r = radius * (1.0 + 0.03 * math.sin(3.0 * a))
            points.append(
                Point(cx + math.cos(a) * r, cy + math.sin(a) * r, 1.0, i / segments)
            )
        stroke.points = points

        recognized = self.tool._recognize_shape(stroke)

        self.assertIsNotNone(recognized)
        if recognized is None:
            return
        shape, _ = recognized
        self.assertEqual(shape, "ellipse")

    def test_square_like_stroke_still_recognized_as_rectangle(self) -> None:
        stroke = Stroke()
        a = (20.0, 20.0)
        b = (120.0, 20.0)
        c = (120.0, 120.0)
        d = (20.0, 120.0)
        points = _sample_segment(a, b, 16)
        points += _sample_segment(b, c, 16)[1:]
        points += _sample_segment(c, d, 16)[1:]
        points += _sample_segment(d, a, 16)[1:]
        stroke.points = points

        recognized = self.tool._recognize_shape(stroke)

        self.assertIsNotNone(recognized)
        if recognized is None:
            return
        shape, _ = recognized
        self.assertEqual(shape, "rectangle")

    def test_rotated_rectangle_is_recognized_as_rectangle(self) -> None:
        stroke = Stroke()
        cx, cy = 120.0, 100.0
        hw, hh = 70.0, 40.0
        angle = math.radians(32.0)
        corners = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
        world = [_rotate_point(cx + dx, cy + dy, cx, cy, angle) for dx, dy in corners]
        points = _sample_segment(world[0], world[1], 16)
        points += _sample_segment(world[1], world[2], 16)[1:]
        points += _sample_segment(world[2], world[3], 16)[1:]
        points += _sample_segment(world[3], world[0], 16)[1:]
        stroke.points = points

        recognized = self.tool._recognize_shape(stroke)

        self.assertIsNotNone(recognized)
        if recognized is None:
            return
        shape, out_points = recognized
        self.assertEqual(shape, "rectangle")
        self.assertGreaterEqual(len(out_points), 5)
        self.assertAlmostEqual(out_points[0].x, out_points[-1].x, delta=1e-3)
        self.assertAlmostEqual(out_points[0].y, out_points[-1].y, delta=1e-3)

        for idx in range(len(out_points) - 1):
            dx = abs(out_points[idx + 1].x - out_points[idx].x)
            dy = abs(out_points[idx + 1].y - out_points[idx].y)
            self.assertTrue(dx <= 1e-3 or dy <= 1e-3)

    def test_rotated_diamond_is_recognized_as_rectangle(self) -> None:
        stroke = Stroke()
        cx, cy = 120.0, 100.0
        hw, hh = 52.0, 52.0
        angle = math.radians(45.0)
        corners = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
        world = [_rotate_point(cx + dx, cy + dy, cx, cy, angle) for dx, dy in corners]
        points = _sample_segment(world[0], world[1], 14)
        points += _sample_segment(world[1], world[2], 14)[1:]
        points += _sample_segment(world[2], world[3], 14)[1:]
        points += _sample_segment(world[3], world[0], 14)[1:]
        stroke.points = points

        recognized = self.tool._recognize_shape(stroke)

        self.assertIsNotNone(recognized)
        if recognized is None:
            return
        shape, _ = recognized
        self.assertEqual(shape, "rectangle")

    def test_near_closed_imperfect_circle_is_recognized_as_ellipse(self) -> None:
        stroke = Stroke()
        cx = 120.0
        cy = 95.0
        rx = 52.0
        ry = 46.0
        segments = 56
        points: list[Point] = []
        for i in range(segments):
            t = i / (segments - 1)
            a = (2.0 * math.pi * t) * 0.95
            jitter = 1.0 + 0.08 * math.sin(5.0 * a + 0.4)
            points.append(
                Point(
                    cx + math.cos(a) * rx * jitter,
                    cy + math.sin(a) * ry * jitter,
                    1.0,
                    t,
                )
            )
        stroke.points = points

        recognized = self.tool._recognize_shape(stroke)

        self.assertIsNotNone(recognized)
        if recognized is None:
            return
        shape, _ = recognized
        self.assertEqual(shape, "ellipse")

    def test_near_closed_circle_with_pen_lift_hook_tail_is_recognized_as_ellipse(
        self,
    ) -> None:
        stroke = Stroke()
        cx = 110.0
        cy = 90.0
        radius = 48.0
        segments = 72
        points: list[Point] = []
        for i in range(segments):
            t = i / (segments - 1)
            a = (2.0 * math.pi * t) * 0.96
            points.append(
                Point(
                    cx + math.cos(a) * radius,
                    cy + math.sin(a) * radius,
                    1.0,
                    t,
                )
            )

        tail_start = points[-1]
        for idx in range(1, 9):
            t = idx / 8.0
            # Small pen-lift tail that bends away from closure.
            points.append(
                Point(
                    tail_start.x + 14.0 * t,
                    tail_start.y - 8.0 * math.sin(math.pi * t),
                    1.0,
                    1.0 + idx / 100.0,
                )
            )

        stroke.points = points

        recognized = self.tool._recognize_shape(stroke)

        self.assertIsNotNone(recognized)
        if recognized is None:
            return
        shape, _ = recognized
        self.assertEqual(shape, "ellipse")

    def test_noisy_near_circle_does_not_fall_back_to_triangle(self) -> None:
        stroke = Stroke()
        cx = 140.0
        cy = 110.0
        radius = 56.0
        segments = 84
        points: list[Point] = []
        for i in range(segments + 1):
            t = i / segments
            a = 2.0 * math.pi * t
            radial_noise = (
                1.0 + 0.04 * math.sin(3.0 * a + 0.35) + 0.02 * math.sin(9.0 * a - 0.5)
            )
            points.append(
                Point(
                    cx + math.cos(a) * radius * radial_noise,
                    cy + math.sin(a) * radius * radial_noise,
                    1.0,
                    t,
                )
            )
        stroke.points = points

        recognized = self.tool._recognize_shape(stroke)

        self.assertIsNotNone(recognized)
        if recognized is None:
            return
        shape, _ = recognized
        self.assertEqual(shape, "ellipse")
        self.assertNotEqual(shape, "triangle")

    def test_high_frequency_wobble_loop_is_recognized_as_ellipse(self) -> None:
        stroke = Stroke()
        cx = 135.0
        cy = 95.0
        radius = 54.0
        segments = 160
        points: list[Point] = []
        for i in range(segments + 1):
            t = i / segments
            a = 2.0 * math.pi * t
            # Keep area and closure circle-like while increasing local turning.
            radial_noise = 1.0 + 0.03 * math.sin(17.0 * a) + 0.015 * math.sin(29.0 * a)
            points.append(
                Point(
                    cx + math.cos(a) * radius * radial_noise,
                    cy + math.sin(a) * radius * radial_noise,
                    1.0,
                    t,
                )
            )
        stroke.points = points

        recognized = self.tool._recognize_shape(stroke)

        self.assertIsNotNone(recognized)
        if recognized is None:
            return
        shape, _ = recognized
        self.assertEqual(shape, "ellipse")

    def test_jittery_wobbly_ellipse_is_recognized_as_ellipse(self) -> None:
        stroke = Stroke()
        cx = 150.0
        cy = 102.0
        rx = 70.0
        ry = 44.0
        segments = 132
        points: list[Point] = []
        for i in range(segments + 1):
            t = i / segments
            a = 2.0 * math.pi * t
            wobble_x = 1.0 + 0.07 * math.sin(11.0 * a + 0.3)
            wobble_y = 1.0 + 0.06 * math.sin(9.0 * a - 0.5)
            points.append(
                Point(
                    cx + math.cos(a) * rx * wobble_x,
                    cy + math.sin(a) * ry * wobble_y,
                    1.0,
                    t,
                )
            )
        stroke.points = points

        recognized = self.tool._recognize_shape(stroke)

        self.assertIsNotNone(recognized)
        if recognized is None:
            return
        shape, _ = recognized
        self.assertEqual(shape, "ellipse")

    def test_mild_three_lobe_circle_stays_ellipse_not_triangle(self) -> None:
        stroke = Stroke()
        cx = 145.0
        cy = 105.0
        radius = 52.0
        segments = 96
        points: list[Point] = []
        for i in range(segments + 1):
            t = i / segments
            a = 2.0 * math.pi * t
            radial_noise = 1.0 + 0.055 * math.sin(3.0 * a + 0.2)
            points.append(
                Point(
                    cx + math.cos(a) * radius * radial_noise,
                    cy + math.sin(a) * radius * radial_noise,
                    1.0,
                    t,
                )
            )
        stroke.points = points

        recognized = self.tool._recognize_shape(stroke)

        self.assertIsNotNone(recognized)
        if recognized is None:
            return
        shape, _ = recognized
        self.assertEqual(shape, "ellipse")
        self.assertNotEqual(shape, "triangle")

    def test_rounded_rectangle_still_prefers_rectangle(self) -> None:
        stroke = Stroke()
        points: list[Point] = []
        ts = 0

        def add_point(x: float, y: float) -> None:
            nonlocal ts
            points.append(Point(x, y, 1.0, ts / 100.0))
            ts += 1

        # top edge
        for p in _sample_segment((30.0, 30.0), (130.0, 30.0), 14):
            add_point(p.x, p.y)
        # top-right corner arc
        for i in range(1, 6):
            a = (math.pi / 2.0) * (i / 5.0)
            add_point(
                130.0 + 8.0 * math.sin(a),
                30.0 + 8.0 * (1.0 - math.cos(a)),
            )
        # right edge
        for p in _sample_segment((138.0, 38.0), (138.0, 118.0), 12)[1:]:
            add_point(p.x, p.y)
        # bottom edge
        for p in _sample_segment((138.0, 118.0), (30.0, 118.0), 14)[1:]:
            add_point(p.x, p.y)
        # left edge back to start
        for p in _sample_segment((30.0, 118.0), (30.0, 30.0), 12)[1:]:
            add_point(p.x, p.y)
        stroke.points = points

        recognized = self.tool._recognize_shape(stroke)

        self.assertIsNotNone(recognized)
        if recognized is None:
            return
        shape, _ = recognized
        self.assertEqual(shape, "rectangle")

    def test_softened_corner_rectangle_does_not_fall_back_to_triangle(self) -> None:
        stroke = Stroke()
        points: list[Point] = []
        ts = 0

        def add_point(x: float, y: float) -> None:
            nonlocal ts
            points.append(Point(x, y, 1.0, ts / 120.0))
            ts += 1

        for p in _sample_segment((35.0, 35.0), (140.0, 35.0), 16):
            add_point(p.x, p.y)
        for p in _sample_segment((140.0, 35.0), (140.0, 120.0), 15)[1:]:
            add_point(p.x, p.y)
        for p in _sample_segment((140.0, 120.0), (35.0, 120.0), 16)[1:]:
            add_point(p.x, p.y)

        arc_center = (45.0, 110.0)
        arc_radius = 10.0
        for i in range(1, 9):
            theta = math.pi + (math.pi / 2.0) * (i / 8.0)
            add_point(
                arc_center[0] + arc_radius * math.cos(theta),
                arc_center[1] + arc_radius * math.sin(theta),
            )

        for p in _sample_segment((35.0, 100.0), (35.0, 35.0), 14)[1:]:
            add_point(p.x, p.y)
        stroke.points = points

        recognized = self.tool._recognize_shape(stroke)

        self.assertIsNotNone(recognized)
        if recognized is None:
            return
        shape, _ = recognized
        self.assertEqual(shape, "rectangle")
        self.assertNotEqual(shape, "triangle")

    def test_highlighter_line_recognition_keeps_line_only(self) -> None:
        stroke = Stroke(tool="highlighter")
        stroke.points = [
            Point(5.0, 5.0),
            Point(40.0, 5.2),
            Point(80.0, 4.8),
            Point(120.0, 5.0),
        ]

        tool = HighlighterTool(_DummyScene(), shape_recognition_mode="auto")
        recognized = tool._recognize_shape(stroke)

        self.assertIsNotNone(recognized)
        if recognized is None:
            return
        shape, _ = recognized
        self.assertEqual(shape, "line")

    def test_highlighter_filters_non_line_recognition(self) -> None:
        stroke = Stroke(tool="highlighter")
        a = (20.0, 20.0)
        b = (120.0, 20.0)
        c = (120.0, 120.0)
        d = (20.0, 120.0)
        points = _sample_segment(a, b, 16)
        points += _sample_segment(b, c, 16)[1:]
        points += _sample_segment(c, d, 16)[1:]
        points += _sample_segment(d, a, 16)[1:]
        stroke.points = points

        tool = HighlighterTool(_DummyScene(), shape_recognition_mode="auto")
        recognized = tool._recognized_shape_for_tool(tool._recognize_shape(stroke))
        self.assertIsNone(recognized)

    def test_shape_recognition_requires_hold_before_conversion(self) -> None:
        scene = _DummyScene()
        scene.current_page = scene._Page()
        tool = PenTool(scene, shape_recognition_mode="auto")

        path = [
            (20.0, 20.0),
            (120.0, 20.0),
            (120.0, 120.0),
            (20.0, 120.0),
            (20.0, 20.0),
        ]
        start_x, start_y = path[0]
        tool.on_press(QPointF(start_x, start_y), 1.0, Qt.KeyboardModifier.NoModifier)
        for x, y in path[1:]:
            tool.on_move(QPointF(x, y), 1.0, Qt.KeyboardModifier.NoModifier)

        tool.on_release(QPointF(start_x, start_y), 1.0, Qt.KeyboardModifier.NoModifier)

        self.assertTrue(scene.current_page.strokes)
        self.assertIsNone(scene.current_page.strokes[-1].shape)

    def test_pen_tool_release_without_scene_items_callable_still_commits_stroke(
        self,
    ) -> None:
        scene = _DummyScene()
        scene.current_page = scene._Page()
        tool = PenTool(scene)

        if hasattr(scene, "items"):
            delattr(scene, "items")

        start = QPointF(10.0, 10.0)
        end = QPointF(40.0, 40.0)
        tool.on_press(start, 1.0, Qt.KeyboardModifier.NoModifier)
        tool.on_move(end, 1.0, Qt.KeyboardModifier.NoModifier)
        tool.on_release(end, 1.0, Qt.KeyboardModifier.NoModifier)

        self.assertEqual(len(scene.current_page.strokes), 1)
        self.assertGreaterEqual(len(scene.current_page.strokes[0].points), 2)

    def test_hold_threshold_uses_updated_duration(self) -> None:
        self.assertAlmostEqual(PenTool._HOLD_RECOGNITION_SECONDS, 0.45, delta=0.05)
        self.assertEqual(PenTool._HOLD_RECOGNITION_MSEC, 450)

        scene = _DummyScene()
        scene.current_page = scene._Page()
        tool = PenTool(scene, shape_recognition_mode="auto")

        path = [
            (20.0, 20.0),
            (120.0, 20.0),
            (120.0, 120.0),
            (20.0, 120.0),
            (20.0, 20.0),
        ]
        start_x, start_y = path[0]
        tool.on_press(QPointF(start_x, start_y), 1.0, Qt.KeyboardModifier.NoModifier)
        for x, y in path[1:]:
            tool.on_move(QPointF(x, y), 1.0, Qt.KeyboardModifier.NoModifier)

        self.assertTrue(tool._hold_timer.isSingleShot())
        self.assertTrue(tool._hold_timer.isActive())

        tool._on_hold_recognition_timeout()
        self.assertTrue(tool._hold_shape_recognized)

    def test_tiny_movement_does_not_rearm_hold_before_shape_is_recognized(self) -> None:
        scene = _DummyScene()
        scene.current_page = scene._Page()
        tool = PenTool(scene, shape_recognition_mode="auto")

        start = QPointF(20.0, 20.0)
        tool.on_press(start, 1.0, Qt.KeyboardModifier.NoModifier)

        calls = {"count": 0}

        def _track_arm_hold_timer() -> None:
            calls["count"] += 1

        tool._arm_hold_timer = _track_arm_hold_timer

        tiny_move = QPointF(start.x() + (tool._min_move_distance * 0.25), start.y())
        tool.on_move(tiny_move, 1.0, Qt.KeyboardModifier.NoModifier)

        self.assertFalse(tool._hold_shape_recognized)
        self.assertEqual(calls["count"], 0)

    def test_hold_conversion_allows_same_stroke_adjustment(self) -> None:
        scene = _DummyScene()
        scene.current_page = scene._Page()
        tool = PenTool(scene, shape_recognition_mode="auto")

        path = [
            (20.0, 20.0),
            (120.0, 20.0),
            (120.0, 120.0),
            (20.0, 120.0),
            (20.0, 20.0),
        ]
        start_x, start_y = path[0]
        tool.on_press(QPointF(start_x, start_y), 1.0, Qt.KeyboardModifier.NoModifier)
        for x, y in path[1:]:
            tool.on_move(QPointF(x, y), 1.0, Qt.KeyboardModifier.NoModifier)

        tool._on_hold_recognition_timeout()
        self.assertIsNotNone(tool._last_input_pos)
        if tool._last_input_pos is not None:
            hold_probe = QPointF(
                tool._last_input_pos.x() + (tool._min_move_distance * 0.25),
                tool._last_input_pos.y(),
            )
            tool.on_move(hold_probe, 1.0, Qt.KeyboardModifier.NoModifier)
        tool.on_move(QPointF(160.0, 70.0), 1.0, Qt.KeyboardModifier.NoModifier)
        tool.on_move(QPointF(200.0, 70.0), 1.0, Qt.KeyboardModifier.NoModifier)
        tool.on_release(QPointF(200.0, 70.0), 1.0, Qt.KeyboardModifier.NoModifier)

        self.assertTrue(scene.current_page.strokes)
        stroke = scene.current_page.strokes[-1]
        self.assertEqual(stroke.shape, "rectangle")
        xs = [p.x for p in stroke.points]
        self.assertGreater(max(xs) - min(xs), 120.0)

    def test_continuous_movement_does_not_trigger_hold_conversion(self) -> None:
        scene = _DummyScene()
        scene.current_page = scene._Page()
        tool = PenTool(scene, shape_recognition_mode="auto")

        path = [
            (20.0, 20.0),
            (120.0, 20.0),
            (120.0, 120.0),
            (20.0, 120.0),
            (20.0, 20.0),
            (120.0, 20.0),
        ]
        start_x, start_y = path[0]
        tool.on_press(QPointF(start_x, start_y), 1.0, Qt.KeyboardModifier.NoModifier)

        for x, y in path[1:]:
            tool.on_move(QPointF(x, y), 1.0, Qt.KeyboardModifier.NoModifier)
            self.assertFalse(tool._hold_shape_recognized)

        tool.on_release(
            QPointF(path[-1][0], path[-1][1]), 1.0, Qt.KeyboardModifier.NoModifier
        )

        self.assertTrue(scene.current_page.strokes)
        self.assertIsNone(scene.current_page.strokes[-1].shape)

    def test_shift_mode_recognition_does_not_latch_after_shift_release(self) -> None:
        scene = _DummyScene()
        scene.current_page = scene._Page()
        tool = PenTool(scene, shape_recognition_mode="shift")

        path = [
            (20.0, 20.0),
            (120.0, 20.0),
            (120.0, 120.0),
            (20.0, 120.0),
            (20.0, 20.0),
        ]
        start_x, start_y = path[0]
        tool.on_press(QPointF(start_x, start_y), 1.0, Qt.KeyboardModifier.ShiftModifier)
        for x, y in path[1:]:
            tool.on_move(QPointF(x, y), 1.0, Qt.KeyboardModifier.ShiftModifier)

        self.assertIsNotNone(tool._last_input_pos)
        if tool._last_input_pos is not None:
            hold_probe = QPointF(
                tool._last_input_pos.x() + (tool._min_move_distance * 0.25),
                tool._last_input_pos.y(),
            )
            tool.on_move(hold_probe, 1.0, Qt.KeyboardModifier.NoModifier)

        self.assertFalse(tool._hold_timer.isActive())

        tool._on_hold_recognition_timeout()
        self.assertFalse(tool._hold_shape_recognized)

        tool.on_release(QPointF(20.0, 20.0), 1.0, Qt.KeyboardModifier.NoModifier)

        self.assertTrue(scene.current_page.strokes)
        self.assertIsNone(scene.current_page.strokes[-1].shape)

    def test_noisy_line_is_still_recognized_as_line(self) -> None:
        stroke = Stroke()
        points: list[Point] = []
        segments = 70
        for i in range(segments + 1):
            t = i / segments
            x = 15.0 + 220.0 * t
            y = 45.0 + 1.6 * math.sin(14.0 * t) + 0.9 * math.sin(37.0 * t)
            points.append(Point(x, y, 1.0, t))
        stroke.points = points

        recognized = self.tool._recognize_shape(stroke)

        self.assertIsNotNone(recognized)
        if recognized is None:
            return
        shape, _ = recognized
        self.assertEqual(shape, "line")

    def test_closed_scribble_is_not_forced_into_rectangle(self) -> None:
        stroke = Stroke()
        points: list[Point] = []
        cx = 140.0
        cy = 110.0
        loops = 2.5
        segments = 150
        for i in range(segments + 1):
            t = i / segments
            angle = 2.0 * math.pi * loops * t
            radius = 28.0 + 22.0 * t + 9.0 * math.sin(11.0 * t)
            points.append(
                Point(
                    cx + math.cos(angle) * radius,
                    cy + math.sin(angle) * radius,
                    1.0,
                    t,
                )
            )
        points.append(Point(points[0].x, points[0].y, 1.0, 1.01))
        stroke.points = points

        recognized = self.tool._recognize_shape(stroke)
        self.assertIsNone(recognized)


if __name__ == "__main__":
    unittest.main()
