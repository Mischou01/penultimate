"""Alignment guides: a dragged selection lines up with the paper and its neighbours.

Pure geometry in scene coordinates, one axis at a time. A selection offers
three lines on each axis — its two edges and its centre — and so does
everything it can line up with. It can also take the spacing two neighbours in
its row already keep: beside them, or centred between them. The nearest fit
within reach decides the snap; every fit that agrees once it has been applied
gets a guide, so a box that lands on two neighbours' edges at once shows both.
"""

from __future__ import annotations

from typing import NamedTuple

from PySide6.QtCore import QLineF, QPointF, QRectF

from ..model.page import Page
from . import page_bounds

# Screen pixels: close enough that a slow drag catches, small enough that a
# deliberate placement a few pixels off is still possible.
SNAP_PX = 6.0

# How much a line's distance away across the axis counts against it, next to
# how far off it is along the axis: a neighbour right beside the selection
# beats a dead-on match from the far side of the page.
ACROSS_WEIGHT = 1.0 / 30.0


class Line(NamedTuple):
    """A line something can align to: where it is, and how far it runs across."""

    at: float
    lo: float
    hi: float
    paper: bool = False


class Guide(NamedTuple):
    line: QLineF
    kind: str  # "edge", "paper", or "gap" (an equal spacing, drawn in the gap)


class _Span(NamedTuple):
    """A rect seen along one axis: its extent there, and across it."""

    lo: float
    hi: float
    olo: float
    ohi: float


def _span(rect: QRectF, axis: int) -> _Span:
    if axis == 0:
        return _Span(rect.left(), rect.right(), rect.top(), rect.bottom())
    return _Span(rect.top(), rect.bottom(), rect.left(), rect.right())


def _thirds(span: _Span) -> tuple[float, float, float]:
    return span.lo, (span.lo + span.hi) / 2.0, span.hi


def _lines(rect: QRectF, axis: int, *, paper: bool = False) -> list[Line]:
    span = _span(rect, axis)
    return [Line(at, span.olo, span.ohi, paper) for at in _thirds(span)]


def _segment(axis: int, lo: float, hi: float, across: float) -> QLineF:
    """From *lo* to *hi* along *axis*, at *across* on the other one."""
    if axis == 0:
        return QLineF(lo, across, hi, across)
    return QLineF(across, lo, across, hi)


def paper_lines(
    page: Page | None, near: QRectF, view: QRectF
) -> tuple[list[Line], list[Line]]:
    """The paper's edges and centre lines nearest *near*, per axis.

    A stack of sheets offers the sheet *near* is on. Paper open on some sides
    offers the edges it does have, drawn across *view* since they run on.
    """
    if page is None:
        return [], []
    if page.sheet_rects():
        sheet = page_bounds.sheet_rect_at_y(page, near.center().y())
        if sheet is not None:
            return _lines(sheet, 0, paper=True), _lines(sheet, 1, paper=True)
    left, top, right, bottom = page_bounds.edges(page)
    xs = [Line(x, view.top(), view.bottom(), True) for x in (left, right) if x is not None]
    ys = [Line(y, view.left(), view.right(), True) for y in (top, bottom) if y is not None]
    if left is not None and right is not None:
        xs.append(Line((left + right) / 2.0, view.top(), view.bottom(), True))
    return xs, ys


def _across_mid(a: _Span, b: _Span) -> float | None:
    """Midway down the band *a* and *b* share across the axis, if they share one."""
    lo, hi = max(a.olo, b.olo), min(a.ohi, b.ohi)
    return (lo + hi) / 2.0 if lo < hi else None


Gap = tuple[float, float, float]  # along-axis lo, hi, and where across


