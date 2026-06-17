"""Repro for the "drawing bites a hole into neighbouring strokes" artifact.

Simulates the user's screen: an accumulator QImage that only ever receives the
regions Qt declares dirty (like the real backing store).  A circle stroke is
drawn and released, then a second stroke is drawn across it with the live
preview pipeline (real PenTool, real timers).  If pixels of the circle vanish
from the accumulator while/after stroke 2 is drawn, the artifact reproduces.

Run from project root:  python repro_artifact.py
"""

from __future__ import annotations

import math
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QImage, QPainter, QRegion  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.core.canvas_scene import CanvasScene  # noqa: E402
from src.core.canvas_view import CanvasView  # noqa: E402
from src.core.tools import PenTool  # noqa: E402
from src.model.page import Page, PageLayout  # noqa: E402

VIEW_W, VIEW_H = 1000, 800


class ScreenSimView(CanvasView):
    """Accumulates exactly what the user would see: each paintEvent's region is
    re-rendered (same item caches, same code path) into a persistent image;
    pixels outside dirty regions keep their stale value, like a backing store."""

    def __init__(self, scene):
        super().__init__(scene)
        self.screen = QImage(VIEW_W, VIEW_H, QImage.Format.Format_RGB32)
        self.screen.fill(0xFFFF00FF)  # magenta = "never painted"
        self._in_accum = False

    def paintEvent(self, event):  # type: ignore[override]
        super().paintEvent(event)
        if self._in_accum:
            return
        self._in_accum = True
        try:
            painter = QPainter(self.screen)
            painter.setClipRegion(event.region())
            self.viewport().render(
                painter, QPoint(0, 0), QRegion(self.viewport().rect())
            )
            painter.end()
        finally:
            self._in_accum = False


def drive_stroke(app, view, tool, pts, pressure=0.9):
    tool.on_press(QPointF(*pts[0]), pressure, Qt.KeyboardModifier.NoModifier)
    app.processEvents()
    for i, (x, y) in enumerate(pts[1:]):
        tool.on_move(QPointF(x, y), pressure, Qt.KeyboardModifier.NoModifier)
        if i % 3 == 0:
            QTest.qWait(17)  # let the preview timer fire like a real frame
    tool.on_release(QPointF(*pts[-1]), pressure, Qt.KeyboardModifier.NoModifier)
    QTest.qWait(30)
    app.processEvents()


def circle_pts(cx, cy, r, n=140):
    return [
        (cx + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n))
        for i in range(n + 1)
    ]


def missing_circle_pixels(view, cx, cy, r, n=720) -> tuple[int, int]:
    """Sample the circle centerline in scene coords, map to view, count
    accumulator pixels that are not dark ink."""
    img = view.screen
    missing = total = 0
    for i in range(n):
        a = 2 * math.pi * i / n
        vp = view.mapFromScene(QPointF(cx + r * math.cos(a), cy + r * math.sin(a)))
        x, y = vp.x(), vp.y()
        if 0 <= x < img.width() and 0 <= y < img.height():
            total += 1
            p = img.pixel(x, y)
            rr, gg, bb = (p >> 16) & 255, (p >> 8) & 255, p & 255
            if (rr + gg + bb) / 3 > 100:  # not dark => circle ink missing here
                missing += 1
    return missing, total


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    scene = CanvasScene()
    page = Page(layout=PageLayout.A4)
    scene.load_page(page)

    view = ScreenSimView(scene)
    view.resize(VIEW_W, VIEW_H)
    view.show()
    view.fitInView(scene.page_bounds_rect(), Qt.AspectRatioMode.KeepAspectRatio)
    QTest.qWait(50)
    app.processEvents()

    w_px, h_px = page.size_px
    cx, cy, r = w_px / 2, h_px / 2, 150.0

    tool = PenTool(scene, color="#000000", width=8.0)
    drive_stroke(app, view, tool, circle_pts(cx, cy, r))

    m0, t0 = missing_circle_pixels(view, cx, cy, r)
    print(f"after circle drawn:        missing {m0}/{t0} circle pixels")
    view.screen.save("repro_1_circle.png")

    # Second stroke: horizontal-ish wavy line crossing the circle's top area.
    line = [
        (cx - 320 + i * 5.0, cy - r + 10 + 18 * math.sin(i * 0.25))
        for i in range(130)
    ]
    drive_stroke(app, view, tool, line)

    m1, t1 = missing_circle_pixels(view, cx, cy, r)
    print(f"after line drawn over it:  missing {m1}/{t1} circle pixels")
    view.screen.save("repro_2_after_line.png")

    # Tolerate the few pixels genuinely covered by the line itself: the line
    # crosses the circle at most ~4 narrow spots.
    bite = m1 - m0
    print(f"=> {'ARTIFACT REPRODUCED' if bite > 40 else 'clean'} (delta {bite})")
    return 1 if bite > 40 else 0


if __name__ == "__main__":
    raise SystemExit(main())
