"""Changing how things already on the page look.

A selection's colour and size, and highlighting typed text. Each change is one
undo step addressed to the models, like the rest of the history (see
core/undo.py). A box that is open for editing is the exception: its edits
are recorded by the editing session (CanvasScene.checkpoint_text_edit).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QTextCharFormat, QTextCursor, QTextDocument

from . import text_commands
from .shape_recognition import encloses_area
from .stroke_item import StrokeItem
from .text_box_item import TextBoxItem
from .undo import STROKE, TEXT, ChangeItems, Patch

# The translucency highlighter ink is drawn at (StrokeItem), so a highlighted
# word and a highlighted scribble are the same yellow.
HIGHLIGHT_ALPHA = 90


def _count(n: int, noun: str) -> str:
    return noun if n == 1 else f"{n} {noun}s"


# ── Strokes ──────────────────────────────────────────────────────────


def restyle_strokes(
    scene: Any,
    items: Iterable[Any],
    *,
    color: str | None = None,
    width: float | None = None,
) -> bool:
    """Recolour and/or re-width the strokes among *items*, and recolour the
    highlights among them. False if nothing changed."""
    from .highlight_marks import MarkItem, recolour

    items = list(items)
    patches: list[Patch] = []
    if color is not None:
        patches += recolour([i for i in items if isinstance(i, MarkItem)], color)
    for item in items:
        if not isinstance(item, StrokeItem):
            continue
        stroke = item.stroke
        before: dict[str, Any] = {}
        after: dict[str, Any] = {}
        if color is not None and stroke.color != color:
            before["color"], after["color"] = stroke.color, color
            item.set_color(color)
        if width is not None and stroke.base_width != width:
            before["base_width"], after["base_width"] = stroke.base_width, width
            stroke.base_width = width
            item.update_path()
        if after:
            patches.append(Patch(STROKE, stroke, before, after))
    if not patches:
        return False
    what = "Recolour" if color is not None else "Resize"
    # A width slider drag is dozens of values; they land as one step.
    key = None
    if width is not None:
        key = "stroke-width:" + ",".join(p.obj.uid for p in patches)
    strokes = sum(p.kind == STROKE for p in patches)
    noun = _count(strokes, "stroke") if strokes == len(patches) else (
        _count(len(patches) - strokes, "highlight") if not strokes else _count(len(patches), "item"))
    scene.push_command(ChangeItems(patches, text=f"{what} {noun}", merge_key=key))
    return True


def fillable(items: Iterable[Any]) -> list[StrokeItem]:
    """The strokes among *items* that have an inside to fill."""
    return [
        item
        for item in items
        if isinstance(item, StrokeItem)
        and encloses_area(item.stroke.points, item.stroke.shape)
    ]


def set_filled(scene: Any, items: Iterable[Any], filled: bool) -> bool:
    """Fill, or empty, the closed strokes among *items*. False if none changed."""
    patches: list[Patch] = []
    for item in fillable(items):
        stroke = item.stroke
        if stroke.filled != filled:
            patches.append(Patch(STROKE, stroke, {"filled": stroke.filled}, {"filled": filled}))
            item.set_filled(filled)
    if not patches:
        return False
    verb = "Fill" if filled else "Unfill"
    scene.push_command(
        ChangeItems(patches, text=f"{verb} {_count(len(patches), 'shape')}")
    )
    return True


def set_fill_color(scene: Any, items: Iterable[Any], color: str | None) -> bool:
    """Fill the closed strokes among *items* in *color*; None is their own."""
    patches: list[Patch] = []
    for item in fillable(items):
        stroke = item.stroke
        before = {"filled": stroke.filled, "fill_color": stroke.fill_color}
        after = {"filled": True, "fill_color": color}
        if before != after:
            patches.append(Patch(STROKE, stroke, before, after))
            stroke.filled, stroke.fill_color = True, color
            item.set_color(stroke.color)  # re-resolves the fill with it
    if not patches:
        return False
    scene.push_command(
        ChangeItems(patches, text=f"Fill {_count(len(patches), 'shape')}")
    )
    return True


# ── Text boxes ───────────────────────────────────────────────────────


def _whole(item: TextBoxItem) -> QTextCursor:
    cursor = QTextCursor(item.document())
    cursor.select(QTextCursor.SelectionType.Document)
    return cursor


def _edit_boxes(
    scene: Any,
    items: Iterable[TextBoxItem],
    edit: Callable[[TextBoxItem], None],
    text: str,
) -> bool:
    """Run *edit* on each box and record what it did to the html as one step."""
    patches: list[Patch] = []
    for item in items:
        item.sync_to_model()
        before = item.text_box.html
        edit(item)
        # Our history holds this step; Qt's own must not undo it from inside
        # the next editing session.
        item.document().clearUndoRedoStacks()
        item.sync_to_model()
        if item.text_box.html != before:
            patches.append(
                Patch(
                    TEXT, item.text_box, {"html": before}, {"html": item.text_box.html}
                )
            )
    if not patches:
        return False
    scene.push_command(ChangeItems(patches, text=text))
    return True


def text_boxes(items: Iterable[Any]) -> list[TextBoxItem]:
    return [
        item
        for item in items
        if isinstance(item, TextBoxItem) and not item.document().isEmpty()
    ]


def restyle_text_boxes(
    scene: Any,
    items: Iterable[Any],
    *,
    color: str | None = None,
    point_size: float | None = None,
) -> bool:
    """Set the colour and/or size of every character in the boxes among *items*."""
    fmt = QTextCharFormat()
    clear = text_commands.ink_format(fmt, color) if color is not None else ()
    if point_size is not None:
        fmt.setFontPointSize(float(point_size))
    boxes = text_boxes(items)

    def edit(item: TextBoxItem) -> None:
        text_commands.merge_char_format(_whole(item), fmt, clear=clear)

    what = "Recolour" if color is not None else "Resize"
    return _edit_boxes(scene, boxes, edit, f"{what} {_count(len(boxes), 'text box')}")


def text_box_style(item: TextBoxItem) -> tuple[str, float]:
    """(colour, point size) of a box's first character — what a toolbar shows."""
    doc: QTextDocument = item.document()
    fmt = doc.begin().charFormat()
    fragments = doc.begin().begin()
    if not fragments.atEnd():
        fmt = fragments.fragment().charFormat()
    if fmt.hasProperty(QTextCharFormat.Property.ForegroundBrush):
        color = fmt.foreground().color().name()
    else:
        color = text_commands.THEME_INK
    size = fmt.fontPointSize() or doc.defaultFont().pointSizeF()
    return color, size


