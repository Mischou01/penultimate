"""Tests for the Qt-free structured math model (Phase 0)."""

from __future__ import annotations

import unittest

from src.core.math_model import (
    Accent,
    Atom,
    BigOp,
    Fraction,
    MathNode,
    Matrix,
    Root,
    Row,
    Script,
    SYMBOL_GLYPHS,
    from_latex,
    new_accent,
    new_fraction,
    new_matrix,
    new_root,
    symbol_atom,
)


class LatexParseTests(unittest.TestCase):
    def test_plain_atoms(self) -> None:
        row = from_latex("xy2")
        self.assertEqual(row, Row([Atom("x"), Atom("y"), Atom("2")]))

    def test_fraction(self) -> None:
        row = from_latex(r"\frac{1}{2}")
        self.assertEqual(row, Row([Fraction(Row([Atom("1")]), Row([Atom("2")]))]))

    def test_nested_fraction(self) -> None:
        row = from_latex(r"\frac{a}{\frac{b}{c}}")
        inner = Fraction(Row([Atom("b")]), Row([Atom("c")]))
        self.assertEqual(row, Row([Fraction(Row([Atom("a")]), Row([inner]))]))

    def test_sqrt(self) -> None:
        self.assertEqual(from_latex(r"\sqrt{x}"), Row([Root(Row([Atom("x")]))]))

    def test_nth_root(self) -> None:
        row = from_latex(r"\sqrt[3]{x}")
        self.assertEqual(row, Row([Root(Row([Atom("x")]), Row([Atom("3")]))]))

    def test_sqrt_no_brace(self) -> None:
        # \sqrt x grabs a single following nucleus.
        self.assertEqual(from_latex(r"\sqrt x"), Row([Root(Row([Atom("x")]))]))

    def test_superscript(self) -> None:
        row = from_latex("x^2")
        self.assertEqual(row, Row([Script(Row([Atom("x")]), sup=Row([Atom("2")]))]))

    def test_sub_and_sup(self) -> None:
        row = from_latex("x_i^2")
        self.assertEqual(
            row,
            Row([Script(Row([Atom("x")]), sup=Row([Atom("2")]), sub=Row([Atom("i")]))]),
        )

    def test_braced_script(self) -> None:
        row = from_latex("x^{i+1}")
        self.assertEqual(
            row,
            Row([Script(Row([Atom("x")]), sup=Row([Atom("i"), Atom("+"), Atom("1")]))]),
        )

    def test_bigop_with_limits(self) -> None:
        row = from_latex(r"\sum_{i=0}^{n}")
        node = row.children[0]
        assert isinstance(node, BigOp)
        self.assertEqual(node.op, r"\sum")
        self.assertEqual(node.lower, Row([Atom("i"), Atom("="), Atom("0")]))
        self.assertEqual(node.upper, Row([Atom("n")]))

    def test_symbol(self) -> None:
        row = from_latex(r"\alpha+\beta")
        self.assertEqual(
            row, Row([Atom("α", latex=r"\alpha"), Atom("+"), Atom("β", latex=r"\beta")])
        )

    def test_tolerates_unbalanced(self) -> None:
        # Should not raise; partial input is expected during live typing.
        row = from_latex(r"\frac{1}{")
        self.assertIsInstance(row, Row)


class LatexRoundTripTests(unittest.TestCase):
    CASES = [
        r"\frac{1}{2}",
        r"\sqrt{x+1}",
        r"\sqrt[3]{x}",
        r"\frac{a}{\frac{b}{c}}",
        r"x^{2}",
        r"x_{i}",
        r"\sum_{i=0}^{n}",
        r"\alpha+\beta",
        r"\hat{x}",
        r"\vec{v}",
        r"\bar{y}",
        r"\tilde{a}",
        r"\dot{x}",
        r"\overline{ab}",
        r"\mathbb{R}",
        r"\mathbb{Z}",
    ]

    def test_latex_roundtrips_through_model(self) -> None:
        for case in self.CASES:
            with self.subTest(case=case):
                self.assertEqual(from_latex(case).to_latex(), case)

    def test_model_roundtrips_through_dict(self) -> None:
        for case in self.CASES:
            with self.subTest(case=case):
                row = from_latex(case)
                clone = MathNode.from_dict(row.to_dict())
                self.assertEqual(row, clone)


