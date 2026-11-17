"""A selection being moved, drawn as one picture slid across the page.

Moving a selection used to re-render the whole viewport live on every frame —
every stroke on the page, not just the moving ones — because the moving items
dirtied the scene and so kept the render buffer out of the drag. Measured at
2x on a 600-stroke page that was ~8 ms a frame, ~25 ms at 3000.

A move is rigid, so the selection's pixels do not change while it travels.
They are painted once into a pixmap when the drag starts; the items themselves
go fully transparent, which Qt treats as nothing to repaint, so the buffer
keeps the rest of the page and each frame is a blit plus this picture.

The pixmap is drawn at whole device pixels, which is where Qt's device cache
puts a translated item anyway.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPixmap, QTransform
from PySide6.QtWidgets import QGraphicsItem, QStyle, QStyleOptionGraphicsItem

from ..qt_compat import parent_item

# Larger than this (in device pixels, against the viewport's own) and the move
# renders live as before: the picture would cost more memory than it saves.
_MAX_VIEWPORTS = 2.0


class LiftedSelection:
    def __init__(self, view, items: list[QGraphicsItem]) -> None:
        self._view = view
        self._items = items  # top-level, in no particular order
        # Each root's own opacity, kept to paint with and to hand back.
        self._opacity = {item: item.opacity() for item in items}
        self._pix: QPixmap | None = None
        self._scale = 0.0
        self._scene_rect = QRectF()
        self.offset = QPointF()

    @classmethod
    def lift(cls, view, items: list[QGraphicsItem]) -> LiftedSelection | None:
        lifted = cls(view, items)
        if not lifted._render():
            return None
        for item in items:
            item.setOpacity(0.0)
        return lifted

    def drop(self) -> None:
        """Hand the items back to the scene, wherever the drag left them."""
        for item, opacity in self._opacity.items():
            item.setOpacity(opacity)
        self._opacity = {}
        self._pix = None

    def painted_rect(self) -> QRectF:
        """Where the picture is on the page now, in scene units."""
        return self._scene_rect.translated(self.offset)

    def _scene_to_device(self) -> QTransform:
        dpr = self._view.devicePixelRatioF()
        return self._view.viewportTransform() * QTransform.fromScale(dpr, dpr)

    def _bounds(self) -> QRectF:
        rect = QRectF()
        for item in self._items:
            rect = rect.united(
                item.mapRectToScene(item.boundingRect() | item.childrenBoundingRect())
            )
        return rect

    def _render(self) -> bool:
        view = self._view
        scene = view.scene()
        viewport = view.viewport()
        if scene is None or viewport is None:
            return False
        to_device = self._scene_to_device()
        if to_device.type().value > QTransform.TransformationType.TxScale.value:
            return False
        bounds = self._bounds()
        device = to_device.mapRect(bounds).toAlignedRect().adjusted(-1, -1, 1, 1)
        dpr = view.devicePixelRatioF()
        budget = viewport.width() * viewport.height() * dpr * dpr * _MAX_VIEWPORTS
        if device.isEmpty() or device.width() * device.height() > budget:
            return False
        from_device, _ = to_device.inverted()
        self._scene_rect = from_device.mapRect(QRectF(device))
        self._scale = to_device.m11()

        pix = QPixmap(device.size())
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        base = to_device * QTransform.fromTranslate(-device.left(), -device.top())
        lifted = set(self._items)
        option = QStyleOptionGraphicsItem()
        option.state = QStyle.StateFlag.State_None
        for item in scene.items(
            bounds,
            Qt.ItemSelectionMode.IntersectsItemBoundingRect,
            Qt.SortOrder.AscendingOrder,
            QTransform(),
        ):
            if not item.isVisible() or not _is_within(item, lifted):
                continue
            painter.setTransform(item.sceneTransform() * base)
            painter.setOpacity(self._opacity_of(item))
            option.exposedRect = item.boundingRect()
            option.rect = option.exposedRect.toAlignedRect()
            item.paint(painter, option, None)
        painter.end()
        self._pix = pix
        return True

    def paint(self, painter: QPainter) -> None:
        """Draw the picture at the drag's offset; *painter* is in scene units."""
        if self._pix is None:
            return
        if abs(self._scene_to_device().m11() - self._scale) > 1e-9:
            # The zoom moved under the drag: the picture is at the wrong size.
            if not self._render():
                return
        corner = self._scene_to_device().map(self.painted_rect().topLeft())
        dpr = self._view.devicePixelRatioF()
        at = QPoint(round(corner.x()), round(corner.y()))
        painter.save()
        painter.resetTransform()
        pix = self._pix
        pix.setDevicePixelRatio(dpr)
        painter.drawPixmap(QPointF(at.x() / dpr, at.y() / dpr), pix)
        painter.restore()


    def _opacity_of(self, item: QGraphicsItem) -> float:
        """What the item's opacity would be if it had not been lifted."""
        opacity = 1.0
        while item is not None:
            opacity *= self._opacity.get(item, item.opacity())
            item = parent_item(item)
        return opacity


def _is_within(item: QGraphicsItem, roots: set[QGraphicsItem]) -> bool:
    while item is not None:
        if item in roots:
            return True
        item = parent_item(item)
    return False
