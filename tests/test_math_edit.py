"""Structural tests for the equation edit controller (Phase 2)."""

from __future__ import annotations

import unittest

from src.core.math_edit import MathEditController, iter_slots, owner_of_slot
from src.core.math_model import Atom, Fraction, Row, Script, new_fraction, symbol_atom


def controller(root: Row | None = None) -> MathEditController:
    return MathEditController("eq", root if root is not None else Row())


class TypeToBuildTests(unittest.TestCase):
    def test_type_fraction(self) -> None:
        c = controller()
        for ch in "1/2":
            c.type_char(ch)
        self.assertEqual(c.root.to_latex(), r"\frac{1}{2}")

    def test_fraction_pulls_preceding_term(self) -> None:
        c = controller()
        for ch in "x/y":
            c.type_char(ch)
        self.assertEqual(c.root.to_latex(), r"\frac{x}{y}")
        # Caret should be in the denominator after building.
        self.assertIs(c.cursor_row, c.root.children[0].den)

    def test_superscript(self) -> None:
        c = controller()
        for ch in "x^2":
            c.type_char(ch)
        self.assertEqual(c.root.to_latex(), "x^{2}")

    def test_subscript(self) -> None:
        c = controller()
        for ch in "a_i":
            c.type_char(ch)
        self.assertEqual(c.root.to_latex(), "a_{i}")

    def test_sup_then_sub_same_base(self) -> None:
        c = controller()
        for ch in "x^2":
            c.type_char(ch)
        # Step out of the superscript to just after the script node, then
        # add a subscript onto the same base.
        c.move_horizontal(right=True)
        c.type_char("_")
        c.type_char("3")
        self.assertEqual(c.root.to_latex(), "x_{3}^{2}")


class NavigationTests(unittest.TestCase):
    def test_insert_fraction_lands_in_numerator(self) -> None:
        c = controller()
        c.insert_node(new_fraction())
        frac = c.root.children[0]
        self.assertIs(c.cursor_row, frac.num)

    def test_tab_cycles_slots(self) -> None:
        c = controller()
        c.insert_node(new_fraction())
        frac = c.root.children[0]
        self.assertIs(c.cursor_row, frac.num)
        c.tab()
        self.assertIs(c.cursor_row, frac.den)

    def test_iter_slots_order(self) -> None:
        root = Row([Fraction(Row([Atom("1")]), Row([Atom("2")]))])
        slots = iter_slots(root)
        self.assertEqual(slots[0], root)
        self.assertEqual(len(slots), 3)  # root, num, den

    def test_owner_of_slot(self) -> None:
        num = Row([Atom("1")])
        den = Row([Atom("2")])
        frac = Fraction(num, den)
        root = Row([frac])
        owner = owner_of_slot(root, den)
        self.assertIsNotNone(owner)
        container, index, construct = owner
        self.assertIs(container, root)
        self.assertEqual(index, 0)
        self.assertIs(construct, frac)
        self.assertIsNone(owner_of_slot(root, root))


class DeletionTests(unittest.TestCase):
    def test_backspace_deletes_atom(self) -> None:
        c = controller()
        for ch in "ab":
            c.type_char(ch)
        c.backspace()
        self.assertEqual(c.root.to_latex(), "a")

    def test_backspace_at_slot_start_unwraps_empty_construct(self) -> None:
        c = controller()
        c.insert_node(new_fraction())  # caret in empty numerator
        self.assertEqual(len(c.root.children), 1)
        c.backspace()  # empty fraction -> removed
        self.assertEqual(len(c.root.children), 0)
        self.assertIs(c.cursor_row, c.root)

    def test_backspace_steps_out_of_filled_construct(self) -> None:
        c = controller()
        for ch in "1/2":
            c.type_char(ch)
        # caret in denominator after '2'; go to denominator start
        c.cursor_index = 0
        c.backspace()  # not empty -> step out, keep fraction
        self.assertEqual(c.root.to_latex(), r"\frac{1}{2}")
        self.assertIs(c.cursor_row, c.root)


class SymbolTests(unittest.TestCase):
    def test_insert_symbol_atom(self) -> None:
        c = controller()
        c.insert_node(symbol_atom(r"\pi"))
        self.assertEqual(c.root.to_latex(), r"\pi")


if __name__ == "__main__":
    unittest.main()
