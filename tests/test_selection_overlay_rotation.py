"""Regression tests for selection overlay rotation behavior."""

from __future__ import annotations

import math
import unittest

from PyQt6.QtCore import QPointF
from PyQt6.QtWidgets import QApplication, QGraphicsScene

from src.core.media_item_graphics import MediaGraphicsItem
from src.core.tools import SelectionOverlayItem
from src.model.media_item import MediaItem


def _rotated_around(point: QPointF, pivot: QPointF, degrees: float) -> QPointF:
    radians = math.radians(degrees)
    cos_a = math.cos(radians)
    sin_a = math.sin(radians)
    dx = point.x() - pivot.x()
    dy = point.y() - pivot.y()
    return QPointF(
        pivot.x() + dx * cos_a - dy * sin_a,
        pivot.y() + dx * sin_a + dy * cos_a,
    )


class SelectionOverlayRotationTests(unittest.TestCase):
    _app: QApplication | None = None

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._app = QApplication.instance() or QApplication([])

    def test_rotating_already_rotated_item_keeps_stable_pivot(self) -> None:
        scene = QGraphicsScene()
        media = MediaItem(
            uid="m1",
            kind="image",
            x=100.0,
            y=50.0,
            width=120.0,
            height=80.0,
            rotation=90.0,
        )
        item = MediaGraphicsItem(media)
        overlay = SelectionOverlayItem()
        scene.addItem(item)
        scene.addItem(overlay)
        overlay.set_targets([item])

        handle_pos = overlay.mapToScene(overlay._rotation_handle.center())
        self.assertTrue(overlay.start_interaction(handle_pos))
        pivot = QPointF(overlay._scene_pivot)

        overlay.update_interaction(_rotated_around(handle_pos, pivot, 4.0))
        self.assertAlmostEqual(media.rotation, 94.0, places=4)
        self.assertIsNone(getattr(overlay, "_draw_angle_guide", None))

        overlay.update_interaction(_rotated_around(handle_pos, pivot, 8.0))
        self.assertAlmostEqual(media.rotation, 98.0, places=4)
        self.assertAlmostEqual(overlay._scene_pivot.x(), pivot.x(), places=4)
        self.assertAlmostEqual(overlay._scene_pivot.y(), pivot.y(), places=4)


if __name__ == "__main__":
    unittest.main()
