"""The page map: a small picture of the page with the view marked on it.

One ``PageMapSource`` follows the active canvas and keeps a thumbnail of the
page; any number of ``PageMapWidget``s draw from it. The sidebar holds one as a
card; the other floats over a corner of the canvas and shows itself while the
view moves (``FloatingPageMap``).

The thumbnail is the expensive half, so it is re-rendered only once edits have
settled, never per scroll tick. What moves on a scroll is only the box drawn
over it.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from ..core import motion
from ..core.accent import accent
from ..core.glass_popup import radius_for
from ..core.island import paint_shadow
from ..core.page_export import export_rect
from ..core.spring import Spring, SpringTicker
from ..core.undo import MEDIA

_THUMB_PX = 420  # the thumbnail's longest side, in device pixels
_RERENDER_MS = 450  # quiet time after an edit before the thumbnail is redrawn
_GLIDE_MS = 320  # a click on the map eases the canvas there
_INPUT_WINDOW_S = 0.6  # a scroll this soon after input is the person's
_HAND_EVENTS = {
    QEvent.Type.Wheel,
    QEvent.Type.NativeGesture,
    QEvent.Type.TouchBegin,
    QEvent.Type.TouchUpdate,
    QEvent.Type.MouseButtonPress,
}
_PAGING_KEYS = {Qt.Key.Key_PageUp, Qt.Key.Key_PageDown}
# (response seconds, damping fraction) — see core/spring.py
_FRAME_SPRING = (0.42, 1.0)  # the framing following the view
_SHAPE_SPRING = (0.5, 0.86)  # the card growing into a new page's shape
_CROSSFADE_SPRING = (0.32, 1.0)
_ARRIVE_SPRING = (0.46, 0.74)  # grows out of its corner, settles past 1 and back
_LEAVE_SPRING = (0.3, 1.0)  # leaves quicker than it came, without a bounce
_LIFT_SPRING = (0.28, 0.7)
_LIFT_SCALE = 0.025  # hovered, the card is this much bigger
_SETTLE_SPRING = (0.42, 0.8)  # let go of, it swings into the nearest corner
_GRIP_SIZE = (26.0, 4.0)  # the handle the card is carried by
_GRIP_REACH = (48.0, 18.0)  # how much of the top edge answers for it
CORNERS = ("tl", "tr", "bl", "br")
_SHADOW_ROOM = 12.0  # the floating card's margin for its shadow and its bounce
_SIDEBAR_MIN_H, _SIDEBAR_MAX_H = 84, 168
_CARD_RADIUS = 12.0
_PAD = 6.0  # map inside its card


class PageMapSource(QObject):
    """The active canvas, as far as a map needs to know it."""

    changed = Signal()  # the box moved or the picture changed: repaint
    moved = Signal()  # the canvas was scrolled or zoomed

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._view = None
        self._thumb: QPixmap | None = None
        self._thumb_rect = QRectF()
        self._surround = QColor(0, 0, 0, 0)
        self._dirty = True
        self._input_at = 0.0  # when the person last touched the canvas
        self._consumers: list[Callable[[], bool]] = []
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(_RERENDER_MS)
        self._render_timer.timeout.connect(self._render)
        self._glide = QVariantAnimation(self)
        motion.timed(self._glide, _GLIDE_MS)
        self._glide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._glide.valueChanged.connect(self._on_glide)

    # ── what is being mapped ──
    def set_view(self, view) -> None:
        if view is self._view:
            return
        if self._view is not None:
            self._wire(self._view, connect=False)
        self._view = view
        self._glide.stop()
        if view is not None:
            self._wire(view, connect=True)
        self.invalidate(now=True)

    def _wire(self, view, connect: bool) -> None:
        scene = view.scene()
        pairs = [
            (view.horizontalScrollBar().valueChanged, self._on_moved),
            (view.verticalScrollBar().valueChanged, self._on_moved),
            (view.zoom_changed, self._on_moved),
            (scene.changed, self._on_scene_changed),
            (scene.page_loaded, self._on_page_loaded),
        ]
        # Only watched, never eaten: the filter answers False to everything.
        for target in (view, view.viewport()):
            if connect:
                target.installEventFilter(self)
            else:
                target.removeEventFilter(self)
        for signal, slot in pairs:
            if connect:
                signal.connect(slot)
            else:
                # Named slots only: a bare disconnect() on a scrollbar would cut
                # the view's own connection and stop it scrolling.
                try:
                    signal.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass

    def add_consumer(self, showing: Callable[[], bool]) -> None:
        """Register a map; *showing* says whether it is on screen right now."""
        self._consumers.append(showing)

    def _wanted(self) -> bool:
        return any(showing() for showing in self._consumers)

    def page(self):
        if self._view is None:
            return None
        return self._view.scene().current_page

    def thumbnail(self) -> tuple[QPixmap | None, QRectF, QColor]:
        return self._thumb, self._thumb_rect, self._surround

    def viewport_rect(self) -> QRectF:
        if self._view is None:
            return QRectF()
        view = self._view
        return view.mapToScene(view.viewport().rect()).boundingRect()

    def zoom(self) -> float:
        return self._view.zoom_level if self._view is not None else 1.0

    # ── keeping the picture fresh ──
    def invalidate(self, now: bool = False) -> None:
        self._dirty = True
        self._render_timer.start(0 if now else _RERENDER_MS)

    def ensure_fresh(self) -> None:
        """A map just came on screen: draw what it missed while hidden."""
        if self._dirty:
            self._render_timer.start(0)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 (Qt override)
        kind = event.type()
        if (
            kind in _HAND_EVENTS
            or (kind == QEvent.Type.MouseMove and event.buttons() != Qt.MouseButton.NoButton)
            # Not every key: typing scrolls the canvas to keep up with the
            # cursor, and the map rising over the writing is no help.
            or (kind == QEvent.Type.KeyPress and event.key() in _PAGING_KEYS)
        ):
            self._input_at = time.monotonic()
        return False

    def _on_moved(self, *_args) -> None:
        self.changed.emit()
        # Only a move somebody made wakes the floating map. The canvas also
        # scrolls by itself — a page opening at its title, the sidebar folding
        # and resizing it — and the map rising over the corner for those would
        # be a card in the way of nothing.
        if time.monotonic() - self._input_at < _INPUT_WINDOW_S:
            self.moved.emit()

    def _on_scene_changed(self, _regions) -> None:
        self.invalidate()

    def _on_page_loaded(self) -> None:
        # The old picture stays up until the new one is drawn — a turn of the
        # event loop — so the map morphs from page to page instead of blanking.
        self.invalidate(now=True)
        self.changed.emit()

    def _render(self) -> None:
        if not self._wanted():
            return  # stays dirty; ensure_fresh() picks it up
        self._dirty = False
        page = self.page()
        if page is None:
            self._thumb, self._thumb_rect = None, QRectF()
            self.changed.emit()
            return
        scene = self._view.scene()
        rect = export_rect(scene, page)
        if rect.width() <= 0 or rect.height() <= 0:
            return
        scale = _THUMB_PX / max(rect.width(), rect.height())
        width = max(1, math.ceil(rect.width() * scale))
        height = max(1, math.ceil(rect.height() * scale))
        surround, sheets, paper = scene.paper_regions(rect)
        thumb = QPixmap(width, height)
        thumb.fill(surround)
        painter = QPainter(thumb)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.scale(scale, scale)
        painter.translate(-rect.topLeft())
        for sheet in sheets:
            painter.fillRect(sheet, paper)
        painter.resetTransform()
        self._wake_media(scene, page, scale)
        scene.render_content(painter, QRectF(0, 0, width, height), rect)
        painter.end()
        self._thumb, self._thumb_rect, self._surround = thumb, rect, surround
        self.changed.emit()

    @staticmethod
    def _wake_media(scene, page, scale: float) -> None:
        # A PDF page never scrolled to has no raster yet, and the offscreen
        # render asks for none — it would come out as "Loading…" on the map.
        for media in page.media_items:
            item = scene.item_for(MEDIA, media)
            wake = getattr(item, "ensure_preview_render", None)
            if wake is not None:
                wake(media.width * scale)

    # ── moving the canvas from the map ──
    def center_on(self, point: QPointF, animate: bool = False) -> None:
        view = self._view
        if view is None:
            return
        self._glide.stop()
        if not animate:
            view.centerOn(point)
            return
        start = view.mapToScene(view.viewport().rect().center())
        self._glide.setStartValue(QPointF(start))
        self._glide.setEndValue(QPointF(point))
        self._glide.start()

    def _on_glide(self, value) -> None:
        if self._view is not None:
            self._view.centerOn(value)


class PageMapWidget(QWidget):
    """Draws a source: the page, the desk round it, and the view as a box.

    The framing follows the union of the page and the view on springs, so
    panning past the edge of the writing pulls the map out smoothly, and the
    map takes the page's own shape — tall for a long column of notes, wide for
    a landscape sheet — growing into a new one on a page switch.
    """

    def __init__(
        self, source: PageMapSource, parent: QWidget | None = None, *, card: bool = False
    ) -> None:
        super().__init__(parent)
        self._source = source
        self._card = card  # floating: paints its own card and shadow
        self._dark = False
        self._card_color = QColor(250, 249, 245)
        self._edge_color = QColor(0, 0, 0, 30)
        self._drag_offset: QPointF | None = None
        # The framing in scene units: left, top, width, height.
        self._frame = [Spring(0.0, *_FRAME_SPRING) for _ in range(4)]
        self._framed = False
        self._aspect: float | None = None
        self._shape = [Spring(0.0, *_SHAPE_SPRING) for _ in range(2)]
        self._shaped = False
        # A picture replaced (an edit settled, another page) fades over the old.
        self._thumb_seen: QPixmap | None = None
        self._previous_rect = QRectF()
        self._previous: tuple[QPixmap, QRectF] | None = None
        self._crossfade = Spring(1.0, *_CROSSFADE_SPRING)
        self._ticker = SpringTicker(self._frame_step, self)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        source.changed.connect(self._retarget)
        source.add_consumer(self.isVisible)

    def set_theme(self, dark: bool, card: QColor, edge: QColor) -> None:
        self._dark = dark
        self._card_color = QColor(card)
        self._edge_color = QColor(edge)
        self.update()

    def showEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().showEvent(a0)
        # Arrive already framed: easing in from where it was last seen, maybe
        # another page entirely, would be motion that means nothing.
        self._framed = False
        self._previous = None
        self._crossfade.snap(1.0)
        self._source.ensure_fresh()
        self._retarget()

    # ── geometry ──
    def _card_rect(self) -> QRectF:
        inset = _SHADOW_ROOM if self._card else 0.0
        return QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)

    def _map_rect(self) -> QRectF:
        return self._card_rect().adjusted(_PAD, _PAD, -_PAD, -_PAD)

    def _shown(self) -> QRectF | None:
        if not self._framed:
            return None
        left, top, width, height = (spring.value for spring in self._frame)
        if width <= 0 or height <= 0:
            return None
        return QRectF(left, top, width, height)

    def _target(self) -> QRectF | None:
        _thumb, thumb_rect, _surround = self._source.thumbnail()
        view = self._source.viewport_rect()
        if thumb_rect.isEmpty() and view.isEmpty():
            return None
        frame = view if thumb_rect.isEmpty() else thumb_rect.united(view)
        margin = max(frame.width(), frame.height()) * 0.04
        frame = frame.adjusted(-margin, -margin, margin, margin)
        # The framing takes the map's aspect, or the picture would stretch.
        # The map's aspect at rest, not mid-reshape: aiming at a moving shape
        # would set the framing and the card chasing each other.
        width, height = self._resting_map_size()
        if width <= 0 or height <= 0:
            return frame
        want = width / height
        have = frame.width() / max(frame.height(), 1e-6)
        if have < want:
            grow = frame.height() * want - frame.width()
            frame.adjust(-grow / 2, 0, grow / 2, 0)
        else:
            grow = frame.width() / want - frame.height()
            frame.adjust(0, -grow / 2, 0, grow / 2)
        return frame

    def _resting_map_size(self) -> tuple[float, float]:
        if self._shaped:
            width, height = self._shape[0].target, self._shape[1].target
        else:
            width, height = float(self.width()), float(self.height())
        chrome = 2 * (_PAD + (_SHADOW_ROOM if self._card else 0.0))
        return width - chrome, height - chrome

    def _retarget(self) -> None:
        if not self.isVisible():
            return
        self._take_thumbnail()
        self._fit_shape()
        target = self._target()
        if target is None:
            self._framed = False
        else:
            values = (target.left(), target.top(), target.width(), target.height())
            for spring, value in zip(self._frame, values):
                if self._framed:
                    spring.target = value
                else:
                    spring.snap(value)
            if self._framed:
                self._ticker.kick()
            self._framed = True
        self.update()

    def _take_thumbnail(self) -> None:
        thumb, rect, _surround = self._source.thumbnail()
        if thumb is self._thumb_seen:
            return
        old = self._thumb_seen
        old_rect = self._previous_rect
        self._thumb_seen, self._previous_rect = thumb, QRectF(rect)
        if old is None or thumb is None or not self._framed:
            self._previous = None
            self._crossfade.snap(1.0)
            return
        self._previous = (old, old_rect)
        self._crossfade.snap(0.0)
        self._crossfade.target = 1.0
        self._ticker.kick()

    def _fit_shape(self) -> None:
        _thumb, page, _surround = self._source.thumbnail()
        if page.isEmpty():
            return
        aspect = page.width() / page.height()
        if self._aspect is not None and abs(aspect / self._aspect - 1.0) < 0.03:
            return
        self._aspect = aspect
        size = self._size_for(aspect)
        targets = (float(size.width()), float(size.height()))
        if not self._shaped:
            for spring, value in zip(self._shape, targets):
                spring.snap(value)
            self._shaped = True
            self._apply_size(size)
            return
        for spring, value in zip(self._shape, targets):
            spring.target = value
        self._ticker.kick()

    def _size_for(self, aspect: float) -> QSize:
        """In the sidebar the width is given; the height follows the page."""
        inner = max(1.0, self.width() - 2 * _PAD)
        height = inner / aspect + 2 * _PAD
        return QSize(self.width(), round(min(_SIDEBAR_MAX_H, max(_SIDEBAR_MIN_H, height))))

    def _apply_size(self, size: QSize) -> None:
        self.setFixedHeight(size.height())

    def _frame_step(self, dt: float) -> bool:
        """One display frame of every spring this map has. False once at rest."""
        moving = False
        shown = self._shown()
        scale = max(shown.width(), shown.height()) if shown is not None else 1.0
        for spring in self._frame:
            spring.step(dt)
            if spring.at_rest(scale * 0.0005):
                spring.snap(spring.target)
            else:
                moving = True
        resized = False
        for spring in self._shape:
            spring.step(dt)
            if spring.at_rest(0.25):
                spring.snap(spring.target)
            else:
                moving = True
            resized = True
        if resized:
            self._apply_size(
                QSize(round(self._shape[0].value), round(self._shape[1].value))
            )
        self._crossfade.step(dt)
        if self._crossfade.at_rest(0.004):
            self._crossfade.snap(1.0)
            self._previous = None
        else:
            moving = True
        moving = self._extra_step(dt) or moving
        self.update()
        return moving

    def _extra_step(self, dt: float) -> bool:
        return False

    def _to_map(self, rect: QRectF) -> QRectF:
        area, shown = self._map_rect(), self._shown()
        sx = area.width() / shown.width()
        sy = area.height() / shown.height()
        return QRectF(
            area.left() + (rect.left() - shown.left()) * sx,
            area.top() + (rect.top() - shown.top()) * sy,
            rect.width() * sx,
            rect.height() * sy,
        )

    def _to_scene(self, pos: QPointF) -> QPointF:
        area, shown = self._map_rect(), self._shown()
        return QPointF(
            shown.left() + (pos.x() - area.left()) * shown.width() / area.width(),
            shown.top() + (pos.y() - area.top()) * shown.height() / area.height(),
        )

    # ── painting ──
    def paint_into(self, p: QPainter) -> None:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        card = self._card_rect()
        radius = radius_for(_CARD_RADIUS)
        if self._card:
            paint_shadow(p, card, radius, self._dark)
            p.setPen(QPen(self._edge_color, 1.0))
            p.setBrush(self._card_color)
            p.drawRoundedRect(card.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

        area = self._map_rect()
        inner = radius_for(max(2.0, _CARD_RADIUS - _PAD))
        clip = QPainterPath()
        clip.addRoundedRect(area, inner, inner)
        thumb, thumb_rect, surround = self._source.thumbnail()
        p.save()
        p.setClipPath(clip)
        p.fillRect(area, surround if surround.alpha() else self._card_color)
        if self._shown() is None or area.width() <= 0:
            p.restore()
            return
        p.save()
        if self._previous is not None:
            old, old_rect = self._previous
            p.drawPixmap(self._to_map(old_rect), old, QRectF(old.rect()))
            p.setOpacity(self._crossfade.value)  # the new one over the old
        if thumb is not None and not thumb_rect.isEmpty():
            p.drawPixmap(self._to_map(thumb_rect), thumb, QRectF(thumb.rect()))
        p.restore()

        # Everything the view is not looking at sinks back a little.
        box = self._to_map(self._source.viewport_rect())
        box_radius = radius_for(4.0)
        outside = QPainterPath()
        outside.addRect(area)
        hole = QPainterPath()
        hole.addRoundedRect(box, box_radius, box_radius)
        p.fillPath(outside.subtracted(hole), QColor(0, 0, 0, 70 if self._dark else 20))

        colour = QColor(accent("border"))
        glow = QColor(colour)
        glow.setAlphaF(0.22)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(glow, 4.0))  # a soft halo, so the box reads on any page
        p.drawRoundedRect(box.adjusted(0.8, 0.8, -0.8, -0.8), box_radius, box_radius)
        fill = QColor(colour)
        fill.setAlphaF(0.08)
        p.setPen(QPen(colour, 1.5))
        p.setBrush(fill)
        p.drawRoundedRect(box.adjusted(0.8, 0.8, -0.8, -0.8), box_radius, box_radius)
        p.restore()

        p.setPen(QPen(self._edge_color, 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(area.adjusted(0.5, 0.5, -0.5, -0.5), inner, inner)

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        self.paint_into(p)
        p.end()

    # ── driving the canvas ──
    def mousePressEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if e.button() != Qt.MouseButton.LeftButton or self._shown() is None:
            super().mousePressEvent(e)
            return
        pos = e.position()
        box = self._to_map(self._source.viewport_rect())
        if box.contains(pos):
            # Grabbed by the box: it moves with the pointer, wherever it was held.
            self._drag_offset = pos - box.center()
        else:
            # Elsewhere: the view glides over, then follows the drag.
            self._drag_offset = QPointF()
            self._source.center_on(self._to_scene(pos), animate=True)
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        e.accept()

    def mouseMoveEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if self._drag_offset is None or self._shown() is None:
            super().mouseMoveEvent(e)
            return
        self._source.center_on(self._to_scene(e.position() - self._drag_offset))
        e.accept()

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802 (Qt override)
        self._drag_offset = None
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        super().mouseReleaseEvent(e)

    def wheelEvent(self, e) -> None:  # noqa: N802 (Qt override)
        e.accept()  # not passed on to whatever is under the card


class FloatingPageMap(PageMapWidget):
    """The map over a corner of the canvas, there while the view moves.

    It grows out of its corner when the canvas is scrolled or zoomed and
    shrinks away after a moment of stillness — or stays, when pinned. Drawn
    as one layer and faded as one, so the card never shows its own insides
    through itself on the way in or out. A child of the window rather than of
    the viewport: a scroll would otherwise drag it along with the canvas.

    It sits in a corner of the canvas and can be carried to another by the
    handle on its top edge: the rest of the card is the map, where a drag
    moves the view.
    """

    corner_chosen = Signal(str)  # dropped in a corner of CORNERS

    _AREA = 190.0 * 124.0  # the map's own area, whatever shape the page is
    _ASPECTS = (0.62, 2.1)  # past these a page is letterboxed instead
    _IDLE_MS = 1500
    _FROM_SCALE = 0.86  # how small it starts, growing out of its corner

    def __init__(self, source: PageMapSource, parent: QWidget) -> None:
        super().__init__(source, parent, card=True)
        self._bounds = QRect()
        self._corner = "bl"
        # Where the card is, as a distance from where its corner puts it:
        # held, it follows the pointer; let go of, it springs back to zero.
        self._stray = [Spring(0.0, *_SETTLE_SPRING) for _ in range(2)]
        self._carry: QPointF | None = None  # pointer to top-left, while held
        self._over_grip = False
        self.setFixedSize(self._size_for(1.5))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._allowed: Callable[[], bool] = lambda: True
        self._pinned = False
        # 0 = gone, 1 = here. A little bounce on the way in, none on the way out.
        self._presence = Spring(0.0, *_ARRIVE_SPRING)
        # Hover lifts the card a touch; a press sinks it.
        self._lift = Spring(0.0, *_LIFT_SPRING)
        self._idle = QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.setInterval(self._IDLE_MS)
        self._idle.timeout.connect(self.fade_out)
        source.moved.connect(self.poke)
        self.hide()

    @property
    def _opacity(self) -> float:
        return min(1.0, max(0.0, self._presence.value))

    def set_corner(self, bounds: QRect, corner: str) -> None:
        """Keep the card in *corner* of *bounds*, the canvas in window terms."""
        self._bounds = QRect(bounds)
        if self._carry is None:
            self._corner = corner if corner in CORNERS else "bl"
        self._place()

    def _rest(self, corner: str) -> QPoint:
        bounds = self._bounds
        x = bounds.right() + 1 - self.width() if "r" in corner else bounds.left()
        y = bounds.top() if "t" in corner else bounds.bottom() + 1 - self.height()
        return QPoint(x, y)

    def _place(self) -> None:
        rest = self._rest(self._corner)
        self.move(
            rest.x() + round(self._stray[0].value),
            rest.y() + round(self._stray[1].value),
        )

    def _size_for(self, aspect: float) -> QSize:
        low, high = self._ASPECTS
        aspect = min(high, max(low, aspect))
        chrome = 2 * (_SHADOW_ROOM + _PAD)
        return QSize(
            round(math.sqrt(self._AREA * aspect) + chrome),
            round(math.sqrt(self._AREA / aspect) + chrome),
        )

    def _apply_size(self, size: QSize) -> None:
        if size != self.size():
            self.setFixedSize(size)
            self._place()  # it grows away from its corner, not from its top-left

    def set_allowed(self, allowed: Callable[[], bool]) -> None:
        """Whether the map may show at all now: no sidebar map, no card open…"""
        self._allowed = allowed

    def set_pinned(self, pinned: bool) -> None:
        self._pinned = pinned
        self.sync()

    def sync(self) -> None:
        """Show or hide to match the rules, without waiting for a scroll."""
        if not self._allowed():
            self._idle.stop()
            self._presence.snap(0.0)
            self.hide()
        elif self._pinned:
            self._idle.stop()
            self._arrive()

    def poke(self) -> None:
        if not self._allowed():
            if self.isVisible():
                self.sync()
            return
        self._arrive()
        if not self._pinned and not self.underMouse():
            self._idle.start()

    def fade_out(self) -> None:
        if self._pinned or self.underMouse() or self._drag_offset is not None:
            return
        if self._carry is not None:
            return
        self._presence.tune(*_LEAVE_SPRING)
        self._presence.target = 0.0
        self._ticker.kick()

    def _arrive(self) -> None:
        if not self.isVisible():
            self._presence.snap(0.0)
            self.show()
            self.raise_()
        if self._presence.target != 1.0:
            self._presence.tune(*_ARRIVE_SPRING)
            self._presence.target = 1.0
            self._ticker.kick()

    def _extra_step(self, dt: float) -> bool:
        moving = False
        for spring in (self._presence, self._lift):
            spring.step(dt)
            if spring.at_rest(0.002):
                spring.snap(spring.target)
            else:
                moving = True
        if self._carry is None and any(s.value != s.target for s in self._stray):
            for spring in self._stray:
                spring.step(dt)
                if spring.at_rest(0.3):
                    spring.snap(spring.target)
                else:
                    moving = True
            self._place()
        if self._presence.target == 0.0 and self._presence.value <= 0.0:
            self.hide()
            return False
        return moving

    def _set_lift(self, level: float) -> None:
        self._lift.target = level
        self._ticker.kick()

    def enterEvent(self, e) -> None:  # noqa: N802 (Qt override)
        super().enterEvent(e)
        self._idle.stop()
        if self._presence.target == 0.0:
            self._arrive()  # caught on its way out: it comes back
        self._set_lift(1.0)

    def leaveEvent(self, e) -> None:  # noqa: N802 (Qt override)
        super().leaveEvent(e)
        self._set_lift(0.0)
        if not self._pinned:
            self._idle.start()

    # ── carrying it to another corner ──
    def _grip_rect(self) -> QRectF:
        card = self._card_rect()
        width, height = _GRIP_REACH
        return QRectF(card.center().x() - width / 2.0, card.top(), width, height)

    def _nearest_corner(self) -> str:
        middle = self.geometry().center()
        centre = self._bounds.center()
        return ("t" if middle.y() < centre.y() else "b") + (
            "l" if middle.x() < centre.x() else "r"
        )

    def _drop(self) -> None:
        """Let go: swing into the nearest corner from wherever it was left."""
        self._carry = None
        corner = self._nearest_corner()
        here, rest = self.pos(), self._rest(corner)
        self._corner = corner
        for spring, gap in zip(self._stray, (here.x() - rest.x(), here.y() - rest.y())):
            spring.value, spring.target = float(gap), 0.0
        self._ticker.kick()
        self.corner_chosen.emit(corner)

    def mousePressEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if e.button() == Qt.MouseButton.LeftButton and self._grip_rect().contains(
            e.position()
        ):
            self._carry = e.globalPosition() - QPointF(self.mapToGlobal(QPoint()))
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self._set_lift(1.0)
            e.accept()
            return
        super().mousePressEvent(e)
        self._set_lift(-0.7)

    def mouseMoveEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if self._carry is not None:
            parent = self.parentWidget()
            spot = parent.mapFromGlobal((e.globalPosition() - self._carry).toPoint())
            room = self._bounds.adjusted(0, 0, -self.width() + 1, -self.height() + 1)
            spot.setX(min(max(spot.x(), room.left()), max(room.left(), room.right())))
            spot.setY(min(max(spot.y(), room.top()), max(room.top(), room.bottom())))
            rest = self._rest(self._corner)
            for spring, gap in zip(self._stray, (spot.x() - rest.x(), spot.y() - rest.y())):
                spring.snap(gap)
            self._place()
            e.accept()
            return
        if self._drag_offset is None:
            over = self._grip_rect().contains(e.position())
            if over != self._over_grip:
                self._over_grip = over
                self.setCursor(
                    Qt.CursorShape.OpenHandCursor
                    if over
                    else Qt.CursorShape.PointingHandCursor
                )
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if self._carry is not None:
            self._drop()
        super().mouseReleaseEvent(e)
        self._over_grip = False
        self._set_lift(1.0 if self.underMouse() else 0.0)
        if not self._pinned and not self.underMouse():
            self._idle.start()

    def paint_into(self, p: QPainter) -> None:
        super().paint_into(p)
        # The handle shows while the pointer is on the card, the only time it
        # can be used; at rest the map is just the map.
        show = 1.0 if self._carry is not None else min(1.0, max(0.0, self._lift.value))
        if show <= 0.0:
            return
        width, height = _GRIP_SIZE
        card = self._card_rect()
        pill = QRectF(
            card.center().x() - width / 2.0, card.top() + _PAD + 3.0, width, height
        )
        p.setOpacity(show)
        p.setPen(QPen(QColor(0, 0, 0, 90), 1.0))  # an edge, so it reads on any page
        p.setBrush(QColor(255, 255, 255, 230))
        p.drawRoundedRect(pill.adjusted(-0.5, -0.5, 0.5, 0.5), 2.5, 2.5)
        p.setOpacity(1.0)

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        opacity = self._opacity
        if opacity <= 0.0:
            return
        dpr = self.devicePixelRatioF()
        layer = QPixmap(round(self.width() * dpr), round(self.height() * dpr))
        layer.setDevicePixelRatio(dpr)
        layer.fill(Qt.GlobalColor.transparent)
        painter = QPainter(layer)
        self.paint_into(painter)
        painter.end()

        presence = self._presence.value
        scale = self._FROM_SCALE + (1.0 - self._FROM_SCALE) * presence
        scale *= 1.0 + _LIFT_SCALE * self._lift.value
        card = self._card_rect()
        corner = QPointF(
            card.right() if "r" in self._corner else card.left(),
            card.top() if "t" in self._corner else card.bottom(),
        )
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setOpacity(opacity)
        p.translate(corner)
        p.scale(scale, scale)
        p.translate(-corner)
        p.drawPixmap(0, 0, layer)
        p.end()
