"""Laser pointer tool — a transient fading trail for presenting.

Nothing here touches the model or the scene: the trail is painted by the view
as foreground chrome (``CanvasTool.paint_overlay``), so it is never serialised,
never undoable, never part of an export — and, because the page underneath it
never changes, never a reason to re-render that page.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QPainter, QPen, QPixmap

from .hidpi import pixmap_cursor
from .tools import CanvasTool, KeyboardModifiers, ToolType

if TYPE_CHECKING:
    from .canvas_scene import CanvasScene


CORE_COLOR = QColor("#ff453a")
GLOW_COLOR = QColor(255, 69, 58, 84)
TRAIL_SECONDS = 0.65
# Cosmetic pen widths (device px) so the trail reads the same at any zoom.
CORE_WIDTH = 3.4
GLOW_WIDTH = 11.0
_FADE_TICK_MS = 30


class LaserTrail:
    """The fading trail: timestamped scene points, repainted as they age."""

    def __init__(self) -> None:
        self._points: list[tuple[float, float, float]] = []  # x, y, born
        self._min_x = self._min_y = self._max_x = self._max_y = 0.0

    def __len__(self) -> int:
        return len(self._points)

    def add_point(self, pos: QPointF) -> None:
        x = pos.x()
        y = pos.y()
        if not self._points:
            self._min_x = self._max_x = x
            self._min_y = self._max_y = y
        else:
            # Extents are carried, not recomputed: this runs at stylus rate
            # while expire() — the only thing that can shrink them — does not.
            if x < self._min_x:
                self._min_x = x
            if x > self._max_x:
                self._max_x = x
            if y < self._min_y:
                self._min_y = y
            if y > self._max_y:
                self._max_y = y
        self._points.append((x, y, time.monotonic()))

    def expire(self) -> bool:
        """Drop aged-out points; True while anything is still visible."""
        cutoff = time.monotonic() - TRAIL_SECONDS
        alive = [p for p in self._points if p[2] >= cutoff]
        if len(alive) != len(self._points):
            self._points = alive
            self._refresh_extents()
        return bool(self._points)

    def clear(self) -> None:
        self._points = []

    def _refresh_extents(self) -> None:
        points = self._points
        if not points:
            return
        self._min_x = min(p[0] for p in points)
        self._max_x = max(p[0] for p in points)
        self._min_y = min(p[1] for p in points)
        self._max_y = max(p[1] for p in points)

    def bounds(self) -> QRectF:
        """Scene rect through the live points — no allowance for pen width."""
        if not self._points:
            return QRectF()
        return QRectF(
            self._min_x,
            self._min_y,
            self._max_x - self._min_x,
            self._max_y - self._min_y,
        )

    def paint(self, painter: QPainter) -> None:
        points = self._points
        if not points:
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        now = time.monotonic()

        # A 0.65 s trail at stylus rates is ~130 points, and the two passes
        # below walk it twice — so geometry and fade are computed once here
        # rather than 260 times. Same segments, same order, same values.
        segments: list[tuple[QLineF, float]] = []
        previous = points[0]
        for current in points[1:]:
            fade = 1.0 - (now - current[2]) / TRAIL_SECONDS
            if fade > 0.0:
                segments.append(
                    (QLineF(previous[0], previous[1], current[0], current[1]), fade)
                )
            previous = current

        glow = QPen(GLOW_COLOR, GLOW_WIDTH)
        core = QPen(CORE_COLOR, CORE_WIDTH)
        for pen in (glow, core):
            pen.setCosmetic(True)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)

        # Newest ink on top: draw glow then core, each segment faded by age.
        # One QColor per pass, re-alphaed in place instead of allocated per
        # segment; still setAlphaF, so the composited pixels are unchanged.
        #
        # Bucketing these into a few alpha bands and issuing one drawLines per
        # band (perf_backlog item 18b) was tried and is wrong twice over:
        # neighbouring segments overlap almost completely, so giving a whole
        # band one alpha compounds through the translucent stack — 32 bands
        # moved pixels by 64/255 — and drawLines with a cosmetic pen measured
        # *slower* per line than these individual calls (0.86 vs 0.44 ms).
        set_pen = painter.setPen
        draw_line = painter.drawLine
        for pen, base in ((glow, GLOW_COLOR), (core, CORE_COLOR)):
            color = QColor(base)
            base_alpha = base.alphaF()
            set_alpha = color.setAlphaF
            set_color = pen.setColor
            for line, fade in segments:
                set_alpha(base_alpha * fade)
                set_color(color)
                set_pen(pen)
                draw_line(line)

        # Hot spot on the newest point.
        x, y, born = points[-1]
        fade = max(0.0, 1.0 - (now - born) / TRAIL_SECONDS)
        dot = QPen(CORE_COLOR, GLOW_WIDTH * 0.75)
        dot.setCosmetic(True)
        dot.setCapStyle(Qt.PenCapStyle.RoundCap)
        color = QColor(CORE_COLOR)
        color.setAlphaF(fade)
        dot.setColor(color)
        painter.setPen(dot)
        painter.drawPoint(QPointF(x, y))


class LaserPointerTool(CanvasTool):
    tool_type = ToolType.LASER

    def __init__(self, scene: CanvasScene):
        super().__init__(scene)
        self._trail = LaserTrail()
        self._painted = QRectF()  # footprint of the last repaint we asked for
        self._cursor: QCursor | None = None
        self._fade_timer = QTimer()
        self._fade_timer.setInterval(_FADE_TICK_MS)
        self._fade_timer.timeout.connect(self._on_fade_tick)

    # ── Foreground chrome ────────────────────────────────────────────

    def requires_live_render(self) -> bool:
        """Pointing at the page does not change it, so it can stay blitted."""
        return False

    def paint_overlay(self, painter: QPainter, rect: QRectF) -> None:
        self._trail.paint(painter)

    def _trail_rect(self) -> QRectF:
        if not len(self._trail):
            return QRectF()
        # Pen widths are device px; convert to scene units for the margin.
        margin = GLOW_WIDTH / self._current_view_scale() + 2.0
        return self._trail.bounds().adjusted(-margin, -margin, margin, margin)

    def _repaint_trail(self) -> None:
        """Repaint where the trail is now *and* where it just was."""
        rect = self._trail_rect()
        dirty = rect.united(self._painted)
        self._painted = rect
        self._repaint_scene_rect(dirty)

    def _on_fade_tick(self) -> None:
        self._trail.expire()
        self._repaint_trail()
        if not len(self._trail):
            self._fade_timer.stop()

    def deactivate(self) -> None:
        self._fade_timer.stop()
        self._trail.clear()
        self._repaint_trail()

    def get_cursor(self) -> QCursor | Qt.CursorShape | None:
        if self._cursor is None:
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance()
            dpr = float(app.devicePixelRatio()) if app is not None else 1.0
            size = 18
            pm = QPixmap(int(size * dpr), int(size * dpr))
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pm)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(GLOW_COLOR)
            painter.drawEllipse(QPointF(size / 2, size / 2), 8.0, 8.0)
            painter.setBrush(CORE_COLOR)
            painter.drawEllipse(QPointF(size / 2, size / 2), 3.6, 3.6)
            painter.end()
            self._cursor = pixmap_cursor(pm, size / 2, size / 2)
        return self._cursor

    def on_press(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        self._trail.add_point(pos)
        self._repaint_trail()
        self._fade_timer.start()

    def on_move(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        self._trail.add_point(pos)
        self._repaint_trail()

    def on_release(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        # Nothing to commit — the trail just fades out on the timer.
        return
