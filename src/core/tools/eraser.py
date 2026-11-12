"""The eraser: rubs out the strokes its swept capsule touches — whole, or in
partial mode only the bits of them under it."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPainterPathStroker, QPen

from ...model.stroke import Point, Stroke
from ..hidpi import pixmap_cursor
from ..shape_recognition import CLOSED_SHAPES
from ..stroke_item import StrokeItem
from ..stroke_split import cut, densify
from ..undo import STROKE, Entry, RemoveItems, ReplaceItems
from .base import CanvasTool, KeyboardModifiers, ToolType, _count_label

if TYPE_CHECKING:
    from PySide6.QtGui import QCursor

    from ...model.page import Page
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
        from PySide6.QtGui import QPixmap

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
        return pixmap_cursor(pm, size / 2, size / 2)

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
        self._sweep(page, start, end)

    def _sweep(self, page: Page, start: QPointF, end: QPointF) -> None:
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
                    self._erase_item(page, item, start, end, radius)

    def _erase_item(
        self, page: Page, item: StrokeItem, start: QPointF, end: QPointF, radius: float
    ) -> None:
        slot = self._slots.get(id(item.stroke))
        if slot is None:
            return
        self.scene.remove_model(page, STROKE, item.stroke)
        self._erased.append(Entry(STROKE, item.stroke, slot))


def _polylines(item: StrokeItem) -> list[list[Point]]:
    """The line a stroke's ink follows, as points close enough to cut.

    Freehand ink is its own samples. A snapped shape is read off the outline
    it is drawn with — its points are corners or control points — and filled
    in, so the pieces it is cut into keep its straight sides.
    """
    stroke = item.stroke
    if stroke.shape is None or item._center_path is None:
        return [stroke.points]
    pts = stroke.points
    pressure = sum(p.pressure for p in pts) / len(pts) if pts else 1.0
    lines = []
    for polygon in item._center_path.toSubpathPolygons():
        line = [Point(p.x(), p.y(), pressure) for p in polygon]
        if stroke.shape in CLOSED_SHAPES and line and (
            line[0].x != line[-1].x or line[0].y != line[-1].y
        ):
            line.append(Point(line[0].x, line[0].y, pressure))
        lines.append(densify(line, max(stroke.base_width, 2.0)))
    return lines


class PartialEraserTool(EraserTool):
    """Erases only the part of each stroke under the eraser.

    A stroke it crosses is cut where the eraser's edge meets the ink and the
    pieces either side take its place, so the rest of the line — and the paper
    under all of it — stay as they were. A swipe is one undo step however many
    times it cuts the same stroke.
    """

    def __init__(self, scene: CanvasScene, radius: float = 12.0):
        super().__init__(scene, radius)
        # Pieces this swipe has made and not cut up again: the swipe's result.
        self._pieces: list[Stroke] = []

    def on_press(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        self._pieces = []
        super().on_press(pos, pressure, modifiers)

    def commit_erasure(self) -> None:
        page = self.scene.current_page
        if not self._erased or page is None:
            self._erased, self._pieces = [], []
            return
        added = [
            Entry(STROKE, piece, i)
            for i, stroke in enumerate(page.strokes)
            for piece in self._pieces
            if stroke is piece
        ]
        self.scene.push_command(
            ReplaceItems(
                self._erased,
                added,
                text=(
                    "Erase part of a stroke"
                    if len(self._erased) == 1
                    else f"Erase part of {len(self._erased)} strokes"
                ),
            )
        )
        self._erased, self._pieces = [], []

    def _erase_item(
        self, page: Page, item: StrokeItem, start: QPointF, end: QPointF, radius: float
    ) -> None:
        stroke = item.stroke
        a, b = item.mapFromScene(start), item.mapFromScene(end)
        t = item.sceneTransform()
        scale = math.hypot(t.m11(), t.m12()) or 1.0
        # Up to the ink's edge, not its center line: what is left ends at the
        # eraser's rim instead of poking a round cap into the erased gap.
        reach = radius / scale + stroke.base_width / 2.0
        pieces: list[list[Point]] = []
        touched = False
        for line in _polylines(item):
            cuts = cut(line, (a.x(), a.y()), (b.x(), b.y()), reach)
            touched = touched or cuts is not None
            pieces.extend([line] if cuts is None else cuts)
        if not touched:
            return
        mine = next((i for i, p in enumerate(self._pieces) if p is stroke), None)
        if mine is not None:
            del self._pieces[mine]  # cut again: only what is left of it counts
        else:
            slot = self._slots.get(id(stroke))
            if slot is None:
                return
            self._erased.append(Entry(STROKE, stroke, slot))
        index = next(i for i, s in enumerate(page.strokes) if s is stroke)
        self.scene.remove_model(page, STROKE, stroke)
        for offset, points in enumerate(pieces):
            piece = Stroke(
                points=points,
                color=stroke.color,
                base_width=stroke.base_width,
                tool=stroke.tool,
                line_style=stroke.line_style,
                rotation=stroke.rotation,
                parent_uid=stroke.parent_uid,
                created_at=stroke.created_at,
            )
            self.scene.insert_model(page, STROKE, piece, index + offset)
            self._pieces.append(piece)
