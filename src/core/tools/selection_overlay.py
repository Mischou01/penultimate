"""The box and handles around a selection: move, scale, rotate, delete."""

from __future__ import annotations

import contextlib
import math
import time
from dataclasses import replace
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QTransform
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsSceneMouseEvent,
    QStyleOptionGraphicsItem,
    QWidget,
)

from ..canvas_of import canvas_of
from ..media_item_graphics import MediaGraphicsItem
from ..shape_recognition import DIRECTIONAL_SHAPES
from ..stroke_item import StrokeItem
from ..text_box_item import TextBoxItem
from ..undo import MEDIA, STROKE, TEXT, ChangeItems, Patch
from .base import KeyboardModifiers, _bypass_render_buffer, _count_label, _wrap_180


class SelectionOverlayItem(QGraphicsPathItem):
    # Chrome, not content: every constant below is in SCREEN pixels and is
    # multiplied by ``_scale`` (scene units per pixel) before it reaches the
    # scene, so a handle stays the same size to the eye — and the same size to
    # the finger — at 40% as at 400%.  Scaling with the canvas instead left the
    # grips as specks when zoomed out and as slabs covering the ink when in.
    _HANDLE_SIZE = 10.0
    # Clearance between a text box's outline and its two width handles.
    _TEXT_HANDLE_GAP = 3.0
    _ROTATE_OFFSET = 26.0
    _DELETE_SIZE = 16.0
    _DELETE_OFFSET = 8.0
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
        self._base_angle = 0.0
        self._current_angle = 0.0
        self._interacting = False
        self._group_base_angle = 0.0
        self._local_pivot = QPointF()
        self._scene_pivot = QPointF()
        self._delete_button = QRectF()
        self._start_overlay_scene_transform = QTransform()
        self._raw_angle = 0.0
        self._snap_candidate: float | None = None
        self._snap_candidate_since = 0.0
        self._snap_locked: float | None = None
        self._snap_progress = 0.0
        self._snap_timer = QTimer()
        self._snap_timer.setInterval(self._SNAP_TICK_MS)
        self._snap_timer.timeout.connect(self._on_snap_tick)
        # Scale factors the preview last drew, so the release bakes that same
        # transform (a rotate leaves these at 1.0).
        self._current_scale: tuple[float, float] = (1.0, 1.0)
        # Strokes riding the drag on their own transform (see _apply_transform).
        self._native_preview: set[StrokeItem] = set()
        # An endpoint drag: where the pointer holds the dragged end, and that
        # end's distance and direction from the anchored one when grabbed.
        self._grab_offset = QPointF()
        self._end_length = 1.0
        self._end_direction = 0.0
        # Scene units per screen pixel, refreshed whenever the geometry is.
        self._scale = 1.0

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
        margin = (
            self._ROTATE_OFFSET + self._HANDLE_SIZE + self._ANGLE_LABEL_MARGIN
        ) * self._scale
        rect = self._bounds.adjusted(-margin, -margin, margin, margin)
        if self._interacting and self._mode in self._ANGLE_MODES:
            reach = (self._dial_radius() + self._ANGLE_LABEL_MARGIN) * self._scale
            center = self.mapFromScene(self._scene_pivot)
            rect = rect.united(
                QRectF(center.x() - reach, center.y() - reach, reach * 2.0, reach * 2.0)
            )
        return rect

    def set_targets(
        self, targets: list[StrokeItem | TextBoxItem | MediaGraphicsItem]
    ) -> None:
        self._sync_text_outline_claim(release_all=True)
        self._targets = targets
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
        if not self._targets:
            self.setPos(0, 0)
            self.setRotation(0)
            self.setTransformOriginPoint(0, 0)
            self._bounds = QRectF()
            self._handles = {}
            self._rotation_handle = QRectF()
            self._delete_button = QRectF()
            self.setPath(QPainterPath())
            return

        if len(self._targets) == 1:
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
            for target in self._targets[1:]:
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
        hs = self._HANDLE_SIZE * scale
        cx = bounds.center().x()
        cy = bounds.center().y()
        self._handles = {
            "nw": QRectF(bounds.left() - hs / 2, bounds.top() - hs / 2, hs, hs),
            "n": QRectF(cx - hs / 2, bounds.top() - hs / 2, hs, hs),
            "ne": QRectF(bounds.right() - hs / 2, bounds.top() - hs / 2, hs, hs),
            "e": QRectF(bounds.right() - hs / 2, cy - hs / 2, hs, hs),
            "se": QRectF(bounds.right() - hs / 2, bounds.bottom() - hs / 2, hs, hs),
            "s": QRectF(cx - hs / 2, bounds.bottom() - hs / 2, hs, hs),
            "sw": QRectF(bounds.left() - hs / 2, bounds.bottom() - hs / 2, hs, hs),
            "w": QRectF(bounds.left() - hs / 2, cy - hs / 2, hs, hs),
        }
        if self._is_lone_text_box():
            # A text box's height is whatever its text needs, so the six handles
            # with a vertical component had nothing to resize: dragging one only
            # slid the box sideways or up. Offer the two that do something — and
            # set them outside the outline rather than astride it, where they
            # covered the first and last character.
            gap = (self._HANDLE_SIZE / 2 + self._TEXT_HANDLE_GAP) * scale
            self._handles = {
                "w": QRectF(bounds.left() - gap - hs / 2, cy - hs / 2, hs, hs),
                "e": QRectF(bounds.right() + gap - hs / 2, cy - hs / 2, hs, hs),
            }
        elif (stroke_item := self._endpoint_stroke()) is not None:
            # A single target's overlay shares its frame, so the stroke's own
            # points are already in overlay coordinates.
            points = stroke_item.stroke.points
            self._handles = {
                key: QRectF(points[index].x - hs / 2, points[index].y - hs / 2, hs, hs)
                for key, index in self._ENDPOINTS.items()
            }
        self._rotation_handle = QRectF(
            cx - hs / 2, bounds.top() - self._ROTATE_OFFSET * scale - hs / 2, hs, hs
        )
        ds = self._DELETE_SIZE * scale
        self._delete_button = QRectF(
            bounds.right() - ds / 2 + self._DELETE_OFFSET * scale,
            bounds.top() - ds / 2 - self._DELETE_OFFSET * scale,
            ds,
            ds,
        )

        path = QPainterPath()
        path.addRect(bounds)
        for key, handle_rect in self._handles.items():
            if key in self._ENDPOINTS:
                path.addEllipse(handle_rect)
            else:
                path.addRect(handle_rect)
        path.addEllipse(self._rotation_handle)
        path.addEllipse(self._delete_button)
        path.moveTo(QPointF(cx, bounds.top()))
        path.lineTo(QPointF(cx, self._rotation_handle.center().y()))
        self.setPath(path)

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
        handle_border = QColor(0, 120, 215, 240)
        guide = QColor(0, 120, 215, 200)
        canvas = canvas_of(self)
        if canvas is not None:
            outline = canvas.selection_outline_color
            handle_fill = canvas.selection_handle_fill_color
            handle_border = canvas.selection_handle_border_color
            guide = canvas.selection_guide_color

        is_rotating = self._interacting and self._mode in self._ANGLE_MODES

        if not is_rotating:
            painter.setPen(self._screen_pen(outline, 1.4, style=Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(self._bounds)

            painter.setPen(self._screen_pen(handle_border, 1.1))
            painter.setBrush(handle_fill)
            for key, handle_rect in self._handles.items():
                if key in self._ENDPOINTS:
                    painter.drawEllipse(handle_rect)
                else:
                    painter.drawRect(handle_rect)
            painter.drawEllipse(self._rotation_handle)
            painter.setPen(self._screen_pen(guide, 1.0))
            painter.drawLine(
                QPointF(self._bounds.center().x(), self._bounds.top()),
                self._rotation_handle.center(),
            )

            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#ef4444"))
            painter.drawEllipse(self._delete_button)
            painter.setPen(
                self._screen_pen(QColor("#ffffff"), 1.5, cap=Qt.PenCapStyle.RoundCap)
            )
            c = self._delete_button.center()
            r = self._delete_button.width() * 0.22
            painter.drawLine(
                QPointF(c.x() - r, c.y() - r), QPointF(c.x() + r, c.y() + r)
            )
            painter.drawLine(
                QPointF(c.x() - r, c.y() + r), QPointF(c.x() + r, c.y() - r)
            )

        if is_rotating:
            self._paint_rotation_dial(painter, outline, guide, handle_fill)

    # ── Rotation dial ────────────────────────────────────────────────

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
        self, scene_pos: QPointF, *, grab_handles: bool = True
    ) -> bool:
        """Begin the drag *scene_pos* grabs.

        *grab_handles* False takes only the body: the press that selects
        something was aimed at the item, not at handles it could not yet see.
        """
        pos = self.mapFromScene(scene_pos)
        self._mode = None
        if not grab_handles:
            if not self._bounds.contains(pos):
                return False
            self._mode = "move"
        elif self._delete_button.contains(pos):
            canvas = canvas_of(self)
            if canvas is not None:
                canvas.delete_selected_items(list(self._targets))
            self._targets = []
            self.hide()
            self._mode = "delete"
            self._interacting = False
            return True
        if self._mode is None:
            for key, rect in self._handles.items():
                if rect.contains(pos):
                    self._mode = key
                    break
        if self._mode is None and self._rotation_handle.contains(pos):
            self._mode = "rotate"
        if self._mode is None and self._bounds.contains(pos):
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
        self._start_data = [
            (item, self._snapshot_points(item, points=want_points))
            for item in self._targets
        ]
        self._current_scale = (1.0, 1.0)
        self._native_preview = set()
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
                # resized — so scaling still rebuilds the path per frame.
                # Ink attached to a selected image is excluded either way: it
                # follows that item's own size, not a transform.
                parent = item.parentItem()
                if self._mode == "rotate" and (
                    parent is None or parent not in targets
                ):
                    self._native_preview.add(item)
        self._start_scene_pos = scene_pos
        self._group_base_angle = self._starting_angle()
        self._clear_snap_state()
        self._raw_angle = 0.0
        self._scene_pivot = self.mapToScene(self._pivot)
        self._base_angle = math.atan2(
            scene_pos.y() - self._scene_pivot.y(),
            scene_pos.x() - self._scene_pivot.x(),
        )
        self._current_angle = 0.0
        if self._mode in self._ENDPOINTS:
            self._start_endpoint_drag(scene_pos)
        self._interacting = True
        _bypass_render_buffer(self.scene(), "selection-drag", True)
        return True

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
                nudge = canvas.page_bounds_correction(scene_group_rect)
                dx += nudge.x()
                dy += nudge.y()

            # A move is a rigid translation, so it is expressed purely as item
            # positions: no ink is rebuilt and no model is touched while the
            # drag runs.  Models catch up once, in _bake_move_offsets().
            selected_set = set(self._targets)
            for item, data in self._start_data:
                parent = item.parentItem()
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
                QPointF(
                    self._overlay_start_pos.x() + dx, self._overlay_start_pos.y() + dy
                )
            )
            return

        if self._mode == "rotate":
            angle = math.atan2(
                scene_pos.y() - self._scene_pivot.y(),
                scene_pos.x() - self._scene_pivot.x(),
            )
            self._raw_angle = angle - self._base_angle
            self._current_angle = self._resolve_rotation(self._raw_angle, shift)
            self._apply_transform()
            return

        if self._mode in self._ENDPOINTS:
            self._drag_endpoint(scene_pos, shift)
            return

        sx, sy = self._scale_factors(local_pos_at_start)
        self._current_scale = (sx, sy)
        self._apply_transform(scale_x=sx, scale_y=sy)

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
            item.translate_by(offset.x(), offset.y())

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
        total_t = self._build_total_transform(*self._current_scale)
        if total_t is None:
            return
        for item, data in self._start_data:
            if item not in self._native_preview or "points_scene" not in data:
                continue
            item.setRotation(0.0)
            item.setTransform(QTransform())
            item.setPos(data["pos"])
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
            if isinstance(item, (StrokeItem, TextBoxItem)):
                item.end_transform_preview()
        self.setPos(self._overlay_start_pos)
        self.setRotation(self._overlay_start_rotation)
        self._interacting = False
        self._mode = None
        self._start_data = []
        self._native_preview = set()
        self._current_scale = (1.0, 1.0)
        self._clear_snap_state()
        self._rebuild_geometry()

    def end_interaction(self) -> None:
        was = self._mode
        self._interacting = False
        _bypass_render_buffer(self.scene(), "selection-drag", False)
        if was == "move":
            self._bake_move_offsets()
        elif was is not None and was != "delete":
            self._bake_stroke_geometry()
            if was in self._ANGLE_MODES:
                self._bake_rotation()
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
        self._current_scale = (1.0, 1.0)
        self._clear_snap_state()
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
                    "points": [replace(p) for p in item.stroke.points],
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
            or mode == "delete"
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

        sx = max(0.1, sx)
        sy = max(0.1, sy)

        if self._mode in {"nw", "ne", "sw", "se"}:
            if abs(sx - 1.0) > abs(sy - 1.0):
                scale = sx
            else:
                scale = sy
            sx = scale
            sy = scale

        return (sx, sy)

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
            parent = item.parentItem()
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
