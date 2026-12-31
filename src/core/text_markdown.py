"""Markdown-style typing in a text box.

What `- `, `1. `, `[] `, `# `, `> `, `---`, `**bold**` and friends turn into as
they are typed, and what Tab, Backspace and Return do inside lists, headings
and quotes. core/markdown_autoformat.py decides what the typed text *means*;
this applies it to a box at its caret. TextBoxItem.keyPressEvent decides which
of these a key reaches.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from PySide6.QtCore import Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextFormat,
    QTextListFormat,
)

from . import text_commands
from .math_object import typing_format
from .markdown_autoformat import (
    HEADING_SCALE,
    detect_auto_list_trigger,
    detect_block_trigger,
    detect_inline_emphasis,
    is_horizontal_rule,
)
from .text_decor import CHECK_GLYPHS

if TYPE_CHECKING:
    from .text_box_item import TextBoxItem

# Marks a block formatted as a markdown blockquote so Enter can exit it.
QUOTE_PROPERTY = QTextFormat.Property.UserProperty + 7


def block_text_before_cursor(cursor: QTextCursor) -> str:
    """The current block's text up to the caret.

    The markdown triggers are defined on what has been typed so far, so
    feeding them the whole block stops `- ` from bulleting a line that
    already has words on it.
    """
    block = cursor.block()
    return block.text()[: cursor.position() - block.position()]


# ── Lists and tables ─────────────────────────────────────────────────


def apply_list_or_table_action(item: TextBoxItem, action: str) -> bool:
    """Turn the caret's line into the list or table *action* names.

    *action* is what a trigger or shortcut resolved to: "bullet", "numbered",
    "checklist", "checklist_done", "table_2" or "table_3".
    """
    if action == "bullet":
        return text_commands.insert_list(item, QTextListFormat.Style.ListDisc)
    if action == "numbered":
        return text_commands.insert_list(item, QTextListFormat.Style.ListDecimal)
    if action in {"checklist", "checklist_done"}:
        return text_commands.insert_checklist(item, checked=action == "checklist_done")
    if action == "table_2":
        return text_commands.insert_table(item, columns=2)
    if action == "table_3":
        return text_commands.insert_table(item, columns=3)
    return False


def handle_auto_list_trigger_space(item: TextBoxItem) -> bool:
    """Space after `-`, `*`, `1.`, `[]` or `[x]` at a line's start makes a list."""
    cursor = item.textCursor()
    if cursor.hasSelection():
        return False
    trigger = detect_auto_list_trigger(block_text_before_cursor(cursor), " ")
    if trigger is None:
        return False
    action, prefix_len = trigger
    start = int(cursor.block().text()[: prefix_len - 1]) if action == "numbered" else 1
    cursor.beginEditBlock()
    cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
    cursor.movePosition(
        QTextCursor.MoveOperation.NextCharacter,
        QTextCursor.MoveMode.KeepAnchor,
        prefix_len,
    )
    cursor.removeSelectedText()
    item.setTextCursor(cursor)
    changed = apply_list_or_table_action(item, action)
    text_list = item.textCursor().currentList()
    if changed and start != 1 and text_list is not None:
        fmt = text_list.format()
        fmt.setStart(start)
        text_list.setFormat(fmt)
    cursor.endEditBlock()
    if changed:
        item.sync_to_model()
    return changed


def caret_tab_stop(item: TextBoxItem, cursor: QTextCursor, *, forward: bool) -> bool:
    """Tab from inside a paragraph moves only the text after the caret.

    Indenting the block would shove the whole line along, words already
    typed before the caret included. List items are exempt: nesting is the
    whole point of Tab there, and a literal tab in a bullet indents nothing.
    """
    block = cursor.block()
    if cursor.hasSelection() or block.textList() is not None:
        return False
    offset = cursor.position() - block.position()
    if offset <= 0:
        return False
    if forward:
        cursor.insertText("\t")
        item.setTextCursor(cursor)
        return True
    # Shift+Tab takes back a tab stop; with none behind the caret it falls
    # through to outdenting the block.
    if block.text()[offset - 1] != "\t":
        return False
    cursor.deletePreviousChar()
    item.setTextCursor(cursor)
    return True


