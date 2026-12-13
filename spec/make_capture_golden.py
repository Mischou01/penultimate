"""Record the page the desktop writes for something captured on the phone,
for android/format/.../model/Capture.kt.

A capture becomes a new page in the A4 column, on blank paper: each PDF page
a card at its true size and each picture the column's width, stacked below
the title the way ``pdf_import.read_pdf_note`` stacks a PDF's pages. The
desktop's own ``Page``, ``MediaItem`` and ``save_page`` write it here, so the
media records and the asset names (``assets/<sha256>.<ext>``) are the
desktop's. ``spec/fixtures/capture_pages.json`` holds, per case, the inputs
(the files, their sizes, the uids) and the exact page text written.

    .venv/bin/python spec/make_capture_golden.py
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.device import set_this_device  # noqa: E402

set_this_device({"kind": "phone", "name": "Spec phone"})

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "fixtures" / "notebook" / "assets"
OUT = HERE / "fixtures" / "capture_pages.json"

NOW = 1795100000.5
PDF = "0d463e2aed5533c1a5e072c9d247e54badba9eada7110ee5a3e0e8041335496f.pdf"
PNG = "2f279fbb4c2e5c934c2e4ea713fdcbc01a3dd7f228f90040c136cb9fcc94b17d.png"

CASES = [
    {"title": "Arbeitsblatt", "page": "cafe00000001", "parts": [{"file": PDF, "source": "cafe0000aaaa", "uids": ["cafe00000002", "cafe00000003"]}]},
    {"title": "Photo · 13 Dec", "page": "cafe00000011", "parts": [{"file": PNG, "uids": ["cafe00000012"]}]},
    {"title": "Shared", "page": "cafe00000021", "parts": [
        {"file": PNG, "uids": ["cafe00000022"]},
        {"file": PDF, "source": "cafe0000bbbb", "uids": ["cafe00000023", "cafe00000024"]},
    ]},
]


def build() -> dict:
    from PySide6.QtGui import QImageReader

    from src.core.pdf_render import page_sizes
    from src.io.file_io import save_page
    from src.io.pdf_import import PT_TO_PX
    from src.model.media_item import MediaItem
    from src.model.page import SHEET_GAP_PX, BackgroundStyle, Page, PageLayout

    out = []
    for case in CASES:
        page = Page(uid=case["page"], title=case["title"], layout=PageLayout.A4_INFINITE,
                    background=BackgroundStyle.BLANK, created_at=NOW, modified_at=NOW)
        column = page.layout_template_size_px[0]
        y = page.content_top_y()
        parts = []
        for part in case["parts"]:
            path = ASSETS / part["file"]
            data = path.read_bytes()
            suffix = path.suffix
            if suffix == ".pdf":
                sizes = page_sizes(str(path), data, str(path))
                parts.append({**part, "sizes_pt": [list(s) for s in sizes]})
                for index, (w_pt, h_pt) in enumerate(sizes):
                    w, h = w_pt * PT_TO_PX, h_pt * PT_TO_PX
                    page.media_items.append(MediaItem(
                        uid=part["uids"][index], kind="pdf", x=0.0, y=y, width=w, height=h,
                        asset_path=f"assets/{part['source']}{suffix}", pdf_source_uid=part["source"],
                        pdf_page_count=len(sizes), page_index=index, asset_bytes=data,
                        created_at=NOW, modified_at=NOW,
                    ))
                    y += h + SHEET_GAP_PX
            else:
                size = QImageReader(str(path)).size()
                parts.append({**part, "size_px": [size.width(), size.height()]})
                h = column * size.height() / size.width()
                page.media_items.append(MediaItem(
                    uid=part["uids"][0], kind="image", x=0.0, y=y, width=column, height=h,
                    asset_path=f"assets/{part['uids'][0]}{suffix}", asset_bytes=data,
                    created_at=NOW, modified_at=NOW,
                ))
                y += h + SHEET_GAP_PX
        with tempfile.TemporaryDirectory() as tmp:
            save_page(tmp, "Inbox", page, "inbox")
            written = Path(tmp, "Inbox", f"{page.uid}.page").read_text(encoding="utf-8")
            assets = sorted(p.name for p in Path(tmp, "assets").iterdir())
        out.append({**case, "parts": parts, "written": written, "assets": assets})
    return {"now": NOW, "device": {"kind": "phone", "name": "Spec phone"}, "cases": out}


def main() -> None:
    OUT.write_text(json.dumps(build(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
