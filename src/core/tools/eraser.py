"""The eraser: rubs out the strokes its swept capsule touches."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPainterPathStroker, QPen

from ..stroke_item import StrokeItem
from ..undo import STROKE, Entry, RemoveItems
from .base import CanvasTool, KeyboardModifiers, ToolType, _count_label

if TYPE_CHECKING:
    from PySide6.QtGui import QCursor

    from ..canvas_scene import CanvasScene


def _describe_entries(entries: list[Entry], verb: str) -> str:
    return f"{verb} {_count_label(len(entries))}"


class EraserTool(CanvasTool):
    tool_type = ToolType.ERASER

    def __init__(self, scene: CanvasScene, radius: float = 12.0):
        super().__init__(scene)
        self.radius = radius
        self._last_pos: QPointF | None = None
        # Everything one swipe rubs out, so it takes one Ctrl+Z to get back.
        self._erased: list[Entry] = []
        # Where each stroke sat before the swipe started. Read at press, because
        # an index taken mid-swipe is relative to a list the earlier erasures
        # have already shortened — undo would put the ink back in the wrong z-order.
        self._slots: dict[int, int] = {}

    # Do not be tempted to hand this gesture to the render buffer the way the
    # pen and the lasso take it.  Measured: 1.83 ms a sample live, 8.47 ms
    # buffered.  ``QGraphicsScene.removeItem`` marks the *whole scene* dirty —
    # Qt's own doing, not this code's, and it lands before the exact vacated
    # rect ``repaint_vacated`` asks for — so every sample of a swipe throws the
    # buffer away and re-renders the viewport and its margins.  Rendering live
    # is the cheap path here, not the fallback.

    def _cursor_key(self, dpr: float) -> tuple | None:
        return (type(self).__name__, round(float(self.radius), 2), dpr)

    def _build_cursor(self, dpr: float) -> QCursor:
        from PySide6.QtGui import QCursor, QPixmap

        size = max(4, int(self.radius * 2))

        pm = QPixmap(int(size * dpr), int(size * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor("#666666"), 1))
        painter.setBrush(QColor(255, 255, 255, 150))
        painter.drawEllipse(1, 1, size - 2, size - 2)
        painter.end()
        return QCursor(pm, size // 2, size // 2)

    def on_press(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        self._last_pos = QPointF(pos)
        self._erased = []
        page = self.scene.current_page
        self._slots = (
            {id(stroke): i for i, stroke in enumerate(page.strokes)}
            if page is not None
            else {}
        )
        self._erase_at(pos, pos)

    def on_move(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        start = self._last_pos if self._last_pos is not None else pos
        self._last_pos = QPointF(pos)
        self._erase_at(start, pos)

    def on_release(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        self._last_pos = None
        self.commit_erasure()

    def commit_erasure(self) -> None:
        """Bank the swipe as one history step."""
        if not self._erased:
            return
        self.scene.push_command(
            RemoveItems(self._erased, text=_describe_entries(self._erased, "Erase"))
        )
        self._erased = []

    def _erase_at(self, start: QPointF, end: QPointF) -> None:
        """Remove any StrokeItem intersecting the swept eraser capsule.

        Sweeping the full segment between consecutive input samples means a
        fast swipe cannot jump over a stroke.  The radius is divided by the
        view scale so the erased area matches the on-screen cursor size at any
        zoom level.
        """
        page = self.scene.current_page
        if page is None:
            return
        if not (
            self.scene.is_inside_page_bounds(start)
            or self.scene.is_inside_page_bounds(end)
        ):
            return

        radius = max(self.radius / self._current_view_scale(), 1.0)
        if math.hypot(end.x() - start.x(), end.y() - start.y()) < 1e-6:
            eraser_path = QPainterPath()
            eraser_path.addEllipse(end, radius, radius)
        else:
            segment = QPainterPath(start)
            segment.lineTo(end)
            stroker = QPainterPathStroker()
            stroker.setWidth(radius * 2.0)
            stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
            stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            eraser_path = stroker.createStroke(segment)
        eraser_rect = eraser_path.boundingRect()

        for item in self.scene.items(eraser_rect):
            if isinstance(item, StrokeItem):
                local_path = item.mapFromScene(eraser_path)
                if item.shape().intersects(local_path):
                    slot = self._slots.get(id(item.stroke))
                    if slot is None:
                        continue
                    self.scene.remove_model(page, STROKE, item.stroke)
                    self._erased.append(Entry(STROKE, item.stroke, slot))
