"""The box and handles around a selection: move, scale, rotate, copy, delete."""

from __future__ import annotations

import contextlib
import math
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QTransform
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsSceneMouseEvent,
    QStyleOptionGraphicsItem,
    QWidget,
)

from .. import align_guides
from ..canvas_of import canvas_of
from ..preferences import get_pref
from ..qt_compat import is_deleted, parent_item
from ...model.stroke import Point
from ..media_item_graphics import MediaGraphicsItem
from ..shape_recognition import DIRECTIONAL_SHAPES
from ..stroke_item import StrokeItem
from ..text_box_item import TextBoxItem
from ..undo import MEDIA, STROKE, TEXT, ChangeItems, Patch
from .base import KeyboardModifiers, _bypass_render_buffer, _count_label, _wrap_180
from .lifted_selection import LiftedSelection


def _is_rigid(t: QTransform) -> bool:
    """A turn and a shift and nothing else: lengths and angles all kept."""
    if t.type().value > QTransform.TransformationType.TxRotate.value:
        return False
    a, b, c, d = t.m11(), t.m12(), t.m21(), t.m22()
    return abs(a - d) < 1e-9 and abs(b + c) < 1e-9 and abs(a * a + b * b - 1.0) < 1e-9


class SelectionOverlayItem(QGraphicsPathItem):
    # Chrome, not content: every constant below is in SCREEN pixels and is
    # multiplied by ``_scale`` (scene units per pixel) before it reaches the
    # scene, so a handle stays the same size to the eye — and the same size to
    # the finger — at 40% as at 400%.  Scaling with the canvas instead left the
    # grips as specks when zoomed out and as slabs covering the ink when in.
    _HANDLE_SIZE = 10.0
    # Clearance between a text box's outline and its two width handles.
    _TEXT_HANDLE_GAP = 3.0
    # The frame stands a little off the ink, so the brackets never sit on it.
    _FRAME_PAD = 6.0
    _FRAME_RADIUS = 6.0
    _TINT_ALPHA = 0.07
    # Corner brackets and edge ticks are drawn slim but grabbed generously:
    # a fingertip is far wider than the 3 px it is aiming at.
    _GRIP_HIT = 22.0
    _BRACKET_ARM = 16.0
    _BRACKET_WIDTH = 3.0
    _EDGE_TICK = 14.0
    # Below the frame, because the action pill has the space above it.
    _ROTATE_OFFSET = 22.0
    # Shortest lever a rotate drag is measured against — see _turn_swept_to.
    _ROTATE_MIN_LEVER = 28.0
    _ROTATE_KNOB = 22.0
    # The action pill: copy and delete, a deliberate gap and a hairline apart
    # so one can't be hit for the other.
    _PILL_HEIGHT = 32.0
    _PILL_BUTTON = 32.0
    _PILL_INSET = 4.0
    _PILL_SPLIT = 14.0
    _PILL_GAP = 12.0
    _PILL_ASK = 62.0  # the Studio's Ask, when it is on
    # How long the copy button wears a tick after it was pressed.
    _COPIED_FLASH_MS = 900
    # Presses that act on the selection at once rather than start a drag.
    _BUTTON_MODES = {"delete", "copy", "ask"}
    _ANGLE_LABEL_MARGIN = 72.0

    # ── Rotation snapping ────────────────────────────────────────────
    #
    # Free rotation cannot land on a right angle: 90.0° is one value out of a
    # continuum and the pointer never quite picks it.  Rest the pointer near a
    # canvas axis instead and the turn latches onto it exactly — the same
    # hold-to-commit gesture the pen uses to snap a shape.
    _SNAP_ANGLES = (0.0, 90.0, 180.0, 270.0)
    _SNAP_TOLERANCE_DEG = 3.0
    _SNAP_RELEASE_DEG = 7.0
    _SNAP_DWELL_MS = 550.0
    _SNAP_TICK_MS = 33
    _SHIFT_STEP_DEG = 15.0

    # ── Endpoint handles ─────────────────────────────────────────────
    #
    # A lone open shape (a line, an arrow) is grabbed by its two ends rather
    # than by a box: dragging one end swings and stretches the shape about the
    # other, which stays put.  Handle key -> index of the point that end is.
    # The keys avoid the letters n/s/e/w, which name box edges to
    # ``_scale_factors``.
    _ENDPOINTS = {"tip0": 0, "tip1": -1}
    # Drags that turn the selection about a pivot, and so get the dial and
    # the quarter-turn latch.
    _ANGLE_MODES = {"rotate", *_ENDPOINTS}

    def __init__(self):
        super().__init__()
        self.setZValue(10_000)
        self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, False)
        self._targets: list[StrokeItem | TextBoxItem | MediaGraphicsItem] = []
        self._bounds = QRectF()
        self._handles: dict[str, QRectF] = {}
        self._rotation_handle = QRectF()
        self._mode: str | None = None
        self._start_pos = QPointF()
        self._start_bounds = QRectF()
        self._start_data: list[
            tuple[StrokeItem | TextBoxItem | MediaGraphicsItem, dict[str, Any]]
        ] = []
        # Model geometry as it stood when the drag began, for undo.
        self._before: list[tuple[str, Any, dict[str, Any]]] = []
        self._pivot = QPointF()
        self._turn_from = QPointF()
        self._current_angle = 0.0
        self._interacting = False
        self._group_base_angle = 0.0
        self._local_pivot = QPointF()
        self._scene_pivot = QPointF()
        self._frame = QRectF()
        # The pill and its two buttons are in SCENE coordinates: the pill stays
        # upright over a rotated text box instead of tilting with it.
        self._pill = QRectF()
        self._delete_button = QRectF()
        self._copy_button = QRectF()
        self._ask_button = QRectF()
        self._copied_flash = QTimer()
        self._copied_flash.setSingleShot(True)
        self._copied_flash.setInterval(self._COPIED_FLASH_MS)
        self._copied_flash.timeout.connect(self._on_timer(self.update))
        self._start_overlay_scene_transform = QTransform()
        self._raw_angle = 0.0
        self._snap_candidate: float | None = None
        self._snap_candidate_since = 0.0
        self._snap_locked: float | None = None
        self._snap_progress = 0.0
        self._snap_timer = QTimer()
        self._snap_timer.setInterval(self._SNAP_TICK_MS)
        self._snap_timer.timeout.connect(self._on_timer(self._on_snap_tick))
        # Scale factors the preview last drew, so the release bakes that same
        # transform (a rotate leaves these at 1.0).
        self._current_scale: tuple[float, float] = (1.0, 1.0)
        # Strokes riding the drag on their own transform (see _apply_transform).
        self._native_preview: set[StrokeItem] = set()
        # Freehand ink a resize re-strokes from its fitted curve (begin_reshape).
        self._reshaping: set[StrokeItem] = set()
        # An endpoint drag: where the pointer holds the dragged end, and that
        # end's distance and direction from the anchored one when grabbed.
        self._grab_offset = QPointF()
        self._end_length = 1.0
        self._end_direction = 0.0
        # Scene units per screen pixel, refreshed whenever the geometry is.
        self._scale = 1.0
        # A move's alignment targets, gathered once when it starts, and the
        # guides showing what it lines up with right now.
        self._align_rects: list[QRectF] = []
        self._align_paper: tuple[list[align_guides.Line], list[align_guides.Line]] | None = None
        self.guides: list[align_guides.Guide] = []
        # A move in flight, drawn as one picture (see lifted_selection). None
        # until the first step of a move, and for selections it cannot carry.
        self.lifted: LiftedSelection | None = None
        self._lift_tried = False

    def _on_timer(self, slot: Callable[[], None]) -> Callable[[], None]:
        """*slot*, for a timer that can outlive the handles it belongs to.

        A page reload deletes this item with the rest of the scene while the
        tool, and so the timers, still hold it; the tick then lands on an
        object that is gone.
        """

        def fire() -> None:
            if is_deleted(self):
                self._copied_flash.stop()
                self._snap_timer.stop()
            else:
                slot()

        return fire

    def _screen_scale(self) -> float:
        """Scene units per screen pixel, from the view this overlay is shown in."""
        scene = self.scene()
        views = scene.views() if scene is not None else []
        if not views:
            return 1.0
        transform = views[0].transform()
        zoom = math.hypot(transform.m11(), transform.m12())
        return 1.0 / zoom if zoom > 1e-6 else 1.0

    def refresh_view_scale(self) -> None:
        """Re-fit the handles to a new zoom level (see the class comment)."""
        if not self._targets or self._interacting:
            return
        if abs(self._screen_scale() - self._scale) < 1e-9:
            return
        self._rebuild_geometry()
        self.update()

    def boundingRect(self) -> QRectF:
        if self._bounds.isNull():
            return QRectF()
        margin = (self._GRIP_HIT + self._ANGLE_LABEL_MARGIN) * self._scale
        rect = self._frame.adjusted(-margin, -margin, margin, margin)
        rect = rect.united(self._rotation_handle)
        if not self._pill.isNull():
            rect = rect.united(self.mapRectFromScene(self._pill))
        if self._interacting and self._mode in self._ANGLE_MODES:
            reach = (self._dial_radius() + self._ANGLE_LABEL_MARGIN) * self._scale
            center = self.mapFromScene(self._scene_pivot)
            rect = rect.united(
                QRectF(center.x() - reach, center.y() - reach, reach * 2.0, reach * 2.0)
            )
        return rect

    def _set_interacting(self, interacting: bool) -> None:
        """Start or stop being mid-drag.

        A turn in flight wears the dial, which reaches well past the frame and
        is part of the bounding rect only then — so Qt hears of the change
        before it happens. Its index files an item under the rect it last
        reported and takes it back out from under the rect it reports *now*:
        shrink unannounced and the removal misses, and once the handles are
        taken off the page the scene goes on painting them — in the fallback
        colours of an item with no scene, where nothing can grab or remove
        them.
        """
        if interacting != self._interacting:
            self.prepareGeometryChange()
            self._interacting = interacting

    def set_targets(
        self, targets: list[StrokeItem | TextBoxItem | MediaGraphicsItem]
    ) -> None:
        from ..highlight_marks import MarkItem

        self._sync_text_outline_claim(release_all=True)
        # Highlights are held and framed, never moved: they stay with their words.
        self._marks = [t for t in targets if isinstance(t, MarkItem)]
        self._targets = [t for t in targets if not isinstance(t, MarkItem)]
        self._rebuild_geometry()
        self._sync_text_outline_claim()

    def _sync_text_outline_claim(self, *, release_all: bool = False) -> None:
        """Own the outline around a lone text box, which draws one of its own.

        Claimed only while this overlay is really on screen, and given back
        whenever it isn't — hidden, re-targeted, or taken out of the scene — so
        a box left selected without an overlay still shows that it is.
        """
        # itemChange can fire while the base class is still constructing us.
        targets = getattr(self, "_targets", None)
        if not targets:
            return
        claim = (
            not release_all
            and self.isVisible()
            and self.scene() is not None
            and self._is_lone_text_box()
        )
        for target in targets:
            if not isinstance(target, TextBoxItem):
                continue
            try:
                target.set_overlay_outlined(claim)
            except RuntimeError:
                pass  # the box went away; nothing left to tell

    def itemChange(self, change: Any, value: Any) -> Any:
        if change in (
            QGraphicsItem.GraphicsItemChange.ItemVisibleHasChanged,
            QGraphicsItem.GraphicsItemChange.ItemSceneHasChanged,
        ):
            # An exception escaping a Qt override aborts the process.
            with contextlib.suppress(RuntimeError):
                self._sync_text_outline_claim()
        return super().itemChange(change, value)

    def _extract_scene_rotation(self, item: QGraphicsItem) -> float:
        t = item.sceneTransform()
        m11, m12 = t.m11(), t.m12()
        return math.degrees(math.atan2(m12, m11))

    @staticmethod
    def _target_bounds(target: QGraphicsItem) -> QRectF:
        """The rect the chrome sits on: an item's own bounds, bar one exception.

        A text box pads its boundingRect to make room for the outline it draws
        while it is being edited.  That pad is a fixed size the text width
        doesn't scale with, so hanging the handles off it made a resize miss the
        pointer by the pad and drift the anchored edge with it.  Hug the text.
        """
        if isinstance(target, TextBoxItem):
            return target.content_rect()
        return target.boundingRect()

    def _rebuild_geometry(self) -> None:
        if self._interacting:
            return

        self.prepareGeometryChange()
        marks = getattr(self, "_marks", [])
        if not self._targets and not marks:
            self.setPos(0, 0)
            self.setRotation(0)
            self.setTransformOriginPoint(0, 0)
            self._bounds = QRectF()
            self._frame = QRectF()
            self._pill = QRectF()
            self._handles = {}
            self._rotation_handle = QRectF()
            self._delete_button = QRectF()
            self._copy_button = QRectF()
            self._ask_button = QRectF()
            self.setPath(QPainterPath())
            return

        if not self._targets or (marks and len(self._targets) == 1):
            self.setPos(0, 0)
            self.setRotation(0)
            self.setTransformOriginPoint(0, 0)
            bounds = QRectF()
            for item in self._targets + marks:
                bounds = bounds.united(item.sceneBoundingRect())
            self._bounds = bounds
        elif len(self._targets) == 1:
            target = self._targets[0]
            # Match scene position and rotation perfectly
            self.setPos(target.scenePos())
            self.setRotation(self._extract_scene_rotation(target))
            self.setTransformOriginPoint(0, 0)
            self._bounds = self._target_bounds(target)
        else:
            self.setPos(0, 0)
            self.setRotation(0)
            self.setTransformOriginPoint(0, 0)
            bounds = self._targets[0].sceneBoundingRect()
            for target in self._targets[1:] + marks:
                bounds = bounds.united(target.sceneBoundingRect())
            self._bounds = bounds

        self._update_path_from_bounds()

    def _is_lone_text_box(self) -> bool:
        """A single text box, whose only meaningful resize is its wrap width."""
        return len(self._targets) == 1 and isinstance(self._targets[0], TextBoxItem)

    def _endpoint_stroke(self) -> StrokeItem | None:
        """The selection, if it is one open shape that is grabbed by its ends."""
        if len(self._targets) != 1:
            return None
        target = self._targets[0]
        if not isinstance(target, StrokeItem):
            return None
        stroke = target.stroke
        if stroke.shape not in DIRECTIONAL_SHAPES or len(stroke.points) < 2:
            return None
        first, last = stroke.points[0], stroke.points[-1]
        if math.hypot(last.x - first.x, last.y - first.y) <= 1e-6:
            return None  # no direction to swing about
        return target

    def _update_path_from_bounds(self) -> None:
        bounds = self._bounds
        self._scale = scale = self._screen_scale()
        pad = self._FRAME_PAD * scale
        frame = self._frame = bounds.adjusted(-pad, -pad, pad, pad)
        # Never so big that the grips swallow a small selection's body, which
        # would leave nothing to grab it by and move it.
        hs = min(self._GRIP_HIT * scale, frame.width() / 3.0, frame.height() / 3.0)
        hs = max(hs, self._HANDLE_SIZE * scale)

        def grip(x: float, y: float, size: float = hs) -> QRectF:
            return QRectF(x - size / 2, y - size / 2, size, size)

        cx, cy = frame.center().x(), frame.center().y()
        left, top, right, bottom = frame.left(), frame.top(), frame.right(), frame.bottom()
        self._handles = {
            "nw": grip(left, top),
            "n": grip(cx, top),
            "ne": grip(right, top),
            "e": grip(right, cy),
            "se": grip(right, bottom),
            "s": grip(cx, bottom),
            "sw": grip(left, bottom),
            "w": grip(left, cy),
        }
        if self._is_lone_text_box():
            # A text box's height is whatever its text needs, so the six handles
            # with a vertical component had nothing to resize: dragging one only
            # slid the box sideways or up. Offer the two that do something.
            self._handles = {"w": grip(left, cy), "e": grip(right, cy)}
        elif (stroke_item := self._endpoint_stroke()) is not None:
            # A single target's overlay shares its frame, so the stroke's own
            # points are already in overlay coordinates.
            points = stroke_item.stroke.points
            self._handles = {
                key: grip(points[index].x, points[index].y)
                for key, index in self._ENDPOINTS.items()
            }
        knob = self._ROTATE_KNOB * scale
        self._rotation_handle = grip(
            cx, bottom + (self._ROTATE_OFFSET + self._ROTATE_KNOB / 2) * scale, knob
        )
        if not self._targets:
            # Only highlights: nothing to scale or turn, only to delete or recolour.
            self._handles = {}
            self._rotation_handle = QRectF()
        self._place_pill()

        path = QPainterPath()
        path.addRect(frame)
        for handle_rect in self._handles.values():
            path.addRect(handle_rect)
        path.addEllipse(self._rotation_handle)
        path.addRect(self.mapRectFromScene(self._pill))
        self.setPath(path)

    def _place_pill(self) -> None:
        """Above the selection, or below its rotate knob when that is off-screen."""
        scale = self._scale
        scene = self.scene()
        ask = self._PILL_ASK if getattr(scene, "ask_about_selection", None) else 0.0
        width = (
            2 * self._PILL_INSET + 2 * self._PILL_BUTTON + self._PILL_SPLIT
            + (ask + self._PILL_INSET if ask else 0.0)
        ) * scale
        height = self._PILL_HEIGHT * scale
        frame = self.mapRectToScene(self._frame)
        knob = self.mapRectToScene(self._rotation_handle)
        gap = self._PILL_GAP * scale
        x = frame.center().x() - width / 2
        y = frame.top() - gap - height
        if scene is not None and scene.views():
            view = scene.views()[0]
            visible = view.mapToScene(view.viewport().rect()).boundingRect()
            if y < visible.top():
                y = max(frame.bottom(), knob.bottom()) + gap
            x = min(max(x, visible.left() + gap), visible.right() - gap - width)
        pill = self._pill = QRectF(x, y, width, height)
        button = self._PILL_BUTTON * scale
        inset = self._PILL_INSET * scale
        left = pill.left() + inset
        self._ask_button = QRectF()
        if ask:
            self._ask_button = QRectF(left, pill.top() + inset, ask * scale, height - 2 * inset)
            left = self._ask_button.right() + inset
        self._copy_button = QRectF(left, pill.top(), button, height)
        self._delete_button = QRectF(
            pill.right() - inset - button, pill.top(), button, height
        )

    @staticmethod
    def _screen_pen(
        color: QColor,
        width: float,
        *,
        style: Qt.PenStyle = Qt.PenStyle.SolidLine,
        cap: Qt.PenCapStyle = Qt.PenCapStyle.SquareCap,
    ) -> QPen:
        """A pen whose width is screen pixels — zoom can't fatten the chrome."""
        pen = QPen(color, width, style)
        pen.setCosmetic(True)
        pen.setCapStyle(cap)
        return pen

    def paint(
        self,
        painter: QPainter | None,
        option: QStyleOptionGraphicsItem | None,
        widget: QWidget | None = None,
    ) -> None:
        if painter is None:
            return
        outline = QColor(0, 120, 215, 220)
        handle_fill = QColor("#ffffff")
        guide = QColor(0, 120, 215, 200)
        canvas = canvas_of(self)
        if canvas is not None:
            outline = canvas.selection_outline_color
            handle_fill = canvas.selection_handle_fill_color
            guide = canvas.selection_guide_color
        accent = QColor(outline)
        accent.setAlpha(255)

        if self._interacting and self._mode in self._ANGLE_MODES:
            self._paint_rotation_dial(painter, outline, guide, handle_fill)
            return

        scale = self._scale
        frame = self._frame
        endpoints = any(key in self._ENDPOINTS for key in self._handles)
        tint = QColor(accent)
        tint.setAlphaF(self._TINT_ALPHA)
        radius = self._FRAME_RADIUS * scale
        if endpoints:
            # No brackets: a line is reshaped by its ends, and corners that
            # look grabbable but aren't would mislead. A hairline still shows
            # what is held.
            edge = QColor(accent)
            edge.setAlphaF(0.45)
            painter.setPen(self._screen_pen(edge, 1.0))
        else:
            painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(tint)
        painter.drawRoundedRect(frame, radius, radius)

        if endpoints:
            painter.setPen(self._screen_pen(accent, 1.6))
            painter.setBrush(handle_fill)
            radius = self._HANDLE_SIZE * scale / 2
            for handle_rect in self._handles.values():
                painter.drawEllipse(handle_rect.center(), radius, radius)
        else:
            self._paint_grips(painter, accent)

        if not self._interacting and not self._rotation_handle.isEmpty():
            self._paint_rotate_knob(painter, accent, handle_fill)
            painter.save()
            # The pill is laid out in the scene, upright whatever this overlay's
            # own rotation, so it is drawn there too.
            painter.setTransform(self.sceneTransform().inverted()[0], True)
            self._paint_pill(painter, accent, handle_fill)
            painter.restore()

    def _paint_grips(self, painter: QPainter, accent: QColor) -> None:
        """Bold brackets on the corners; short ticks where an edge can be pulled."""
        scale = self._scale
        frame = self._frame
        painter.setBrush(Qt.BrushStyle.NoBrush)
        corners = {
            "nw": (frame.topLeft(), 1, 1),
            "ne": (frame.topRight(), -1, 1),
            "sw": (frame.bottomLeft(), 1, -1),
            "se": (frame.bottomRight(), -1, -1),
        }
        arm = min(
            self._BRACKET_ARM * scale, frame.width() * 0.35, frame.height() * 0.35
        )
        bend = min(4.0 * scale, arm / 2)
        painter.setPen(
            self._screen_pen(accent, self._BRACKET_WIDTH, cap=Qt.PenCapStyle.RoundCap)
        )
        for key, (corner, sx, sy) in corners.items():
            if key not in self._handles:
                continue
            x, y = corner.x(), corner.y()
            bracket = QPainterPath(QPointF(x, y + sy * arm))
            bracket.lineTo(x, y + sy * bend)
            bracket.quadTo(x, y, x + sx * bend, y)
            bracket.lineTo(x + sx * arm, y)
            painter.drawPath(bracket)
        tick = QColor(accent)
        tick.setAlphaF(0.7)
        painter.setPen(
            self._screen_pen(tick, self._BRACKET_WIDTH - 0.4, cap=Qt.PenCapStyle.RoundCap)
        )
        half = min(self._EDGE_TICK * scale, frame.width() * 0.3, frame.height() * 0.3) / 2
        for key in ("n", "s", "e", "w"):
            if key not in self._handles:
                continue
            c = self._handles[key].center()
            if key in ("n", "s"):
                painter.drawLine(QPointF(c.x() - half, c.y()), QPointF(c.x() + half, c.y()))
            else:
                painter.drawLine(QPointF(c.x(), c.y() - half), QPointF(c.x(), c.y() + half))

    def _paint_shadow(self, painter: QPainter, rect: QRectF, radius: float) -> None:
        scale = self._scale
        painter.setPen(Qt.PenStyle.NoPen)
        for step, alpha in ((3.0, 10), (2.0, 12), (1.0, 16)):
            painter.setBrush(QColor(0, 0, 0, alpha))
            grow = step * scale
            painter.drawRoundedRect(
                rect.adjusted(-grow, -grow + scale, grow, grow + scale),
                radius + grow,
                radius + grow,
            )

    def _paint_rotate_knob(
        self, painter: QPainter, accent: QColor, fill: QColor
    ) -> None:
        knob = self._rotation_handle
        radius = knob.width() / 2
        self._paint_shadow(painter, knob, radius)
        painter.setPen(self._screen_pen(accent, 1.3))
        painter.setBrush(fill)
        painter.drawEllipse(knob)
        # A curl with its head, the usual "turn this" mark.
        c, r = knob.center(), radius * 0.45
        arc = QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r)
        painter.setPen(self._screen_pen(accent, 1.4, cap=Qt.PenCapStyle.RoundCap))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawArc(arc, 30 * 16, 260 * 16)
        tip = QPointF(c.x() + r * math.cos(math.radians(30)), c.y() - r * 0.5)
        head = r * 0.6
        painter.drawLine(tip, tip + QPointF(-head, -0.1 * head))
        painter.drawLine(tip, tip + QPointF(0.1 * head, -head))

    def _paint_pill(self, painter: QPainter, accent: QColor, fill: QColor) -> None:
        """The floating copy / delete pill, in scene coordinates."""
        pill = self._pill
        if pill.isNull():
            return
        scale = self._scale
        dark = fill.lightnessF() < 0.5
        radius = pill.height() / 2
        self._paint_shadow(painter, pill, radius)
        rim = QColor(255, 255, 255, 28) if dark else QColor(0, 0, 0, 20)
        painter.setPen(self._screen_pen(rim, 1.0))
        painter.setBrush(fill)
        painter.drawRoundedRect(pill, radius, radius)
        if not self._ask_button.isNull():
            ask = self._ask_button
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(accent)
            painter.drawRoundedRect(ask, ask.height() / 2, ask.height() / 2)
            font = painter.font()
            font.setPixelSize(max(1, round(12.5 * scale)))
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            painter.setPen(QColor("white"))
            painter.drawText(ask, Qt.AlignmentFlag.AlignCenter, "✦ Ask")
        mid = (self._copy_button.right() + self._delete_button.left()) / 2
        rule = pill.height() * 0.28
        painter.setPen(self._screen_pen(rim, 1.0))
        painter.drawLine(
            QPointF(mid, pill.center().y() - rule), QPointF(mid, pill.center().y() + rule)
        )

        ink = QColor("#e8e4dc") if dark else QColor("#2b2a27")
        size = 14.0 * scale
        c = self._copy_button.center()
        if self._copied_flash.isActive():
            painter.setPen(self._screen_pen(accent, 1.8, cap=Qt.PenCapStyle.RoundCap))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            tick = QPainterPath(QPointF(c.x() - 0.4 * size, c.y()))
            tick.lineTo(QPointF(c.x() - 0.1 * size, c.y() + 0.3 * size))
            tick.lineTo(QPointF(c.x() + 0.42 * size, c.y() - 0.3 * size))
            painter.drawPath(tick)
        else:
            corner = 2.0 * scale
            back = QRectF(c.x() - 0.45 * size, c.y() - 0.5 * size, 0.6 * size, 0.72 * size)
            front = back.translated(0.25 * size, 0.25 * size)
            painter.setPen(self._screen_pen(ink, 1.4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(back, corner, corner)
            # The front sheet hides the back one where they overlap.
            painter.setBrush(fill)
            painter.drawRoundedRect(front, corner, corner)

        red = QColor("#f08b75") if dark else QColor("#c4452f")
        c = self._delete_button.center()
        painter.setPen(self._screen_pen(red, 1.4, cap=Qt.PenCapStyle.RoundCap))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        lid = c.y() - 0.32 * size
        painter.drawLine(QPointF(c.x() - 0.45 * size, lid), QPointF(c.x() + 0.45 * size, lid))
        painter.drawLine(
            QPointF(c.x() - 0.15 * size, c.y() - 0.47 * size),
            QPointF(c.x() + 0.15 * size, c.y() - 0.47 * size),
        )
        can = QPainterPath(QPointF(c.x() - 0.35 * size, lid))
        can.lineTo(c.x() - 0.27 * size, c.y() + 0.48 * size)
        can.lineTo(c.x() + 0.27 * size, c.y() + 0.48 * size)
        can.lineTo(c.x() + 0.35 * size, lid)
        painter.drawPath(can)

    def _dial_radius(self) -> float:
        """In screen pixels — ``_paint_rotation_dial`` draws in that space."""
        bounds = self._start_bounds if self._interacting else self._bounds
        half_diagonal = 0.5 * math.hypot(bounds.width(), bounds.height())
        return max(52.0, min(half_diagonal / self._scale + 20.0, 190.0))

    @staticmethod
    def _on_dial(radius: float, degrees: float) -> QPointF:
        radians = math.radians(degrees)
        return QPointF(radius * math.cos(radians), radius * math.sin(radians))

    def _paint_rotation_dial(
        self, painter: QPainter, outline: QColor, guide: QColor, label_fill: QColor
    ) -> None:
        """A canvas-fixed protractor around the pivot.

        Rotating used to show a bare number floating off one corner, which said
        how far but never against what.  The dial keeps the canvas axes in
        view — where the turn started, where it is, and which axis it is about
        to latch onto — and it counter-rotates with the overlay so those axes
        stay put while the selection turns under them.

        Everything below the ``scale`` is drawn in screen pixels: the dial is a
        readout, so its ticks, rays and degree pill hold their size and legibility
        at every zoom.
        """
        radius = self._dial_radius()
        total = self.total_angle_deg()
        start = self._group_base_angle % 360.0
        accent = QColor(outline)
        accent.setAlpha(255)

        painter.save()
        painter.translate(self.mapFromScene(self._scene_pivot))
        painter.rotate(-self.rotation())
        painter.scale(self._scale, self._scale)

        track = QColor(guide)
        track.setAlpha(75)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(track, 1.0))
        painter.drawEllipse(QPointF(0.0, 0.0), radius, radius)

        # Swept sector: how far this drag has come, from the start ray.
        sweep = _wrap_180(total - start)
        if abs(sweep) > 0.05:
            fill = QColor(outline)
            fill.setAlpha(28)
            arc_r = radius * 0.46
            arc_rect = QRectF(-arc_r, -arc_r, arc_r * 2.0, arc_r * 2.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            # Qt measures counter-clockwise from 3 o'clock; scene angles run
            # clockwise (y grows downward), hence the sign flips.
            painter.drawPie(
                arc_rect, int(round(-start * 16)), int(round(-sweep * 16))
            )

        painter.setBrush(Qt.BrushStyle.NoBrush)
        for angle in self._SNAP_ANGLES:
            hot = self._snap_locked is not None and abs(
                _wrap_180(angle - self._snap_locked)
            ) < 0.05
            warm = self._snap_candidate is not None and abs(
                _wrap_180(angle - self._snap_candidate)
            ) < 0.05
            tick = QColor(accent if (hot or warm) else guide)
            tick.setAlpha(210 if hot else (200 if warm else 145))
            painter.setPen(QPen(tick, 2.2 if hot else 1.3))
            if hot:
                # Latched: run the axis clean through the pivot, so the eye can
                # check the selection against it rather than against a stub.
                painter.drawLine(
                    self._on_dial(-(radius + 9.0), angle),
                    self._on_dial(radius + 9.0, angle),
                )
            else:
                painter.drawLine(
                    self._on_dial(radius - 7.0, angle),
                    self._on_dial(radius + 6.0, angle),
                )

        # Dwell progress: an arc closing in on the axis being held.
        if self._snap_candidate is not None and self._snap_progress > 0.02:
            charge = QColor(accent)
            charge.setAlpha(210)
            painter.setPen(
                QPen(charge, 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            )
            span = 26.0 * self._snap_progress
            rect = QRectF(-radius, -radius, radius * 2.0, radius * 2.0)
            painter.drawArc(
                rect,
                int(round(-(self._snap_candidate + span) * 16)),
                int(round(span * 2 * 16)),
            )

        start_ray = QColor(guide)
        start_ray.setAlpha(110)
        painter.setPen(QPen(start_ray, 1.2, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(0.0, 0.0), self._on_dial(radius, start))

        painter.setPen(QPen(accent, 1.6))
        painter.drawLine(QPointF(0.0, 0.0), self._on_dial(radius, total))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        painter.drawEllipse(QPointF(0.0, 0.0), 2.6, 2.6)

        self._paint_angle_label(painter, total, radius, accent, label_fill)
        painter.restore()

    def _paint_angle_label(
        self,
        painter: QPainter,
        total: float,
        radius: float,
        accent: QColor,
        label_fill: QColor,
    ) -> None:
        locked = self._snap_locked is not None
        text = f"{total:.0f}°" if locked else f"{total:.1f}°"
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(text) + 16.0
        height = metrics.height() + 8.0
        anchor = self._on_dial(radius + 6.0 + height * 0.5, total)
        pill = QRectF(
            anchor.x() - width * 0.5, anchor.y() - height * 0.5, width, height
        )
        painter.setPen(Qt.PenStyle.NoPen)
        if locked:
            painter.setBrush(accent)
        else:
            backdrop = QColor(label_fill)
            backdrop.setAlpha(232)
            painter.setBrush(backdrop)
        painter.drawRoundedRect(pill, height * 0.5, height * 0.5)
        if not locked:
            border = QColor(accent)
            border.setAlpha(90)
            painter.setPen(QPen(border, 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(pill, height * 0.5, height * 0.5)
        text_color = QColor("#ffffff") if locked else accent
        painter.setPen(QPen(text_color))
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)

    def _snapshot_points(
        self, item: StrokeItem | TextBoxItem | MediaGraphicsItem, *, points: bool
    ) -> dict[str, Any]:
        """Snapshot item data in SCENE coordinates.

        *points* maps every stroke point into the scene, which is O(ink) and
        only worth paying for the modes that deform the ink; a move needs
        nothing but the item's position.
        """
        data: dict[str, Any] = {
            "scene_transform": item.sceneTransform(),
            "scene_pos": item.scenePos(),
            "pos": item.pos(),
        }
        if isinstance(item, StrokeItem):
            data["rotation"] = float(item.stroke.rotation)
            if points:
                data["points_scene"] = [
                    item.mapToScene(QPointF(p.x, p.y)) for p in item.stroke.points
                ]
        elif isinstance(item, TextBoxItem):
            data["width"] = item.text_box.width
            data["height"] = item.text_box.height
            data["rotation"] = item.text_box.rotation
        elif isinstance(item, MediaGraphicsItem):
            data["width"] = item.media_item.width
            data["height"] = item.media_item.height
            data["rotation"] = item.media_item.rotation
        return data

    def _clamp_targets_to_scene_bounds(self) -> None:
        canvas = canvas_of(self)
        if canvas is not None:
            canvas.clamp_selection_items_to_page_bounds(list(self._targets))

    def _starting_angle(self) -> float:
        """The angle the readout counts on from.

        Every item carries the turn already applied to it, so a second rotation
        continues the first: turn a line upright and it keeps reading 90°
        instead of dropping back to 0° the moment the handle is grabbed again.
        A mixed selection has no shared answer, so it starts from the overlay.
        """
        rotations = [data.get("rotation") for _, data in self._start_data]
        if rotations and all(value is not None for value in rotations):
            first = float(rotations[0])
            if all(abs(_wrap_180(float(v) - first)) < 0.05 for v in rotations):
                return first % 360.0
        return self.rotation() % 360.0

    def start_interaction(  # noqa: C901
        self, scene_pos: QPointF, *, grab_handles: bool = True, grab_body: bool = True
    ) -> bool:
        """Begin the drag *scene_pos* grabs.

        *grab_handles* False takes only the body: the press that selects
        something was aimed at the item, not at handles it could not yet see.
        *grab_body* False takes only the handles: a Shift/Ctrl press inside the
        frame is adding to or taking from the selection, not moving it.
        """
        pos = self.mapFromScene(scene_pos)
        self._set_interacting(False)  # a drag that never saw its release
        self._mode = None
        if not grab_handles:
            if not self._frame.contains(pos):
                return False
            self._mode = "move"
        elif self._delete_button.contains(scene_pos):
            canvas = canvas_of(self)
            if canvas is not None:
                canvas.delete_selected_items(list(self._targets) + getattr(self, "_marks", []))
            self._targets = []
            self._marks = []
            self.hide()
            self._mode = "delete"
            return True
        elif self._ask_button.contains(scene_pos):
            ask = getattr(self.scene(), "ask_about_selection", None)
            if callable(ask):
                ask()
            self._mode = "ask"
            return True
        elif self._copy_button.contains(scene_pos):
            canvas = canvas_of(self)
            if canvas is not None:
                canvas.copy_selected_items()
            self._copied_flash.start()
            self.update()
            self._mode = "copy"
            return True
        if self._mode is None:
            for key, rect in self._handles.items():
                if rect.contains(pos):
                    self._mode = key
                    break
        if self._mode is None and self._rotation_handle.contains(pos):
            self._mode = "rotate"
        if self._mode is None and grab_body and self._targets and self._frame.contains(pos):
            self._mode = "move"
        if self._mode is None:
            return False

        self._start_pos = pos
        ref = self._start_bounds = QRectF(self._bounds)

        # Set pivot to the opposite handle for directional resizing
        if self._mode == "nw":
            self._pivot = ref.bottomRight()
        elif self._mode == "n":
            self._pivot = QPointF(ref.center().x(), ref.bottom())
        elif self._mode == "ne":
            self._pivot = ref.bottomLeft()
        elif self._mode == "e":
            self._pivot = QPointF(ref.left(), ref.center().y())
        elif self._mode == "se":
            self._pivot = ref.topLeft()
        elif self._mode == "s":
            self._pivot = QPointF(ref.center().x(), ref.top())
        elif self._mode == "sw":
            self._pivot = ref.topRight()
        elif self._mode == "w":
            self._pivot = QPointF(ref.right(), ref.center().y())
        elif self._mode in self._ENDPOINTS:
            points = self._targets[0].stroke.points
            anchor = points[-1] if self._ENDPOINTS[self._mode] == 0 else points[0]
            self._pivot = QPointF(anchor.x, anchor.y)
        else:
            self._pivot = ref.center()
        self._local_pivot = QPointF(self._pivot)

        # CAPTURE START STATE
        self._start_overlay_scene_transform = self.sceneTransform()
        self._overlay_start_pos = self.pos()
        self._overlay_start_rotation = self.rotation()

        # A drag that never saw its release (overlay torn down mid-gesture) left
        # its targets uncached; nothing else clears that, so do it here.
        for item, _data in self._start_data:
            if isinstance(item, (StrokeItem, TextBoxItem)):
                item.end_transform_preview()

        self._before = self._capture_geometry()
        want_points = self._mode != "move"
        self._current_scale = (1.0, 1.0)
        self._native_preview = set()
        self._reshaping = set()
        if want_points:
            targets = set(self._targets)
            for item in self._targets:
                if isinstance(item, TextBoxItem):
                    # Same reason as strokes below — plus it suppresses the
                    # per-frame model sync behind setTextWidth, whose page clamp
                    # walked the box out from under the pointer near an edge.
                    item.begin_transform_preview()
                    continue
                if not isinstance(item, StrokeItem):
                    continue
                # Rotate and scale both change every stroke's transform or
                # geometry per frame, which the device cache cannot absorb.
                item.begin_transform_preview()
                # Only a rotation can ride the item's transform.  A scale would
                # take the ink's *width* with it and then pop back on release,
                # since base_width is deliberately left alone when a stroke is
                # resized — so a resize re-strokes the ink per frame instead.
                # Ink attached to a selected image is excluded either way: it
                # follows that item's own size, not a transform.
                parent = parent_item(item)
                if self._mode == "rotate" and (
                    parent is None or parent not in targets
                ):
                    self._native_preview.add(item)
                elif self._mode != "rotate" and item.begin_reshape():
                    self._reshaping.add(item)
        # After the loop: ink that reshapes never needs its points in the scene.
        self._start_data = [
            (item, self._snapshot_points(
                item, points=want_points and item not in self._reshaping
            ))
            for item in self._targets
        ]
        self._start_scene_pos = scene_pos
        self._group_base_angle = self._starting_angle()
        self._clear_snap_state()
        self._raw_angle = 0.0
        self._scene_pivot = self.mapToScene(self._pivot)
        self._turn_from = scene_pos
        self._current_angle = 0.0
        if self._mode in self._ENDPOINTS:
            self._start_endpoint_drag(scene_pos)
        self._gather_align_targets()
        self._set_interacting(True)
        self._lift_tried = False
        _bypass_render_buffer(self.scene(), "selection-drag", True)
        return True

    def _lift(self) -> None:
        """Carry the selection as a picture for the rest of this move or turn."""
        self._lift_tried = True
        scene = self.scene()
        views = scene.views() if scene is not None else []
        if not views or not hasattr(views[0], "begin_render_bypass"):
            return
        targets = set(self._targets)
        roots: list[QGraphicsItem] = []
        for item in self._targets:
            # A media card renders itself on demand (PDF pages at the zoom it is
            # seen at), and a box's child could be anything: both keep the live
            # path rather than be painted somewhere they do not expect.
            if isinstance(item, MediaGraphicsItem):
                return
            if any(not isinstance(child, StrokeItem) for child in item.childItems()):
                return
            parent = parent_item(item)
            if parent is None or parent not in targets:
                roots.append(item)
        # A turn keeps its dial live, so the overlay is not in the picture.
        if self._mode == "rotate":
            self.lifted = LiftedSelection.lift(views[0], roots, live=[self])
        else:
            self.lifted = LiftedSelection.lift(views[0], [*roots, self])
        if self.lifted is not None:
            _bypass_render_buffer(scene, "selection-drag", False)

    def _drop_lifted(self) -> None:
        lifted, self.lifted = self.lifted, None
        if lifted is not None:
            lifted.drop()

    # ── Alignment guides ─────────────────────────────────────────────

    # Freehand writing has ragged edges and there is a lot of it: offered as
    # targets, every stroke on the page would tug at the drag. Things with
    # edges someone placed on purpose are what a selection lines up with.
    @staticmethod
    def _is_align_target(item: QGraphicsItem) -> bool:
        if isinstance(item, (TextBoxItem, MediaGraphicsItem)):
            return True
        return isinstance(item, StrokeItem) and item.stroke.shape is not None

    def _gather_align_targets(self) -> None:
        self._align_rects = []
        self._align_paper = None
        self.guides = []
        scene = self.scene()
        canvas = canvas_of(self)
        if (
            self._mode != "move"
            or scene is None
            or canvas is None
            or not scene.views()
            or not get_pref("alignment_guides")
        ):
            return
        view = scene.views()[0]
        visible = view.mapToScene(view.viewport().rect()).boundingRect()
        selected = set(self._targets)
        for item in scene.items(visible):
            if not item.isVisible() or not self._is_align_target(item):
                continue
            parent = parent_item(item)
            if item in selected or (parent is not None and parent in selected):
                continue
            self._align_rects.append(
                item.mapRectToScene(self._target_bounds(item))
            )
        start_rect = self._start_overlay_scene_transform.mapRect(self._start_bounds)
        self._align_paper = align_guides.paper_lines(
            canvas.current_page, start_rect, visible
        )

    def _align(self, rect: QRectF) -> QPointF:
        """The nudge that lines *rect* up, remembering the guides to draw."""
        if self._align_paper is None:
            return QPointF()
        shift, self.guides = align_guides.snap_rect(
            rect,
            self._align_rects,
            self._align_paper,
            align_guides.SNAP_PX * self._scale,
        )
        return shift

    def _start_endpoint_drag(self, scene_pos: QPointF) -> None:
        """Measure the end being dragged from the end that stays.

        The dial and the axis latch read the shape's own direction, anchor to
        grabbed end, so resting it near level latches it level — not the turn
        since it was drawn, which is what the rotate handle reads.
        """
        stroke_item = self._targets[0]
        tip = stroke_item.stroke.points[self._ENDPOINTS[self._mode]]
        end = stroke_item.mapToScene(QPointF(tip.x, tip.y))
        anchor = self._scene_pivot
        # Kept so the end does not jump onto the pointer when the grab was a
        # few pixels off its centre.
        self._grab_offset = end - scene_pos
        self._end_length = math.hypot(end.x() - anchor.x(), end.y() - anchor.y())
        self._end_direction = math.atan2(end.y() - anchor.y(), end.x() - anchor.x())
        self._group_base_angle = math.degrees(self._end_direction) % 360.0

    # ── Rotation snapping ────────────────────────────────────────────

    def total_angle_deg(self) -> float:
        """Where the selection points now, in canvas degrees [0, 360)."""
        return (self._group_base_angle + math.degrees(self._current_angle)) % 360.0

    def _delta_for_total(self, total_deg: float) -> float:
        """Turn (radians) that lands on *total_deg*, taking the short way there."""
        delta = total_deg - self._group_base_angle
        raw = math.degrees(self._raw_angle)
        return math.radians(raw + _wrap_180(delta - raw))

    def _nearest_snap_angle(self, total_deg: float) -> tuple[float, float]:
        best = min(
            self._SNAP_ANGLES, key=lambda a: abs(_wrap_180(total_deg - a))
        )
        return best, abs(_wrap_180(total_deg - best))

    def _clear_snap_state(self) -> None:
        self._snap_timer.stop()
        self._snap_candidate = None
        self._snap_locked = None
        self._snap_progress = 0.0

    def _resolve_rotation(self, raw_angle: float, shift: bool = False) -> float:
        """Map the pointer's raw turn to the one the selection actually takes."""
        total = (self._group_base_angle + math.degrees(raw_angle)) % 360.0

        if shift:
            self._snap_timer.stop()
            self._snap_candidate = None
            self._snap_locked = None
            self._snap_progress = 0.0
            stepped = round(total / self._SHIFT_STEP_DEG) * self._SHIFT_STEP_DEG
            return self._delta_for_total(stepped)

        locked = self._snap_locked
        if locked is not None:
            if abs(_wrap_180(total - locked)) <= self._SNAP_RELEASE_DEG:
                return self._delta_for_total(locked)
            self._snap_locked = None

        target, distance = self._nearest_snap_angle(total)
        if distance > self._SNAP_TOLERANCE_DEG:
            self._snap_timer.stop()
            self._snap_candidate = None
            self._snap_progress = 0.0
            return raw_angle

        if self._snap_candidate != target:
            self._snap_candidate = target
            self._snap_candidate_since = time.monotonic()
            self._snap_progress = 0.0
            # The pointer can now sit perfectly still, so the countdown cannot
            # be driven by pointer events: it needs its own clock.
            self._snap_timer.start()
        return raw_angle

    def _on_snap_tick(self) -> None:
        """Advance the dwell countdown while the pointer rests on an axis."""
        if not self._interacting or self._mode not in self._ANGLE_MODES:
            self._clear_snap_state()
            return
        target = self._snap_candidate
        if target is None:
            self._snap_timer.stop()
            return
        elapsed = (time.monotonic() - self._snap_candidate_since) * 1000.0
        progress = max(0.0, min(elapsed / self._SNAP_DWELL_MS, 1.0))
        try:
            if progress < 1.0:
                self._snap_progress = progress
                self.update()
                return
            self._snap_timer.stop()
            self._snap_locked = target
            self._snap_candidate = None
            self._snap_progress = 1.0
            self._current_angle = self._delta_for_total(target)
            self._apply_transform(*self._current_scale)
        except RuntimeError:
            # The overlay went away mid-countdown; an escaping exception in a
            # Qt slot takes the whole app down.
            self._snap_timer.stop()

    def update_interaction(
        self, scene_pos: QPointF, modifiers: KeyboardModifiers | None = None
    ) -> None:
        if not self._interacting or self._mode is None:
            return
        shift = bool(
            modifiers is not None and modifiers & Qt.KeyboardModifier.ShiftModifier
        )

        # Map current mouse to the original overlay coordinate system for stable interaction
        s2o_start, ok = self._start_overlay_scene_transform.inverted()
        if not ok:
            return
        local_pos_at_start = s2o_start.map(scene_pos)

        if self._mode == "move":
            dx = scene_pos.x() - self._start_scene_pos.x()
            dy = scene_pos.y() - self._start_scene_pos.y()

            canvas = canvas_of(self)
            if canvas is not None:
                scene_group_rect = self._start_overlay_scene_transform.mapRect(
                    self._start_bounds
                )
                scene_group_rect.translate(dx, dy)
                aligned = self._align(scene_group_rect)
                dx += aligned.x()
                dy += aligned.y()
                scene_group_rect.translate(aligned)
                nudge = canvas.page_bounds_correction(scene_group_rect)
                dx += nudge.x()
                dy += nudge.y()

            if not self._lift_tried and (dx or dy):
                self._lift()
            if self.lifted is not None:
                # Moving an item reports its old area to the scene even while it
                # is transparent, so a lifted selection stays put until release.
                self.lifted.offset = QPointF(dx, dy)
                return
            self._place_moved(dx, dy)
            return

        if self._mode == "rotate":
            self._raw_angle += self._turn_swept_to(scene_pos)
            self._current_angle = self._resolve_rotation(self._raw_angle, shift)
            if not self._lift_tried:
                self._lift()
            if self.lifted is not None:
                self.lifted.turn = self._build_total_transform() or QTransform()
                return
            self._apply_transform()
            return

        if self._mode in self._ENDPOINTS:
            self._drag_endpoint(scene_pos, shift)
            return

        sx, sy = self._scale_factors(local_pos_at_start)
        self._current_scale = (sx, sy)
        self._apply_transform(scale_x=sx, scale_y=sy)

    def _turn_swept_to(self, scene_pos: QPointF) -> float:
        """The turn (radians) the pointer's step to *scene_pos* makes.

        Read off the pointer's bearing from the pivot, a pixel of travel beside
        the pivot is a quarter turn and one across it is half: a drag that cut
        through the middle spun the selection. So the lever is never taken as
        shorter than ``_ROTATE_MIN_LEVER`` — out past that the selection
        follows the pointer exactly, inside it the turn slows instead of
        whipping round.
        """
        pivot = self._scene_pivot
        was, self._turn_from = self._turn_from, scene_pos
        ax, ay = was.x() - pivot.x(), was.y() - pivot.y()
        bx, by = scene_pos.x() - pivot.x(), scene_pos.y() - pivot.y()
        swept = math.radians(
            _wrap_180(math.degrees(math.atan2(by, bx) - math.atan2(ay, ax)))
        )
        lever = min(math.hypot(ax, ay), math.hypot(bx, by))
        floor = self._ROTATE_MIN_LEVER * self._scale
        return swept * lever / floor if lever < floor else swept

    def _place_moved(self, dx: float, dy: float) -> None:
        # A move is a rigid translation, so it is expressed purely as item
        # positions: no ink is rebuilt and no model is touched while the
        # drag runs.  Models catch up once, in _bake_move_offsets().
        selected_set = set(self._targets)
        for item, data in self._start_data:
            parent = parent_item(item)
            if parent is not None and parent in selected_set:
                continue

            new_scene_pos = QPointF(
                data["scene_pos"].x() + dx, data["scene_pos"].y() + dy
            )
            if parent is not None:
                item.setPos(parent.mapFromScene(new_scene_pos))
            else:
                item.setPos(new_scene_pos)

        # Move overlay itself
        self.setPos(
            QPointF(self._overlay_start_pos.x() + dx, self._overlay_start_pos.y() + dy)
        )

    def _drag_endpoint(self, scene_pos: QPointF, shift: bool) -> None:
        """Swing and stretch the shape about its anchored end.

        Moving one end of a line is a turn plus a uniform scale about the
        other, so it rides the same transform as a rotate and holds for any
        open shape: a curve keeps its bend, an arrow its head.
        """
        anchor = self._scene_pivot
        end = scene_pos + self._grab_offset
        dx, dy = end.x() - anchor.x(), end.y() - anchor.y()
        # Dragged onto its anchor a shape would collapse to a point whose two
        # handles sit on top of each other, past grabbing apart again.
        floor = min(2.0 * self._HANDLE_SIZE * self._scale, self._end_length)
        length = max(math.hypot(dx, dy), floor)
        self._raw_angle = math.atan2(dy, dx) - self._end_direction
        self._current_angle = self._resolve_rotation(self._raw_angle, shift)
        scale = length / self._end_length
        self._current_scale = (scale, scale)
        self._apply_transform(scale, scale)

    def _bake_move_offsets(self) -> None:
        """Fold a finished move back into the stroke models.

        Stroke points are stored in item coordinates, and the rest of the app
        (clamping, saving, hit-testing) assumes a stroke item sits at the
        origin — so the offset the drag put on the item is moved onto the
        points here, once, instead of on every frame.
        """
        for item, data in self._start_data:
            if not isinstance(item, StrokeItem):
                continue
            offset = item.pos() - data["pos"]
            if offset.isNull():
                continue
            item.setPos(data["pos"])
            item.translate_by(
                offset.x(), offset.y(), pos_compensates=self._cache_survives(offset)
            )

    def _cache_survives(self, offset: QPointF) -> bool:
        """Whether a stroke's device cache is still exact after moving by *offset*.

        Qt places a cached item on whole logical pixels, so a move by a whole
        number of them (any pointer drag that no guide or edge nudged) lands the
        cached pixels exactly where a fresh render would put them.
        """
        scene = self.scene()
        views = scene.views() if scene is not None else []
        if not views:
            return False
        t = views[0].transform()
        if t.type().value > QTransform.TransformationType.TxScale.value:
            return False
        dx, dy = offset.x() * t.m11(), offset.y() * t.m22()
        return abs(dx - round(dx)) < 1e-6 and abs(dy - round(dy)) < 1e-6

    def _bake_rotation(self) -> None:
        """Record the turn on the models a stroke's points don't carry.

        A rotated stroke has its rotation baked into its points, so its item
        transform stays identity and nothing on it remembers which way up it
        is — unless the total is written down.
        """
        delta = math.degrees(self._current_angle)
        for item, data in self._start_data:
            if isinstance(item, StrokeItem):
                start = float(data.get("rotation", 0.0))
                item.stroke.rotation = round((start + delta) % 360.0, 6)

    def _bake_stroke_geometry(self) -> None:
        """Flatten a stroke transform preview into its points — one rebuild each.

        During the drag each stroke rode on its own item transform; here that is
        reset to the identity baseline the rest of the app assumes and the turn
        (and any growth) is folded into the points, so exactly one path rebuild
        happens per stroke instead of one per frame.
        """
        for item in self._reshaping:
            item.end_reshape()
        total_t = self._build_total_transform(*self._current_scale)
        if total_t is None:
            return
        for item, data in self._start_data:
            if item not in self._native_preview or "points_scene" not in data:
                continue
            item.setRotation(0.0)
            item.setTransform(QTransform())
            item.setPos(data["pos"])
            start = data["scene_transform"]
            local = start * total_t * start.inverted()[0]
            if _is_rigid(local):
                item.turn_by(local)
            else:
                item.replace_points([total_t.map(p) for p in data["points_scene"]])

    def interaction_mode(self) -> str | None:
        """Which drag is in flight — "move", "rotate", a handle key, or None."""
        return self._mode if self._interacting else None

    def abort_interaction(self) -> None:
        """Drop the drag in flight, putting everything back where it started.

        Only a move can be abandoned, and a move is nothing but item positions
        — no model has been touched and no ink rebuilt, so there is nothing to
        undo either. The caller is a selection dragged out of this canvas
        altogether: the page it is leaving must not also record a move.
        """
        if not self._interacting:
            return
        _bypass_render_buffer(self.scene(), "selection-drag", False)
        for item, data in self._start_data:
            item.setPos(data["pos"])
        self.setPos(self._overlay_start_pos)
        self._drop_lifted()
        for item, data in self._start_data:
            if isinstance(item, (StrokeItem, TextBoxItem)):
                item.end_transform_preview()
        self.setPos(self._overlay_start_pos)
        self.setRotation(self._overlay_start_rotation)
        self._set_interacting(False)
        self._mode = None
        self._start_data = []
        self._native_preview = set()
        self._reshaping = set()
        self._current_scale = (1.0, 1.0)
        self._clear_snap_state()
        self._align_paper = None
        self.guides = []
        self._rebuild_geometry()

    def end_interaction(self) -> None:
        was = self._mode
        self._set_interacting(False)
        _bypass_render_buffer(self.scene(), "selection-drag", False)
        if was == "move":
            if self.lifted is not None:
                offset = self.lifted.offset
                self._place_moved(offset.x(), offset.y())
            self._bake_move_offsets()
            self._drop_lifted()
        elif was is not None and was not in self._BUTTON_MODES:
            if self.lifted is not None:
                self._apply_transform()  # the turn so far rode the picture only
            self._bake_stroke_geometry()
            if was in self._ANGLE_MODES:
                self._bake_rotation()
            self._drop_lifted()
        # Before the clamp, so its sync_to_model() isn't suppressed as a preview.
        for item, _data in self._start_data:
            if isinstance(item, TextBoxItem):
                item.end_transform_preview()
        self._clamp_targets_to_scene_bounds()  # also syncs text/media to model
        # After the geometry is final, so the size guard sees the rect it will
        # actually have to cache.
        for item, _data in self._start_data:
            if isinstance(item, StrokeItem):
                item.end_transform_preview()
        self._push_transform_command(was)
        self._mode = None
        self._start_data = []
        self._native_preview = set()
        self._reshaping = set()
        self._current_scale = (1.0, 1.0)
        self._clear_snap_state()
        self._align_paper = None
        self.guides = []
        self._rebuild_geometry()

    # ── Undo for drags ───────────────────────────────────────────────

    _MODE_VERBS = {
        "move": "Move",
        "rotate": "Rotate",
        **dict.fromkeys(_ENDPOINTS, "Reshape"),
    }

    @staticmethod
    def _geometry_state(item: Any) -> tuple[str, Any, dict[str, Any]] | None:
        """The model fields a drag can disturb, as plain values.

        Points are copied rather than referenced: they are mutable and the drag
        edits them in place, so a live reference would record the *result* as
        the "before" and undo to nothing.
        """
        if isinstance(item, StrokeItem):
            return (
                STROKE,
                item.stroke,
                {
                    # Not dataclasses.replace: ~5x slower, and a big selection
                    # copies tens of thousands of points at each end of a drag.
                    "points": [
                        Point(p.x, p.y, p.pressure, p.timestamp)
                        for p in item.stroke.points
                    ],
                    "rotation": float(item.stroke.rotation),
                },
            )
        if isinstance(item, TextBoxItem):
            model = item.text_box
        elif isinstance(item, MediaGraphicsItem):
            model = item.media_item
        else:
            return None
        state = {
            "x": model.x,
            "y": model.y,
            "width": model.width,
            "height": model.height,
            "rotation": model.rotation,
        }
        if isinstance(item, TextBoxItem):
            # Resizing a box turns auto-width off; undoing that resize has to
            # turn it back on, or the restored width stops tracking the text.
            state["auto_width"] = model.auto_width
            return (TEXT, model, state)
        return (MEDIA, model, state)

    def _capture_geometry(self) -> list[tuple[str, Any, dict[str, Any]]]:
        states = [self._geometry_state(item) for item in self._targets]
        return [state for state in states if state is not None]

    def _push_transform_command(self, mode: str | None) -> None:
        """Bank a finished drag as one history step, if it changed anything."""
        canvas = canvas_of(self)
        if (
            canvas is None
            or canvas.current_page is None
            or mode is None
            or mode in self._BUTTON_MODES
            or not self._before
        ):
            self._before = []
            return
        patches = [
            Patch(kind, model, before, after)
            for (kind, model, before), (_, _, after) in zip(
                self._before, self._capture_geometry()
            )
            if before != after
        ]
        self._before = []
        if not patches:
            return  # a click that grabbed a handle but never moved it
        verb = self._MODE_VERBS.get(mode, "Resize")
        canvas.push_command(
            ChangeItems(patches, text=f"{verb} {_count_label(len(patches))}")
        )

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent | None) -> None:
        if event is None:
            return
        if not self.start_interaction(event.scenePos()):
            event.ignore()
            return
        event.accept()

    def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent | None) -> None:
        if event is None:
            return
        self.update_interaction(event.scenePos(), event.modifiers())
        event.accept()

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent | None) -> None:
        self.end_interaction()
        if event is not None:
            event.accept()

    def _scale_factors(self, local_pos: QPointF) -> tuple[float, float]:
        """How far the drag has stretched the selection, per axis.

        Measured from where the pointer *grabbed* rather than from the handle's
        centre, so the size never snaps on the first frame: a grip taken a few
        pixels off-centre used to jump the edge to the pointer, and the handles
        beside a text box deliberately sit clear of the glyphs, which under the
        old absolute form would have jumped the width by that whole gap.
        """
        start = self._start_bounds
        px, py = self._local_pivot.x(), self._local_pivot.y()
        dx = local_pos.x() - self._start_pos.x()
        dy = local_pos.y() - self._start_pos.y()
        if self._mode in {"nw", "ne", "sw", "se"}:
            # The corner slides along its diagonal to the point nearest the
            # pointer. Taking whichever axis moved more instead flipped from
            # growing to shrinking where one axis grew as the other shrank.
            cx = (start.right() if "e" in self._mode else start.left()) - px
            cy = (start.bottom() if "s" in self._mode else start.top()) - py
            reach = cx * cx + cy * cy
            if reach < 1e-12:
                return (1.0, 1.0)
            scale = max(0.1, 1.0 + (dx * cx + dy * cy) / reach)
            return (scale, scale)
        sx = 1.0
        sy = 1.0
        if "e" in (self._mode or ""):
            denom = start.right() - px
            if abs(denom) > 1e-6:
                sx = (denom + dx) / denom
        elif "w" in (self._mode or ""):
            denom = start.left() - px
            if abs(denom) > 1e-6:
                sx = (denom + dx) / denom

        if "s" in (self._mode or ""):
            denom = start.bottom() - py
            if abs(denom) > 1e-6:
                sy = (denom + dy) / denom
        elif "n" in (self._mode or ""):
            denom = start.top() - py
            if abs(denom) > 1e-6:
                sy = (denom + dy) / denom

        return (max(0.1, sx), max(0.1, sy))

    def _build_total_transform(
        self, scale_x: float = 1.0, scale_y: float = 1.0
    ) -> QTransform | None:
        """Scene_At_Start -> Scene_At_Current for the live angle/scale."""
        o2s_start = self._start_overlay_scene_transform
        s2o_start, ok = o2s_start.inverted()
        if not ok:
            return None
        # Interaction happens relative to pivot in original overlay space.
        it = QTransform()
        it.translate(self._local_pivot.x(), self._local_pivot.y())
        it.rotate(math.degrees(self._current_angle))
        it.scale(scale_x, scale_y)
        it.translate(-self._local_pivot.x(), -self._local_pivot.y())
        return s2o_start * it * o2s_start

    @staticmethod
    def _apply_native_transform(
        item: Any, data: dict[str, Any], total_t: QTransform, parent: Any
    ) -> None:
        """Ride the drag on the item's own transform, with no geometry rebuild.

        ``M`` maps item-local -> Scene_At_Start, so ``M * total_t`` maps
        item-local -> Scene_At_Current; dividing the parent back out leaves the
        item->parent transform Qt wants.  Qt builds that as ``transform()``
        followed by the position, so the linear part and the translation are set
        separately — and ``setRotation`` is zeroed because it would compose on
        top of the matrix rather than being described by it.
        """
        local = data["scene_transform"] * total_t
        if parent is not None:
            p_inv, ok = parent.sceneTransform().inverted()
            if not ok:
                return
            local = local * p_inv
        item.setRotation(0.0)
        item.setTransform(
            QTransform(local.m11(), local.m12(), local.m21(), local.m22(), 0.0, 0.0)
        )
        item.setPos(QPointF(local.dx(), local.dy()))

    def _apply_transform(  # noqa: C901
        self, scale_x: float = 1.0, scale_y: float = 1.0
    ) -> None:
        total_t = self._build_total_transform(scale_x, scale_y)
        if total_t is None:
            return

        selected_set = set(self._targets)
        for item, data in self._start_data:
            parent = parent_item(item)
            # Inherited transformations (Move, Rotate) handle children automatically.
            # Non-inherited transformations (Scale via width/height) require manual update of children
            # to maintain their relative scene-space positions and sizes.
            if parent is not None and parent in selected_set:
                if scale_x == 1.0 and scale_y == 1.0:
                    continue

            if isinstance(item, StrokeItem):
                if item in self._native_preview:
                    # Rotate and scale are both affine, so preview them with the
                    # item's own transform (paint-time, no path rebuild) exactly
                    # as text/media do below; the ink is folded back into points
                    # once on release, in _bake_stroke_geometry.
                    self._apply_native_transform(item, data, total_t, parent)
                elif item in self._reshaping:
                    to_local, _ = item.sceneTransform().inverted()
                    item.reshape(data["scene_transform"] * total_t * to_local)
                else:
                    item.replace_points([total_t.map(p) for p in data["points_scene"]])
            elif isinstance(item, (TextBoxItem, MediaGraphicsItem)):
                # M maps Item_Local -> Scene_At_Start
                # M_prime = M * total_t maps Item_Local -> Scene_At_Current
                M = data["scene_transform"]
                M_prime = M * total_t

                # New scene position is M_prime mapping item local (0,0)
                new_scene_pos = M_prime.map(QPointF(0, 0))
                if parent:
                    item.setPos(parent.mapFromScene(new_scene_pos))
                else:
                    item.setPos(new_scene_pos)

                # New scene rotation
                m11, m12 = M_prime.m11(), M_prime.m12()
                new_scene_rot = math.degrees(math.atan2(m12, m11))

                if parent:
                    parent_rot = self._extract_scene_rotation(parent)
                    item.setRotation(new_scene_rot - parent_rot)
                else:
                    item.setRotation(new_scene_rot)

                # Special handling for internal item dimensions
                if len(self._targets) == 1:
                    if isinstance(item, TextBoxItem):
                        if self._mode != "rotate":
                            # A width the user dragged out is theirs to keep;
                            # stop growing the box to fit what's typed.
                            item.text_box.auto_width = False
                        item.setTextWidth(max(40.0, data["width"] * scale_x))
                    elif isinstance(item, MediaGraphicsItem):
                        item.set_display_size(
                            max(48.0, data["width"] * scale_x),
                            max(48.0, data["height"] * scale_y),
                        )

        # Update overlay visual state
        self.prepareGeometryChange()
        if len(self._targets) == 1:
            target = self._targets[0]
            # Match target exactly to avoid jitter/rubber-banding
            self.setPos(target.scenePos())
            self.setRotation(self._extract_scene_rotation(target))
            self._bounds = self._target_bounds(target)
            self._update_path_from_bounds()
        elif self._mode == "rotate":
            # Group rotation: rotate around pivot
            self.setTransformOriginPoint(self._local_pivot)
            self.setRotation(
                self._overlay_start_rotation + math.degrees(self._current_angle)
            )
            self.setPos(self._overlay_start_pos)
            self._bounds = self._start_bounds
            self._update_path_from_bounds()
        else:
            # Group scaling: keep fixed rotation/pos, update local bounds rect relative to pivot
            px, py = self._local_pivot.x(), self._local_pivot.y()
            start = self._start_bounds
            new_left = px + (start.left() - px) * scale_x
            new_right = px + (start.right() - px) * scale_x
            new_top = py + (start.top() - py) * scale_y
            new_bottom = py + (start.bottom() - py) * scale_y
            self._bounds = QRectF(
                QPointF(new_left, new_top), QPointF(new_right, new_bottom)
            ).normalized()
            self.setRotation(self._overlay_start_rotation)
            self.setPos(self._overlay_start_pos)
            self._update_path_from_bounds()
