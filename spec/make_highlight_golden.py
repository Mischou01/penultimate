"""Record what the desktop does when PDF text is marked with the highlighter,
for the phone's write path (android/format/.../model/PdfHighlights.kt,
``MediaItem.withHighlights``, ``Page.withMedia``).

``spec/fixtures/highlight_edits.json`` holds, per case, the marks made one
after another on a PDF card of the fixture notebook (characters, colour), the
card's highlights after each, and the exact text ``save_page`` writes at the
end. Where a mark lands needs the PDF's text, which the phone reads itself;
here it comes from ``rects_for`` below, which the phone's test copies.

    .venv/bin/python spec/make_highlight_golden.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.device import set_this_device  # noqa: E402

# Pages record the device that edited them: never the machine that ran this.
set_this_device({"kind": "laptop", "name": "Spec laptop"})

HERE = Path(__file__).resolve().parent
NOTEBOOK = HERE / "fixtures" / "notebook"
OUT = HERE / "fixtures" / "highlight_edits.json"

PAGE = "Mathe/36a954296732.page"


def rects_for(start: int, end: int) -> list[list[float]]:
    """A stand-in for a PDF's lines: 40 characters a line; characters 30-34 are spaces."""
    rects = []
    for line in range(start // 40, end // 40 + 1):
        a, b = max(start, line * 40), min(end, line * 40 + 39)
        if line == 0:
            a, b = (a, min(b, 29)) if a < 30 else (max(a, 35), b)
        if a > b:
            continue
        rects.append([round(0.1 + (a % 40) / 57, 5), round(0.0855 + line * 0.0213, 5),
                      round((b - a + 1) / 57, 5), 0.0189])
    return rects


CASES = [
    {
        "name": "mark, cut, unmark, colour over, spaces only",
        "card": "48ef64f923a8",
        "marks": [
            {"start": 20, "end": 25, "color": "#FFDD00"},  # beside the two there
            {"start": 5, "end": 15, "color": "#4dd0e1"},  # cuts both, takes over the middle
            {"start": 20, "end": 25, "color": "#ffdd00"},  # worn throughout: comes off
            {"start": 30, "end": 34, "color": "#ffdd00"},  # nothing to tint
            {"start": 38, "end": 85, "color": "#ffdd00"},  # three lines
            {"start": 40, "end": 41, "color": "#ffdd00"},  # inside a mark of its colour: off
        ],
        "modified_at": 1764200000.5,
    },
    {
        "name": "first mark on a bare card",
        "card": "d1030f3c31e1",
        "marks": [{"start": 0, "end": 3, "color": "#ffdd00"}],
        "modified_at": 1764200001.0,
    },
]


def build() -> dict:
    from src.core import pdf_highlights
    from src.model.page import Page

    out = []
    for case in CASES:
        page = Page.from_dict(json.loads((NOTEBOOK / PAGE).read_text(encoding="utf-8")))
        media = next(m for m in page.media_items if m.uid == case["card"])
        after = []
        for mark in case["marks"]:
            media.highlights = pdf_highlights.toggled(
                media.highlights, media.page_index, mark["start"], mark["end"], mark["color"], rects_for
            )
            after.append(media.highlights)
        page.modified_at = case["modified_at"]
        out.append({
            **case,
            "page": PAGE,
            "after": after,
            "written": json.dumps(page.to_dict(), separators=(",", ":")),
        })
    return {"cases": out}


def main() -> None:
    OUT.write_text(json.dumps(build(), indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
