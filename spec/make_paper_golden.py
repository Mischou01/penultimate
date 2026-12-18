"""Record how the desktop cuts a page into pieces of paper, for
android/format/.../model/PaperSheets.kt.

``spec/fixtures/paper_sheets.json`` holds pages of each layout, with and
without an inserted PDF, where their content lies, and the sheets
``core/page_export.py`` prints them on.

    QT_QPA_PLATFORM=offscreen .venv/bin/python spec/make_paper_golden.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

OUT = Path(__file__).resolve().parent / "fixtures" / "paper_sheets.json"

# Where the content lies: x, y, width, height.
CONTENTS = [(300.0, 34.0, 200.0, 41.0), (20.0, 34.0, 700.0, 1100.0), (-60.0, -30.0, 900.0, 2600.5), (10.0, 34.0, 1500.0, 3400.0)]


def _card(uid: str, y: float, height: float = 1000.0, source: str | None = "pdf", rotation: float = 0.0) -> dict:
    return {"uid": uid, "kind": "pdf", "x": 40.0, "y": y, "width": 700.0, "height": height, "rotation": rotation, "pdf_source_uid": source}


CARDS = {
    "column": [_card("b", 1200.0), _card("a", 180.0), _card("c", 2220.0, 500.0)],
    "touching": [_card("a", 180.0), _card("b", 1100.0)],
    "overlapping": [_card("a", 180.0), _card("b", 700.0)],
    "turned": [_card("a", 180.0), _card("b", 1200.0, rotation=5.0)],
    "two files": [_card("a", 180.0), _card("b", 1200.0, source="other")],
    "one": [_card("a", 180.0)],
    "far down": [_card("a", 2500.0), _card("b", 3520.0)],
}


def build() -> list[dict]:
    from PySide6.QtCore import QRectF

    from src.core.page_export import export_rect, print_sheet_rects
    from src.model.page import Page, PageLayout

    def case(name: str, data: dict, content: tuple) -> dict:
        page = Page.from_dict({"uid": "p", "title": name, "strokes": [], "text_boxes": [], "media_items": [], **data})
        scene = SimpleNamespace(itemsBoundingRect=lambda: QRectF(*content), _suppress_page_header=False)
        sheets = print_sheet_rects(page, export_rect(scene, page))
        return {"page": {"uid": "p", "title": name, **data}, "content": list(content),
                "sheets": [[round(v, 6) for v in (r.x(), r.y(), r.width(), r.height())] for r in sheets]}

    cases = [case(layout.value, {"layout": layout.value}, content) for layout in PageLayout for content in CONTENTS]
    cases.append(case("stacked", {"layout": "a4", "sheet_count": 3, "sheet_layouts": ["a5", "a4"]}, CONTENTS[1]))
    for name, cards in CARDS.items():
        bottom = max(c["y"] + c["height"] for c in cards)
        for layout in ("infinite", "a4_infinite"):
            for below in (0.0, 1500.0):
                cases.append(case(f"{name}, {layout}", {"layout": layout, "media_items": cards}, (40.0, 34.0, 700.0, bottom + below - 34.0)))
    return cases


if __name__ == "__main__":
    OUT.write_text(json.dumps(build(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {OUT}")
