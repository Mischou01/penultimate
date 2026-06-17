"""Smoke tests for the math layout engine (Phase 1a).

Layout correctness is fundamentally visual (verified via rendered previews);
these guard against crashes and degenerate metrics under each construct.
"""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtGui import QFont  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from src.core.math_layout import layout_formula, render_to_image  # noqa: E402
from src.core.math_model import Row, from_latex  # noqa: E402


CASES = [
    r"\frac{1}{2}",
    r"\frac{x^2+1}{\sqrt{y}}",
    r"\sqrt{x+1}",
    r"\sqrt[3]{x}",
    r"x^2 + y_i",
    r"\sum_{i=0}^{n} i^2",
    r"\frac{-b \pm \sqrt{b^2-4ac}}{2a}",
    r"\hat{x} + \vec{v}",
    r"\begin{pmatrix}1 & 2 \\ 3 & 4\end{pmatrix}",
    r"\begin{bmatrix}x \\ y \\ z\end{bmatrix}",
]


class LayoutSmokeTests(unittest.TestCase):
    _app: QApplication | None = None

    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])
        cls.font = QFont("Sans Serif")
        cls.font.setPixelSize(28)

    def test_constructs_have_positive_metrics(self) -> None:
        for case in CASES:
            with self.subTest(case=case):
                box = layout_formula(from_latex(case), self.font)
                self.assertGreater(box.width, 0.0)
                self.assertGreater(box.ascent, 0.0)
                self.assertGreaterEqual(box.descent, 0.0)
                self.assertGreater(box.height, 0.0)

    def test_empty_slot_is_visible(self) -> None:
        # An empty row (the box the user tabs into) must occupy space.
        box = layout_formula(Row([]), self.font)
        self.assertGreater(box.width, 0.0)
        self.assertGreater(box.height, 0.0)

    def test_render_produces_image(self) -> None:
        image = render_to_image(from_latex(r"\frac{1}{2}"), self.font)
        self.assertFalse(image.isNull())
        self.assertGreater(image.width(), 1)
        self.assertGreater(image.height(), 1)

    def test_coefficient_gets_implicit_space(self) -> None:
        w2 = layout_formula(from_latex("2"), self.font).width
        wx = layout_formula(from_latex("x"), self.font).width
        # "2x" is a coefficient times a variable: a hair wider than 2 and x tight.
        self.assertGreater(layout_formula(from_latex("2x"), self.font).width, w2 + wx)

    def test_multidigit_number_stays_tight(self) -> None:
        w1 = layout_formula(from_latex("1"), self.font).width
        w2 = layout_formula(from_latex("2"), self.font).width
        # "12" is one number, not 1·2 — no implicit-multiplication space.
        self.assertAlmostEqual(
            layout_formula(from_latex("12"), self.font).width, w1 + w2, delta=0.01
        )


if __name__ == "__main__":
    unittest.main()
