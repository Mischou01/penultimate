"""Tests for page text-box/background serialization and latex conversion."""

from __future__ import annotations

import unittest

from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication

from src.core.canvas_scene import CanvasScene
from src.core.canvas_view import CanvasView
from src.core.page_header_item import PageHeaderItem
from src.core.tools import CanvasTool, ToolType
from src.model.page import BackgroundStyle, Page, PageLayout, RulerStyle
from src.model.stroke import Point, Stroke
from src.model.text_box import TextBox


class _NoOpCursorTool(CanvasTool):
    tool_type = ToolType.SELECT

    def __init__(self, scene: CanvasScene, cursor: Qt.CursorShape):
        super().__init__(scene)
        self._cursor = cursor

    def get_cursor(self):
        return self._cursor

    def on_press(self, pos: QPointF, pressure: float, modifiers) -> None:
        return

    def on_move(self, pos: QPointF, pressure: float, modifiers) -> None:
        return

    def on_release(self, pos: QPointF, pressure: float, modifiers) -> None:
        return


class _FakeTabletEvent:
    def __init__(self, event_type: QEvent.Type, position: QPointF):
        self._event_type = event_type
        self._position = position
        self.accepted = False

    def type(self) -> QEvent.Type:
        return self._event_type

    def position(self) -> QPointF:
        return self._position

    def pressure(self) -> float:
        return 1.0

    def modifiers(self) -> Qt.KeyboardModifier:
        return Qt.KeyboardModifier.NoModifier

    def accept(self) -> None:
        self.accepted = True


