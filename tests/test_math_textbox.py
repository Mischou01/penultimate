"""Integration tests for interactive equations embedded in a text box."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QFocusEvent, QKeyEvent  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMenu  # noqa: E402

from src.core.math_layout import layout_formula, slot_map  # noqa: E402
from src.core.math_model import Atom, Fraction, Row, new_matrix  # noqa: E402
from src.core.text_box_item import TextBoxItem  # noqa: E402
from src.model.text_box import TextBox  # noqa: E402


def _find_action(menu: QMenu, text: str):
    for action in menu.actions():
        if action.text() == text:
            return action
    raise AssertionError(f"no action {text!r}")


class EquationIntegrationTests(unittest.TestCase):
    _app: QApplication | None = None

    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_insert_math_enters_edit_mode(self) -> None:
        item = TextBoxItem(TextBox())
        item.begin_editing()
        eqid = item.insert_math()
        self.assertIn(eqid, item._equations)
        self.assertIsNotNone(item._math_editor)
        self.assertEqual(item._math_editor.equation_id, eqid)

    def test_type_to_build_through_item(self) -> None:
        item = TextBoxItem(TextBox())
        item.begin_editing()
        eqid = item.insert_math()
        ed = item._math_editor
        for ch in "1/2":
            ed.type_char(ch)
        self.assertEqual(item._equations[eqid].to_latex(), r"\frac{1}{2}")

    @staticmethod
    def _key(key, text=""):
        return QKeyEvent(
            QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier, text
        )

    def test_backslash_key_starts_equation_and_builds(self) -> None:
        item = TextBoxItem(TextBox())
        item.begin_editing()
        item.keyPressEvent(self._key(Qt.Key.Key_Backslash, "\\"))
        self.assertIsNotNone(item._math_editor)
        self.assertTrue(item._math_editor.command_active)
        for k, t in (
            (Qt.Key.Key_F, "f"),
            (Qt.Key.Key_R, "r"),
            (Qt.Key.Key_A, "a"),
            (Qt.Key.Key_C, "c"),
            (Qt.Key.Key_Space, " "),
        ):
            item.keyPressEvent(self._key(k, t))
        eqid = item._math_editor.equation_id
        self.assertEqual(item._equations[eqid].to_latex(), r"\frac{}{}")

    def test_escape_discards_autostarted_equation(self) -> None:
        item = TextBoxItem(TextBox())
        item.begin_editing()
        item.keyPressEvent(self._key(Qt.Key.Key_Backslash, "\\"))
        self.assertEqual(len(item._equations), 1)
        item.keyPressEvent(self._key(Qt.Key.Key_Escape))
        # No equation and no stray backslash left behind.
        self.assertIsNone(item._math_editor)
        self.assertEqual(len(item._equations), 0)
        self.assertNotIn("\\", item.toPlainText())

    def test_backspace_out_of_autostarted_equation(self) -> None:
        item = TextBoxItem(TextBox())
        item.begin_editing()
        item.keyPressEvent(self._key(Qt.Key.Key_Backslash, "\\"))
        item.keyPressEvent(self._key(Qt.Key.Key_Backspace))
        self.assertIsNone(item._math_editor)
        self.assertEqual(len(item._equations), 0)

    def test_enter_in_matrix_adds_row(self) -> None:
        item = TextBoxItem(TextBox())
        item.begin_editing()
        eqid = item.insert_math(Row([new_matrix(2, 2, "pmatrix")]))
        ed = item._math_editor
        self.assertTrue(ed.in_matrix)
        before = ed.matrix_context()[0].n_rows
        item.keyPressEvent(self._key(Qt.Key.Key_Return, "\r"))
        self.assertIsNotNone(item._math_editor)  # grew the grid, didn't exit
        self.assertEqual(ed.matrix_context()[0].n_rows, before + 1)

    def test_double_click_lands_in_clicked_slot(self) -> None:
        den = Row([Atom("2")])
        frac = Fraction(Row([Atom("1")]), den)
        item = TextBoxItem(TextBox())
        item.begin_editing()
        eqid = item.insert_math(Row([frac]))
        item._end_math_edit()
        # Seed geometry the way drawObject would, then "click" the denominator.
        box = layout_formula(item._equations[eqid], item.font())
        ox, baseline_y = 5.0, 20.0
        item.record_equation_geometry(eqid, box, ox, baseline_y)
        geo = slot_map(box)[id(den)]
        at = QPointF(ox + geo.left + geo.width / 2, baseline_y + geo.baseline_y)
        item._begin_math_edit(eqid, at_point=at)
        self.assertIs(item._math_editor.cursor_row, den)

    def test_save_reload_roundtrip(self) -> None:
        tb = TextBox()
        item = TextBoxItem(tb)
        item.begin_editing()
        eqid = item.insert_math()
        for ch in "x^2":
            item._math_editor.type_char(ch)
        item._end_math_edit()

        data = tb.to_dict()
        self.assertIn("equations", data)
        self.assertIn("eqn:" + eqid, data["html"])

        item2 = TextBoxItem(TextBox.from_dict(data))
        self.assertEqual(item2._equations[eqid].to_latex(), "x^{2}")

    def test_deleting_marker_prunes_equation(self) -> None:
        tb = TextBox()
        item = TextBoxItem(tb)
        item.begin_editing()
        item.insert_math()
        for ch in "ab":
            item._math_editor.type_char(ch)
        item._end_math_edit()
        self.assertEqual(len(item._equations), 1)

        # Select-all + delete removes the equation marker from the document.
        item.setHtml("")
        item.sync_to_model()
        self.assertEqual(len(item._equations), 0)
        self.assertEqual(tb.equations, {})

    def test_context_menu_insert_fraction(self) -> None:
        item = TextBoxItem(TextBox())
        item.begin_editing()
        menu = QMenu()
        item.build_equation_menu(menu)
        eq_action = _find_action(menu, "Insert equation")
        frac_action = _find_action(eq_action.menu(), "Fraction   a⁄b")
        frac_action.trigger()
        self.assertEqual(len(item._equations), 1)
        self.assertIsNotNone(item._math_editor)
        # Caret should land in the (empty) numerator slot.
        self.assertTrue(item._math_editor.cursor_row.is_empty())

    def test_open_menu_does_not_drop_equation_edit(self) -> None:
        # Opening a context menu steals focus; the box must stay in edit mode so
        # the chosen action lands here (regression: empty boxes were finalized
        # away under the menu, so the insert went nowhere).
        item = TextBoxItem(TextBox())
        item.begin_editing()
        item.insert_math()
        self.assertIsNotNone(item._math_editor)

        item._menu_active = True
        item.focusOutEvent(
            QFocusEvent(QEvent.Type.FocusOut, Qt.FocusReason.PopupFocusReason)
        )
        self.assertIsNotNone(item._math_editor)
        self.assertTrue(item.is_editing())

    def test_normal_focus_out_ends_equation_edit(self) -> None:
        item = TextBoxItem(TextBox())
        item.begin_editing()
        item.insert_math()
        item.focusOutEvent(
            QFocusEvent(QEvent.Type.FocusOut, Qt.FocusReason.MouseFocusReason)
        )
        self.assertIsNone(item._math_editor)

    def test_context_menu_is_themed(self) -> None:
        item = TextBoxItem(TextBox())
        item.set_theme_mode(True)
        menu = item._make_menu()
        self.assertIn("border-radius", menu.styleSheet())
        self.assertIn("#262624", menu.styleSheet())


if __name__ == "__main__":
    unittest.main()
