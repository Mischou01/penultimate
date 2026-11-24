"""Draw every page of a notebook the way the desktop exports it, for comparing
against the phone (run.sh does the whole round).

Writes <out>/desktop/<uid>-l.png and -d.png (light, dark), <out>/pages.json,
the part of each page drawn (the phone draws exactly those parts), and
<out>/lines-desktop.json, where each text box's lines start and what they hold.

    QT_QPA_PLATFORM=offscreen .venv/bin/python android/tools/compare/desktop_pages.py ~/Documents/notes/Q13 out/
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("notebook", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--scale", type=float, default=1.0, help="pixels per page unit")
    parser.add_argument("--only", nargs="*", help="page uids")
    args = parser.parse_args()
    notebook, out = args.notebook.resolve(), args.out.resolve()
    (out / "desktop").mkdir(parents=True, exist_ok=True)

    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])  # noqa: F841
    from src.core import page_export
    from src.io.file_io import load_workspace

    os.chdir(notebook)  # media keep paths relative to the notebook
    book = load_workspace(notebook)
    pages = [(s, p) for s in book.sections for p in s.pages]
    if args.only:
        pages = [(s, p) for s, p in pages if p.uid in args.only]
    manifest = {}
    lines = {}
    for dark in (False, True):
        scene = page_export.build_export_scene(dark=dark, include_header=True)
        for n, (section, page) in enumerate(pages, 1):
            rect = page_export.load_into(scene, page, notebook)
            if not dark:
                lines[page.uid] = {tb.uid: text_lines(scene.item_for("text", tb)) for tb in page.text_boxes
                                   if scene.item_for("text", tb) is not None}
            w, h = max(1, round(rect.width() * args.scale)), max(1, round(rect.height() * args.scale))
            image = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            scene.render(painter, QRectF(0, 0, w, h), rect)
            painter.end()
            image.save(str(out / "desktop" / f"{page.uid}-{'d' if dark else 'l'}.png"))
            manifest[page.uid] = {
                "title": page.title,
                "section": section.title,
                "rect": [rect.x(), rect.y(), rect.width(), rect.height()],
                "size": [w, h],
            }
            print(f"{'dark' if dark else 'light'} {n}/{len(pages)} {page.title}", flush=True)
        scene.clear_active_page()
    (out / "pages.json").write_text(json.dumps({"scale": args.scale, "pages": manifest}, ensure_ascii=False, indent=1))
    (out / "lines-desktop.json").write_text(json.dumps(lines, ensure_ascii=False))


def text_lines(item) -> list:
    """[y, height, text] per laid-out line of a text box, in box units; y is
    None inside tables, whose cells place their blocks on their own."""
    doc = item.document()
    layout = doc.documentLayout()
    out = []
    block = doc.begin()
    while block.isValid():
        in_table = _in_table(block)
        top = layout.blockBoundingRect(block).y()
        text = block.text()
        lay = block.layout()
        for i in range(lay.lineCount()):
            line = lay.lineAt(i)
            run = text[line.textStart():line.textStart() + line.textLength()]
            out.append([None if in_table else round(top + line.y(), 2), round(line.height(), 2), run])
        block = block.next()
    return out


def _in_table(block) -> bool:
    from PySide6.QtGui import QTextCursor
    return QTextCursor(block).currentTable() is not None


if __name__ == "__main__":
    main()
