"""Integration tests for interactive equations embedded in a text box."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, Qt  # noqa: E402
from PyQt6.QtGui import QFocusEvent  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMenu  # noqa: E402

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
