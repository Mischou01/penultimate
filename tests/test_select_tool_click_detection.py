"""Tests for SelectTool click-like gesture classification."""

from __future__ import annotations

import unittest

from PyQt6.QtCore import QPointF

from src.core.tools import SelectTool


class SelectToolClickDetectionTests(unittest.TestCase):
    def test_tiny_movement_is_click_like(self) -> None:
        points = [
            QPointF(100.0, 100.0),
            QPointF(101.2, 100.8),
            QPointF(100.9, 100.4),
        ]

        self.assertTrue(SelectTool._is_click_like(points, tolerance=9.0))

    def test_closed_loop_near_start_is_not_click_like(self) -> None:
        points = [
            QPointF(100.0, 100.0),
            QPointF(130.0, 100.0),
            QPointF(130.0, 130.0),
            QPointF(100.0, 130.0),
            QPointF(101.0, 100.5),
        ]

        self.assertFalse(SelectTool._is_click_like(points, tolerance=9.0))


if __name__ == "__main__":
    unittest.main()
