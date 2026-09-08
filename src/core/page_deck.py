"""Reading a page as a deck: the repeat a presentation can follow.

Some pages already *are* a stack of page-shaped things — a PDF inserted as a
column of linked cards, or a note stacked out of several sheets. That repeat is
exactly the deck a presenter would otherwise draw by hand, one frame per page,
every one the same size and in the order they already sit.

Finding the repeat is the same question printing asks when it decides where to
cut the paper, so the card-column reading lives here and both callers share it.
What each does with it differs: printing tiles the whole page so no stray ink
falls between two sheets, while a frame only has to hold its own page.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from PySide6.QtCore import QRectF

if TYPE_CHECKING:
    from ..model.media_item import MediaItem
    from ..model.page import Page

# How far a card may reach into the one above and still be read as the next one
# down. Cards nudged together by a drag are still a column; a card sitting a
# quarter of the way up its neighbour is a collage.
PDF_CARD_OVERLAP_TOLERANCE = 0.25

# Air around a page, as a fraction of its longer side. Small on purpose: a
# presented page should read as a slide, and any more than a hairline of the
# canvas around it reads as a paper mount around the slide instead — dot grid
# and all. This is only enough that the page never bleeds off the screen edge
# and a mark made right against it is not clipped. Trimmed further where the
# next page down is close enough to show in it — see _padded.
_FRAME_MARGIN = 0.01


@dataclass(frozen=True)
class Deck:
    """The page-shaped regions of one page, in presentation order."""

    noun: str  # what one of them is called: "page" or "sheet"
    rects: list[QRectF]

    def titles(self) -> list[str]:
        return [
            f"{self.noun.capitalize()} {i}" for i in range(1, len(self.rects) + 1)
        ]


def pdf_card_column(page: Page) -> list[MediaItem] | None:
    """The inserted-PDF cards of *page* top to bottom, if it is a column.

    ``None`` for anything else: no PDF, a single card, cards from different
    PDFs, rotated cards, or a layout the user has arranged into something that
    is not one card under another. Reads no content — a page still waiting on
    ``load_content()`` simply has no media to find.
    """
    cards = [
        item for item in page.media_items if item.kind == "pdf" and item.pdf_source_uid
    ]
    if len(cards) < 2 or len({item.pdf_source_uid for item in cards}) != 1:
        return None
    if any(item.rotation for item in cards):
        return None

    cards.sort(key=lambda item: item.y)
    for above, below in zip(cards, cards[1:]):
        overlap = above.y + above.height - below.y
        slack = PDF_CARD_OVERLAP_TOLERANCE * min(above.height, below.height)
        if overlap > slack:
            return None
    return cards


def read_deck(page: Page) -> Deck | None:
    """The deck *page* already holds, or ``None`` if it holds no repeat.

    Sheets before cards, so this agrees with where printing cuts the paper: a
    stacked page is several pieces of paper whatever is arranged on them.
    """
    sheets = page.sheet_rects()
    if len(sheets) > 1:
        return Deck("sheet", _padded([QRectF(*rect) for rect in sheets]))

    cards = pdf_card_column(page)
    if cards is None:
        return None
    return Deck(
        "page",
        _padded([QRectF(c.x, c.y, c.width, c.height) for c in cards]),
    )


def _padded(rects: list[QRectF]) -> list[QRectF]:
    """A little air around each page, but never enough to let the next one in.

    A frame is flown to fit inside the viewport, so whatever it holds is on
    screen — including the top of the page below it if the margin reaches that
    far. Half the tightest gap is the most any of them can take.
    """
    gaps = [
        below.top() - above.bottom() for above, below in zip(rects, rects[1:])
    ]
    room = min(gaps) / 2.0 if gaps else float("inf")
    padded = []
    for rect in rects:
        margin = min(_FRAME_MARGIN * max(rect.width(), rect.height()), room)
        margin = max(0.0, margin)
        padded.append(rect.adjusted(-margin, -margin, margin, margin))
    return padded
