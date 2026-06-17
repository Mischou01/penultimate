"""Regression guard: a StrokeItem must render as solid ink, with no interior
fill gaps, in both finished and live-preview geometry.

A self-crossing, sharply-bent stroke (the case that produced the white stripes
the user reported "while drawing") is rendered offscreen, then checked two ways:

  • centerline coverage — every point on the stroke centerline sits at the
    ribbon centre, so a background pixel there is unambiguously a fill hole;
  • small enclosed background regions — flood-fill the background from the
    image border; any *small* unreachable region is an interior gap (the large
    unreachable regions are the legitimate open centres of loops).

Run from project root:  python check_stroke_holes.py
"""

from __future__ import annotations

import math
import os
import sys
from collections import deque

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QRectF  # noqa: E402
from PyQt6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PyQt6.QtWidgets import QApplication, QStyleOptionGraphicsItem  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.core.stroke_item import StrokeItem  # noqa: E402
from src.model.stroke import Stroke  # noqa: E402

BG = QColor("#ffffff").rgb()
SIZE = 400
SMALL_REGION_PX = 64  # a true gap is small; legit loop centres are far larger


def _lissajous(n: int = 240) -> list[tuple[float, float]]:
    return [
        (200.0 + 130.0 * math.sin(2.0 * i * 0.05), 200.0 + 130.0 * math.sin(3.0 * i * 0.05))
        for i in range(n)
    ]


def _render(item: StrokeItem) -> QImage:
    img = QImage(SIZE, SIZE, QImage.Format.Format_ARGB32)
    img.fill(QColor("#ffffff"))
    painter = QPainter(img)
    item.paint(painter, QStyleOptionGraphicsItem(), None)
    painter.end()
    return img


def _centerline_holes(img: QImage, pts) -> tuple[int, int]:
    holes = samples = 0
    for a, b in zip(pts, pts[1:]):
        steps = max(1, int(math.hypot(b.x - a.x, b.y - a.y)))
        for s in range(steps):
            f = s / steps
            ix = int(round(a.x + (b.x - a.x) * f))
            iy = int(round(a.y + (b.y - a.y) * f))
            if 0 <= ix < img.width() and 0 <= iy < img.height():
                samples += 1
                if img.pixel(ix, iy) == BG:
                    holes += 1
    return holes, samples


def _small_enclosed_regions(img: QImage) -> int:
    w, h = img.width(), img.height()
    px = img.pixel
    reachable = bytearray(w * h)
    dq: deque[tuple[int, int]] = deque()
    for x in range(w):
        for y in (0, h - 1):
            if px(x, y) == BG and not reachable[y * w + x]:
                reachable[y * w + x] = 1
                dq.append((x, y))
    for y in range(h):
        for x in (0, w - 1):
            if px(x, y) == BG and not reachable[y * w + x]:
                reachable[y * w + x] = 1
                dq.append((x, y))
    while dq:
        x, y = dq.popleft()
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if 0 <= nx < w and 0 <= ny < h and px(nx, ny) == BG and not reachable[ny * w + nx]:
                reachable[ny * w + nx] = 1
                dq.append((nx, ny))

    visited = bytearray(w * h)
    small = 0
    for y in range(h):
        for x in range(w):
            if px(x, y) == BG and not reachable[y * w + x] and not visited[y * w + x]:
                area = 0
                comp: deque[tuple[int, int]] = deque([(x, y)])
                visited[y * w + x] = 1
                while comp:
                    cx, cy = comp.popleft()
                    area += 1
                    for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                        if (
                            0 <= nx < w
                            and 0 <= ny < h
                            and px(nx, ny) == BG
                            and not reachable[ny * w + nx]
                            and not visited[ny * w + nx]
                        ):
                            visited[ny * w + nx] = 1
                            comp.append((nx, ny))
                if area <= SMALL_REGION_PX:
                    small += 1
    return small


def _check(label: str, img: QImage, pts) -> bool:
    holes, samples = _centerline_holes(img, pts)
    small = _small_enclosed_regions(img)
    ok = holes == 0 and small == 0
    print(
        f"[{label:>8}] centerline-holes={holes}/{samples}  "
        f"small-enclosed-gaps={small}  -> {'CLEAN' if ok else 'HOLES'}"
    )
    return ok


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)  # noqa: F841
    raw = _lissajous()

    fin = Stroke(color="#000000", base_width=12.0)
    for x, y in raw:
        fin.add_point(x, y, 1.0)
    ok_fin = _check("finished", _render(StrokeItem(fin)), fin.points)

    # Replicate PenTool.on_press faithfully: the first point exists *before* the
    # item is built, so __init__ renders it as a dot path — the accumulator must
    # still end up WindingFill despite that.
    prev = Stroke(color="#000000", base_width=12.0)
    prev.add_point(*raw[0], 1.0)
    item = StrokeItem(prev)
    item.begin_preview(QRectF(0, 0, SIZE, SIZE))
    for x, y in raw[1:]:
        prev.add_point(x, y, 1.0)
        item.update_path(preview=True)
    ok_prev = _check("preview", _render(item), prev.points)
    item.end_preview()

    return 0 if (ok_fin and ok_prev) else 1


if __name__ == "__main__":
    raise SystemExit(main())
