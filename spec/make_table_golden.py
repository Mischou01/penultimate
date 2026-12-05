"""Record where Qt puts the cells of a few tables, for the phone's port of its
column sizing (android/render/.../text/QtTable.kt).

``spec/render/tables.json`` holds, per case, the html (one plain paragraph per
cell), the width it is laid out in, and each cell's content rect: x and width
of the cell's text, y and height of its first line, as ``QTextDocumentLayout``
places them in a 10 pt Adwaita Sans on a 96 dpi device, the way text boxes are
drawn; Qt's measure of each cell's text (widest letter, whole line), so a port
measuring the font another way can tell its font from its logic; and the
table's frame.

    QT_QPA_PLATFORM=offscreen .venv/bin/python spec/make_table_golden.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.device import set_this_device  # noqa: E402

# Pages record the device that edited them: never the machine that ran this.
set_this_device({"kind": "laptop", "name": "Spec laptop"})
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

OUT = Path(__file__).resolve().parent / "render" / "tables.json"

# What the desktop's "insert table" writes (insert_table_at_cursor).
INSERTED = 'border="1" style="border-collapse:collapse;" width="100%" cellspacing="0" cellpadding="6"'


def table(attrs: str, rows: list[list[str]], widths: list[str] | None = None) -> str:
    out = [f"<table {attrs}>"]
    for r, row in enumerate(rows):
        out.append("<tr>")
        for c, text in enumerate(row):
            width = f' width="{widths[c]}"' if r == 0 and widths and widths[c] else ""
            out.append(f"<td{width}><p>{text}</p></td>")
        out.append("</tr>")
    out.append("</table>")
    return "".join(out)


SHORT = [["a", "bb", "ccc"], ["1", "22", "333"]]
LONG = [
    ["Gegenseitiger Vertrag", "Durch das Bestellen im Onlineshop entsteht ein wirksamer Kaufvertrag mit Pflichten"],
    ["Rechtsfolge", "Rücktritt"],
]
CASES = {
    "inserted, short": (table(INSERTED, SHORT), 400),
    "inserted, one long cell": (table(INSERTED, LONG), 400),
    "inserted, a resized column": (table(INSERTED, SHORT, ["50%", None, None]), 400),
    "inserted, two resized columns": (table(INSERTED, SHORT, ["20%", "30%", None]), 520),
    "fixed column": (table(INSERTED, LONG, ["120", None]), 400),
    "fits its content": (table('border="1" cellspacing="2" cellpadding="4"', SHORT), 400),
    "fits, long": (table('border="1" cellspacing="2" cellpadding="4"', LONG), 300),
    "thick collapsed border": (table('border="3" style="border-collapse:collapse;" width="100%" cellspacing="0" cellpadding="6"', SHORT), 300),
    "half width": (table('border="1" style="border-collapse:collapse;" width="50%" cellspacing="0" cellpadding="6"', LONG), 520),
}


def natural(text: str, font, device) -> float:
    from PySide6.QtGui import QTextLayout

    layout = QTextLayout(text, font, device)
    layout.beginLayout()
    line = layout.createLine()
    if line.isValid():
        line.setLineWidth(1e6)
    layout.endLayout()
    return line.naturalTextWidth() if line.isValid() else 0.0


def build() -> dict:
    from PySide6.QtGui import QFont, QImage, QTextCursor, QTextDocument, QGuiApplication

    from src.core import note_font

    _app = QGuiApplication.instance() or QGuiApplication([])
    note_font.register()
    device = QImage(1, 1, QImage.Format.Format_ARGB32)
    device.setDotsPerMeterX(round(96 / 0.0254))
    device.setDotsPerMeterY(round(96 / 0.0254))
    cases = []
    for name, (html, width) in CASES.items():
        doc = QTextDocument()
        doc.documentLayout().setPaintDevice(device)
        font = QFont("Adwaita Sans")
        font.setPointSizeF(10)
        doc.setDefaultFont(font)
        doc.setDocumentMargin(0)
        doc.setTextWidth(width)
        doc.setHtml(f"<html><body>{html}</body></html>")
        layout = doc.documentLayout()
        cursor = QTextCursor(doc)
        cursor.movePosition(QTextCursor.MoveOperation.NextBlock)
        qt_table = cursor.currentTable()
        assert qt_table is not None, name
        cells = []
        for r in range(qt_table.rows()):
            for c in range(qt_table.columns()):
                block = qt_table.cellAt(r, c).firstCursorPosition().block()
                rect = layout.blockBoundingRect(block)
                text = block.text()
                cells.append({
                    "row": r, "column": c,
                    "x": round(rect.x(), 3), "y": round(rect.y(), 3),
                    "width": round(rect.width(), 3), "height": round(rect.height(), 3),
                    # Qt's own measure of the text: widest letter (a document
                    # breaks a word anywhere when it must), whole line.
                    "min": round(max((natural(ch, font, device) for ch in text if not ch.isspace()), default=0.0), 3),
                    "max": round(natural(text, font, device), 3),
                })
        frame = layout.frameBoundingRect(qt_table)
        cases.append({"name": name, "html": html, "width": width, "cells": cells,
                      "frame": [round(v, 3) for v in (frame.x(), frame.y(), frame.width(), frame.height())]})
    return {"point_size": 10.0, "dpi": 96, "cases": cases}


def main() -> None:
    OUT.write_text(json.dumps(build(), indent=1, ensure_ascii=False) + "\n")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
