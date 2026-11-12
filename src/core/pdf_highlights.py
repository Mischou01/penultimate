"""Highlights laid on a PDF page's text.

Each is a run of one page's characters in one colour: ``{"page", "color",
"start", "end", "rects"}``, the range inclusive. The range is what a later mark
is cut against. The rects — one per line, in fractions of the page from its top
left — are what gets painted, so a card draws its highlights without the
page's text having been read.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath

from .undo import MEDIA, ChangeItems, Patch

# The highlighter's own translucency, so a marked line and a scribbled one match.
ALPHA = 90

Rects = list[list[float]]


def _covered(highlights: list[dict], page: int, start: int, end: int, color: str) -> bool:
    """Every character of [start, end] already wears *color*."""
    at = start
    worn = (h for h in highlights if h["page"] == page and h["color"] == color)
    for h in sorted(worn, key=lambda h: h["start"]):
        if h["start"] > at:
            break
        at = max(at, h["end"] + 1)
    return at > end


def toggled(
    highlights: list[dict],
    page: int,
    start: int,
    end: int,
    color: str,
    rects_for: Callable[[int, int], Rects],
) -> list[dict]:
    """*highlights* with characters [start, end] of *page* marked in *color*.

    Whatever the run wore before comes off first, so colours never stack. A
    run that wore *color* throughout is left bare: marking twice unmarks, as
    it does on typed text.
    """
    color = color.lower()
    out: list[dict] = []
    for h in highlights:
        if h["page"] != page or h["end"] < start or h["start"] > end:
            out.append(h)
            continue
        for a, b in ((h["start"], start - 1), (end + 1, h["end"])):
            if a <= b and (rects := rects_for(a, b)):
                out.append({**h, "start": a, "end": b, "rects": rects})
    rects = rects_for(start, end)
    # No rects: only spaces and line breaks, which have nothing to tint.
    if rects and not _covered(highlights, page, start, end, color):
        out.append(
            {"page": page, "color": color, "start": start, "end": end, "rects": rects}
        )
    return out


def at(highlights: list[dict], page: int, x: float, y: float) -> dict | None:
    """The highlight under a point given in fractions of the page."""
    for h in highlights:
        if h["page"] != page:
            continue
        for left, top, width, height in h["rects"]:
            if left <= x <= left + width and top <= y <= top + height:
                return h
    return None


def paths(highlights: list[dict], page: int, rect: QRectF) -> list[tuple[QColor, QPainterPath]]:
    """What to fill to show *page*'s highlights on a card covering *rect*."""
    by_color: dict[str, QPainterPath] = {}
    for h in highlights:
        if h["page"] != page:
            continue
        path = by_color.setdefault(h["color"], QPainterPath())
        for left, top, width, height in h["rects"]:
            path.addRect(
                QRectF(
                    rect.x() + left * rect.width(),
                    rect.y() + top * rect.height(),
                    width * rect.width(),
                    height * rect.height(),
                )
            )
    out = []
    for name, path in by_color.items():
        # United, so lines whose boxes overlap don't double the tint.
        path.setFillRule(Qt.FillRule.WindingFill)
        tint = QColor(name)
        tint.setAlpha(ALPHA)
        out.append((tint, path.simplified()))
    return out


def apply(scene: Any, card: Any, highlights: list[dict], text: str) -> bool:
    """Give a PDF card *highlights*, as one undo step. False if nothing changed."""
    media = card.media_item
    if highlights == media.highlights:
        return False
    before, media.highlights = media.highlights, highlights
    card.highlights_changed()
    scene.push_command(
        ChangeItems(
            [Patch(MEDIA, media, {"highlights": before}, {"highlights": highlights})],
            text=text,
        )
    )
    return True
