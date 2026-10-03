"""What a text box under edit actually repainted, for the render buffer.

The render buffer learns what to redraw from ``QGraphicsScene.changed``, and
while anything listens to that signal Qt reports an item's *whole* bounding
rect for every update it gets, however small. A keystroke in a tall box full of
formulae therefore re-rendered the entire box — every line, every formula —
where Qt itself had only asked for the one line the key touched.

So a box being edited keeps its own ledger: the rects its document layout
asked to repaint, the caret and selection before and after, the edges that
moved. When the scene's report for the box arrives, the ledger stands in for
it. Anything the ledger cannot vouch for — an update with no rect, a change of
transform, selection or focus that Qt repaints on its own — lets the whole
rect through, which is only what happened before.
"""

from __future__ import annotations

from typing import NamedTuple

from PySide6.QtCore import QRectF
from PySide6.QtGui import QTextCursor

# Around the caret: its width, plus Qt's direction marker, plus antialiasing.
_CARET_PAD = 4.0
# Around a moved edge: the outline sits a pixel inside it with a 4 px corner.
_EDGE_PAD = 8.0


def _key(rect: QRectF) -> tuple[float, float, float, float]:
    return (rect.x(), rect.y(), rect.width(), rect.height())


def _same(a: QRectF, b: QRectF) -> bool:
    return all(abs(p - q) < 0.01 for p, q in zip(_key(a), _key(b)))


class _State(NamedTuple):
    """What the box looked like at the last report, beyond its document."""

    transform: tuple
    bounds: tuple[float, float, float, float]
    scene_bounds: tuple[float, float, float, float]
    looks: tuple  # anything Qt repaints the whole item for by itself
    cursor: tuple[int, int]
    caret: QRectF
    selection: QRectF | None


def _caret_rect(item, cursor: QTextCursor) -> QRectF:
    block = cursor.block()
    layout = block.layout()
    doc_layout = item.document().documentLayout()
    if layout is None or layout.lineCount() == 0:
        return doc_layout.blockBoundingRect(block)
    rel = cursor.position() - block.position()
    line = layout.lineForTextPosition(rel)
    if not line.isValid():
        return doc_layout.blockBoundingRect(block)
    x = line.cursorToX(rel)
    x = float(x[0] if isinstance(x, (tuple, list)) else x)
    origin = doc_layout.blockBoundingRect(block).topLeft()
    return QRectF(
        origin.x() + x - _CARET_PAD,
        origin.y() + line.y() - _CARET_PAD,
        2 * _CARET_PAD,
        line.height() + 2 * _CARET_PAD,
    )


def _selection_rect(item, cursor: QTextCursor) -> QRectF | None:
    """Whole lines from the selection's first block to its last."""
    if not cursor.hasSelection():
        return None
    doc = item.document()
    layout = doc.documentLayout()
    first = doc.findBlock(cursor.selectionStart())
    last = doc.findBlock(cursor.selectionEnd())
    rect = layout.blockBoundingRect(first).united(layout.blockBoundingRect(last))
    return rect.adjusted(-_CARET_PAD, 0, _CARET_PAD, 0)


def _edge_strips(old: QRectF, new: QRectF) -> list[QRectF]:
    """The bands where an outline drawn round *old* and one round *new* differ."""
    whole = old.united(new)
    strips = []
    for a, b in ((old.left(), new.left()), (old.right(), new.right())):
        if abs(a - b) > 0.01:
            strips.append(
                QRectF(min(a, b) - _EDGE_PAD, whole.top(),
                       abs(a - b) + 2 * _EDGE_PAD, whole.height())
            )
    for a, b in ((old.top(), new.top()), (old.bottom(), new.bottom())):
        if abs(a - b) > 0.01:
            strips.append(
                QRectF(whole.left(), min(a, b) - _EDGE_PAD,
                       whole.width(), abs(a - b) + 2 * _EDGE_PAD)
            )
    return strips


