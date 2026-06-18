"""Structural tests for the equation edit controller (Phase 2)."""

from __future__ import annotations

import unittest

from src.core.math_edit import (
    MathEditController,
    command_suggestions,
    construct_slots,
    first_slot,
    iter_slots,
    owner_of_slot,
)
from src.core.math_model import (
    Accent,
    Atom,
    Fraction,
    Matrix,
    Root,
    Row,
    Script,
    new_fraction,
    new_matrix,
    symbol_atom,
)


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


class MatrixEditTests(unittest.TestCase):
    def test_cells_are_slots_in_row_major_order(self) -> None:
        mat = new_matrix(2, 2, "pmatrix")
        slots = construct_slots(mat)
        self.assertEqual(
            slots, [mat.rows[0][0], mat.rows[0][1], mat.rows[1][0], mat.rows[1][1]]
        )

    def test_first_slot_is_top_left(self) -> None:
        mat = new_matrix(2, 3, "bmatrix")
        self.assertIs(first_slot(mat), mat.rows[0][0])

    def test_tab_walks_every_cell(self) -> None:
        root = Row([new_matrix(2, 2, "pmatrix")])
        c = MathEditController("eq", root)
        # root + 4 cells are all tab-navigable slots.
        self.assertEqual(len(iter_slots(root)), 5)
        c.cursor_row = root
        c.cursor_index = 0
        visited = {id(root)}
        for _ in range(4):
            c.tab(forward=True)
            visited.add(id(c.cursor_row))
        self.assertEqual(len(visited), 5)


class CommandAutocompleteTests(unittest.TestCase):
    @staticmethod
    def _type(c: MathEditController, s: str) -> None:
        for ch in s:
            c.type_char(ch)

    def test_command_builds_fraction(self) -> None:
        c = controller()
        self._type(c, "\\frac ")
        self.assertEqual(len(c.root.children), 1)
        self.assertIsInstance(c.root.children[0], Fraction)
        self.assertFalse(c.command_active)

    def test_command_builds_sqrt(self) -> None:
        c = controller()
        self._type(c, "\\sqrt ")
        self.assertIsInstance(c.root.children[0], Root)

    def test_command_builds_accent(self) -> None:
        c = controller()
        self._type(c, "\\vec ")
        self.assertIsInstance(c.root.children[0], Accent)

    def test_command_inserts_symbol(self) -> None:
        c = controller()
        self._type(c, "\\alpha ")
        self.assertEqual(c.root.to_latex(), r"\alpha")

    def test_nonletter_terminates_then_inserts(self) -> None:
        c = controller()
        self._type(c, "\\alpha+")
        self.assertEqual(c.root.to_latex(), r"\alpha+")

    def test_commit_without_terminator(self) -> None:
        c = controller()
        self._type(c, "\\sqrt")
        self.assertTrue(c.command_active)
        c.commit_command()
        self.assertIsInstance(c.root.children[0], Root)

    def test_unknown_command_stays_literal(self) -> None:
        c = controller()
        self._type(c, "\\zzz ")
        self.assertEqual(c.root.to_latex(), r"\zzz")

    def test_escape_cancels_to_literal(self) -> None:
        c = controller()
        self._type(c, "\\al")
        c.cancel_command()
        self.assertFalse(c.command_active)
        self.assertEqual(c.root.to_latex(), r"\al")

    def test_backspace_edits_buffer(self) -> None:
        c = controller()
        self._type(c, "\\alp")
        c.backspace()  # drop the 'p'; buffer -> "al"
        self._type(c, "pha ")  # "al" + "pha" -> "alpha"
        self.assertEqual(c.root.to_latex(), r"\alpha")


class MatrixStructureTests(unittest.TestCase):
    def _editor_in_cell(self, rows=2, cols=2):
        m = new_matrix(rows, cols, "pmatrix")
        c = controller(Row([m]))
        c.cursor_row = m.rows[0][0]
        c.cursor_index = 0
        return c, m

    def test_in_matrix_detection(self) -> None:
        c, _ = self._editor_in_cell()
        self.assertTrue(c.in_matrix)
        c.cursor_row = c.root
        self.assertFalse(c.in_matrix)

    def test_add_row_below_and_above(self) -> None:
        c, m = self._editor_in_cell()
        self.assertTrue(c.add_matrix_row(below=True))
        self.assertEqual(m.n_rows, 3)
        self.assertTrue(c.add_matrix_row(below=False))
        self.assertEqual(m.n_rows, 4)
        self.assertIs(c.cursor_row, m.rows[c.matrix_context()[1]][0])

    def test_add_and_remove_column(self) -> None:
        c, m = self._editor_in_cell()
        self.assertTrue(c.add_matrix_column(after=True))
        self.assertEqual(m.n_cols, 3)
        self.assertTrue(c.remove_matrix_column())
        self.assertEqual(m.n_cols, 2)

    def test_cannot_shrink_below_one(self) -> None:
        c, m = self._editor_in_cell(rows=1, cols=1)
        self.assertFalse(c.remove_matrix_row())
        self.assertFalse(c.remove_matrix_column())
        self.assertEqual((m.n_rows, m.n_cols), (1, 1))

    def test_ops_noop_outside_matrix(self) -> None:
        c = controller()
        self.assertFalse(c.add_matrix_row())
        self.assertFalse(c.add_matrix_column())


class SuggestionTests(unittest.TestCase):
    @staticmethod
    def _type(c: MathEditController, s: str) -> None:
        for ch in s:
            c.type_char(ch)

    def test_prefix_match_and_preview(self) -> None:
        out = command_suggestions("inf")
        self.assertEqual(out, [("infty", "∞")])

    def test_empty_prefix_yields_nothing(self) -> None:
        self.assertEqual(command_suggestions(""), [])

    def test_shortest_match_ranks_first(self) -> None:
        names = [name for name, _ in command_suggestions("pi")]
        self.assertIn("pi", names)
        self.assertLess(names.index("pi"), names.index("varpi"))

    def test_limit_is_respected(self) -> None:
        self.assertLessEqual(len(command_suggestions("a", limit=3)), 3)

    def test_editor_exposes_live_suggestions(self) -> None:
        c = controller()
        self._type(c, "\\fra")
        self.assertEqual(c.command_buffer, "fra")
        self.assertIn("frac", [name for name, _ in c.suggestions()])

    def test_accept_suggestion_overrides_typed_text(self) -> None:
        c = controller()
        self._type(c, "\\inf")  # only "\inf" is in the document
        self.assertTrue(c.commit_command("infty"))
        self.assertEqual(c.root.to_latex(), r"\infty")

    def test_no_suggestions_when_idle(self) -> None:
        c = controller()
        self.assertEqual(c.suggestions(), [])
        self.assertEqual(c.command_buffer, "")


if __name__ == "__main__":
    unittest.main()
