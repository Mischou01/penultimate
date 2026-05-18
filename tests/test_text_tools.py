"""Tests for rich text productivity helper operations."""

from __future__ import annotations

import unittest

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import (
    QColor,
    QKeyEvent,
    QTextCursor,
    QTextDocument,
    QTextFrameFormat,
    QTextListFormat,
)
from PyQt6.QtWidgets import QApplication

from src.core.canvas_scene import CanvasScene
from src.core.spell_checker import MultiLanguageSpellChecker
from src.core.text_box_item import TextBoxItem
from src.model.page import Page
from src.model.text_box import TextBox


class TextToolHelperTests(unittest.TestCase):
    _app: QApplication | None = None

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._app = QApplication.instance() or QApplication([])

    def test_create_bullet_list_at_cursor(self) -> None:
        doc = QTextDocument("Alpha")
        cursor = QTextCursor(doc)
        cursor.movePosition(QTextCursor.MoveOperation.Start)

        changed = CanvasScene.create_list_at_cursor(
            cursor, QTextListFormat.Style.ListDisc
        )

        self.assertTrue(changed)
        current_list = cursor.currentList()
        self.assertIsNotNone(current_list)
        if current_list is not None:
            self.assertEqual(
                current_list.format().style(), QTextListFormat.Style.ListDisc
            )

    def test_checklist_prefix_applies_to_selected_blocks(self) -> None:
        doc = QTextDocument("one\ntwo")
        cursor = QTextCursor(doc)
        cursor.select(QTextCursor.SelectionType.Document)

        changed = CanvasScene.prefix_checklist_blocks_at_cursor(cursor)

        self.assertTrue(changed)
        self.assertEqual(doc.toPlainText(), "☐ one\n☐ two")

    def test_indent_and_outdent_blocks(self) -> None:
        doc = QTextDocument("left\nright")
        cursor = QTextCursor(doc)
        cursor.select(QTextCursor.SelectionType.Document)

        changed_indent = CanvasScene.apply_block_indent_at_cursor(cursor, 1)
        self.assertTrue(changed_indent)
        first_block = doc.begin()
        self.assertEqual(first_block.blockFormat().indent(), 1)

        changed_outdent = CanvasScene.apply_block_indent_at_cursor(cursor, -1)
        self.assertTrue(changed_outdent)
        self.assertEqual(doc.begin().blockFormat().indent(), 0)

    def test_insert_table_with_expected_column_count(self) -> None:
        doc = QTextDocument("start")
        cursor = QTextCursor(doc)
        cursor.movePosition(QTextCursor.MoveOperation.End)

        changed = CanvasScene.insert_table_at_cursor(cursor, columns=3)

        self.assertTrue(changed)
        table = cursor.currentTable()
        self.assertIsNotNone(table)
        if table is not None:
            self.assertEqual(table.columns(), 3)
            fmt = table.format()
            self.assertEqual(
                fmt.borderStyle(), QTextFrameFormat.BorderStyle.BorderStyle_Solid
            )
            self.assertGreaterEqual(fmt.border(), 1.0)
            self.assertGreaterEqual(fmt.cellPadding(), 6.0)

    def test_table_row_and_column_helpers_mutate_active_table(self) -> None:
        scene = CanvasScene()
        text_box = TextBox(html="seed", modified_at=0.0)
        page = Page(text_boxes=[text_box])
        scene.load_page(page)

        item = next(item for item in scene.items() if isinstance(item, TextBoxItem))
        item.setSelected(True)

        self.assertTrue(scene.insert_text_table(columns=2))

        cursor = item.textCursor()
        table = cursor.currentTable()
        self.assertIsNotNone(table)
        if table is None:
            return
        self.assertEqual((table.rows(), table.columns()), (2, 2))

        self.assertTrue(scene.add_table_row_after_cursor())
        self.assertEqual((table.rows(), table.columns()), (3, 2))

        self.assertTrue(scene.add_table_column_after_cursor())
        self.assertEqual((table.rows(), table.columns()), (3, 3))

        self.assertTrue(scene.remove_table_row_at_cursor())
        self.assertEqual((table.rows(), table.columns()), (2, 3))

        self.assertTrue(scene.remove_table_column_at_cursor())
        self.assertEqual((table.rows(), table.columns()), (2, 2))
        self.assertGreater(text_box.modified_at, 0.0)

    def test_table_row_and_column_helpers_noop_without_table_or_at_min_size(
        self,
    ) -> None:
        scene = CanvasScene()
        text_box = TextBox(html="plain")
        page = Page(text_boxes=[text_box])
        scene.load_page(page)

        item = next(item for item in scene.items() if isinstance(item, TextBoxItem))
        item.setSelected(True)

        self.assertFalse(scene.add_table_row_after_cursor())
        self.assertFalse(scene.remove_table_row_at_cursor())
        self.assertFalse(scene.add_table_column_after_cursor())
        self.assertFalse(scene.remove_table_column_at_cursor())

        self.assertTrue(scene.insert_text_table(columns=2))
        cursor = item.textCursor()
        table = cursor.currentTable()
        self.assertIsNotNone(table)
        if table is None:
            return

        while table.rows() > 1:
            self.assertTrue(scene.remove_table_row_at_cursor())
        self.assertFalse(scene.remove_table_row_at_cursor())
        self.assertEqual(table.rows(), 1)

        while table.columns() > 1:
            self.assertTrue(scene.remove_table_column_at_cursor())
        self.assertFalse(scene.remove_table_column_at_cursor())
        self.assertEqual(table.columns(), 1)

    def test_finalize_text_item_removes_empty_text_box(self) -> None:
        scene = CanvasScene()
        empty = TextBox(uid="empty", html="")
        keep = TextBox(uid="keep", html="Keep")
        page = Page(text_boxes=[empty, keep])
        scene.load_page(page)

        target_item = next(
            item
            for item in scene.items()
            if isinstance(item, TextBoxItem) and item.text_box.uid == "empty"
        )

        scene.finalize_text_item(target_item)

        self.assertEqual([tb.uid for tb in page.text_boxes], ["keep"])
        remaining_uids = [
            item.text_box.uid for item in scene.items() if isinstance(item, TextBoxItem)
        ]
        self.assertEqual(remaining_uids, ["keep"])

    def test_finalize_active_text_item_cleans_stale_empty_items_and_models(
        self,
    ) -> None:
        scene = CanvasScene()
        keep = TextBox(uid="keep", html="Keep")
        empty = TextBox(uid="empty", html="")
        stale_model_only = TextBox(uid="stale", html="")
        page = Page(text_boxes=[keep, empty])
        scene.load_page(page)
        page.text_boxes.append(stale_model_only)

        scene.clearFocus()
        scene.clearSelection()
        scene.finalize_active_text_item(clear_selection=True)

        self.assertEqual([tb.uid for tb in page.text_boxes], ["keep"])
        remaining_uids = [
            item.text_box.uid for item in scene.items() if isinstance(item, TextBoxItem)
        ]
        self.assertEqual(remaining_uids, ["keep"])

    def test_detect_auto_list_trigger_prefixes(self) -> None:
        self.assertEqual(
            TextBoxItem.detect_auto_list_trigger("-", " "),
            ("bullet", 1),
        )
        self.assertEqual(
            TextBoxItem.detect_auto_list_trigger("*", " "),
            ("bullet", 1),
        )
        self.assertEqual(
            TextBoxItem.detect_auto_list_trigger("1.", " "),
            ("numbered", 2),
        )
        self.assertEqual(
            TextBoxItem.detect_auto_list_trigger("42.", " "),
            ("numbered", 3),
        )
        self.assertEqual(
            TextBoxItem.detect_auto_list_trigger("[]", " "),
            ("checklist", 2),
        )
        self.assertEqual(
            TextBoxItem.detect_auto_list_trigger("[ ]", " "),
            ("checklist", 3),
        )
        self.assertIsNone(TextBoxItem.detect_auto_list_trigger("1.", "x"))
        self.assertIsNone(TextBoxItem.detect_auto_list_trigger("a.", " "))
        self.assertIsNone(TextBoxItem.detect_auto_list_trigger("- ", " "))

    def test_shortcut_action_detection_includes_list_and_table(self) -> None:
        cases = [
            (
                QKeyEvent(
                    QEvent.Type.KeyPress,
                    Qt.Key.Key_Period,
                    Qt.KeyboardModifier.ControlModifier,
                ),
                "bullet",
            ),
            (
                QKeyEvent(
                    QEvent.Type.KeyPress,
                    Qt.Key.Key_Minus,
                    Qt.KeyboardModifier.ControlModifier,
                ),
                "bullet",
            ),
            (
                QKeyEvent(
                    QEvent.Type.KeyPress,
                    Qt.Key.Key_1,
                    Qt.KeyboardModifier.ControlModifier,
                ),
                "numbered",
            ),
            (
                QKeyEvent(
                    QEvent.Type.KeyPress,
                    Qt.Key.Key_9,
                    Qt.KeyboardModifier.ControlModifier
                    | Qt.KeyboardModifier.ShiftModifier,
                ),
                "checklist",
            ),
            (
                QKeyEvent(
                    QEvent.Type.KeyPress,
                    Qt.Key.Key_T,
                    Qt.KeyboardModifier.ControlModifier,
                ),
                "table_2",
            ),
        ]

        for event, expected in cases:
            self.assertEqual(TextBoxItem.shortcut_action_for_event(event), expected)

    def test_apply_list_or_table_action_routes_table_columns(self) -> None:
        class _FakeScene:
            def __init__(self) -> None:
                self.columns: list[int] = []

            def insert_text_table(self, columns: int = 2) -> bool:
                self.columns.append(columns)
                return True

        class _HarnessItem(TextBoxItem):
            def __init__(self, scene_obj: object):
                self._scene_obj = scene_obj
                super().__init__(TextBox())

            def scene(self):  # type: ignore[override]
                return self._scene_obj

        fake_scene = _FakeScene()
        item = _HarnessItem(fake_scene)

        self.assertTrue(item._apply_list_or_table_action("table_2"))
        self.assertTrue(item._apply_list_or_table_action("table_3"))
        self.assertEqual(fake_scene.columns, [2, 3])

    def test_latex_capture_shortcut_detection(self) -> None:
        event = QKeyEvent(
            QEvent.Type.KeyPress,
            Qt.Key.Key_Backslash,
            Qt.KeyboardModifier.ControlModifier,
        )
        self.assertTrue(TextBoxItem.is_latex_capture_shortcut(event))

        plain_backslash = QKeyEvent(
            QEvent.Type.KeyPress,
            Qt.Key.Key_Backslash,
            Qt.KeyboardModifier.NoModifier,
        )
        self.assertFalse(TextBoxItem.is_latex_capture_shortcut(plain_backslash))

    def test_backslash_input_event_detects_text_with_altgr_like_modifiers(self) -> None:
        altgr_like_backslash = QKeyEvent(
            QEvent.Type.KeyPress,
            Qt.Key.Key_Backslash,
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier,
            "\\",
        )
        self.assertTrue(TextBoxItem.is_backslash_input_event(altgr_like_backslash))

    def test_latex_capture_range_invalidates_when_marker_removed(self) -> None:
        item = TextBoxItem(TextBox(html=""))
        item.setPlainText("x")
        item._start_latex_capture_at(0)

        self.assertIsNone(item._active_latex_capture_range())

    def test_commit_active_latex_capture_replaces_inline_sequence(self) -> None:
        class _FakeScene:
            @staticmethod
            def convert_latex_to_text(expression: str) -> str:
                return "β" if expression == r"\beta" else expression

        class _HarnessItem(TextBoxItem):
            def __init__(self, scene_obj: object):
                self._scene_obj = scene_obj
                super().__init__(TextBox())

            def scene(self):  # type: ignore[override]
                return self._scene_obj

        item = _HarnessItem(_FakeScene())
        item.setPlainText("A \\beta B")
        cursor = item.textCursor()
        cursor.setPosition(8)
        item.setTextCursor(cursor)
        item._start_latex_capture_at(2)

        self.assertTrue(item._commit_active_latex_capture())
        self.assertEqual(item.toPlainText(), "A β B")

    def test_commit_active_latex_capture_preserves_trailing_spaces(self) -> None:
        class _FakeScene:
            @staticmethod
            def convert_latex_to_text(expression: str) -> str:
                return "β" if expression == r"\beta" else expression

        class _HarnessItem(TextBoxItem):
            def __init__(self, scene_obj: object):
                self._scene_obj = scene_obj
                super().__init__(TextBox())

            def scene(self):  # type: ignore[override]
                return self._scene_obj

        item = _HarnessItem(_FakeScene())
        item.setPlainText("A \\beta   ")
        cursor = item.textCursor()
        cursor.setPosition(len(item.toPlainText()))
        item.setTextCursor(cursor)
        item._start_latex_capture_at(2)

        self.assertTrue(item._commit_active_latex_capture())
        self.assertEqual(item.toPlainText(), "A β   ")

    def test_commit_active_latex_capture_prefers_html_converter(self) -> None:
        class _FakeScene:
            @staticmethod
            def convert_latex_to_html(expression: str) -> str:
                if expression == r"\frac{a}{b}":
                    return "<b>STACK</b>"
                return expression

            @staticmethod
            def convert_latex_to_text(expression: str) -> str:
                return "SHOULD_NOT_BE_USED"

        class _HarnessItem(TextBoxItem):
            def __init__(self, scene_obj: object):
                self._scene_obj = scene_obj
                super().__init__(TextBox())

            def scene(self):  # type: ignore[override]
                return self._scene_obj

        item = _HarnessItem(_FakeScene())
        item.setPlainText(r"A \frac{a}{b}   ")
        cursor = item.textCursor()
        cursor.setPosition(len(item.toPlainText()))
        item.setTextCursor(cursor)
        item._start_latex_capture_at(2)

        self.assertTrue(item._commit_active_latex_capture())
        self.assertEqual(item.toPlainText(), "A STACK   ")

    def test_commit_active_latex_capture_handles_empty_expression(self) -> None:
        class _FakeScene:
            @staticmethod
            def convert_latex_to_text(expression: str) -> str:
                return expression

        class _HarnessItem(TextBoxItem):
            def __init__(self, scene_obj: object):
                self._scene_obj = scene_obj
                super().__init__(TextBox())

            def scene(self):  # type: ignore[override]
                return self._scene_obj

            def _active_latex_capture_range(self) -> tuple[int, int] | None:
                return 0, 0

        item = _HarnessItem(_FakeScene())
        item.setPlainText("")

        self.assertFalse(item._commit_active_latex_capture())

    def test_commit_active_latex_capture_rejects_noop_conversion(self) -> None:
        class _FakeScene:
            @staticmethod
            def convert_latex_to_html(expression: str) -> str:
                return expression

            @staticmethod
            def convert_latex_to_text(expression: str) -> str:
                return expression

        class _HarnessItem(TextBoxItem):
            def __init__(self, scene_obj: object):
                self._scene_obj = scene_obj
                super().__init__(TextBox())

            def scene(self):  # type: ignore[override]
                return self._scene_obj

        item = _HarnessItem(_FakeScene())
        item.setPlainText(r"A \unknown")
        cursor = item.textCursor()
        cursor.setPosition(len(item.toPlainText()))
        item.setTextCursor(cursor)
        item._start_latex_capture_at(2)

        self.assertFalse(item._commit_active_latex_capture())
        self.assertEqual(item.toPlainText(), r"A \unknown")

    def test_enter_converts_active_latex_capture_inline(self) -> None:
        scene = CanvasScene()
        text_box = TextBox(html="")
        page = Page(text_boxes=[text_box])
        scene.load_page(page)

        item = next(item for item in scene.items() if isinstance(item, TextBoxItem))
        item.begin_editing()
        item.setPlainText("A \\alpha")
        cursor = item.textCursor()
        cursor.setPosition(8)
        item.setTextCursor(cursor)
        item._start_latex_capture_at(2)

        enter_event = QKeyEvent(
            QEvent.Type.KeyPress,
            Qt.Key.Key_Return,
            Qt.KeyboardModifier.NoModifier,
        )
        item.keyPressEvent(enter_event)

        self.assertEqual(item.toPlainText(), "A α")

    def test_spell_highlighter_marks_latex_commands_when_spellcheck_disabled(
        self,
    ) -> None:
        doc = QTextDocument(r"\frac alpha")
        highlighter = MultiLanguageSpellChecker(doc, language="en")
        highlighter.disable()
        highlighter.rehighlight()

        block = doc.firstBlock()
        ranges = block.layout().formats()
        latex_range = next(
            (
                fmt_range
                for fmt_range in ranges
                if fmt_range.start == 0 and fmt_range.length == len(r"\frac")
            ),
            None,
        )

        self.assertIsNotNone(latex_range)
        if latex_range is None:
            return
        self.assertEqual(
            latex_range.format.foreground().color(),
            QColor("#8fbc9f"),
        )

    def test_spell_highlighter_keeps_misspelling_underlines_when_enabled(self) -> None:
        doc = QTextDocument(r"\frac qzxqzxqzx")
        highlighter = MultiLanguageSpellChecker(doc, language="en")
        highlighter.enable()
        highlighter.rehighlight()

        block = doc.firstBlock()
        ranges = block.layout().formats()

        latex_range = next(
            (
                fmt_range
                for fmt_range in ranges
                if fmt_range.start == 0 and fmt_range.length == len(r"\frac")
            ),
            None,
        )
        misspelled_start = doc.toPlainText().index("qzxqzxqzx")
        misspelled_range = next(
            (
                fmt_range
                for fmt_range in ranges
                if fmt_range.start == misspelled_start
                and fmt_range.length == len("qzxqzxqzx")
            ),
            None,
        )

        self.assertIsNotNone(latex_range)
        self.assertIsNotNone(misspelled_range)
        if latex_range is None or misspelled_range is None:
            return

        self.assertEqual(
            latex_range.format.foreground().color(),
            QColor("#8fbc9f"),
        )
        self.assertEqual(
            misspelled_range.format.underlineStyle(),
            misspelled_range.format.UnderlineStyle.SpellCheckUnderline,
        )

    def test_spell_highlighter_only_marks_supported_latex_commands(self) -> None:
        text = r"\frac \fract \alpha \alphaa \to \toa"
        doc = QTextDocument(text)
        highlighter = MultiLanguageSpellChecker(doc, language="en")
        highlighter.disable()
        highlighter.rehighlight()

        block = doc.firstBlock()
        ranges = block.layout().formats()
        latex_ranges = {
            (fmt_range.start, fmt_range.length)
            for fmt_range in ranges
            if fmt_range.format.foreground().color() == QColor("#8fbc9f")
        }

        self.assertIn((text.index(r"\frac"), len(r"\frac")), latex_ranges)
        self.assertIn((text.index(r"\alpha"), len(r"\alpha")), latex_ranges)
        self.assertIn((text.index(r"\to"), len(r"\to")), latex_ranges)

        self.assertNotIn((text.index(r"\fract"), len(r"\fract")), latex_ranges)
        self.assertNotIn((text.index(r"\alphaa"), len(r"\alphaa")), latex_ranges)
        self.assertNotIn((text.index(r"\toa"), len(r"\toa")), latex_ranges)

    def test_commit_active_latex_capture_restores_baseline_typing_format(self) -> None:
        scene = CanvasScene()
        text_box = TextBox(html="")
        page = Page(text_boxes=[text_box])
        scene.load_page(page)

        item = next(item for item in scene.items() if isinstance(item, TextBoxItem))
        item.begin_editing()
        item.setPlainText(r"A \frac{1}{2}")
        cursor = item.textCursor()
        cursor.setPosition(len(item.toPlainText()))
        item.setTextCursor(cursor)
        item._start_latex_capture_at(2)

        self.assertTrue(item._commit_active_latex_capture())

        cursor = item.textCursor()
        insert_pos = cursor.position()
        cursor.insertText("x")
        item.setTextCursor(cursor)

        check_cursor = item.textCursor()
        check_cursor.setPosition(insert_pos)
        check_cursor.movePosition(
            QTextCursor.MoveOperation.NextCharacter,
            QTextCursor.MoveMode.KeepAnchor,
            1,
        )
        self.assertEqual(
            check_cursor.charFormat().verticalAlignment(),
            check_cursor.charFormat().VerticalAlignment.AlignNormal,
        )

    def test_commit_active_latex_capture_trailing_spaces_use_normal_baseline(
        self,
    ) -> None:
        scene = CanvasScene()
        text_box = TextBox(html="")
        page = Page(text_boxes=[text_box])
        scene.load_page(page)

        item = next(item for item in scene.items() if isinstance(item, TextBoxItem))
        item.begin_editing()
        item.setPlainText(r"A \frac{1}{2}   ")
        cursor = item.textCursor()
        cursor.setPosition(len(item.toPlainText()))
        item.setTextCursor(cursor)
        item._start_latex_capture_at(2)

        self.assertTrue(item._commit_active_latex_capture())

        text = item.toPlainText()
        self.assertTrue(text.endswith("   "))
        trailing_start = len(text.rstrip(" "))
        for pos in range(trailing_start, len(text)):
            check_cursor = item.textCursor()
            check_cursor.setPosition(pos)
            check_cursor.movePosition(
                QTextCursor.MoveOperation.NextCharacter,
                QTextCursor.MoveMode.KeepAnchor,
                1,
            )
            self.assertEqual(
                check_cursor.charFormat().verticalAlignment(),
                check_cursor.charFormat().VerticalAlignment.AlignNormal,
            )

    def test_insert_latex_restores_baseline_typing_format(self) -> None:
        scene = CanvasScene()
        text_box = TextBox(html="")
        page = Page(text_boxes=[text_box])
        scene.load_page(page)

        item = next(item for item in scene.items() if isinstance(item, TextBoxItem))
        item.begin_editing()
        item.setSelected(True)

        scene.insert_latex(r"\frac{1}{2}")

        cursor = item.textCursor()
        insert_pos = cursor.position()
        cursor.insertText("x")
        item.setTextCursor(cursor)

        check_cursor = item.textCursor()
        check_cursor.setPosition(insert_pos)
        check_cursor.movePosition(
            QTextCursor.MoveOperation.NextCharacter,
            QTextCursor.MoveMode.KeepAnchor,
            1,
        )
        self.assertEqual(
            check_cursor.charFormat().verticalAlignment(),
            check_cursor.charFormat().VerticalAlignment.AlignNormal,
        )


if __name__ == "__main__":
    unittest.main()
