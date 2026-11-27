"""Highlights on typed and PDF text, held by the select tool like ink.

A highlight is not an item of its own: on a PDF card it is an entry in the
card's ``highlights``, in a text box a run of characters wearing one tint. To be
selected it gets a stand-in, a ``MarkItem`` childed to its card or box, made
when a lasso or a click takes it and removed when the selection goes. Held, a
highlight can be deleted and recoloured; it is tied to its words, so it is
never moved, turned or scaled, and copying leaves it out.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen, QTextCursor
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPathItem

from .media_item_graphics import MediaGraphicsItem
from .qt_compat import is_deleted
from .restyle import set_highlight
from .text_box_item import TextBoxItem
from .undo import MEDIA, TEXT, Patch


class MarkItem(QGraphicsPathItem):
    """One highlight, selectable. The card or box paints the highlight; held,
    this traces it in the accent, since the overlay's faint tint vanishes on
    a yellow mark."""

    # Fixed, so the scene index's cached bounds never go stale; the outline
    # thins rather than outgrow it when zoomed far out.
    _MARGIN = 4.0

    def __init__(self, owner: MediaGraphicsItem | TextBoxItem, key: tuple, rects: list[QRectF]):
        super().__init__(owner)
        self.owner = owner
        # PDF: (page, start, end), unique as marks never overlap. Text: (start, end).
        self.key = key
        path = QPainterPath()
        for rect in rects:
            path.addRect(rect)
        self.setPath(path.simplified())
        self.setPen(Qt.PenStyle.NoPen)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)

    @property
    def is_pdf(self) -> bool:
        return isinstance(self.owner, MediaGraphicsItem)

    @property
    def color(self) -> str:
        if self.is_pdf:
            mark = _pdf_mark(self.owner, self.key)
            return mark["color"] if mark else "#ffdd00"
        cursor = QTextCursor(self.owner.document())
        cursor.setPosition(self.key[0] + 1)
        return cursor.charFormat().background().color().name()

    def boundingRect(self) -> QRectF:
        m = self._MARGIN
        return self.path().boundingRect().adjusted(-m, -m, m, m)

    def paint(self, painter: Any, option: Any, widget: Any = None) -> None:
        # Never Qt's own, which would draw a dashed box.
        if not self.isSelected():
            return
        scene = self.scene()
        accent = QColor(getattr(scene, "selection_outline_color", QColor(0, 120, 215)))
        accent.setAlpha(255)
        halo = QColor(getattr(scene, "selection_handle_fill_color", QColor("#ffffff")))
        px = 1.0 / max(option.levelOfDetailFromTransform(painter.worldTransform()), 1e-6)
        width = min(2.0 * px, self._MARGIN * 0.6)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for colour, w in ((halo, min(width + 2.0 * px, self._MARGIN)), (accent, width)):
            pen = QPen(colour, w)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawPath(self.path())


# ── Finding highlights ───────────────────────────────────────────────


def text_runs(box: TextBoxItem) -> list[tuple[int, int]]:
    """Each highlight in a box as [start, end): characters wearing one tint
    without a break, across a paragraph's end as the highlighter lays them."""
    runs: list[tuple[int, int, int]] = []
    block = box.document().begin()
    while block.isValid():
        fragments = block.begin()
        while not fragments.atEnd():
            fragment = fragments.fragment()
            fragments += 1
            brush = fragment.charFormat().background()
            if brush.style() != Qt.BrushStyle.SolidPattern:
                continue
            start, end = fragment.position(), fragment.position() + fragment.length()
            tint = brush.color().rgb()
            if runs and runs[-1][2] == tint and start - runs[-1][1] <= 1:
                runs[-1] = (runs[-1][0], end, tint)
            else:
                runs.append((start, end, tint))
        block = block.next()
    return [(start, end) for start, end, _tint in runs]


def _text_rects(box: TextBoxItem, start: int, end: int) -> list[QRectF]:
    from .tools.highlighter import HighlighterTool

    return HighlighterTool._range_rects(box, start, end)


def _pdf_rects(card: MediaGraphicsItem, mark: dict) -> list[QRectF]:
    rect = card.boundingRect()
    return [
        QRectF(rect.x() + left * rect.width(), rect.y() + top * rect.height(),
               width * rect.width(), height * rect.height())
        for left, top, width, height in mark["rects"]
    ]


def _pdf_mark(card: MediaGraphicsItem, key: tuple) -> dict | None:
    return next(
        (h for h in card.media_item.highlights if (h["page"], h["start"], h["end"]) == key),
        None,
    )


