"""Record how the desktop builds the geometry of every stroke in the samples.

``spec/render/strokes.json`` holds, per stroke of ``fixtures/notebook``, what
``src/core/stroke_item.py`` computes before anything is painted: the smoothed
centre line, the overlapping chunks it is stroked in and their widths, a dot's
radius, and a snapped shape's centre path with its synthesised arrowheads;
and per page, where its sheets lie and the axis its content is laid out on.
The Kotlin renderer is tested against it (spec/format.md §6).

    QT_QPA_PLATFORM=offscreen .venv/bin/python spec/make_render_golden.py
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

OUT = Path(__file__).resolve().parent / "render" / "strokes.json"
NOTEBOOK = Path(__file__).resolve().parent / "fixtures" / "notebook"


def path_elements(path) -> list[list]:
    """A QPainterPath as ["M", x, y] / ["L", x, y] / ["C", x1, y1, x2, y2, x, y]."""
    from PySide6.QtGui import QPainterPath

    out, i, n = [], 0, path.elementCount()
    while i < n:
        e = path.elementAt(i)
        if e.type == QPainterPath.ElementType.MoveToElement:
            out.append(["M", e.x, e.y])
            i += 1
        elif e.type == QPainterPath.ElementType.LineToElement:
            out.append(["L", e.x, e.y])
            i += 1
        else:
            c2, end = path.elementAt(i + 1), path.elementAt(i + 2)
            out.append(["C", e.x, e.y, c2.x, c2.y, end.x, end.y])
            i += 3
    return out


def geometry(stroke) -> dict:
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QPainterPath

    from src.core import stroke_item as si

    pts = stroke.points
    out: dict = {"uid": stroke.uid}
    if not pts:
        out["kind"] = "empty"
        return out
    if stroke.shape is None and all(p.x == pts[0].x and p.y == pts[0].y for p in pts):
        p = max(pts, key=lambda p: p.pressure)
        out["kind"] = "dot"
        out["radius"] = max(stroke.base_width * si._effective_pressure(max(p.pressure, 0.0)) / 2.0, 0.6)
        return out

    avg = sum(p.pressure for p in pts) / len(pts)
    if stroke.shape in si._SHAPE_KINDS:
        width = max(stroke.base_width * si._effective_pressure(avg), 0.4)
        out["shape_width"] = width
        centers = [QPointF(p.x, p.y) for p in pts]
        if stroke.shape in {"curve", "curved_arrow"}:
            out["kind"] = "curve"
            start, spans, node_pr = si._bezier_spans(centers, [avg] * len(pts), smooth=True)
            out["spans"] = [[b1.x(), b1.y(), b2.x(), b2.y(), e.x(), e.y()] for b1, b2, e in spans]
            out["chunks"] = [list(c) for c in si._chunk_plan(node_pr, stroke.base_width)]
            if stroke.shape == "curved_arrow":
                ux, uy = si.StrokeItem._end_tangent(centers, max(width * 3.0, 14.0))
                head = QPainterPath()
                si.StrokeItem._append_arrowhead(head, centers[-1], ux, uy, width, si._path_length(centers))
                out["head"] = path_elements(head)
            return out
        out["kind"] = "shape"
        center = QPainterPath()
        if stroke.shape == "line":
            center.moveTo(centers[0])
            center.lineTo(centers[-1])
        elif stroke.shape in {"arrow", "double_arrow"}:
            center = si.StrokeItem._build_arrow_path(
                centers[0], centers[-1], width, double=stroke.shape == "double_arrow"
            )
        elif stroke.shape == "axes" and len(centers) >= 3:
            center = si.StrokeItem._build_axes_path(centers[0], centers[1], centers[2], width)
        else:
            center.moveTo(centers[0])
            for c in centers[1:]:
                center.lineTo(c)
            center.closeSubpath()
        out["center"] = path_elements(center)
        return out

    out["kind"] = "freehand"
    start, spans, node_pr = si._bezier_spans(
        [QPointF(p.x, p.y) for p in pts], [p.pressure for p in pts], smooth=True
    )
    out["spans"] = [[b1.x(), b1.y(), b2.x(), b2.y(), e.x(), e.y()] for b1, b2, e in spans]
    out["chunks"] = [list(c) for c in si._chunk_plan(node_pr, stroke.base_width)]
    out["styled_width"] = max(stroke.base_width * avg, 0.4)
    return out


def build() -> dict:
    from PySide6.QtGui import QGuiApplication

    from src.model.page import Page

    _app = QGuiApplication.instance() or QGuiApplication([])
    strokes, pages = [], []
    for path in sorted(NOTEBOOK.glob("*/*.page")):
        page = Page.from_dict(json.loads(path.read_bytes()))
        strokes += [geometry(s) for s in page.strokes]
        anchor, centred = page.content_anchor_x()
        pages.append({
            "uid": page.uid,
            "sheet_rects": [list(r) for r in page.sheet_rects()],
            "template_size": list(page.layout_template_size_px or []) or None,
            "anchor_x": anchor,
            "anchor_centred": centred,
        })
    return {"strokes": strokes, "pages": pages}


if __name__ == "__main__":
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(build(), indent=1) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}")