class NumberSetTests(unittest.TestCase):
    def test_shorthand_renders_and_exports_mathbb(self) -> None:
        atom = symbol_atom(r"\R")
        self.assertEqual(atom.text, "ℝ")
        self.assertEqual(atom.to_latex(), r"\mathbb{R}")

    def test_shorthand_parses_to_mathbb(self) -> None:
        self.assertEqual(from_latex(r"\R").to_latex(), r"\mathbb{R}")

    def test_mathbb_parses_to_glyph(self) -> None:
        row = from_latex(r"\mathbb{Q}")
        self.assertEqual(row.children[0].text, "ℚ")


class HelpersTests(unittest.TestCase):
    def test_new_fraction_has_empty_slots(self) -> None:
        frac = new_fraction()
        self.assertTrue(frac.num.is_empty())
        self.assertTrue(frac.den.is_empty())

    def test_new_root_nth_has_index(self) -> None:
        self.assertIsNone(new_root().index)
        self.assertIsNotNone(new_root(nth=True).index)

    def test_symbol_atom(self) -> None:
        atom = symbol_atom(r"\pi")
        self.assertEqual(atom.text, SYMBOL_GLYPHS[r"\pi"])
        self.assertEqual(atom.to_latex(), r"\pi")

    def test_new_accent_has_empty_nucleus(self) -> None:
        acc = new_accent("vec")
        self.assertEqual(acc.kind, "vec")
        self.assertTrue(acc.nucleus.is_empty())

    def test_accent_parses(self) -> None:
        row = from_latex(r"\hat{x}")
        self.assertEqual(row, Row([Accent(Row([Atom("x")]), "hat")]))

    def test_new_matrix_dimensions(self) -> None:
        mat = new_matrix(3, 2, "bmatrix")
        self.assertEqual((mat.n_rows, mat.n_cols), (3, 2))
        self.assertEqual(mat.delim, "bmatrix")
        self.assertTrue(all(cell.is_empty() for row in mat.rows for cell in row))


class MatrixTests(unittest.TestCase):
    def test_parses_cells(self) -> None:
        mat = from_latex(r"\begin{pmatrix}a & b \\ c & d\end{pmatrix}").children[0]
        self.assertIsInstance(mat, Matrix)
        self.assertEqual(
            [[c.to_latex() for c in row] for row in mat.rows],
            [["a", "b"], ["c", "d"]],
        )
        self.assertEqual(mat.delim, "pmatrix")

    def test_column_vector(self) -> None:
        mat = from_latex(r"\begin{bmatrix}1 \\ 2\end{bmatrix}").children[0]
        self.assertEqual((mat.n_rows, mat.n_cols), (2, 1))

    def test_latex_round_trip(self) -> None:
        mat = from_latex(r"\begin{vmatrix}1 & 2 \\ 3 & 4\end{vmatrix}").children[0]
        self.assertEqual(from_latex(mat.to_latex()).children[0], mat)

    def test_dict_round_trip(self) -> None:
        mat = from_latex(r"\begin{pmatrix}x^2 & y \\ z & w\end{pmatrix}").children[0]
        self.assertEqual(MathNode.from_dict(mat.to_dict()), mat)

    def test_unknown_env_falls_back(self) -> None:
        mat = from_latex(r"\begin{zmatrix}a\end{zmatrix}").children[0]
        self.assertEqual(mat.delim, "matrix")


if __name__ == "__main__":
    unittest.main()
