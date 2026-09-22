"""Where a page's paper ends, and keeping ink, boxes and media on it.

Pure geometry over a Page, in scene coordinates. Each layout has its own
shape of edge:

- fixed sheets (A4, A5, Letter, Legal): all four sides, per sheet, since a
  stack can mix formats;
- the A4/A5 columns that repeat downwards: left and right only;
- Semi-Infinite: left and top, at the origin;
- Infinite: none.

`edges` is the one place that table is written down; every other question
here is answered from it, or from the sheets themselves.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF

from ..model.page import Page, PageLayout

# Paper that repeats downwards forever at a template sheet's width.
COLUMN_LAYOUTS = frozenset({PageLayout.A4_INFINITE, PageLayout.A5_INFINITE})

# (left, top, right, bottom); None on a side the paper runs on past.
Edges = tuple[float | None, float | None, float | None, float | None]
_OPEN: Edges = (None, None, None, None)


def edges(page: Page | None) -> Edges:
    """The paper's four edges in scene coordinates; None where it is open.

    The A4/A5 columns are *not* bounded at the top, however much they look
    it: their scene rect has always reached above the origin, so pages exist
    with writing up there, and claiming an edge would strand it.
    """
    if page is None:
        return _OPEN
    if page.layout == PageLayout.SEMI_INFINITE:
        return 0.0, 0.0, None, None
    if page.layout in COLUMN_LAYOUTS:
        template = page.layout_template_size_px
        return _OPEN if template is None else (0.0, None, float(template[0]), None)
    size = page.size_px
    if size is None:
        return _OPEN
    return 0.0, 0.0, float(size[0]), float(size[1])


def page_rect(page: Page | None) -> QRectF | None:
    """The whole stack of sheets, or None for paper without a fixed size."""
    size = page.size_px if page is not None else None
    if size is None:
        return None
    return QRectF(0.0, 0.0, float(size[0]), float(size[1]))


def sheet_rect_at_y(page: Page, y: float) -> QRectF | None:
    """The stacked sheet spanning ``y``, or the nearest one in a gap."""
    nearest: QRectF | None = None
    nearest_dist = float("inf")
    for x, top, w, h in page.sheet_rects():
        if top <= y <= top + h:
            return QRectF(x, top, w, h)
        dist = min(abs(y - top), abs(y - (top + h)))
        if dist < nearest_dist:
            nearest_dist = dist
            nearest = QRectF(x, top, w, h)
    return nearest


def contains(page: Page | None, pos: QPointF, margin: float = 0.0) -> bool:
    """True when *pos* is on the paper, at least *margin* in from any edge."""
    sheets = page.sheet_rects() if page is not None else []
    if not sheets:
        left, top, right, bottom = edges(page)
        x, y = pos.x(), pos.y()
        return (
            (left is None or x >= left + margin)
            and (top is None or y >= top + margin)
            and (right is None or x <= right - margin)
            and (bottom is None or y <= bottom - margin)
        )
    for x, y, w, h in sheets:
        sheet = QRectF(x, y, w, h)
        if margin > 0.0:
            sheet = sheet.adjusted(margin, margin, -margin, -margin)
            if sheet.isEmpty():
                continue
        if sheet.contains(pos):
            return True
    return False


def clamp_point(page: Page | None, pos: QPointF) -> QPointF:
    """*pos* moved onto the paper along whichever axes it overshoots."""
    left, top, right, bottom = edges(page)
    lo_x = -math.inf if left is None else left
    hi_x = math.inf if right is None else right
    lo_y = -math.inf if top is None else top
    hi_y = math.inf if bottom is None else bottom
    return QPointF(max(lo_x, min(pos.x(), hi_x)), max(lo_y, min(pos.y(), hi_y)))


def clip_segment(
    page: Page | None, start: QPointF, end: QPointF, margin: float = 0.0
) -> tuple[QPointF, QPointF] | None:
    """The part of the segment on the paper, or None if none of it is.

    On stacked sheets ink stays within the sheet it started on horizontally,
    or it spills onto the workspace beside a narrower one.
    """
    bounds = page_rect(page)
    if bounds is not None:
        # A stack can mix formats, so the widest sheet sets the page bounds.
        sheet = sheet_rect_at_y(page, start.y())
        if sheet is not None:
            bounds = QRectF(sheet.left(), bounds.top(), sheet.width(), bounds.height())
        if margin > 0.0:
            bounds = bounds.adjusted(margin, margin, -margin, -margin)
            if bounds.isEmpty():
                return None
        return _clip(
            start, end, bounds.left(), bounds.top(), bounds.right(), bounds.bottom()
        )

    left, top, right, bottom = edges(page)
    if left is None and top is None and right is None and bottom is None:
        return start, end
    left = -math.inf if left is None else left + margin
    top = -math.inf if top is None else top + margin
    right = math.inf if right is None else right - margin
    bottom = math.inf if bottom is None else bottom - margin
    if right < left:
        return None
    return _clip(start, end, left, top, right, bottom)


def _clip(
    start: QPointF, end: QPointF, left: float, top: float, right: float, bottom: float
) -> tuple[QPointF, QPointF] | None:
    """Liang–Barsky against a rect whose open sides are infinite."""
    x0, y0 = start.x(), start.y()
    dx = end.x() - x0
    dy = end.y() - y0

    p = [-dx, dx, -dy, dy]
    q = [x0 - left, right - x0, y0 - top, bottom - y0]

    u1 = 0.0
    u2 = 1.0
    for pi, qi in zip(p, q, strict=True):
        if abs(pi) < 1e-12:
            if qi < 0.0:
                return None
            continue
        t = qi / pi
        if pi < 0:
            if t > u2:
                return None
            u1 = max(u1, t)
        else:
            if t < u1:
                return None
            u2 = min(u2, t)

    if u1 > u2:
        return None
    return QPointF(x0 + u1 * dx, y0 + u1 * dy), QPointF(x0 + u2 * dx, y0 + u2 * dy)


def _axis_correction(
    low: float, high: float, min_v: float, max_v: float, anchor: bool = False
) -> float:
    """Shift that shoves the span [low, high] inside [min_v, max_v].

    A span longer than the range cannot be contained, and picking an edge to
    align it to would yank it sideways out from under the pointer, so it is
    left alone unless *anchor*: overflowing is better than jumping.
    """
    if high - low > max_v - min_v:
        return min_v - low if anchor else 0.0
    if low < min_v:
        return min_v - low
    if high > max_v:
        return max_v - high
    return 0.0


def correction(
    page: Page | None, rect: QRectF, *, anchor_oversized: bool = False
) -> QPointF:
    """The rigid shift that brings *rect* (scene coords) back onto the page."""
    left, top, right, bottom = edges(page)
    anchor = anchor_oversized
    return QPointF(
        _axis_correction(
            rect.left(),
            rect.right(),
            -math.inf if left is None else left,
            math.inf if right is None else right,
            anchor,
        ),
        _axis_correction(
            rect.top(),
            rect.bottom(),
            -math.inf if top is None else top,
            math.inf if bottom is None else bottom,
            anchor,
        ),
    )
