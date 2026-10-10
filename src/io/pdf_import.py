"""A PDF read in as one note: its pages as linked cards down the canvas.

Laid out the way a Xournal++ document built on the same PDF arrives — true
size, stacked in order below the title — so a folder of both reads as one
kind of thing.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from ..model.media_item import MediaItem
from ..model.page import SHEET_GAP_PX, BackgroundStyle, Page

PT_TO_PX = 96.0 / 72.0


def read_pdf_note(path: str | Path) -> Page:
    from ..core.pdf_render import page_sizes

    pdf_path = Path(path).expanduser().resolve()
    data = pdf_path.read_bytes()
    sizes = page_sizes(str(pdf_path), data, str(pdf_path))
    if not sizes:
        raise ValueError("not a PDF that can be opened")

    note = Page(title=pdf_path.stem, background=BackgroundStyle.BLANK)
    source_uid = uuid.uuid4().hex[:12]
    y = note.content_top_y()
    for index, (width_pt, height_pt) in enumerate(sizes):
        width, height = width_pt * PT_TO_PX, height_pt * PT_TO_PX
        note.media_items.append(
            MediaItem(
                kind="pdf",
                x=0.0,
                y=y,
                width=width,
                height=height,
                source_path=str(pdf_path),
                pdf_source_uid=source_uid,
                pdf_page_count=len(sizes),
                page_index=index,
                asset_bytes=data,
            )
        )
        y += height + SHEET_GAP_PX
    return note