class EditDamage:
    """The ledger of one text box; see the module docstring."""

    def __init__(self, item) -> None:
        self._item = item
        self._rects: list[QRectF] = []
        self._full = True
        self._state: _State | None = None
        # Every view of the scene hears the same report; the first to ask
        # settles the ledger and the rest must be given the same answer.
        self._generation = 0
        self._memo: tuple | None = None
        # Bounds the box passed through between two reports: a line wrapping
        # for a moment before auto-width widens the box past it. Qt reports
        # each; nothing was ever drawn at them, so they need no repaint.
        self._passed: list[QRectF] = []
        # What the last report matched, for the other views still to hear it.
        self._settled: list[QRectF] = []

    def saw_bounds(self) -> None:
        """Note the bounds the box has now, as one it passed through."""
        self._passed.append(self._item.sceneBoundingRect())

    def add(self, rect: QRectF | None = None) -> None:
        """Note a repaint of *rect* in item coordinates; None is the whole box."""
        self._generation += 1
        if rect is None or rect.isNull():
            self._full = True
        elif not self._full:
            self._rects.append(QRectF(rect))

    def reset(self) -> None:
        """Forget everything: the next report goes through whole."""
        self.add(None)
        self._state = None

    def _snapshot(self) -> _State:
        item = self._item
        t = item.sceneTransform()
        cursor = item.textCursor()
        return _State(
            transform=(t.m11(), t.m12(), t.m21(), t.m22(), t.dx(), t.dy()),
            bounds=_key(item.boundingRect()),
            scene_bounds=_key(item.sceneBoundingRect()),
            looks=(
                item.isSelected(),
                item.hasFocus(),
                item.draws_own_outline(),
                item.cacheMode(),
                item.opacity(),
                item.zValue(),
                item.isVisible(),
                item.defaultTextColor().rgba(),
                cursor.currentTable() is not None,
            ),
            cursor=(cursor.anchor(), cursor.position()),
            caret=_caret_rect(item, cursor),
            selection=_selection_rect(item, cursor),
        )

    def narrow(self, regions: list[QRectF]) -> list[QRectF]:
        """*regions* with the box's whole-rect report swapped for its ledger."""
        prev = self._state
        mine = [self._item.sceneBoundingRect(), *self._passed, *self._settled]
        if prev is not None:
            mine.append(QRectF(*prev.scene_bounds))
        rest = [r for r in regions if not any(_same(r, m) for m in mine)]
        if len(rest) == len(regions):
            return regions  # not about this box: leave the ledger for its report

        key = (tuple(_key(r) for r in regions), self._generation)
        now = self._snapshot()
        if self._memo is not None and self._memo[:2] == (key, now):
            return self._memo[2]
        damage = self._settle(prev, now)
        self._settled = [r for r in regions if r not in rest]
        self._rects = []
        self._passed = []
        self._full = False
        self._state = now
        result = regions if damage is None else rest + damage
        self._memo = (key, now, result)
        return result

    def _settle(self, prev: _State | None, now: _State) -> list[QRectF] | None:
        """The ledger as scene rects, or None if it cannot stand in."""
        if (
            self._full
            or prev is None
            or prev.transform != now.transform
            or prev.looks != now.looks
        ):
            return None
        item = self._item
        rects = list(self._rects)
        rects += [prev.caret, now.caret]
        if prev.cursor != now.cursor:
            rects += [r for r in (prev.selection, now.selection) if r is not None]
        bounds = QRectF(*now.bounds)
        if prev.bounds != now.bounds:
            rects += _edge_strips(QRectF(*prev.bounds), bounds)
            bounds = bounds.united(QRectF(*prev.bounds))
        to_scene = item.sceneTransform()
        out = []
        for rect in rects:
            clipped = rect.intersected(bounds)
            if not clipped.isEmpty():
                out.append(to_scene.mapRect(clipped))
        return out