def _highlights(owner: Any) -> list[tuple[tuple, list[QRectF]]]:
    """Every highlight an item carries: its key and where it sits, in item coordinates."""
    if isinstance(owner, MediaGraphicsItem):
        page = owner.media_item.page_index
        return [
            ((h["page"], h["start"], h["end"]), _pdf_rects(owner, h))
            for h in owner.media_item.highlights
            if h["page"] == page
        ]
    if isinstance(owner, TextBoxItem) and not owner.is_editing():
        return [((a, b), _text_rects(owner, a, b)) for a, b in text_runs(owner)]
    return []


def _alive(scene: Any) -> list[MarkItem]:
    # Held here as well as by their owner: a child item only Python refers to
    # can be collected out from under the scene (see qt_compat.parent_item).
    marks = getattr(scene, "_mark_items", None)
    if marks is None:
        marks = []
        scene._mark_items = marks
    marks[:] = [m for m in marks if not is_deleted(m) and not is_deleted(m.owner)]
    return marks


def _mark(scene: Any, owner: Any, key: tuple, rects: list[QRectF]) -> MarkItem:
    marks = _alive(scene)
    for m in marks:
        if m.owner is owner and m.key == key:
            return m
    m = MarkItem(owner, key, rects)
    marks.append(m)
    return m


def mark_at(scene: Any, pos: QPointF, tolerance: float = 0.0) -> MarkItem | None:
    """The highlight under scene point *pos*, ready to select."""
    for item in scene.items(pos):
        if not isinstance(item, MediaGraphicsItem | TextBoxItem):
            continue
        local = item.mapFromScene(pos)
        for key, rects in _highlights(item):
            if any(r.adjusted(-tolerance, 0, tolerance, 0).contains(local) for r in rects):
                return _mark(scene, item, key, rects)
    return None


def marks_in(scene: Any, path: QPainterPath) -> list[MarkItem]:
    """The highlights a lasso takes: at least half their lines inside it.
    Those on a card or box that is itself selected ride along with it."""
    found: list[MarkItem] = []
    for item in scene.items(path.boundingRect()):
        if not isinstance(item, MediaGraphicsItem | TextBoxItem) or item.isSelected():
            continue
        for key, rects in _highlights(item):
            inside = sum(path.contains(item.mapToScene(r.center())) for r in rects)
            if rects and inside * 2 >= len(rects):
                found.append(_mark(scene, item, key, rects))
    return found


def clear(scene: Any) -> None:
    """Take every stand-in away (the highlights themselves stay)."""
    marks = _alive(scene)
    for m in marks:
        m.setSelected(False)
        if m.scene() is not None:
            m.scene().removeItem(m)
    marks.clear()


# ── Changing them ────────────────────────────────────────────────────


def _by_owner(marks: list[MarkItem]) -> dict[int, list[MarkItem]]:
    groups: dict[int, list[MarkItem]] = {}
    for m in marks:
        if not is_deleted(m) and not is_deleted(m.owner):
            groups.setdefault(id(m.owner), []).append(m)
    return groups


def _edit(marks: list[MarkItem], color: str | None) -> list[Patch]:
    """Recolour the highlights *marks* stand for, or take them off (None).
    Applied here; the patches say what to undo."""
    patches: list[Patch] = []
    for group in _by_owner(marks).values():
        owner = group[0].owner
        keys = {m.key for m in group}
        if isinstance(owner, MediaGraphicsItem):
            media = owner.media_item
            before = media.highlights
            after = [
                h if (h["page"], h["start"], h["end"]) not in keys
                else {**h, "color": color.lower()}
                for h in before
                if color is not None or (h["page"], h["start"], h["end"]) not in keys
            ]
            if after != before:
                media.highlights = after
                owner.highlights_changed()
                patches.append(Patch(MEDIA, media, {"highlights": before}, {"highlights": after}))
            continue
        owner.sync_to_model()
        before = owner.text_box.html
        for start, end in keys:
            cursor = QTextCursor(owner.document())
            cursor.setPosition(start)
            cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            set_highlight(cursor, color)
        # Our history holds this step; Qt's own must not undo it later.
        owner.document().clearUndoRedoStacks()
        owner.sync_to_model()
        if owner.text_box.html != before:
            patches.append(Patch(TEXT, owner.text_box, {"html": before}, {"html": owner.text_box.html}))
    return patches


def remove(marks: list[MarkItem]) -> list[Patch]:
    return _edit(marks, None)


def recolour(marks: list[MarkItem], color: str) -> list[Patch]:
    return _edit(marks, color)