# ── Highlighting typed text ──────────────────────────────────────────


def highlight_color(color: str) -> QColor:
    tint = QColor(color)
    tint.setAlpha(HIGHLIGHT_ALPHA)
    return tint


def _runs(cursor: QTextCursor) -> Iterator[QTextCharFormat]:
    """The format of every run of text the cursor's selection touches."""
    start, end = cursor.selectionStart(), cursor.selectionEnd()
    block = cursor.document().findBlock(start)
    while block.isValid() and block.position() < end:
        fragments = block.begin()
        while not fragments.atEnd():
            fragment = fragments.fragment()
            fragments += 1
            if (
                fragment.position() < end
                and fragment.position() + fragment.length() > start
            ):
                yield fragment.charFormat()
        block = block.next()


def _wears(fmt: QTextCharFormat, tint: QColor) -> bool:
    # rgb only: the alpha comes back from html a unit off (0.352941 -> 89).
    brush = fmt.background()
    return (
        brush.style() == Qt.BrushStyle.SolidPattern
        and brush.color().rgb() == tint.rgb()
    )


def is_highlighted(cursor: QTextCursor, color: str) -> bool:
    """Everything the cursor covers — or the next thing typed — wears *color*."""
    tint = highlight_color(color)
    if not cursor.hasSelection():
        return _wears(cursor.charFormat(), tint)
    return all(_wears(fmt, tint) for fmt in _runs(cursor))


def set_highlight(cursor: QTextCursor, color: str | None) -> None:
    """Highlight the cursor's text in *color*, or take the highlight off (None).

    With no selection this sets what the next typed text wears, as Bold does.
    """
    fmt = QTextCharFormat()
    fmt.setBackground(
        highlight_color(color) if color else QBrush(Qt.BrushStyle.NoBrush)
    )
    cursor.mergeCharFormat(fmt)


def toggle_highlight(cursor: QTextCursor, color: str) -> None:
    set_highlight(cursor, None if is_highlighted(cursor, color) else color)


def highlight_range(
    scene: Any, item: TextBoxItem, start: int, end: int, color: str
) -> bool:
    """Toggle the highlight on characters [start, end) of a box, as one step."""

    def edit(box: TextBoxItem) -> None:
        cursor = QTextCursor(box.document())
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        toggle_highlight(cursor, color)

    return _edit_boxes(scene, [item], edit, "Highlight text")


def highlight_boxes(scene: Any, items: Iterable[Any], color: str) -> bool:
    """Toggle the highlight on whole boxes: on for all, unless all already wear it."""
    boxes = text_boxes(items)
    on = not all(is_highlighted(_whole(box), color) for box in boxes)
    return _edit_boxes(
        scene,
        boxes,
        lambda box: set_highlight(_whole(box), color if on else None),
        "Highlight text",
    )