class PageTextAndBackgroundTests(unittest.TestCase):
    _app: QApplication | None = None

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._app = QApplication.instance() or QApplication([])

    def test_page_round_trip_with_text_boxes_and_custom_background(self) -> None:
        page = Page(
            uid="p1",
            title="Rich",
            background=BackgroundStyle.CUSTOM,
            background_image_path="/tmp/bg.png",
            text_boxes=[
                TextBox(
                    uid="t1", x=10.0, y=20.0, width=200.0, height=90.0, html="<b>Hi</b>"
                ),
            ],
        )

        serialized = page.to_dict()
        restored = Page.from_dict(serialized)

        self.assertEqual(restored.background, BackgroundStyle.CUSTOM)
        self.assertEqual(restored.background_image_path, "/tmp/bg.png")
        self.assertEqual(len(restored.text_boxes), 1)
        self.assertEqual(restored.text_boxes[0].uid, "t1")
        self.assertEqual(restored.text_boxes[0].html, "<b>Hi</b>")

    def test_latex_minimal_conversion(self) -> None:
        text = CanvasScene.convert_latex_to_text(r"\alpha^2 + x_2 + \beta_{10}")
        self.assertEqual(text, "α² + x₂ + β₁₀")

    def test_latex_conversion_covers_symbols_fraction_sqrt_and_text(self) -> None:
        text = CanvasScene.convert_latex_to_text(
            r"\sqrt{x} + \frac{a+b}{c} \leq \infty \text{units}"
        )
        self.assertEqual(text, "√(x) + (a+b)/(c) ≤ ∞ units")

    def test_latex_conversion_covers_reported_inline_examples(self) -> None:
        text = CanvasScene.convert_latex_to_text(
            r"\pi, \pm, \cdot, \approx, \sum_{i=1}^{n} i, [\frac{a}{b}], \infty"
        )
        self.assertEqual(text, "π, ±, ·, ≈, ∑ᵢ₌₁ⁿ i, [(a)/(b)], ∞")

    def test_latex_conversion_supports_nested_fraction_braces(self) -> None:
        text = CanvasScene.convert_latex_to_text(r"\frac{1}{\frac{a}{b}}")
        self.assertEqual(text, "(1)/((a)/(b))")

    def test_latex_html_conversion_renders_inline_fraction_markup(self) -> None:
        html = CanvasScene.convert_latex_to_html(r"\frac{a+b}{c}")
        self.assertIn("display:inline-block", html)
        self.assertIn("&#8260;", html)
        self.assertIn("a+b", html)
        self.assertIn("c", html)
        self.assertNotIn("<table", html)

    def test_latex_html_conversion_supports_nested_fractions(self) -> None:
        html = CanvasScene.convert_latex_to_html(r"\frac{1}{\frac{a}{b}}")
        self.assertGreaterEqual(html.count("&#8260;"), 2)
        self.assertNotIn("<table", html)

    def test_latex_html_conversion_preserves_unsupported_commands(self) -> None:
        html = CanvasScene.convert_latex_to_html(r"\unknown{z}")
        self.assertEqual(html, r"\unknown{z}")

    def test_latex_html_conversion_preserves_malformed_fraction(self) -> None:
        html = CanvasScene.convert_latex_to_html(r"\frac{a}")
        self.assertEqual(html, r"\frac{a}")

    def test_latex_html_conversion_preserves_malformed_sqrt(self) -> None:
        html = CanvasScene.convert_latex_to_html(r"\sqrt{a")
        self.assertEqual(html, r"\sqrt{a")

    def test_latex_html_conversion_preserves_malformed_unsupported_group(self) -> None:
        html = CanvasScene.convert_latex_to_html(r"\unknown{z")
        self.assertEqual(html, r"\unknown{z")

    def test_latex_html_conversion_escapes_literal_text(self) -> None:
        html = CanvasScene.convert_latex_to_html(r"1 < 2 & \text{a < b}")
        self.assertIn("1 &lt; 2 &amp;", html)
        self.assertIn("a &lt; b", html)

    def test_latex_html_conversion_supports_script_command_arguments(self) -> None:
        html = CanvasScene.convert_latex_to_html(r"x^\alpha + y_\beta")
        self.assertEqual(html, "x<sup>α</sup> + y<sub>β</sub>")

    def test_latex_html_conversion_preserves_incomplete_script_operators(self) -> None:
        html_sup = CanvasScene.convert_latex_to_html(r"x^")
        html_sub = CanvasScene.convert_latex_to_html(r"x_")
        self.assertEqual(html_sup, "x^")
        self.assertEqual(html_sub, "x_")

    def test_latex_html_conversion_preserves_malformed_braced_scripts(self) -> None:
        html_sup = CanvasScene.convert_latex_to_html(r"x^{2")
        html_sub = CanvasScene.convert_latex_to_html(r"x_{i")
        self.assertEqual(html_sup, "x^{2")
        self.assertEqual(html_sub, "x_{i")

    def test_stroke_line_style_round_trip_defaults_and_explicit(self) -> None:
        stroke = Stroke(uid="s1", color="#111111", base_width=3.0, line_style="dashed")
        stroke.points = [Point(0.0, 0.0), Point(10.0, 10.0)]
        restored = Stroke.from_dict(stroke.to_dict())
        self.assertEqual(restored.line_style, "dashed")

        legacy = {
            "uid": "legacy",
            "color": "#000000",
            "base_width": 2.0,
            "tool": "pen",
            "shape": None,
            "created_at": 0.0,
            "points": [(0.0, 0.0, 1.0, 0.0), (1.0, 1.0, 1.0, 0.1)],
        }
        legacy_restored = Stroke.from_dict(legacy)
        self.assertEqual(legacy_restored.line_style, "solid")

    def test_text_box_rotation_round_trip(self) -> None:
        text_box = TextBox(
            uid="t2", x=5.0, y=9.0, width=180.0, height=70.0, rotation=32.5, html="x"
        )
        restored = TextBox.from_dict(text_box.to_dict())
        self.assertEqual(restored.rotation, 32.5)

    def test_layout_round_trip_for_new_layouts(self) -> None:
        for layout in (
            PageLayout.SEMI_INFINITE,
            PageLayout.A4_INFINITE,
            PageLayout.A5_INFINITE,
        ):
            page = Page(uid="px", layout=layout)
            restored = Page.from_dict(page.to_dict())
            self.assertEqual(restored.layout, layout)
            self.assertIsNone(restored.size_px)

    def test_fixed_layouts_still_have_fixed_size(self) -> None:
        self.assertIsNotNone(Page(layout=PageLayout.A4).size_px)
        self.assertIsNotNone(Page(layout=PageLayout.A5).size_px)

    def test_unknown_layout_falls_back_to_infinite(self) -> None:
        raw = {
            "uid": "p-legacy",
            "title": "Legacy",
            "layout": "unknown-layout",
            "background": "blank",
            "strokes": [],
            "text_boxes": [],
        }
        restored = Page.from_dict(raw)
        self.assertEqual(restored.layout, PageLayout.INFINITE)
        self.assertIsNone(restored.size_px)

    def test_ruler_round_trip(self) -> None:
        page = Page(
            uid="r1",
            ruler_style=RulerStyle.PROTRACTOR,
            ruler_angle_deg=45.0,
            ruler_center_x=333.0,
            ruler_center_y=444.0,
        )
        restored = Page.from_dict(page.to_dict())
        self.assertEqual(restored.ruler_style, RulerStyle.PROTRACTOR)
        self.assertEqual(restored.ruler_angle_deg, 45.0)
        self.assertEqual(restored.ruler_center_x, 333.0)
        self.assertEqual(restored.ruler_center_y, 444.0)

    def test_ruler_center_fallback_for_legacy_or_invalid_data(self) -> None:
        restored = Page.from_dict(
            {
                "uid": "legacy-ruler",
                "title": "Legacy",
                "layout": "infinite",
                "background": "blank",
                "ruler_center_x": "bad",
                "ruler_center_y": None,
                "strokes": [],
                "text_boxes": [],
            }
        )
        self.assertEqual(restored.ruler_center_x, 120.0)
        self.assertEqual(restored.ruler_center_y, 110.0)

    def test_a4_and_a5_infinite_have_template_sizes(self) -> None:
        a4 = Page(layout=PageLayout.A4_INFINITE).layout_template_size_px
        a5 = Page(layout=PageLayout.A5_INFINITE).layout_template_size_px
        self.assertIsNotNone(a4)
        self.assertIsNotNone(a5)
        if a4 is None or a5 is None:
            return
        self.assertGreater(a4[0], a5[0])
        self.assertGreater(a4[1], a5[1])

    def test_load_page_a4_infinite_scene_rect_uses_template_width_with_margin(
        self,
    ) -> None:
        scene = CanvasScene()
        page = Page(layout=PageLayout.A4_INFINITE)
        scene.load_page(page)

        template = page.layout_template_size_px
        self.assertIsNotNone(template)
        if template is None:
            return

        rect = scene.sceneRect()
        self.assertAlmostEqual(rect.left(), -220.0, places=6)
        self.assertAlmostEqual(rect.right(), template[0] + 220.0, places=6)

    def test_non_fixed_scene_rect_growth_follows_layout_rules(self) -> None:
        # Infinite pages can grow in any direction.
        infinite_scene = CanvasScene()
        infinite_scene.load_page(Page(layout=PageLayout.INFINITE))
        infinite_scene.ensure_scene_rect_covers_point(QPointF(-6000.0, 3400.0))
        infinite_rect = infinite_scene.sceneRect()
        self.assertLessEqual(infinite_rect.left(), -6000.0)
        self.assertGreaterEqual(infinite_rect.bottom(), 3400.0)

        # Semi-infinite pages keep left/top clamped to zero.
        semi_scene = CanvasScene()
        semi_scene.load_page(Page(layout=PageLayout.SEMI_INFINITE))
        semi_scene.ensure_scene_rect_covers_point(QPointF(-300.0, -400.0))
        semi_scene.ensure_scene_rect_covers_point(QPointF(4200.0, 3900.0))
        semi_rect = semi_scene.sceneRect()
        self.assertAlmostEqual(semi_rect.left(), 0.0, places=6)
        self.assertAlmostEqual(semi_rect.top(), 0.0, places=6)
        self.assertGreaterEqual(semi_rect.right(), 4200.0)
        self.assertGreaterEqual(semi_rect.bottom(), 3900.0)

        # A5-infinite pages keep template-based X bounds while Y can grow both ways.
        a5_scene = CanvasScene()
        a5_page = Page(layout=PageLayout.A5_INFINITE)
        a5_scene.load_page(a5_page)
        before = a5_scene.sceneRect()
        a5_scene.ensure_scene_rect_covers_point(QPointF(99_999.0, 5000.0))
        a5_scene.ensure_scene_rect_covers_point(QPointF(-99_999.0, -4500.0))
        after = a5_scene.sceneRect()
        self.assertAlmostEqual(after.left(), before.left(), places=6)
        self.assertAlmostEqual(after.right(), before.right(), places=6)
        self.assertLessEqual(after.top(), -4500.0)
        self.assertGreaterEqual(after.bottom(), 5000.0)

    def test_set_ruler_center_emits_change_signal_once_per_update(self) -> None:
        scene = CanvasScene()
        scene.load_page(Page(layout=PageLayout.INFINITE))
        emissions: list[int] = []
        scene.ruler_center_changed.connect(lambda: emissions.append(1))

        changed = scene.set_ruler_center(QPointF(400.0, 300.0))
        unchanged = scene.set_ruler_center(QPointF(400.0, 300.0))

        self.assertTrue(changed)
        self.assertFalse(unchanged)
        self.assertEqual(len(emissions), 1)

    def test_header_anchor_position_respects_layout_categories(self) -> None:
        scene = CanvasScene()

        # Infinite canvas centres the heading on the origin (x=0), like the
        # fixed/templated layouts below.
        scene.load_page(Page(layout=PageLayout.INFINITE))
        infinite_anchor = scene.header_anchor_position()
        self.assertIsNotNone(infinite_anchor)
        if infinite_anchor is not None:
            self.assertAlmostEqual(infinite_anchor.x(), 0.0, places=6)

        scene.load_page(Page(layout=PageLayout.SEMI_INFINITE))
        semi_anchor = scene.header_anchor_position()
        self.assertIsNotNone(semi_anchor)
        if semi_anchor is not None:
            self.assertAlmostEqual(semi_anchor.x(), 26.0, places=6)

        fixed_page = Page(layout=PageLayout.A4)
        scene.load_page(fixed_page)
        fixed_anchor = scene.header_anchor_position()
        self.assertIsNotNone(fixed_anchor)
        self.assertIsNotNone(fixed_page.size_px)
        if fixed_anchor is not None and fixed_page.size_px is not None:
            self.assertAlmostEqual(
                fixed_anchor.x(), fixed_page.size_px[0] * 0.5, places=6
            )

        templated_page = Page(layout=PageLayout.A5_INFINITE)
        scene.load_page(templated_page)
        templated_anchor = scene.header_anchor_position()
        self.assertIsNotNone(templated_anchor)
        self.assertIsNotNone(templated_page.layout_template_size_px)
        if (
            templated_anchor is not None
            and templated_page.layout_template_size_px is not None
        ):
            self.assertAlmostEqual(
                templated_anchor.x(),
                templated_page.layout_template_size_px[0] * 0.5,
                places=6,
            )

    def test_set_page_header_title_updates_model_and_emits_signal(self) -> None:
        scene = CanvasScene()
        page = Page(title="Old", layout=PageLayout.INFINITE)
        scene.load_page(page)
        emitted: list[str] = []
        scene.page_title_changed.connect(emitted.append)

        scene.set_page_header_title("  New Title  ")

        self.assertEqual(page.title, "New Title")
        self.assertEqual(emitted, ["New Title"])

    def test_space_key_does_not_toggle_pan_while_page_header_editing(self) -> None:
        scene = CanvasScene()
        page = Page(title="Header", layout=PageLayout.INFINITE)
        scene.load_page(page)
        view = CanvasView(scene)

        header = next(
            item for item in scene.items() if isinstance(item, PageHeaderItem)
        )
        header.begin_editing()
        scene.setFocusItem(header)

        press = QKeyEvent(
            QEvent.Type.KeyPress,
            Qt.Key.Key_Space,
            Qt.KeyboardModifier.NoModifier,
            " ",
        )
        release = QKeyEvent(
            QEvent.Type.KeyRelease,
            Qt.Key.Key_Space,
            Qt.KeyboardModifier.NoModifier,
            " ",
        )

        view.keyPressEvent(press)
        view.keyReleaseEvent(release)

        self.assertFalse(view._space_held)

    def test_tablet_press_applies_tool_cursor_without_prior_mouse_move(self) -> None:
        scene = CanvasScene()
        scene.load_page(Page(layout=PageLayout.A4))
        view = CanvasView(scene)
        view.set_tool(_NoOpCursorTool(scene, Qt.CursorShape.IBeamCursor))

        view.viewport().unsetCursor()
        event = _FakeTabletEvent(QEvent.Type.TabletPress, QPointF(25.0, 25.0))

        view.tabletEvent(event)

        self.assertTrue(event.accepted)
        self.assertEqual(view.viewport().cursor().shape(), Qt.CursorShape.IBeamCursor)

    def test_tablet_press_replaces_stale_previous_tool_cursor(self) -> None:
        scene = CanvasScene()
        scene.load_page(Page(layout=PageLayout.A4))
        view = CanvasView(scene)

        view.set_tool(_NoOpCursorTool(scene, Qt.CursorShape.CrossCursor))
        view._apply_tool_cursor(QPointF(25.0, 25.0).toPoint())
        self.assertEqual(view.viewport().cursor().shape(), Qt.CursorShape.CrossCursor)

        view.set_tool(_NoOpCursorTool(scene, Qt.CursorShape.IBeamCursor))
        event = _FakeTabletEvent(QEvent.Type.TabletPress, QPointF(25.0, 25.0))

        view.tabletEvent(event)

        self.assertTrue(event.accepted)
        self.assertEqual(view.viewport().cursor().shape(), Qt.CursorShape.IBeamCursor)

    def test_page_header_paint_handles_none_painter(self) -> None:
        header = PageHeaderItem("Header")
        header.paint(None, None)
        self.assertEqual(header.toPlainText(), "Header")


if __name__ == "__main__":
    unittest.main()