def tab_table_gesture(item: TextBoxItem, cursor: QTextCursor) -> bool:
    """Tab-Tab on a blank plain line drops in a 2-column table.

    Confined to blank non-list lines so it can't hijack Tab-Tab meaning
    "nest two levels"; the indent the first Tab applied is rolled back.
    """
    block = cursor.block()
    if block.text() or block.textList() is not None:
        return False
    text_commands.shift_indent(item, -1)
    return text_commands.insert_table(item, columns=2)


def handle_list_backspace(item: TextBoxItem) -> bool:
    """Backspace at the head of a list item outdents it one level.

    Qt's own handling drops the block out of the list however deep it was
    nested, and folds the list indent into the block format — leaving a
    plain line stranded at an indent nothing in the UI can clear.
    """
    cursor = item.textCursor()
    if cursor.hasSelection() or not cursor.atBlockStart():
        return False
    if cursor.block().textList() is None:
        return False
    return text_commands.shift_indent(item, -1)


def select_checkbox_before_caret(item: TextBoxItem) -> None:
    """Backspace right after a checkbox takes the box and its space as one.
    Only the space went, and the words then ran into the box."""
    cursor = item.textCursor()
    text = cursor.block().text()
    if (
        not cursor.hasSelection()
        and cursor.positionInBlock() == 2
        and text[:1] in CHECK_GLYPHS
        and text[1].isspace()
    ):
        cursor.movePosition(
            QTextCursor.MoveOperation.StartOfBlock, QTextCursor.MoveMode.KeepAnchor
        )
        item.setTextCursor(cursor)


def handle_list_return(item: TextBoxItem) -> bool:
    """Return on an empty list item leaves the list, caret format intact.

    Qt's own exit resets the caret to the document's default character
    format, so a list written at 20pt bold is followed by a paragraph typed
    at body size in plain black — the size change is the one you notice.
    """
    cursor = item.textCursor()
    if cursor.hasSelection():
        return False
    block = cursor.block()
    text_list = block.textList()
    if text_list is None or block.text():
        return False
    char_fmt = QTextCharFormat(cursor.charFormat())
    cursor.beginEditBlock()
    text_list.remove(block)
    # QTextList.remove() folds the list indent back into the block, leaving
    # a plain line hanging at an indent nothing in the UI can clear.
    block_fmt = cursor.blockFormat()
    block_fmt.setIndent(0)
    cursor.setBlockFormat(block_fmt)
    cursor.setBlockCharFormat(char_fmt)
    cursor.setCharFormat(char_fmt)
    cursor.endEditBlock()
    item.setTextCursor(cursor)
    item.sync_to_model()
    return True


def break_paragraph(item: TextBoxItem) -> bool:
    """Return anywhere else starts a new line, always.

    Qt's own Return takes an empty line whose block format is anything but
    the default as a request to clear that format, and inserts nothing. Every
    line read back from a saved note carries margins in its format, so on a
    reopened note the first Return on an empty line did nothing at all.
    """
    cursor = item.textCursor()
    block_fmt = cursor.blockFormat()
    # What Qt's own separator drops too: the rule belongs to its own line,
    # and a new checklist item starts unticked.
    block_fmt.clearProperty(QTextFormat.Property.BlockTrailingHorizontalRulerWidth)
    if block_fmt.marker() == QTextBlockFormat.MarkerType.Checked:
        block_fmt.setMarker(QTextBlockFormat.MarkerType.Unchecked)
    cursor.insertBlock(block_fmt, typing_format(cursor.charFormat()))
    item.setTextCursor(cursor)
    return True


# ── Inline emphasis ──────────────────────────────────────────────────


