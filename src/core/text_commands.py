"""Editing commands for a text box: character style, lists, checklists,
tables and indentation.

The cursor-level functions work on any QTextCursor. The item-level ones take
the TextBoxItem being edited, apply the change at its caret, and stamp the box
as modified. The scene's methods of the same names find that box and call
these; nothing here knows about the scene.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QTextBlock,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextFormat,
    QTextFrameFormat,
    QTextLength,
    QTextList,
    QTextListFormat,
    QTextTable,
    QTextTableCell,
    QTextTableFormat,
)

from . import feature_use

if TYPE_CHECKING:
    from .text_box_item import TextBoxItem

# Nesting depth cycles the marker the way Word/Obsidian do, so a nested
# list reads as nested even where the indent alone is ambiguous.
_BULLET_CYCLE: tuple[QTextListFormat.Style, ...] = (
    QTextListFormat.Style.ListDisc,
    QTextListFormat.Style.ListCircle,
    QTextListFormat.Style.ListSquare,
)
_NUMBER_CYCLE: tuple[QTextListFormat.Style, ...] = (
    QTextListFormat.Style.ListDecimal,
    QTextListFormat.Style.ListLowerAlpha,
    QTextListFormat.Style.ListLowerRoman,
)
_ORDERED_STYLES = frozenset(
    {
        QTextListFormat.Style.ListDecimal,
        QTextListFormat.Style.ListLowerAlpha,
        QTextListFormat.Style.ListUpperAlpha,
        QTextListFormat.Style.ListLowerRoman,
        QTextListFormat.Style.ListUpperRoman,
    }
)


# What a list marker is drawn in: the font and the ink, nothing else.
_MARKER_PROPERTIES = (
    QTextFormat.Property.FontFamily,
    QTextFormat.Property.FontFamilies,
    QTextFormat.Property.FontPointSize,
    QTextFormat.Property.FontSizeAdjustment,
    QTextFormat.Property.FontWeight,
    QTextFormat.Property.FontItalic,
    QTextFormat.Property.ForegroundBrush,
)


# ── Character style ──────────────────────────────────────────────────

# Text with no colour of its own is drawn in the theme's ink and follows it
# from light to dark; a colour asked for as this means "no colour of its own".
THEME_INK = "auto"


def match_marker_to_text(
    block: QTextBlock, caret: QTextCharFormat | None = None
) -> None:
    """Give *block*'s own char format the font and ink of its first character
    — or, on an empty line, of *caret*, what will be typed there.

    Qt draws a line's bullet or number in the *block's* char format, which
    nothing else keeps in step with the words: resize a line and its bullet
    stayed the size it was, sitting low and too big (or too small) beside
    them.
    """
    fragments = block.begin()
    if not fragments.atEnd():
        run = fragments.fragment().charFormat()
        if run.isImageFormat():
            return
    elif caret is not None:
        run = caret
    else:
        return
    current = block.charFormat()
    wanted = QTextCharFormat(current)
    for prop in _MARKER_PROPERTIES:
        if run.hasProperty(prop):
            wanted.setProperty(prop, run.property(prop))
        else:
            wanted.clearProperty(prop)
    if wanted != current:
        QTextCursor(block).setBlockCharFormat(wanted)


def match_list_markers(doc: QTextDocument) -> None:
    """:func:`match_marker_to_text` for every list line in *doc*."""
    block = doc.begin()
    while block.isValid():
        if block.textList() is not None:
            match_marker_to_text(block)
        block = block.next()


def ink_format(fmt: QTextCharFormat, color: str) -> tuple[QTextFormat.Property, ...]:
    """Put *color* on *fmt*; for THEME_INK, name the property to clear instead."""
    if color == THEME_INK:
        return (QTextFormat.Property.ForegroundBrush,)
    fmt.setForeground(QColor(color))
    return ()


def _clear_char_properties(
    cursor: QTextCursor, props: tuple[QTextFormat.Property, ...]
) -> None:
    """Drop *props* from the selection, or from what the caret types next —
    which a merge cannot do, since an unset property merges as "unchanged"."""
    if not cursor.hasSelection():
        fmt = cursor.charFormat()
        for prop in props:
            fmt.clearProperty(prop)
        cursor.setCharFormat(fmt)
        return
    doc = cursor.document()
    start, end = cursor.selectionStart(), cursor.selectionEnd()
    # Collected first: restyling a piece splits the fragments being walked.
    pieces = []
    block = doc.findBlock(start)
    while block.isValid() and block.position() < end:
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            a = max(frag.position(), start)
            b = min(frag.position() + frag.length(), end)
            if a < b:
                pieces.append((a, b, frag.charFormat()))
            it += 1
        block = block.next()
    for a, b, fmt in pieces:
        for prop in props:
            fmt.clearProperty(prop)
        piece = QTextCursor(doc)
        piece.setPosition(a)
        piece.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
        piece.setCharFormat(fmt)


def merge_char_format(
    cursor: QTextCursor,
    fmt: QTextCharFormat,
    *,
    clear: tuple[QTextFormat.Property, ...] = (),
) -> None:
    """Merge *fmt* into the selection, or into what the caret types next, less
    the *clear* properties, and carry it on to the markers of the lines it
    starts."""
    doc = cursor.document()
    start, end = cursor.selectionStart(), cursor.selectionEnd()
    cursor.beginEditBlock()
    cursor.mergeCharFormat(fmt)
    if clear:
        _clear_char_properties(cursor, clear)
    if start == end:
        match_marker_to_text(cursor.block(), cursor.charFormat())
    else:
        block = doc.findBlock(start)
        while block.isValid() and block.position() < end:
            if block.position() >= start:
                match_marker_to_text(block)
            block = block.next()
    cursor.endEditBlock()


def _merge_char_format(
    item: TextBoxItem,
    fmt: QTextCharFormat,
    clear: tuple[QTextFormat.Property, ...] = (),
) -> None:
    cursor = item.textCursor()
    merge_char_format(cursor, fmt, clear=clear)
    item.setTextCursor(cursor)
    item.text_box.modified_at = time.time()


def set_char_style(
    item: TextBoxItem,
    *,
    bold: bool | None = None,
    italic: bool | None = None,
    underline: bool | None = None,
) -> None:
    """Bold/italic/underline the selection, or what is typed next; None leaves it."""
    fmt = QTextCharFormat()
    if bold is not None:
        fmt.setFontWeight(700 if bold else 400)
    if italic is not None:
        fmt.setFontItalic(italic)
    if underline is not None:
        fmt.setFontUnderline(underline)
    _merge_char_format(item, fmt)


def set_char_color(item: TextBoxItem, color: str) -> None:
    fmt = QTextCharFormat()
    _merge_char_format(item, fmt, ink_format(fmt, color))


def set_char_point_size(item: TextBoxItem, point_size: float) -> None:
    fmt = QTextCharFormat()
    fmt.setFontPointSize(float(point_size))
    _merge_char_format(item, fmt)


# ── Lists and checklists ─────────────────────────────────────────────


def list_style_for_depth(
    style: QTextListFormat.Style, depth: int
) -> QTextListFormat.Style:
    cycle = _NUMBER_CYCLE if style in _ORDERED_STYLES else _BULLET_CYCLE
    return cycle[max(0, depth - 1) % len(cycle)]


def create_list_at_cursor(cursor: QTextCursor, style: QTextListFormat.Style) -> bool:
    if cursor.isNull():
        return False
    # A line already indented with Tab must hand its indent over to the list
    # rather than stack under it, or the bullet lands a level further out
    # than the text it replaces.
    block_fmt = cursor.blockFormat()
    carried = 0 if cursor.hasSelection() else block_fmt.indent()
    depth = max(1, carried + 1)
    fmt = QTextListFormat()
    fmt.setStyle(list_style_for_depth(style, depth))
    fmt.setIndent(depth)
    cursor.beginEditBlock()
    if carried:
        block_fmt.setIndent(0)
        cursor.setBlockFormat(block_fmt)
    cursor.createList(fmt)
    caret = None if cursor.hasSelection() else cursor.charFormat()
    for position in _spanned_block_positions(cursor):
        match_marker_to_text(cursor.document().findBlock(position), caret)
    cursor.endEditBlock()
    return True


def _spanned_block_positions(cursor: QTextCursor) -> list[int]:
    """Document positions of every block the *cursor* touches."""
    doc = cursor.document()
    if doc is None:
        return []
    first = doc.findBlock(cursor.selectionStart())
    last = doc.findBlock(cursor.selectionEnd())
    if not first.isValid() or not last.isValid():
        return []
    positions: list[int] = []
    block = first
    while block.isValid():
        positions.append(block.position())
        if block == last:
            break
        block = block.next()
    return positions


def prefix_checklist_blocks_at_cursor(cursor: QTextCursor, prefix: str = "☐ ") -> bool:
    if cursor.isNull() or not prefix:
        return False
    doc = cursor.document()
    if doc is None:
        return False

    if not cursor.hasSelection():
        block_cursor = QTextCursor(cursor)
        block_cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
        block_cursor.insertText(prefix)
        return True

    positions = _spanned_block_positions(cursor)
    if not positions:
        return False
    cursor.beginEditBlock()
    for position in reversed(positions):
        block_cursor = QTextCursor(doc)
        block_cursor.setPosition(position)
        block_cursor.insertText(prefix)
    cursor.endEditBlock()
    return True


# ── Indentation ──────────────────────────────────────────────────────


def _adjacent_list(
    block: QTextBlock, indent: int, style: QTextListFormat.Style
) -> QTextList | None:
    """A list at *indent*/*style* run-adjacent to *block*, or ``None``.

    Only contiguous list blocks are crossed, so nesting rejoins the list it
    came out of instead of a same-shaped list further down the document.
    """
    for direction in ("previous", "next"):
        probe = getattr(block, direction)()
        while probe.isValid():
            candidate = probe.textList()
            if candidate is None:
                break
            fmt = candidate.format()
            if fmt.indent() == indent and fmt.style() == style:
                return candidate
            probe = getattr(probe, direction)()
    return None


def _shift_list_block(block_cursor: QTextCursor, delta: int) -> None:
    current = block_cursor.currentList()
    if current is None:
        return
    block = block_cursor.block()
    target = current.format().indent() + delta
    if target < 1:
        # QTextList.remove() folds the list indent back into the block, which
        # leaves a plain line hanging at a phantom indent. Flush it left.
        current.remove(block)
        block_fmt = block_cursor.blockFormat()
        block_fmt.setIndent(0)
        block_cursor.setBlockFormat(block_fmt)
        return
    style = list_style_for_depth(current.format().style(), target)
    sibling = _adjacent_list(block, target, style)
    if sibling is not None:
        sibling.add(block)
        return
    list_fmt = QTextListFormat()
    list_fmt.setStyle(style)
    list_fmt.setIndent(target)
    block_cursor.createList(list_fmt)


def apply_indent_at_cursor(cursor: QTextCursor, delta: int) -> bool:
    """Tab-style indentation: nest list items, indent everything else.

    A list item's depth lives in its *list* format, not the block's, so
    indenting one as a plain block only shifts the label and leaves the item
    un-nested — hence the split.
    """
    if cursor.isNull() or delta == 0:
        return False
    doc = cursor.document()
    if doc is None:
        return False
    positions = _spanned_block_positions(cursor)
    if not positions:
        return False

    cursor.beginEditBlock()
    for position in positions:
        block_cursor = QTextCursor(doc)
        block_cursor.setPosition(position)
        if block_cursor.currentList() is not None:
            _shift_list_block(block_cursor, delta)
        else:
            block_fmt = block_cursor.blockFormat()
            block_fmt.setIndent(max(0, block_fmt.indent() + delta))
            block_cursor.setBlockFormat(block_fmt)
    cursor.endEditBlock()
    return True


# ── Tables ───────────────────────────────────────────────────────────

# The colour is baked into the saved html, so it has to read on the light page
# and the dark one alike: a warm mid-grey does both.
TABLE_BORDER = "#8a8678"


def table_format() -> QTextTableFormat:
    table_fmt = QTextTableFormat()
    table_fmt.setBorderStyle(QTextFrameFormat.BorderStyle.BorderStyle_Solid)
    table_fmt.setBorderBrush(QBrush(QColor(TABLE_BORDER)))
    table_fmt.setBorder(1.0)
    table_fmt.setBorderCollapse(True)
    table_fmt.setCellPadding(6.0)
    table_fmt.setCellSpacing(0.0)
    table_fmt.setWidth(QTextLength(QTextLength.Type.PercentageLength, 100.0))
    return table_fmt


def insert_table_at_cursor(cursor: QTextCursor, columns: int, rows: int = 2) -> bool:
    # A table inside a cell is never what Ctrl+T in a table meant.
    if cursor.isNull() or columns < 2 or cursor.currentTable() is not None:
        return False
    feature_use.mark("tables")
    cursor.beginEditBlock()
    cursor.insertTable(max(1, rows), columns, table_format())
    cursor.endEditBlock()
    return True


def table_column_edges(table: QTextTable) -> list[float]:
    """x of each vertical line of *table*, outer left to outer right."""
    layout = table.document().documentLayout()
    frame = layout.frameBoundingRect(table)
    edges = [frame.left()]
    for column in range(table.columns() - 1):
        # Midway between one column's text and the next's: the line between
        # them, whatever the padding and border widths.
        row = next(
            (
                r
                for r in range(table.rows())
                if table.cellAt(r, column).columnSpan() == 1
                and table.cellAt(r, column + 1).column() == column + 1
            ),
            0,
        )
        left, right = (
            layout.blockBoundingRect(
                table.cellAt(row, c).firstCursorPosition().block()
            )
            for c in (column, column + 1)
        )
        edges.append((left.right() + right.left()) / 2)
    edges.append(frame.right())
    return edges


def table_cell_rect(table: QTextTable, cell: QTextTableCell) -> QRectF:
    """The box *cell* occupies, centred on its border lines.

    Measured from the cells' text blocks: the table's frameBoundingRect sits
    several px off the lines Qt actually paints.
    """
    layout = table.document().documentLayout()
    fmt = table.format()
    pad, border = fmt.cellPadding(), fmt.border()
    first = layout.blockBoundingRect(cell.firstCursorPosition().block())
    last_row = cell.row() + cell.rowSpan() - 1
    text_bottom = max(
        layout.blockBoundingRect(c.lastCursorPosition().block()).bottom()
        for c in (table.cellAt(last_row, col) for col in range(table.columns()))
        if c.row() + c.rowSpan() - 1 == last_row
    )
    # A block starts a border and a half plus the padding inside its lines,
    # and ends half a border plus the padding short of them.
    left = first.left() - pad - border * 1.5
    top = first.top() - pad - border * 1.5
    right = first.right() + pad - border * 0.5
    bottom = text_bottom + pad - border * 0.5
    return QRectF(left, top, right - left, bottom - top)


# Further off than this, Qt is refusing the width rather than rounding it.
_CORRECTABLE_MISS = 20.0


def _set_column_shares(table: QTextTable, inner: list[float]) -> None:
    """Columns as percentages, from where each inner line falls (0-100)."""
    cuts = [0.0, *inner, 100.0]
    fmt = table.format()
    fmt.setColumnWidthConstraints(
        [
            QTextLength(QTextLength.Type.PercentageLength, max(b - a, 0.1))
            for a, b in zip(cuts, cuts[1:])
        ]
    )
    table.setFormat(fmt)


def _rescale_column_shares(table: QTextTable) -> None:
    """Shares that add up to 100 again after a column came or went.

    Qt gives an inserted column a copy of its neighbour's share, and the
    table then claims more than its width: the last columns are squeezed.
    """
    shares = [
        c.rawValue()
        for c in table.format().columnWidthConstraints()
        if c.type() == QTextLength.Type.PercentageLength
    ]
    total = sum(shares)
    if len(shares) != table.columns() or total <= 0 or abs(total - 100.0) < 0.01:
        return
    cut, inner = 0.0, []
    for share in shares[:-1]:
        cut += share * 100.0 / total
        inner.append(cut)
    _set_column_shares(table, inner)


def set_table_column_edges(table: QTextTable, edges: list[float]) -> None:
    """Put the column lines at *edges*, as measured by table_column_edges.

    Stored as percentages, so the columns keep their proportions when the box
    is resized. Qt measures a percentage against a width a little narrower
    than the table and rounds, so the first guess lands a few units off:
    one measured correction puts every line where it was asked to be, the
    ones not being dragged included.
    """
    if len(edges) != table.columns() + 1 or edges[-1] <= edges[0]:
        return
    scale = (edges[-1] - edges[0]) / 100.0
    inner = [(x - edges[0]) / scale for x in edges[1:-1]]
    _set_column_shares(table, inner)
    landed = table_column_edges(table)[1:-1]
    for i, (want, got) in enumerate(zip(edges[1:-1], landed)):
        miss = want - got
        # A big miss is a column Qt won't make narrower than its longest word;
        # chasing it would only take the width from the next column.
        if abs(miss) < _CORRECTABLE_MISS:
            inner[i] += miss / scale
    _set_column_shares(table, inner)


def move_to_adjacent_table_cell(
    cursor: QTextCursor, forward: bool
) -> QTextCursor | None:
    """Cursor in the next/previous cell, or ``None`` when there isn't one.

    Tab past the last cell appends a row, the way every other table editor
    behaves. Qt itself does nothing here, so Tab would drop a literal tab
    into the cell instead of moving.
    """
    table = cursor.currentTable()
    if table is None or table.columns() <= 0:
        return None
    cell = table.cellAt(cursor)
    if not cell.isValid():
        return None
    index = cell.row() * table.columns() + cell.column()
    index += 1 if forward else -1
    if index < 0:
        return None
    if index >= table.rows() * table.columns():
        if not forward:
            return None
        table.appendRows(1)
    row, column = divmod(index, table.columns())
    target = table.cellAt(row, column)
    if not target.isValid():
        return None
    # The end of what is there, so typing on adds to the cell rather than
    # pushing its text along from the front.
    return target.lastCursorPosition()


def _first_table_in_document(cursor: QTextCursor) -> QTextTable | None:
    doc = cursor.document()
    if doc is None:
        return None
    root = doc.rootFrame()
    if root is None:
        return None
    stack = [root]
    while stack:
        frame = stack.pop()
        for child in frame.childFrames():
            if isinstance(child, QTextTable):
                return child
            stack.append(child)
    return None


def _table_cell_position(
    table: QTextTable, cursor: QTextCursor
) -> tuple[int, int] | None:
    cell = table.cellAt(cursor)
    if cell.isValid():
        return cell.row(), cell.column()
    if table.rows() <= 0 or table.columns() <= 0:
        return None
    fallback = table.cellAt(0, 0)
    if not fallback.isValid():
        return None
    return fallback.row(), fallback.column()


def _anchor_cursor_to_table_cell(
    item: TextBoxItem, table: QTextTable, row: int, col: int
) -> QTextCursor | None:
    if table.rows() <= 0 or table.columns() <= 0:
        return None
    safe_row = min(max(row, 0), table.rows() - 1)
    safe_col = min(max(col, 0), table.columns() - 1)
    cell = table.cellAt(safe_row, safe_col)
    if not cell.isValid():
        return None
    anchored_cursor = cell.firstCursorPosition()
    if anchored_cursor.isNull():
        return None
    item.setTextCursor(anchored_cursor)
    return item.textCursor()


TableAtCaret = tuple[QTextCursor, QTextTable]


def table_at_caret(item: TextBoxItem) -> TableAtCaret | None:
    """The table the caret is in, with the caret."""
    cursor = item.textCursor()
    table = cursor.currentTable()
    return None if table is None else (cursor, table)


def table_to_edit(item: TextBoxItem) -> TableAtCaret | None:
    """The table the caret is in, else the box's first one, caret moved into it.

    What a table command from the toolbar acts on: the caret need not be in the
    table for "add a row" to mean the only table there is.
    """
    cursor = item.textCursor()
    if cursor.isNull():
        return None
    table = cursor.currentTable()
    if table is not None:
        return cursor, table
    table = _first_table_in_document(cursor)
    if table is None:
        return None
    cursor = _anchor_cursor_to_table_cell(item, table, 0, 0)
    if cursor is None:
        return None
    table = cursor.currentTable()
    return None if table is None else (cursor, table)


def _change_table(
    item: TextBoxItem,
    found: TableAtCaret,
    change: Callable[[QTextTable, int, int], tuple[int, int]],
) -> bool:
    """Run *change* at the caret's cell, then put the caret in the cell it names."""
    cursor, table = found
    cell = _table_cell_position(table, cursor)
    if cell is None:
        return False
    row, column = change(table, *cell)
    _rescale_column_shares(table)
    anchored_cursor = _anchor_cursor_to_table_cell(item, table, row, column)
    if anchored_cursor is not None:
        item.setTextCursor(anchored_cursor)
        item.setFocus(Qt.FocusReason.MouseFocusReason)
    item.sync_to_model()
    return True


def _add_row(table: QTextTable, row: int, column: int) -> tuple[int, int]:
    table.insertRows(row + 1, 1)
    return row + 1, column


def _add_row_above(table: QTextTable, row: int, column: int) -> tuple[int, int]:
    table.insertRows(row, 1)
    return row, column


def _remove_row(table: QTextTable, row: int, column: int) -> tuple[int, int]:
    table.removeRows(row, 1)
    return row, column


def _add_column(table: QTextTable, row: int, column: int) -> tuple[int, int]:
    table.insertColumns(column + 1, 1)
    return row, column + 1


def _add_column_left(table: QTextTable, row: int, column: int) -> tuple[int, int]:
    table.insertColumns(column, 1)
    return row, column


def _remove_column(table: QTextTable, row: int, column: int) -> tuple[int, int]:
    table.removeColumns(column, 1)
    return row, column


def _append_row(table: QTextTable, row: int, column: int) -> tuple[int, int]:
    table.appendRows(1)
    return table.rows() - 1, 0


def _append_column(table: QTextTable, row: int, column: int) -> tuple[int, int]:
    table.appendColumns(1)
    return 0, table.columns() - 1


def append_table_row(item: TextBoxItem, found: TableAtCaret) -> bool:
    return _change_table(item, found, _append_row)


def append_table_column(item: TextBoxItem, found: TableAtCaret) -> bool:
    return _change_table(item, found, _append_column)


def table_outline(table: QTextTable) -> QRectF:
    """The box *table*'s outer lines enclose, as table_cell_rect measures them."""
    first = table_cell_rect(table, table.cellAt(0, 0))
    last = table_cell_rect(table, table.cellAt(table.rows() - 1, table.columns() - 1))
    return QRectF(first.topLeft(), last.bottomRight())


def add_table_row(item: TextBoxItem, found: TableAtCaret) -> bool:
    return _change_table(item, found, _add_row)


def add_table_row_above(item: TextBoxItem, found: TableAtCaret) -> bool:
    return _change_table(item, found, _add_row_above)


def remove_table_row(item: TextBoxItem, found: TableAtCaret) -> bool:
    return found[1].rows() > 1 and _change_table(item, found, _remove_row)


def add_table_column(item: TextBoxItem, found: TableAtCaret) -> bool:
    return _change_table(item, found, _add_column)


def add_table_column_left(item: TextBoxItem, found: TableAtCaret) -> bool:
    return _change_table(item, found, _add_column_left)


def remove_table_column(item: TextBoxItem, found: TableAtCaret) -> bool:
    return found[1].columns() > 1 and _change_table(item, found, _remove_column)


def delete_table(item: TextBoxItem, found: TableAtCaret) -> bool:
    cursor, table = found
    cursor = QTextCursor(cursor)
    cursor.setPosition(table.firstPosition() - 1)
    cursor.setPosition(table.lastPosition() + 1, QTextCursor.MoveMode.KeepAnchor)
    cursor.removeSelectedText()
    item.setTextCursor(cursor)
    item.sync_to_model()
    return True


# ── At a box's caret ─────────────────────────────────────────────────


def _edit_at_caret(item: TextBoxItem, edit: Callable[[QTextCursor], bool]) -> bool:
    cursor = item.textCursor()
    changed = edit(cursor)
    if changed:
        item.setTextCursor(cursor)
        item.text_box.modified_at = time.time()
    return changed


def insert_list(item: TextBoxItem, style: QTextListFormat.Style) -> bool:
    return _edit_at_caret(item, lambda cursor: create_list_at_cursor(cursor, style))


def insert_checklist(item: TextBoxItem, *, checked: bool = False) -> bool:
    prefix = "☑ " if checked else "☐ "
    return _edit_at_caret(
        item, lambda cursor: prefix_checklist_blocks_at_cursor(cursor, prefix)
    )


def insert_table(item: TextBoxItem, columns: int = 2) -> bool:
    col_count = 2 if columns <= 2 else 3
    return _edit_at_caret(
        item, lambda cursor: insert_table_at_cursor(cursor, col_count, rows=2)
    )


def shift_indent(item: TextBoxItem, delta: int) -> bool:
    return _edit_at_caret(item, lambda cursor: apply_indent_at_cursor(cursor, delta))


def move_table_cell(item: TextBoxItem, forward: bool = True) -> bool:
    moved = move_to_adjacent_table_cell(item.textCursor(), forward)
    if moved is None:
        return False
    item.setTextCursor(moved)
    item.text_box.modified_at = time.time()
    return True