def _spacing_fits(own: _Span, others: list[_Span]) -> list[tuple[float, list[Gap]]]:
    """Where *own* could start to repeat a gap two of its row-mates keep.

    Returns each start with the gaps that would then be equal — the two to
    mark. Only neighbours side by side in *own*'s row count, so a box spaces
    itself against the row it is in, not against something far above it.
    """
    size = own.hi - own.lo
    row = sorted(
        (o for o in others if o.olo < own.ohi and o.ohi > own.olo), key=lambda o: o.lo
    )
    fits: list[tuple[float, list[Gap]]] = []
    for a, b in zip(row, row[1:]):
        gap = b.lo - a.hi
        shared = _across_mid(a, b)
        if gap <= 0.0 or shared is None:
            continue
        pair = (a.hi, b.lo, shared)
        after = b.hi + gap
        before = a.lo - gap - size
        between = a.hi + (gap - size) / 2.0
        fits.append((after, [pair, (b.hi, after, _across_mid(b, own))]))
        fits.append((before, [pair, (before + size, a.lo, _across_mid(own, a))]))
        if gap > size:
            fits.append(
                (
                    between,
                    [
                        (a.hi, between, _across_mid(a, own)),
                        (between + size, b.lo, _across_mid(own, b)),
                    ],
                )
            )
    return [
        (start, gaps)
        for start, gaps in fits
        if all(mark[2] is not None for mark in gaps)
    ]


def _axis_shift(
    own: _Span, lines: list[Line], fits: list[tuple[float, list[Gap]]], reach: float
) -> float:
    best, best_cost = 0.0, float("inf")
    for line in lines:
        away = max(0.0, line.lo - own.ohi, own.olo - line.hi)
        for value in _thirds(own):
            distance = abs(line.at - value)
            cost = distance + away * ACROSS_WEIGHT
            if distance <= reach and cost <= best_cost:
                best, best_cost = line.at - value, cost
    for start, _gaps in fits:
        distance = abs(start - own.lo)
        if distance <= reach and distance <= best_cost:
            best, best_cost = start - own.lo, distance
    return best


def _axis_guides(
    own: _Span, lines: list[Line], fits: list[tuple[float, list[Gap]]], axis: int
) -> list[Guide]:
    """A guide for each line *own* now sits on, merged by place, and its gaps."""
    merged: dict[float, Line] = {}
    for line in lines:
        if not any(abs(line.at - value) < 0.5 for value in _thirds(own)):
            continue
        key = round(line.at, 1)
        lo, hi = min(line.lo, own.olo), max(line.hi, own.ohi)
        held = merged.get(key)
        if held is not None:
            lo, hi = min(lo, held.lo), max(hi, held.hi)
        paper = line.paper and (held is None or held.paper)
        merged[key] = Line(line.at, lo, hi, paper)
    # Both edges lined up already say the centres are: a third line through
    # the middle only covers the spacing marks drawn there.
    def near(value: float) -> list[float]:
        return [key for key in merged if abs(key - value) < 0.5]

    if near(own.lo) and near(own.hi):
        for key in near((own.lo + own.hi) / 2.0):
            del merged[key]
    guides = [
        Guide(_segment(1 - axis, m.lo, m.hi, m.at), "paper" if m.paper else "edge")
        for m in merged.values()
    ]
    for start, gaps in fits:
        if abs(start - own.lo) < 0.5:
            guides += [Guide(_segment(axis, lo, hi, at), "gap") for lo, hi, at in gaps]
            break
    return guides


def snap_rect(
    rect: QRectF,
    neighbours: list[QRectF],
    paper: tuple[list[Line], list[Line]],
    reach: float,
) -> tuple[QPointF, list[Guide]]:
    """The shift that lines *rect* up, and the guides that show what it met."""
    shift = [0.0, 0.0]
    lines = []
    for axis in (0, 1):
        axis_lines = list(paper[axis])
        for other in neighbours:
            axis_lines += _lines(other, axis)
        lines.append(axis_lines)
        own = _span(rect, axis)
        fits = _spacing_fits(own, [_span(o, axis) for o in neighbours])
        shift[axis] = _axis_shift(own, axis_lines, fits, reach)
    moved = rect.translated(shift[0], shift[1])
    guides: list[Guide] = []
    for axis in (0, 1):
        own = _span(moved, axis)
        fits = _spacing_fits(own, [_span(o, axis) for o in neighbours])
        guides += _axis_guides(own, lines[axis], fits, axis)
    return QPointF(shift[0], shift[1]), guides


def guides_rect(guides: list[Guide]) -> QRectF:
    rect = QRectF()
    for guide in guides:
        line = guide.line
        rect = rect.united(QRectF(line.p1(), line.p2()).normalized())
    return rect
