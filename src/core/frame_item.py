"""Scene items for presentation frames: the authoring rectangle and the
spotlight dim shown while presenting.

Neither item is ever serialised — both are built from the page's ``Frame``
models when a mode is entered and removed when it exits, the same throwaway
pattern the laser trail uses.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsItem

from ..model.frame import Frame, REVEAL_REPLAY

# Above page content. (The laser trail used to sit above both at 1e6; it is now
# painted by the view, over everything the scene holds.) The spotlight sits
# above the frames so a frame outline can't show through the dim while
# presenting.
FRAME_Z = 4e5
SPOTLIGHT_Z = 5e5

# Everything constant-size is in device px, so frames read identically at any
# zoom — like the selection handles they stand in for.
_OUTLINE_WIDTH = 1.6
_ACTIVE_OUTLINE_WIDTH = 2.2
_HANDLE_R = 4.5
_BADGE_R = 11.0
_BADGE_INSET = 9.0
_CORNER_RADIUS = 3.0

_DIM_COLOR = QColor(14, 13, 11)
# Dimming toward black compresses paper hard but leaves black ink black, so the
# gap between them is what has to close: at 232 neighbouring notes fall to about
# 1.2:1 against the dimmed paper — a ghost that places you on the canvas without
# being readable from the audience's seats.
_DIM_ALPHA = 232


def _item_view_scale(item: QGraphicsItem) -> float:
    scene = item.scene()
    views = scene.views() if scene is not None else []
    if not views:
        return 1.0
    t = views[0].transform()
    return max(0.05, (abs(t.m11()) + abs(t.m22())) * 0.5)


class FrameItem(QGraphicsItem):
    """One presentation frame, drawn while the presentation panel is open.

    The item's position is the frame's top-left, so moving it is a ``setPos``;
    the local rect is always anchored at the origin.
    """

    def __init__(self, frame: Frame) -> None:
        super().__init__()
        self.frame = frame
        self._index = 0
        self._active = False
        self._accent = QColor("#c96442")
        self._dark = False
        self._bounds = QRectF()
        self.setZValue(FRAME_Z)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.sync_from_model()

    # ── model sync ───────────────────────────────────────────────────
    def sync_from_model(self) -> None:
        self.prepareGeometryChange()
        self.setPos(self.frame.x, self.frame.y)
        self._bounds = self._current_bounds()
        self.update()

    def sync_to_model(self) -> None:
        pos = self.pos()
        self.frame.set_rect(pos.x(), pos.y(), self.frame.width, self.frame.height)

    def set_rect(self, rect: QRectF) -> None:
        """Move and resize in one go, writing straight through to the model."""
        self.prepareGeometryChange()
        self.setPos(rect.topLeft())
        self.frame.set_rect(rect.x(), rect.y(), rect.width(), rect.height())
        self._bounds = self._current_bounds()
        self.update()

    def set_index(self, index: int) -> None:
        if index != self._index:
            self._index = index
            self.update()

    def set_active(self, active: bool) -> None:
        if active != self._active:
            self._active = active
            self.prepareGeometryChange()  # handles extend past the outline
            self.update()

    def set_theme(self, dark: bool, accent: str) -> None:
        self._dark = dark
        self._accent = QColor(accent)
        self.update()

    # ── geometry ─────────────────────────────────────────────────────
    def local_rect(self) -> QRectF:
        return QRectF(0.0, 0.0, self.frame.width, self.frame.height)

    def scene_rect(self) -> QRectF:
        return QRectF(
            self.frame.x, self.frame.y, self.frame.width, self.frame.height
        )

    def _current_bounds(self) -> QRectF:
        # Handles straddle the border at a fixed *device* size, so their reach in
        # scene units grows as you zoom out — hence refresh_bounds() on zoom.
        margin = (_HANDLE_R + _ACTIVE_OUTLINE_WIDTH + 1.0) / _item_view_scale(self)
        return self.local_rect().adjusted(-margin, -margin, margin, margin)

    def boundingRect(self) -> QRectF:  # noqa: N802 (Qt override)
        # A cache, never the live zoom or model: removeItem un-indexes by the
        # CURRENT boundingRect, so a rect that shrank unannounced leaves the item
        # in index cells it no longer covers — dangling once it is freed, and a
        # segfault on the next paint. Only refresh it after prepareGeometryChange.
        return self._bounds

    def refresh_bounds(self) -> None:
        """Re-read the bounds after a zoom, whose scale they depend on."""
        self.prepareGeometryChange()
        self._bounds = self._current_bounds()
        self.update()

    def itemChange(self, change, value):  # noqa: N802 (Qt override)
        if change == QGraphicsItem.GraphicsItemChange.ItemSceneHasChanged:
            self.refresh_bounds()
        return super().itemChange(change, value)

    def handle_at(self, scene_pos: QPointF, tolerance: float) -> str | None:
        """Which resize handle is under *scene_pos*, if any."""
        if not self._active:
            return None
        local = self.mapFromScene(scene_pos)
        for name, point in self._handle_points().items():
            delta = local - point
            if delta.x() ** 2 + delta.y() ** 2 <= tolerance**2:
                return name
        return None

    def _handle_points(self) -> dict[str, QPointF]:
        r = self.local_rect()
        cx, cy = r.center().x(), r.center().y()
        return {
            "nw": QPointF(r.left(), r.top()),
            "n": QPointF(cx, r.top()),
            "ne": QPointF(r.right(), r.top()),
            "e": QPointF(r.right(), cy),
            "se": QPointF(r.right(), r.bottom()),
            "s": QPointF(cx, r.bottom()),
            "sw": QPointF(r.left(), r.bottom()),
            "w": QPointF(r.left(), cy),
        }

    # ── painting ─────────────────────────────────────────────────────
    def paint(self, painter: QPainter, option, widget=None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self.local_rect()
        scale = _item_view_scale(self)
        radius = _CORNER_RADIUS / scale

        fill = QColor(self._accent)
        fill.setAlpha(20 if self._active else 10)
        painter.setBrush(fill)

        pen = QPen(self._accent, _ACTIVE_OUTLINE_WIDTH if self._active else _OUTLINE_WIDTH)
        pen.setCosmetic(True)
        if not self._active:
            edge = QColor(self._accent)
            edge.setAlpha(150)
            pen.setColor(edge)
        painter.setPen(pen)
        painter.drawRoundedRect(rect, radius, radius)

        self._paint_badge(painter, rect, scale)
        if self._active:
            self._paint_handles(painter)

    def _paint_badge(self, painter: QPainter, rect: QRectF, scale: float) -> None:
        """The order number, at a constant on-screen size in the top-left."""
        device_rect = painter.transform().mapRect(rect)
        painter.save()
        painter.resetTransform()
        # Both badge and label are fixed on-screen sizes, so on a frame that is
        # small on screen — or with a long title — they would otherwise spill
        # past the outline and outside boundingRect.
        painter.setClipRect(device_rect)
        center = device_rect.topLeft() + QPointF(
            _BADGE_INSET + _BADGE_R, _BADGE_INSET + _BADGE_R
        )

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._accent)
        painter.drawEllipse(center, _BADGE_R, _BADGE_R)

        font = QFont(painter.font())
        font.setPixelSize(round(_BADGE_R * 1.2))
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor("#fffaf6"))
        painter.drawText(
            QRectF(
                center.x() - _BADGE_R,
                center.y() - _BADGE_R,
                _BADGE_R * 2,
                _BADGE_R * 2,
            ),
            int(Qt.AlignmentFlag.AlignCenter),
            str(self._index + 1),
        )

        label = self.frame.title.strip()
        if self.frame.reveal == REVEAL_REPLAY:
            label = f"↻  {label}" if label else "↻"
        if label:
            font.setWeight(QFont.Weight.Medium)
            painter.setFont(font)
            painter.setPen(
                QColor(self._accent).darker(115) if not self._dark else self._accent
            )
            painter.drawText(
                QPointF(center.x() + _BADGE_R + 6.0, center.y() + _BADGE_R * 0.45),
                label,
            )
        painter.restore()

    def _paint_handles(self, painter: QPainter) -> None:
        painter.save()
        transform = painter.transform()
        painter.resetTransform()
        painter.setPen(QPen(self._accent, 1.4))
        painter.setBrush(QColor("#fffaf6") if not self._dark else QColor("#262624"))
        for point in self._handle_points().values():
            painter.drawEllipse(transform.map(point), _HANDLE_R, _HANDLE_R)
        painter.restore()


class SpotlightItem(QGraphicsItem):
    """Darkens everything outside the current frame while presenting.

    This is a scene item, not view foreground: ``drawForeground`` runs after
    every item, which would paint the dim over the laser trail. Sitting at
    :data:`SPOTLIGHT_Z` puts it above content and below the laser instead.
    """

    def __init__(self) -> None:
        super().__init__()
        self._frame_rect: QRectF | None = None
        self._dim = 0.0  # 0 = fully lit, 1 = full dim outside the frame
        self.setZValue(SPOTLIGHT_Z)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def set_frame_rect(self, rect: QRectF | None) -> None:
        self._frame_rect = QRectF(rect) if rect is not None else None
        self.update()

    def set_dim(self, dim: float) -> None:
        dim = max(0.0, min(1.0, float(dim)))
        if dim != self._dim:
            self._dim = dim
            self.update()

    def dim(self) -> float:
        return self._dim

    def boundingRect(self) -> QRectF:  # noqa: N802 (Qt override)
        # Deliberately unbounded-ish: covering any reachable scene coordinate
        # means the dim needs no bookkeeping as the canvas pans or grows.
        # paint() only ever touches the exposed sliver of it.
        return QRectF(-1e7, -1e7, 2e7, 2e7)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        if self._dim <= 0.0:
            return
        visible = option.exposedRect
        color = QColor(_DIM_COLOR)
        color.setAlpha(round(_DIM_ALPHA * self._dim))

        if self._frame_rect is None:  # blackout: no hole at all
            painter.fillRect(visible, color)
            return
        if self._frame_rect.contains(visible):
            return

        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        outside = QPainterPath()
        outside.addRect(visible)
        hole = QPainterPath()
        hole.addRect(self._frame_rect)
        painter.fillPath(outside.subtracted(hole), color)
