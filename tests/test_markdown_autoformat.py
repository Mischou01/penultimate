"""Tests for Obsidian-style markdown autoformatting in text boxes."""

from __future__ import annotations

import unittest

from PyQt6.QtGui import QTextCursor
from PyQt6.QtWidgets import QApplication

from src.core.markdown_autoformat import (
    detect_block_trigger,
    detect_inline_emphasis,
    is_horizontal_rule,
)
from src.core.text_box_item import TextBoxItem
from src.model.text_box import TextBox


class InlineEmphasisDetectionTests(unittest.TestCase):
    """Pure detection logic — no Qt required."""

    def test_bold_double_star(self) -> None:
        match = detect_inline_emphasis("**bold**")
        assert match is not None
        self.assertEqual(match.kind, "bold")
        self.assertEqual((match.start, match.inner_start, match.inner_end), (0, 2, 6))
        self.assertEqual(match.marker_len, 2)

    def test_italic_single_star(self) -> None:
        match = detect_inline_emphasis("hi *there*")
        assert match is not None
        self.assertEqual(match.kind, "italic")
        self.assertEqual(match.start, 3)
        self.assertEqual(match.marker_len, 1)

    def test_italic_spans_internal_spaces(self) -> None:
        match = detect_inline_emphasis("*two words*")
        assert match is not None
        self.assertEqual(match.kind, "italic")

    def test_italic_underscore_word_boundary(self) -> None:
        match = detect_inline_emphasis("_word_")
        assert match is not None
        self.assertEqual(match.kind, "italic")

    def test_underscore_inside_word_does_not_trigger(self) -> None:
        # snake_case must not be turned into italics.
        self.assertIsNone(detect_inline_emphasis("foo_bar_"))

    def test_strikethrough(self) -> None:
        match = detect_inline_emphasis("~~gone~~")
        assert match is not None
        self.assertEqual(match.kind, "strikethrough")

    def test_inline_code(self) -> None:
        match = detect_inline_emphasis("`x = 1`")
        assert match is not None
        self.assertEqual(match.kind, "code")

    def test_lone_closing_star_without_opener(self) -> None:
        self.assertIsNone(detect_inline_emphasis("plain*"))

    def test_empty_emphasis_rejected(self) -> None:
        self.assertIsNone(detect_inline_emphasis("****"))

    def test_whitespace_flanked_rejected(self) -> None:
        self.assertIsNone(detect_inline_emphasis("** bad **"))

    def test_partial_bold_close_is_not_italic(self) -> None:
        # Typing the first of the two closing stars of **bold** must not
        # prematurely italicise using the second opening star.
        self.assertIsNone(detect_inline_emphasis("**bold*"))


class BlockTriggerDetectionTests(unittest.TestCase):
    def test_heading_levels(self) -> None:
        self.assertEqual(detect_block_trigger("#"), "h1")
        self.assertEqual(detect_block_trigger("##"), "h2")
        self.assertEqual(detect_block_trigger("###"), "h3")

    def test_quote(self) -> None:
        self.assertEqual(detect_block_trigger(">"), "quote")

    def test_non_trigger(self) -> None:
        self.assertIsNone(detect_block_trigger("####"))
        self.assertIsNone(detect_block_trigger("text #"))
        self.assertIsNone(detect_block_trigger("#tag"))

    def test_horizontal_rule(self) -> None:
        self.assertTrue(is_horizontal_rule("---"))
        self.assertTrue(is_horizontal_rule("***"))
        self.assertTrue(is_horizontal_rule("___"))
        self.assertFalse(is_horizontal_rule("--"))
        self.assertFalse(is_horizontal_rule("text"))