def _inline_formats(
    kind: str, body_family: str
) -> tuple[QTextCharFormat, QTextCharFormat]:
    """Return (apply, off) char formats for an inline emphasis *kind*.

    ``off`` is merged at the cursor afterwards so continued typing is plain.
    """
    apply_fmt = QTextCharFormat()
    off_fmt = QTextCharFormat()
    if kind == "bold":
        apply_fmt.setFontWeight(700)
        off_fmt.setFontWeight(400)
    elif kind == "italic":
        apply_fmt.setFontItalic(True)
        off_fmt.setFontItalic(False)
    elif kind == "strikethrough":
        apply_fmt.setFontStrikeOut(True)
        off_fmt.setFontStrikeOut(False)
    elif kind == "code":
        apply_fmt.setFontFamilies(["monospace"])
        apply_fmt.setFontFixedPitch(True)
        apply_fmt.setBackground(QColor(135, 131, 120, 40))
        off_fmt.setFontFamilies([body_family])
        off_fmt.setFontFixedPitch(False)
        off_fmt.setBackground(QBrush(Qt.BrushStyle.NoBrush))
    return apply_fmt, off_fmt


def apply_inline_markdown(item: TextBoxItem, typed_text: str) -> bool:
    """A closing `*`, `_`, `` ` `` or `~` formats the run it closes."""
    if typed_text not in ("*", "_", "`", "~"):
        return False
    cursor = item.textCursor()
    if cursor.hasSelection():
        return False
    block = cursor.block()
    base_pos = block.position()
    text = block.text()[: cursor.position() - base_pos]
    match = detect_inline_emphasis(text)
    if match is None:
        return False

    open_doc = base_pos + match.start
    inner_start_doc = base_pos + match.inner_start
    inner_end_doc = base_pos + match.inner_end
    close_end_doc = inner_end_doc + match.marker_len
    inner_len = match.inner_end - match.inner_start
    body_family = cast(QTextDocument, item.document()).defaultFont().family()
    apply_fmt, off_fmt = _inline_formats(match.kind, body_family)

    cursor.beginEditBlock()
    # Delete trailing markers first so the leading offsets stay valid.
    cursor.setPosition(inner_end_doc)
    cursor.setPosition(close_end_doc, QTextCursor.MoveMode.KeepAnchor)
    cursor.removeSelectedText()
    cursor.setPosition(open_doc)
    cursor.setPosition(inner_start_doc, QTextCursor.MoveMode.KeepAnchor)
    cursor.removeSelectedText()
    cursor.setPosition(open_doc)
    cursor.setPosition(open_doc + inner_len, QTextCursor.MoveMode.KeepAnchor)
    cursor.mergeCharFormat(apply_fmt)
    cursor.setPosition(open_doc + inner_len)
    cursor.mergeCharFormat(off_fmt)
    cursor.endEditBlock()
    item.setTextCursor(cursor)
    item.sync_to_model()
    return True


# ── Headings, quotes and rules ───────────────────────────────────────


def handle_block_markdown_space(item: TextBoxItem) -> bool:
    """Space after `#`, `##`, `###` or `>` makes the line a heading or quote."""
    cursor = item.textCursor()
    if cursor.hasSelection():
        return False
    prefix = block_text_before_cursor(cursor)
    kind = detect_block_trigger(prefix)
    if kind is None:
        return False
    if kind == "quote":
        _apply_quote_block(item, len(prefix))
    else:
        _apply_heading_block(item, {"h1": 1, "h2": 2, "h3": 3}[kind], len(prefix))
    return True


def handle_return_markdown(item: TextBoxItem) -> bool:
    """Return after `---` draws a rule; at the end of a heading or quote, leaves it."""
    cursor = item.textCursor()
    if cursor.hasSelection():
        return False
    block = cursor.block()
    block_text = block.text()
    at_end = cursor.position() == block.position() + len(block_text)
    if is_horizontal_rule(block_text) and at_end:
        _insert_horizontal_rule(item)
        return True
    bfmt = block.blockFormat()
    is_heading = bfmt.headingLevel() != 0
    # The custom quote property is not preserved by toHtml()/setHtml(), but
    # the left margin is, so fall back to it for reloaded documents. Nothing
    # else in the app sets a block left margin (indentation uses indent()).
    is_quote = bool(bfmt.property(QUOTE_PROPERTY)) or bfmt.leftMargin() > 0
    if (is_heading or is_quote) and at_end:
        _exit_block_format(item)
        return True
    return False


