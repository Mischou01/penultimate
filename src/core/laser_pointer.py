"""Laser pointer tool — a transient fading trail for presenting.

Nothing here touches the model: the trail lives in one throwaway
QGraphicsItem that the tool removes on deactivate, so it is never
serialised, never undoable and never part of an export.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from PyQt6.QtCore import QLineF, QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QCursor, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QGraphicsItem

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


class LaserTrailItem(QGraphicsItem):
    """The fading trail: timestamped scene points, repainted as they age."""

    def __init__(self) -> None:
        super().__init__()
        self._points: list[tuple[float, float, float]] = []  # x, y, born
        self._bounds = QRectF()
        self.setZValue(1e6)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def add_point(self, pos: QPointF) -> None:
        self._points.append((pos.x(), pos.y(), time.monotonic()))
        self._refresh_bounds()

    def expire(self) -> bool:
        """Drop aged-out points; True while anything is still visible."""
        cutoff = time.monotonic() - TRAIL_SECONDS
        alive = [p for p in self._points if p[2] >= cutoff]
        if len(alive) != len(self._points):
            self._points = alive
            self._refresh_bounds()
        else:
            self.update()
        return bool(self._points)

    def clear(self) -> None:
        self._points = []
        self._refresh_bounds()

    def _view_scale(self) -> float:
        scene = self.scene()
        views = scene.views() if scene is not None else []
        if not views:
            return 1.0
        t = views[0].transform()
        return max(0.05, (abs(t.m11()) + abs(t.m22())) * 0.5)

    def _refresh_bounds(self) -> None:
        self.prepareGeometryChange()
        if not self._points:
            self._bounds = QRectF()
            return
        xs = [p[0] for p in self._points]
        ys = [p[1] for p in self._points]
        # Pen widths are device px; convert to scene units for the margin.
        margin = GLOW_WIDTH / self._view_scale() + 2.0
        self._bounds = QRectF(
            min(xs) - margin,
            min(ys) - margin,
            (max(xs) - min(xs)) + 2 * margin,
            (max(ys) - min(ys)) + 2 * margin,
        )
        self.update()

    def boundingRect(self) -> QRectF:
        return self._bounds

    def paint(self, painter: QPainter, option, widget=None) -> None:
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
        x, y, born = self._points[-1]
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
        self._item: LaserTrailItem | None = None
        self._cursor: QCursor | None = None
        self._fade_timer = QTimer()
        self._fade_timer.setInterval(_FADE_TICK_MS)
        self._fade_timer.timeout.connect(self._on_fade_tick)

    def _ensure_item(self) -> LaserTrailItem:
        # Page switches can clear the scene; re-add whenever we got detached.
        if self._item is None:
            self._item = LaserTrailItem()
        if self._item.scene() is not self.scene:
            self.scene.addItem(self._item)
        return self._item

    def _on_fade_tick(self) -> None:
        if self._item is None or not self._item.expire():
            self._fade_timer.stop()

    def deactivate(self) -> None:
        self._fade_timer.stop()
        item = self._item
        if item is not None and item.scene() is not None:
            dirty = item.sceneBoundingRect()
            item.scene().removeItem(item)
            # removeItem alone can leave ghosts on the next pan.
            self.scene.update(dirty)
        self._item = None

    def get_cursor(self) -> QCursor | Qt.CursorShape | None:
        if self._cursor is None:
            from PyQt6.QtWidgets import QApplication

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
            self._cursor = QCursor(pm, size // 2, size // 2)
        return self._cursor

    def on_press(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        self._ensure_item().add_point(pos)
        self._fade_timer.start()

    def on_move(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        if self._item is not None:
            self._item.add_point(pos)

    def on_release(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        # Nothing to commit — the trail just fades out on the timer.
        return