class MarkdownApplyTests(unittest.TestCase):
    """Integration: the cursor edits actually applied to the document."""

    _app: QApplication | None = None

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._app = QApplication.instance() or QApplication([])

    def _item_with_caret_at_end(self, text: str) -> TextBoxItem:
        item = TextBoxItem(TextBox(html=""))
        item.begin_editing()
        item.setPlainText(text)
        cursor = item.textCursor()
        cursor.setPosition(len(text))
        item.setTextCursor(cursor)
        return item

    def _weight_at(self, item: TextBoxItem, pos: int) -> int:
        cursor = item.textCursor()
        cursor.setPosition(pos + 1)
        return cursor.charFormat().fontWeight()

    def test_bold_strips_markers_and_applies_weight(self) -> None:
        item = self._item_with_caret_at_end("**bold**")
        self.assertTrue(item._apply_inline_markdown("*"))
        self.assertEqual(item.toPlainText(), "bold")
        self.assertEqual(self._weight_at(item, 0), 700)

    def test_italic_strips_markers(self) -> None:
        item = self._item_with_caret_at_end("*soft*")
        self.assertTrue(item._apply_inline_markdown("*"))
        self.assertEqual(item.toPlainText(), "soft")
        cursor = item.textCursor()
        cursor.setPosition(1)
        self.assertTrue(cursor.charFormat().fontItalic())

    def test_code_applies_fixed_pitch(self) -> None:
        item = self._item_with_caret_at_end("`code`")
        self.assertTrue(item._apply_inline_markdown("`"))
        self.assertEqual(item.toPlainText(), "code")
        cursor = item.textCursor()
        cursor.setPosition(1)
        self.assertTrue(cursor.charFormat().fontFixedPitch())

    def test_typing_after_emphasis_is_plain(self) -> None:
        item = self._item_with_caret_at_end("**x**")
        item._apply_inline_markdown("*")
        # Caret sits past the emphasised run; the typing format must be plain.
        self.assertNotEqual(item.textCursor().charFormat().fontWeight(), 700)

    def test_no_emphasis_without_opener(self) -> None:
        item = self._item_with_caret_at_end("plain*")
        self.assertFalse(item._apply_inline_markdown("*"))
        self.assertEqual(item.toPlainText(), "plain*")

    def test_heading_sets_level_and_strips_prefix(self) -> None:
        item = TextBoxItem(TextBox(html=""))
        item.begin_editing()
        item.setPlainText("##")
        cursor = item.textCursor()
        cursor.setPosition(2)
        item.setTextCursor(cursor)
        self.assertTrue(item._handle_block_markdown_space())
        self.assertEqual(item.toPlainText(), "")
        self.assertEqual(item.textCursor().blockFormat().headingLevel(), 2)

    def test_bold_round_trips_through_html(self) -> None:
        item = self._item_with_caret_at_end("**keep**")
        item._apply_inline_markdown("*")
        reloaded = TextBoxItem(TextBox(html=item.toHtml()))
        self.assertEqual(reloaded.toPlainText().strip(), "keep")
        self.assertEqual(self._weight_at(reloaded, 0), 700)

    def _make_block(self, prefix: str, body: str) -> TextBoxItem:
        item = TextBoxItem(TextBox(html=""))
        item.begin_editing()
        item.setPlainText(prefix)
        cursor = item.textCursor()
        cursor.setPosition(len(prefix))
        item.setTextCursor(cursor)
        item._handle_block_markdown_space()
        cursor = item.textCursor()
        cursor.insertText(body)
        item.setTextCursor(cursor)
        return item

    def _caret_at_block_end(self, item: TextBoxItem) -> None:
        block = item.document().findBlockByNumber(0)
        cursor = item.textCursor()
        cursor.setPosition(block.position() + len(block.text()))
        item.setTextCursor(cursor)

    def test_heading_exit_survives_html_round_trip(self) -> None:
        item = self._make_block("##", "Title")
        reloaded = TextBoxItem(TextBox(html=item.toHtml()))
        reloaded.begin_editing()
        self.assertEqual(
            reloaded.document().findBlockByNumber(0).blockFormat().headingLevel(), 2
        )
        self._caret_at_block_end(reloaded)
        # Enter at the end of a reloaded heading must still revert to normal text.
        self.assertTrue(reloaded._handle_return_markdown())

    def test_quote_exit_survives_html_round_trip(self) -> None:
        item = self._make_block(">", "quoted")
        reloaded = TextBoxItem(TextBox(html=item.toHtml()))
        reloaded.begin_editing()
        # The custom quote property is lost on reload, but the persistent left
        # margin must still let Enter exit the blockquote.
        self.assertGreater(
            reloaded.document().findBlockByNumber(0).blockFormat().leftMargin(), 0
        )
        self._caret_at_block_end(reloaded)
        self.assertTrue(reloaded._handle_return_markdown())


if __name__ == "__main__":
    unittest.main()