def _base_point_size(item: TextBoxItem, cursor: QTextCursor) -> float:
    size = cursor.charFormat().fontPointSize()
    if size <= 0:
        size = cast(QTextDocument, item.document()).defaultFont().pointSizeF()
    return size if size > 0 else 12.0


def _strip_block_prefix(cursor: QTextCursor, length: int | None = None) -> None:
    """Drop the first *length* characters of the block (all of it by default)."""
    cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
    if length is None:
        cursor.movePosition(
            QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor
        )
    else:
        cursor.movePosition(
            QTextCursor.MoveOperation.NextCharacter,
            QTextCursor.MoveMode.KeepAnchor,
            length,
        )
    cursor.removeSelectedText()


def _restyle_block_body(cursor: QTextCursor, fmt: QTextCharFormat) -> None:
    """Apply *fmt* to text already on the line, not just to what comes next.

    A prefix typed in front of existing words has to restyle them too, or the
    line ends up a heading whose body is still body-sized.
    """
    body = QTextCursor(cursor)
    body.movePosition(QTextCursor.MoveOperation.StartOfBlock)
    body.movePosition(
        QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor
    )
    if body.hasSelection():
        body.mergeCharFormat(fmt)


def _apply_heading_block(
    item: TextBoxItem, level: int, prefix_len: int | None = None
) -> None:
    cursor = item.textCursor()
    base = _base_point_size(item, cursor)
    cursor.beginEditBlock()
    _strip_block_prefix(cursor, prefix_len)
    bfmt = QTextBlockFormat(cursor.blockFormat())
    bfmt.setHeadingLevel(level)
    cursor.setBlockFormat(bfmt)
    cfmt = QTextCharFormat()
    cfmt.setFontWeight(700)
    cfmt.setFontPointSize(base * HEADING_SCALE[level])
    cursor.mergeBlockCharFormat(cfmt)
    _restyle_block_body(cursor, cfmt)
    cursor.mergeCharFormat(cfmt)
    cursor.endEditBlock()
    item.setTextCursor(cursor)
    item.sync_to_model()


def _apply_quote_block(item: TextBoxItem, prefix_len: int | None = None) -> None:
    cursor = item.textCursor()
    cursor.beginEditBlock()
    _strip_block_prefix(cursor, prefix_len)
    bfmt = QTextBlockFormat(cursor.blockFormat())
    bfmt.setLeftMargin(18.0)
    bfmt.setProperty(QUOTE_PROPERTY, True)
    cursor.setBlockFormat(bfmt)
    cfmt = QTextCharFormat()
    cfmt.setFontItalic(True)
    cursor.mergeBlockCharFormat(cfmt)
    _restyle_block_body(cursor, cfmt)
    cursor.mergeCharFormat(cfmt)
    cursor.endEditBlock()
    item.setTextCursor(cursor)
    item.sync_to_model()


def _exit_block_format(item: TextBoxItem) -> None:
    cursor = item.textCursor()
    cursor.beginEditBlock()
    cursor.insertBlock(QTextBlockFormat(), QTextCharFormat())
    cursor.setCharFormat(QTextCharFormat())
    cursor.endEditBlock()
    item.setTextCursor(cursor)
    item.sync_to_model()


def _insert_horizontal_rule(item: TextBoxItem) -> None:
    cursor = item.textCursor()
    cursor.beginEditBlock()
    _strip_block_prefix(cursor)
    cursor.setBlockFormat(QTextBlockFormat())
    cursor.setBlockCharFormat(QTextCharFormat())
    cursor.insertHtml("<hr/>")
    cursor.insertBlock(QTextBlockFormat(), QTextCharFormat())
    cursor.setCharFormat(QTextCharFormat())
    cursor.endEditBlock()
    item.setTextCursor(cursor)
    item.sync_to_model()
