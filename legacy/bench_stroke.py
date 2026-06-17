"""Micro-benchmark for live stroke drawing cost.

Drives the StrokeItem *preview* path the way PenTool.on_move does, against a
**representative** scene (real CanvasScene → dot-grid drawBackground runs, plus a
page full of pre-existing strokes), forcing a synchronous repaint each frame.

It separates the two costs that matter:
  • short stroke (≤200 pts): dominated by re-rendering background + other strokes
    under the per-frame dirty rect (cost #2 — what makes *writing* feel laggy).
  • long stroke (2000 pts): adds the O(length) cost of repainting the growing
    committed prefix (cost #1).

Per-frame cost should stay roughly *flat* as a stroke grows.  Run from project root:

    python bench_stroke.py
"""

from __future__ import annotations

import math
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.core.canvas_scene import CanvasScene  # noqa: E402
from src.core.canvas_view import CanvasView  # noqa: E402
from src.core.stroke_item import StrokeItem  # noqa: E402
from src.model.page import Page, PageLayout  # noqa: E402
from src.model.stroke import Stroke  # noqa: E402


class _BenchView(CanvasView):
    """CanvasView that records time spent inside paintEvent — i.e. the cost of
    actually repainting whatever region Qt decided was dirty this frame."""

    def __init__(self, scene):
        super().__init__(scene)
        self.paint_ns = 0
        self.paint_px = 0

    def paintEvent(self, event):  # type: ignore[override]
        t0 = time.perf_counter_ns()
        super().paintEvent(event)
        self.paint_ns += time.perf_counter_ns() - t0
        self.paint_px += event.region().boundingRect().width() * event.region().boundingRect().height()

VIEW_W, VIEW_H = 1200, 900
EXISTING_STROKES = 80


def _make_page() -> Page:
    """An A4 page (fixed bounds, dot-grid) covered with pre-existing strokes."""
    page = Page(layout=PageLayout.A4)
    w_px, h_px = page.size_px  # type: ignore[misc]
    rng = 12345
    for s in range(EXISTING_STROKES):
        rng = (rng * 1103515245 + 12345) & 0x7FFFFFFF
        cx = 40 + (rng % int(w_px - 80))
        rng = (rng * 1103515245 + 12345) & 0x7FFFFFFF
        cy = 40 + (rng % int(h_px - 80))
        stroke = Stroke(color="#000000", base_width=2.5)
        for i in range(30):
            stroke.add_point(cx + i * 2.0, cy + 14 * math.sin(i * 0.4), 0.7)
        page.strokes.append(stroke)
    return page


def _scribble_point(i: int, w: float, h: float) -> tuple[float, float]:
    """Cursive-like path: small local loops whose centre drifts slowly, so the
    ~80-point tail occupies a compact region (as real handwriting does), not
    the whole page."""
    cx = 60.0 + (i * 0.9) % (w - 120.0)
    cy = h / 2.0 + 140.0 * math.sin(i * 0.012)
    r = 26.0
    x = cx + r * math.cos(i * 0.5)
    y = cy + r * math.sin(i * 0.5)
    return x, y


def run(n_points: int, label: str) -> None:
    app = QApplication.instance() or QApplication(sys.argv)

    scene = CanvasScene()
    page = _make_page()
    scene.load_page(page)
    w_px, h_px = page.size_px  # type: ignore[misc]

    view = _BenchView(scene)
    view.resize(VIEW_W, VIEW_H)
    view.show()
    view.fitInView(scene.page_bounds_rect(), Qt.AspectRatioMode.KeepAspectRatio)
    app.processEvents()

    stroke = Stroke(color="#000000", base_width=3.0)
    item = StrokeItem(stroke)
    scene.addItem(item)
    item.begin_preview(scene.page_bounds_rect())
    app.processEvents()  # flush the initial full paint
    view.paint_ns = 0
    view.paint_px = 0

    frame_ms: list[float] = []
    for i in range(n_points):
        x, y = _scribble_point(i, w_px, h_px)
        stroke.add_point(x, y, 0.7)
        if len(stroke.points) < 2:
            continue
        t0 = time.perf_counter()
        item.update_path(preview=True)  # marks only the dirty region
        app.processEvents()             # Qt paints just that region
        frame_ms.append((time.perf_counter() - t0) * 1000.0)

    item.end_preview()

    mean = sum(frame_ms) / len(frame_ms)
    half = len(frame_ms) // 2
    first = sum(frame_ms[:half]) / max(half, 1)
    second = sum(frame_ms[half:]) / max(len(frame_ms) - half, 1)
    p95 = sorted(frame_ms)[int(len(frame_ms) * 0.95)]
    avg_paint_px = view.paint_px / max(len(frame_ms), 1)
    print(
        f"[{label:>5}] {n_points:>4} pts  mean={mean:6.2f}ms  p95={p95:6.2f}ms  "
        f"first-half={first:6.2f}ms  second-half={second:6.2f}ms  "
        f"growth={second / first:.2f}x  avg-paint-area={avg_paint_px:,.0f}px²"
    )
    scene.clear()


if __name__ == "__main__":
    print(f"scene: real CanvasScene + {EXISTING_STROKES} strokes, view {VIEW_W}x{VIEW_H}")
    run(200, "short")
    run(2000, "long")
