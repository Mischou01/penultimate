"""Tests for the graph plotter's pure parsing/geometry helpers.

The Qt window itself is exercised manually; these cover the math that drives
polar/parametric sampling and the hover read-out, which are headless-testable.
"""

from __future__ import annotations

import unittest

import numpy as np

try:
    import sympy  # noqa: F401
    import matplotlib  # noqa: F401

    from src.ui.graph_plotter import (
        _nearest_point,
        _parse_parametric,
        _parse_polar,
        _split_top_comma,
    )

    _DEPS = True
except Exception:  # pragma: no cover - environment without optional deps
    _DEPS = False


@unittest.skipUnless(_DEPS, "sympy/matplotlib not installed")
class PolarParseTests(unittest.TestCase):
    def test_rose_curve_radius_bounded(self) -> None:
        sample, err = _parse_polar("sin(3*theta)")
        self.assertIsNone(err)
        theta = np.linspace(0, 2 * np.pi, 400)
        x, y = sample(theta)
        self.assertLessEqual(float(np.nanmax(np.hypot(x, y))), 1.0001)

    def test_cardioid_at_zero(self) -> None:
        sample, err = _parse_polar("1 + cos(t)")
        self.assertIsNone(err)
        x, y = sample(np.array([0.0]))
        self.assertAlmostEqual(float(x[0]), 2.0)
        self.assertAlmostEqual(float(y[0]), 0.0)


@unittest.skipUnless(_DEPS, "sympy/matplotlib not installed")
class ParametricParseTests(unittest.TestCase):
    def test_unit_circle(self) -> None:
        sample, err = _parse_parametric("cos(t), sin(t)")
        self.assertIsNone(err)
        t = np.linspace(0, 2 * np.pi, 256)
        x, y = sample(t)
        self.assertTrue(np.allclose(np.hypot(x, y), 1.0, atol=1e-6))

    def test_requires_two_components(self) -> None:
        sample, err = _parse_parametric("cos(t)")
        self.assertIsNone(sample)
        self.assertTrue(err)

    def test_split_respects_parentheses(self) -> None:
        self.assertEqual(_split_top_comma("cos(t,2), sin(t)"), ["cos(t,2)", " sin(t)"])


@unittest.skipUnless(_DEPS, "sympy/matplotlib not installed")
class NearestPointTests(unittest.TestCase):
    def test_picks_closest_sample(self) -> None:
        curves = [("f", np.array([0.0, 1.0, 2.0]), np.array([0.0, 1.0, 4.0]))]
        best = _nearest_point(curves, 1.1, 1.0, 2.0, 4.0)
        self.assertIsNotNone(best)
        assert best is not None
        _, label, x, y = best
        self.assertEqual((label, x, y), ("f", 1.0, 1.0))

    def test_all_nan_curve_ignored(self) -> None:
        curves = [("g", np.array([np.nan, np.nan]), np.array([np.nan, np.nan]))]
        self.assertIsNone(_nearest_point(curves, 0.0, 0.0, 1.0, 1.0))


if __name__ == "__main__":
    unittest.main()
