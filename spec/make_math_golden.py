"""Record how the desktop lays out every equation in the samples.

``spec/render/math.json`` holds, per equation of ``fixtures/notebook``, the box
tree ``src/core/math_layout.py`` builds in a 10 pt Adwaita Sans: each box's
width, ascent and descent, and where its children sit (``dx``, ``dy`` from its
own origin and baseline). Alongside, the font metrics the layout leans on, so a
port measuring the same font another way can tell its font from its logic.

    QT_QPA_PLATFORM=offscreen .venv/bin/python spec/make_math_golden.py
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

OUT = Path(__file__).resolve().parent / "render" / "math.json"
NOTEBOOK = Path(__file__).resolve().parent / "fixtures" / "notebook"
POINT_SIZE = 10.0


def _r(v: float) -> float:
    return round(v, 3)


def tree(box) -> dict:
    out: dict = {"w": _r(box.width), "a": _r(box.ascent), "d": _r(box.descent)}
    if box.placements:
        out["kids"] = [[_r(dx), _r(dy), tree(child)] for child, dx, dy in box.placements]
    return out


def font_metrics(font) -> dict:
    from PySide6.QtGui import QFontMetricsF

    fm = QFontMetricsF(font)
    ink = fm.tightBoundingRect("∑")
    return {
        "px": font.pixelSize(),
        "ascent": _r(fm.ascent()),
        "descent": _r(fm.descent()),
        "x_height": _r(fm.xHeight()),
        "cap_height": _r(fm.capHeight()),
        "advance_x": _r(fm.horizontalAdvance("x")),
        "ink_sum": [_r(ink.left()), _r(ink.top()), _r(ink.width()), _r(ink.height())],
    }


def build() -> dict:
    from PySide6.QtGui import QFont, QGuiApplication

    from src.core import math_layout, note_font
    from src.core.math_model import MathNode
    from src.model.page import Page

    _app = QGuiApplication.instance() or QGuiApplication([])
    note_font.register()
    base = QFont("Adwaita Sans")
    base.setPointSizeF(POINT_SIZE)
    equations = []
    for path in sorted(NOTEBOOK.glob("*/*.page")):
        page = Page.from_dict(json.loads(path.read_bytes()))
        for box in page.text_boxes:
            for eqid, data in sorted(box.equations.items()):
                laid = math_layout.layout_formula(MathNode.from_dict(data), base)
                equations.append({"box": box.uid, "id": eqid, "tree": tree(laid)})
    sizes = []
    for px in (7, 10, 13, 100):
        font = QFont(base)
        font.setPixelSize(px)
        sizes.append(font_metrics(font))
    return {"point_size": POINT_SIZE, "fonts": sizes, "equations": equations}


if __name__ == "__main__":
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(build(), indent=1) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}")
