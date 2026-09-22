"""The pen: live ink, and hold-to-snap shapes with their charge ring and axis
guide. What a stroke is recognised as is decided in core/shape_recognition.py."""

from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QGraphicsItem, QStyleOptionGraphicsItem, QWidget

from ...model.stroke import Point, Stroke
from ..shape_recognition import principal_angle, recognize_shape
from ..stroke_item import StrokeItem, theme_ink
from ..undo import STROKE, AddItems, Entry
from .base import (
    CanvasTool,
    KeyboardModifiers,
    ToolType,
    _bypass_render_buffer,
    _remove_overlay_item,
    _wrap_180,
)

if TYPE_CHECKING:
    from PySide6.QtGui import QCursor

    from ..canvas_scene import CanvasScene


class HoldChargeItem(QGraphicsItem):
    """Ring at the pen tip that fills while the hold-to-snap countdown runs.

    Hold-to-snap was invisible: the only way to learn how long "hold" meant was
    to keep holding and find out. Constant screen size (it ignores the view
    transform) so the affordance reads the same at every zoom.
    """

    _RADIUS = 14.0
    _PEN_WIDTH = 2.6
    # Length of the indeterminate sweep shown while recognition keeps retrying.
    _SEARCH_ARC_DEG = 72.0

    def __init__(self) -> None:
        super().__init__()
        self.setZValue(9_500)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self._progress = 0.0
        self._searching = False
        self._phase = 0.0
        self._color = QColor("#000000")

    def boundingRect(self) -> QRectF:
        r = self._RADIUS + self._PEN_WIDTH + 1.0
        return QRectF(-r, -r, r * 2.0, r * 2.0)

    def set_state(
        self, progress: float, searching: bool, color: QColor, phase: float = 0.0
    ) -> None:
        progress = max(0.0, min(float(progress), 1.0))
        # The step filter keeps a 25 fps tick from repainting for a change
        # nobody can see — but never at either end of the countdown, where the
        # last hundredth is the whole point: the ring exists to be watched
        # closing, and a swallowed final frame leaves it visibly short. The
        # searching sweep is exempt too; it moves every frame by definition.
        if (
            not searching
            and not self._searching
            and 0.0 < progress < 1.0
            and abs(progress - self._progress) < 0.02
            and color == self._color
        ):
            return
        self._progress = progress
        self._searching = searching
        self._phase = float(phase) % 1.0
        self._color = QColor(color)
        self.update()

    def paint(
        self,
        painter: QPainter | None,
        option: QStyleOptionGraphicsItem | None,
        widget: QWidget | None = None,
    ) -> None:
        if painter is None:
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = self._RADIUS
        rect = QRectF(-r, -r, r * 2.0, r * 2.0)
        track = QColor(self._color)
        track.setAlpha(46)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(track, self._PEN_WIDTH))
        painter.drawEllipse(rect)
        arc = QColor(self._color)
        arc.setAlpha(190)
        painter.setPen(
            QPen(
                arc, self._PEN_WIDTH, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap
            )
        )
        if self._searching:
            # The countdown is over and recognition is still trying. This used
            # to paint the bare track, which reads as a ring that gave up — an
            # indeterminate sweep says "still working" instead.
            painter.drawArc(
                rect,
                int(round((90.0 - self._phase * 360.0) * 16)),
                -int(round(self._SEARCH_ARC_DEG * 16)),
            )
            return
        # Qt arcs run counter-clockwise from 3 o'clock in 1/16° units; start at
        # 12 o'clock and sweep clockwise so it fills like a progress dial.
        painter.drawArc(rect, 90 * 16, -int(round(self._progress * 360.0)) * 16)


class AxisGuideItem(QGraphicsItem):
    """Canvas-axis tick marks around a shape that has come onto an axis.

    Turning a snapped shape, the thing you are usually aiming for is level or
    upright — and by eye, "nearly" and "exactly" look alike. This says which
    one you have: it fades in as the shape approaches an axis and goes solid
    the moment the turn latches onto it.

    The marks stop short of the shape and reach outwards. Drawn as a cross
    *through* it, the arms lay over the ink and recoloured it — a level line
    read as fading away into the guide, which is the opposite of reassuring.
    """

    _CLEARANCE = 12.0
    _ARM_MIN = 16.0
    _ARM_MAX = 54.0

    def __init__(self) -> None:
        super().__init__()
        self.setZValue(9_400)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self._inner_x = 0.0
        self._inner_y = 0.0
        self._arm = 0.0
        self._strength = 0.0
        self._color = QColor(150, 150, 150)

    def boundingRect(self) -> QRectF:
        x = self._inner_x + self._arm + 2.0
        y = self._inner_y + self._arm + 2.0
        return QRectF(-x, -y, x * 2.0, y * 2.0)

    def set_state(
        self, half_width: float, half_height: float, strength: float, color: QColor
    ) -> None:
        strength = max(0.0, min(float(strength), 1.0))
        inner_x = half_width + self._CLEARANCE
        inner_y = half_height + self._CLEARANCE
        arm = max(
            self._ARM_MIN, min(max(half_width, half_height) * 0.45, self._ARM_MAX)
        )
        moved = (
            abs(inner_x - self._inner_x) >= 0.5
            or abs(inner_y - self._inner_y) >= 0.5
            or abs(arm - self._arm) >= 0.5
        )
        if not moved and abs(strength - self._strength) < 0.03 and color == self._color:
            return
        if moved:
            self.prepareGeometryChange()
        self._inner_x = inner_x
        self._inner_y = inner_y
        self._arm = arm
        self._strength = strength
        self._color = QColor(color)
        self.update()

    def paint(
        self,
        painter: QPainter | None,
        option: QStyleOptionGraphicsItem | None,
        widget: QWidget | None = None,
    ) -> None:
        if painter is None or self._arm <= 0.0:
            return
        ink = QColor(self._color)
        ink.setAlpha(int(55 + 150 * self._strength))
        painter.setPen(
            QPen(
                ink,
                1.3 if self._strength < 1.0 else 1.7,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
            )
        )
        outer_x = self._inner_x + self._arm
        outer_y = self._inner_y + self._arm
        for sign in (-1.0, 1.0):
            painter.drawLine(
                QPointF(sign * self._inner_x, 0.0), QPointF(sign * outer_x, 0.0)
            )
            painter.drawLine(
                QPointF(0.0, sign * self._inner_y), QPointF(0.0, sign * outer_y)
            )


class PenTool(CanvasTool):
    tool_type = ToolType.PEN
    _HOLD_RECOGNITION_SECONDS = 0.45
    _HOLD_RECOGNITION_MSEC = 450
    # A stylus is never truly still.  Re-arming the countdown on every
    # capture-worthy sample meant hand tremor kept restarting it, so the hold
    # only ever completed for a mouse; it now survives anything inside this
    # radius (screen px at 100% zoom) of where the pen came to rest.
    _HOLD_DWELL_RADIUS_PX = 7.0
    # Recognition can legitimately fail on the ink drawn so far.  Rather than
    # going dead until the pen moves again, retry while the hold continues.
    _HOLD_RETRY_MSEC = 200
    _CHARGE_TICK_MS = 40
    # How long the ring stays on screen, closed, after the shape has snapped.
    _RING_COMPLETE_MS = 130.0
    # Turning a snapped shape while still holding it snaps the same way the
    # selection handle does: rest near a quarter turn and it latches there.
    _ROTATION_SNAP_TOLERANCE_DEG = 3.0
    _ROTATION_SNAP_RELEASE_DEG = 7.0
    _ROTATION_SNAP_DWELL_MS = 550.0
    # Cap live preview rebuild+repaint at ~60 fps regardless of tablet rate.
    _PREVIEW_INTERVAL_MS = 16

    def __init__(
        self,
        scene: CanvasScene,
        color: str = "#000000",
        width: float = 2.5,
        tool_name: str = "pen",
        line_style: str = "solid",
        shape_recognition_mode: str = "auto",
        stabilization_strength: float = 0.2,
        pressure_smoothing_strength: float = 0.2,
    ):
        super().__init__(scene)
        self.color = color
        self.width = width
        self.tool_name = tool_name
        self.line_style = (
            line_style if line_style in {"solid", "dashed", "dotted"} else "solid"
        )
        self.shape_recognition_mode = (
            shape_recognition_mode
            if shape_recognition_mode in {"off", "shift", "auto"}
            else "auto"
        )
        self._current_stroke: Stroke | None = None
        self._current_item: StrokeItem | None = None
        self._shape_recognition_active = False
        self._last_input_pos: QPointF | None = None
        self._ruler_snap_active = False
        self._stabilization_strength = self._clamp_smoothing_strength(
            stabilization_strength
        )
        self._pressure_smoothing_strength = self._clamp_smoothing_strength(
            pressure_smoothing_strength
        )
        self._smoothed_pos: QPointF | None = None
        self._smoothed_pressure: float | None = None
        # Pixel-equivalent capture spacing (at 100% zoom).  Divided by the live
        # view scale at pen-down so on-screen point density — and therefore
        # smoothness — stays constant regardless of zoom level.  Kept fine
        # (~1.2px) so small letterforms keep their shape; adaptive Catmull-Rom
        # subdivision handles the cost side.
        self._min_move_distance = max(1.2, self.width * 0.10)
        self._view_scale = 1.0
        # Capture happens on every input event (full fidelity); the preview
        # rebuild+repaint is coalesced to <= one per frame by this timer, so a
        # 150-200 Hz tablet does not trigger 150-200 Python tail rebuilds/sec.
        self._preview_dirty = False
        self._preview_timer = QTimer()
        self._preview_timer.setInterval(self._PREVIEW_INTERVAL_MS)
        self._preview_timer.timeout.connect(self._flush_preview)
        self._hold_shape_points: list[Point] | None = None
        self._hold_shape_center: QPointF | None = None
        self._hold_reference_vector: QPointF | None = None
        self._hold_initial_pos: QPointF | None = None
        self._hold_shape_recognized = False
        self._has_moved_since_recognition = False
        self._is_snapped = False
        self._is_near_original = False
        self._snap_timer = QTimer()
        self._snap_timer.setSingleShot(True)
        self._snap_timer.timeout.connect(self._on_snap_timeout)
        self._hold_timer = QTimer()
        self._hold_timer.setSingleShot(True)
        self._hold_timer.timeout.connect(self._on_hold_recognition_timeout)
        self._hold_anchor_pos: QPointF | None = None
        self._hold_searching = False
        self._hold_last_adjust_pos: QPointF | None = None
        self._hold_shape_principal = 0.0
        self._rotation_candidate: float | None = None
        self._rotation_candidate_since = 0.0
        self._rotation_lock: float | None = None
        self._rotation_progress = 0.0
        self._charge_item: HoldChargeItem | None = None
        self._ring_complete_until = 0.0
        self._axis_guide: AxisGuideItem | None = None
        self._charge_timer = QTimer()
        self._charge_timer.setInterval(self._CHARGE_TICK_MS)
        self._charge_timer.timeout.connect(self._tick_charge_ring)
        self._ink_overlay = False

    def deactivate(self) -> None:
        # A tool swap mid-stroke — a stylus side button, most often — still has
        # to end the stroke. The release that follows is delivered to whatever
        # tool replaced this one, and that tool has never heard of this ink.
        self._commit_current_stroke()
        self._preview_timer.stop()
        self._preview_dirty = False
        self._set_ink_overlay(False)
        self._clear_hold_state()
        self._discard_charge_ring()
        self._discard_axis_guide()

    # ── In-flight ink, painted by the view ───────────────────────────
    #
    # Nothing under a stroke changes while it is being drawn, so the view can
    # keep blitting its rendered copy of the page and paint the growing ink
    # over the top — the bargain the laser trail and the lasso outline already
    # strike.  The difference is that this item is real page content and has to
    # stay in the scene throughout; it is hidden instead, which keeps it out of
    # the copy both ways round.  It cannot dirty the copy every frame, and the
    # copy can never be taken with a half-drawn stroke baked into it, which for
    # translucent ink would composite the same dab twice.
    #
    # The scene's own chrome for a hold — the charge ring, the axis guide —
    # animates as scene items, so the moment either of those appears the stroke
    # is handed back and the rest of it renders live.

    def requires_live_render(self) -> bool:
        return not self._ink_overlay

    def paint_overlay(self, painter: QPainter, rect: QRectF) -> None:
        item = self._current_item
        if not self._ink_overlay or item is None:
            return
        painter.save()
        try:
            painter.setTransform(item.sceneTransform(), True)
            item.paint(painter, None, None)
        except RuntimeError:  # the scene took the item out from under us
            self._ink_overlay = False
        finally:
            painter.restore()

    def _set_ink_overlay(self, active: bool) -> None:
        """Hand the in-flight stroke to the view's foreground, or back.

        Both halves move together or the stroke disappears: ink the scene is
        not drawing has to be drawn by the foreground, and ink the foreground
        has stopped drawing has to be given back.
        """
        item = self._current_item
        if active == self._ink_overlay or (active and item is None):
            return
        self._ink_overlay = active
        if item is not None:
            try:
                item.setVisible(not active)
            except RuntimeError:
                self._ink_overlay = False
        self._repaint_ink_overlay()

    def _repaint_ink_overlay(self, *, only: QRectF | None = None) -> None:
        """The item is hidden, so its own update() is a no-op — tell the view.

        *only* is the region the stroke actually moved this frame, in the
        item's coordinates — the same region the item would have dirtied were
        the scene drawing it. Passing it makes the repaint cost the ink rather
        than the window, which is most of what a long stroke spends. Anything
        that changes the whole picture — the overlay itself turning on or off —
        omits it and repaints everything. The ink path has a long history of
        artifacts that only show on real hardware, so the region has to cover
        every pixel the stroke could have moved, not only its newest points.
        """
        view = self._view()
        viewport = view.viewport() if view is not None else None
        if viewport is None:
            return
        rect = self._overlay_viewport_rect(view, only) if only is not None else None
        if rect is None:
            viewport.update()
        else:
            viewport.update(rect)

    def _overlay_viewport_rect(self, view, only: QRectF) -> QRect | None:
        """*only*, in item coordinates, as a viewport rectangle to repaint.

        None whenever that cannot be worked out, which asks for the whole
        viewport: a region that is wrong is a stroke with holes in it, and the
        saving is not worth guessing for.
        """
        item = self._current_item
        if item is None or only.isNull():
            return None
        try:
            scene_rect = item.mapRectToScene(only)
        except RuntimeError:  # the scene took the item out from under us
            return None
        # Two device pixels of slack for the antialiased edge, on top of the
        # margin _preview_dirty_rect already leaves in item coordinates.
        return view.mapFromScene(scene_rect).boundingRect().adjusted(-2, -2, 2, 2)

    def _ink_color(self) -> str:
        """What the next stroke will look like, not what the pen is set to.

        Default ink (pure black/white) follows the theme at draw time, so the
        two part company the moment the theme flips: a cursor built from
        self.color shows a black dot over ink that lands white.
        """
        return theme_ink(self.color, self.scene.theme_is_dark)

    def _cursor_key(self, dpr: float) -> tuple | None:
        return (
            type(self).__name__,
            round(float(self.width), 2),
            self._ink_color(),
            dpr,
        )

    def _build_cursor(self, dpr: float) -> QCursor:
        from PySide6.QtGui import QCursor, QPixmap

        size = max(3, min(int(self.width) + 1, 20))
        pm_size = size + 2

        pm = QPixmap(int(pm_size * dpr), int(pm_size * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self._ink_color()))
        painter.drawEllipse(1, 1, size, size)
        painter.end()
        hot = pm_size // 2
        return QCursor(pm, hot, hot)

    def _clear_hold_state(self) -> None:
        self._hold_timer.stop()
        self._snap_timer.stop()
        self._hold_shape_points = None
        self._hold_shape_center = None
        self._hold_reference_vector = None
        self._hold_initial_pos = None
        self._hold_shape_recognized = False
        self._has_moved_since_recognition = False
        self._is_snapped = False
        self._is_near_original = False
        self._hold_anchor_pos = None
        self._hold_searching = False
        self._hold_last_adjust_pos = None
        self._hold_shape_principal = 0.0
        self._rotation_candidate = None
        self._rotation_lock = None
        self._rotation_progress = 0.0
        self._stop_charge_ring()
        self._hide_axis_guide()

    def _arm_hold_timer(self) -> None:
        if self._shape_recognition_active and not self._hold_shape_recognized:
            self._hold_searching = False
            self._hold_timer.start(self._HOLD_RECOGNITION_MSEC)
            self._charge_timer.start()
        else:
            self._hold_timer.stop()
            self._stop_charge_ring()

    def _hold_dwell_radius(self) -> float:
        return max(1.5, self._HOLD_DWELL_RADIUS_PX / max(self._view_scale, 1e-6))

    def _refresh_hold_dwell(self, pos: QPointF) -> None:
        """Restart the countdown only once the pen leaves the dwell circle.

        The stroke keeps growing while the pen rests — tremor still clears the
        capture threshold — so "has moved" cannot mean "got a new sample".
        """
        anchor = self._hold_anchor_pos
        radius = self._hold_dwell_radius()
        if anchor is not None and self._distance(anchor, pos) <= radius:
            return
        self._hold_anchor_pos = QPointF(pos)
        self._arm_hold_timer()

    def _stop_hold_timer(self) -> None:
        self._hold_timer.stop()
        self._stop_charge_ring()

    # ── Hold-to-snap charge ring ─────────────────────────────────────

    def _charge_ring(self) -> HoldChargeItem | None:
        """The ring, live in the scene.

        Kept out of the scene between holds rather than merely hidden: hidden
        items still count towards ``itemsBoundingRect``, which is what sizes
        exports and the scene rect.
        """
        add = getattr(self.scene, "addItem", None)
        if not callable(add):
            return None
        # The ring animates in the scene, so the stroke goes back to it.
        self._set_ink_overlay(False)
        item = self._charge_item
        try:
            if item is not None and item.scene() is not self.scene:
                add(item)
        except RuntimeError:  # scene cleared the item out from under us
            item = None
        if item is None:
            item = HoldChargeItem()
            add(item)
            self._charge_item = item
        return item

    def _tick_charge_ring(self) -> None:
        if self._hold_shape_recognized:
            self._tick_rotation_dwell()
            return
        if not self._hold_timer.isActive() and not self._hold_searching:
            self._stop_charge_ring()
            return
        anchor = self._hold_anchor_pos
        if anchor is None:
            return
        interval = max(1, self._hold_timer.interval())
        remaining = max(0, self._hold_timer.remainingTime())
        progress = 1.0 - (remaining / interval)
        # The countdown lands between ticks, so the last frame the ring ever
        # gets to paint is one tick short of the end and it never visibly
        # closed. Anything inside a tick of the end is drawn shut.
        if remaining <= self._CHARGE_TICK_MS:
            progress = 1.0
        # Below a third the stroke is still plausibly a normal pause; showing
        # the ring that early would flicker one up on every stroke.
        if progress < 0.33 and not self._hold_searching:
            self._hide_charge_ring()
            return
        try:
            ring = self._charge_ring()
            if ring is None:
                return
            ring.setPos(anchor)
            # Through _ink_color, not self.color: default ink is stored black
            # and flips to white under a dark theme, so the raw pen colour
            # paints the ring black-on-dark and the countdown goes invisible.
            ring.set_state(
                progress,
                self._hold_searching,
                QColor(self._ink_color()),
                phase=time.monotonic() * 0.8,  # ~0.8 rev/s while searching
            )
        except RuntimeError:
            # An exception escaping a Qt slot aborts the process, and the ring
            # is decoration: drop it and let the hold carry on.
            self._charge_item = None
            self._charge_timer.stop()

    def _complete_charge_ring(self) -> None:
        """Close the ring on screen, then let it go.

        It used to be removed the instant recognition fired, so the countdown
        never finished where the user was watching it: the ring vanished a tick
        short and the shape appeared out of an unfinished circle.  Held shut
        for a moment instead, so the snap reads as the thing the ring was
        counting down to.
        """
        try:
            ring = self._charge_ring()
            if ring is None:
                self._stop_charge_ring()
                return
            anchor = self._hold_anchor_pos
            if anchor is not None:
                ring.setPos(anchor)
            ring.set_state(1.0, False, QColor(self._ink_color()))
        except RuntimeError:  # the scene took the ring; the hold carries on
            self._charge_item = None
            self._stop_charge_ring()
            return
        self._ring_complete_until = (
            time.monotonic() + self._RING_COMPLETE_MS / 1000.0
        )
        self._charge_timer.start()  # something has to come back and hide it

    def _tick_rotation_dwell(self) -> None:
        """Countdown for turning a held shape onto a canvas axis.

        Runs on its own clock because a pen resting on an angle is exactly the
        case where no further input events arrive to drive it.
        """
        # The nib ring's job ends at recognition — but not before it has been
        # seen closed, so the clock has to keep running through that.
        closing = time.monotonic() < self._ring_complete_until
        if not closing:
            self._hide_charge_ring()
        if self._rotation_lock is not None:
            self._show_axis_guide(1.0)
            return
        candidate = self._rotation_candidate
        anchor = self._hold_last_adjust_pos
        if candidate is None or anchor is None:
            if not closing:
                self._charge_timer.stop()
            self._hide_axis_guide()
            return
        elapsed = (time.monotonic() - self._rotation_candidate_since) * 1000.0
        self._rotation_progress = max(
            0.0, min(elapsed / self._ROTATION_SNAP_DWELL_MS, 1.0)
        )
        self._show_axis_guide(self._rotation_progress)
        if self._rotation_progress >= 1.0:
            self._update_hold_shape_adjustment(anchor)

    # ── Canvas-axis guide ────────────────────────────────────────────

    def _show_axis_guide(self, strength: float) -> None:
        center = self._hold_shape_center
        item = self._current_item
        if center is None or item is None:
            return
        add = getattr(self.scene, "addItem", None)
        if not callable(add):
            return
        self._set_ink_overlay(False)  # as the ring: the guide animates in the scene
        try:
            guide = self._axis_guide
            if guide is not None and guide.scene() is not self.scene:
                add(guide)
            if guide is None:
                guide = AxisGuideItem()
                add(guide)
                self._axis_guide = guide
            # Sized *and* centred off the shape's box.  The rotation pivot is
            # the point centroid, which on hand-drawn ink sits wherever the
            # samples happened to bunch up — hanging the marks on it put them
            # visibly out of true against the very edges they measure.
            rect = item.sceneBoundingRect()
            guide.setPos(rect.center())
            guide.set_state(
                rect.width() * 0.5,
                rect.height() * 0.5,
                strength,
                self.scene.selection_guide_color,
            )
        except (RuntimeError, AttributeError):
            self._axis_guide = None

    def _hide_axis_guide(self) -> None:
        guide = self._axis_guide
        if guide is None:
            return
        try:
            if guide.scene() is not None:
                _remove_overlay_item(self.scene, guide)
        except RuntimeError:
            self._axis_guide = None

    def _discard_axis_guide(self) -> None:
        self._hide_axis_guide()
        self._axis_guide = None

    def _hide_charge_ring(self) -> None:
        item = self._charge_item
        if item is None:
            return
        try:
            if item.scene() is not None:
                # The ring ignores the view transform, so its scene rect
                # understates its footprint below 100% zoom.
                _remove_overlay_item(
                    self.scene,
                    item,
                    pad=HoldChargeItem._RADIUS / max(self._view_scale, 1e-6),
                )
        except RuntimeError:
            self._charge_item = None

    def _stop_charge_ring(self) -> None:
        self._ring_complete_until = 0.0
        self._charge_timer.stop()
        self._hide_charge_ring()

    def _discard_charge_ring(self) -> None:
        self._stop_charge_ring()
        self._charge_item = None

    def _effective_min_move_distance(self) -> float:
        return max(0.5, self._min_move_distance / self._view_scale)

    def _ensure_scene_rect_for_point(self, pos: QPointF) -> None:
        ensure = getattr(self.scene, "ensure_scene_rect_covers_point", None)
        if callable(ensure):
            ensure(pos)

    @staticmethod
    def _points_close(a: QPointF, b: QPointF, eps: float = 0.4) -> bool:
        return math.hypot(a.x() - b.x(), a.y() - b.y()) <= eps

    @staticmethod
    def _distance(a: QPointF, b: QPointF) -> float:
        return math.hypot(a.x() - b.x(), a.y() - b.y())

    @staticmethod
    def _clamp_smoothing_strength(value: float) -> float:
        return max(0.0, min(float(value), 0.85))

    @staticmethod
    def _clamp_pressure(pressure: float) -> float:
        return max(0.0, min(float(pressure), 1.0))

    def _effective_stabilization_strength(self, distance: float) -> float:
        base = self._stabilization_strength
        if base <= 1e-6:
            return 0.0
        bonus_ratio = max(0.0, min(1.0, 1.0 - (distance / 6.0)))
        return self._clamp_smoothing_strength(base + 0.18 * bonus_ratio)

    def _smooth_position(self, pos: QPointF) -> QPointF:
        prev = self._smoothed_pos
        if prev is None:
            self._smoothed_pos = QPointF(pos)
            return QPointF(pos)
        distance = self._distance(prev, pos)
        strength = self._effective_stabilization_strength(distance)
        if strength <= 1e-6:
            self._smoothed_pos = QPointF(pos)
            return QPointF(pos)
        alpha = 1.0 - strength
        smoothed = QPointF(
            prev.x() + (pos.x() - prev.x()) * alpha,
            prev.y() + (pos.y() - prev.y()) * alpha,
        )
        self._smoothed_pos = smoothed
        return smoothed

    def _smooth_pressure(self, pressure: float) -> float:
        clamped = self._clamp_pressure(pressure)
        prev = self._smoothed_pressure
        strength = self._pressure_smoothing_strength
        if prev is None or strength <= 1e-6:
            self._smoothed_pressure = clamped
            return clamped
        alpha = 1.0 - strength
        smoothed = prev + (clamped - prev) * alpha
        self._smoothed_pressure = smoothed
        return smoothed

    def _flush_preview(self) -> None:
        """Coalesced preview rebuild: at most one per timer tick (~frame)."""
        if not self._preview_dirty:
            return
        item = self._current_item
        if item is None:
            return
        self._preview_dirty = False
        item.update_path(preview=True)
        if self._ink_overlay:
            self._repaint_ink_overlay(only=item.preview_paint_rect())

    def _append_point(self, pos: QPointF, pressure: float) -> None:
        if self._current_stroke is None:
            return
        points = self._current_stroke.points
        if points:
            last = QPointF(points[-1].x, points[-1].y)
            if self._points_close(last, pos):
                points[-1].pressure = pressure
                return
        self._current_stroke.add_point(pos.x(), pos.y(), pressure)

    @staticmethod
    def _point_center(points: list[Point]) -> QPointF:
        if not points:
            return QPointF(0.0, 0.0)
        sx = sum(point.x for point in points)
        sy = sum(point.y for point in points)
        count = float(len(points))
        return QPointF(sx / count, sy / count)

    @staticmethod
    def _copy_points(points: list[Point]) -> list[Point]:
        return [
            Point(point.x, point.y, point.pressure, point.timestamp) for point in points
        ]

    @staticmethod
    def _transform_shape_points(
        points: list[Point],
        center: QPointF,
        from_vector: QPointF,
        to_vector: QPointF,
    ) -> list[Point]:
        from_len = math.hypot(from_vector.x(), from_vector.y())
        to_len = math.hypot(to_vector.x(), to_vector.y())
        if from_len <= 1e-6 or to_len <= 1e-6:
            return PenTool._copy_points(points)

        scale = max(0.15, min(to_len / from_len, 12.0))
        from_angle = math.atan2(from_vector.y(), from_vector.x())
        to_angle = math.atan2(to_vector.y(), to_vector.x())
        angle = to_angle - from_angle
        c = math.cos(angle)
        s = math.sin(angle)

        transformed: list[Point] = []
        cx = center.x()
        cy = center.y()
        for point in points:
            dx = (point.x - cx) * scale
            dy = (point.y - cy) * scale
            transformed.append(
                Point(
                    cx + (dx * c - dy * s),
                    cy + (dx * s + dy * c),
                    point.pressure,
                    point.timestamp,
                )
            )
        return transformed

    def _hold_turn_degrees(self, to_vector: QPointF) -> float:
        ref = self._hold_reference_vector
        if ref is None:
            return 0.0
        return math.degrees(
            math.atan2(to_vector.y(), to_vector.x()) - math.atan2(ref.y(), ref.x())
        )

    def _resolve_hold_rotation(self, turn_deg: float) -> float | None:
        """Latch a held shape onto a canvas axis once the pen rests near one.

        Works in absolute canvas degrees and hands back a *turn*, which is what
        the caller and :class:`Stroke` both speak.
        """
        principal = self._hold_shape_principal
        absolute = (principal + turn_deg) % 360.0
        locked = self._rotation_lock
        if locked is not None:
            if abs(_wrap_180(absolute - locked)) <= self._ROTATION_SNAP_RELEASE_DEG:
                return locked - principal
            self._rotation_lock = None

        target = (round(absolute / 90.0) * 90.0) % 360.0
        if abs(_wrap_180(absolute - target)) > self._ROTATION_SNAP_TOLERANCE_DEG:
            self._rotation_candidate = None
            self._rotation_progress = 0.0
            return None
        if self._rotation_candidate != target:
            self._rotation_candidate = target
            self._rotation_candidate_since = time.monotonic()
            self._rotation_progress = 0.0
            self._charge_timer.start()
        elif (
            time.monotonic() - self._rotation_candidate_since
        ) * 1000.0 >= self._ROTATION_SNAP_DWELL_MS:
            self._rotation_lock = target
            self._rotation_candidate = None
            self._rotation_progress = 1.0
            return target - principal
        return None

    def _snap_hold_rotation(self, to_vector: QPointF) -> QPointF:
        """Quantise the turn a held shape is taking, leaving its scale alone."""
        ref = self._hold_reference_vector
        length = math.hypot(to_vector.x(), to_vector.y())
        if ref is None or length <= 1e-6:
            return to_vector
        locked = self._resolve_hold_rotation(self._hold_turn_degrees(to_vector))
        if locked is None:
            return to_vector
        angle = math.atan2(ref.y(), ref.x()) + math.radians(locked)
        return QPointF(math.cos(angle) * length, math.sin(angle) * length)

    def _page_bounds_shift(self, points: list[Point], pad: float) -> QPointF:
        """The rigid shift that brings a held shape back onto the page.

        Clamping the points one at a time — which this used to do — folds every
        outlying corner onto the page edge on its own account, so a square
        dragged oversized came back as an arbitrary quadrilateral and a circle
        came back as the page border itself.  A shape can only move rigidly, so
        it is offered one correction for the whole of it, exactly as a
        selection drag is (see ``clamp_selection_items_to_page_bounds``); a
        shape too big to fit is left overflowing rather than deformed.

        *points* are in item coordinates, which for the stroke being drawn are
        the scene's: the item is added at the origin and never moved until the
        pen comes up.
        """
        correction = getattr(self.scene, "page_bounds_correction", None)
        if not callable(correction) or not points:
            return QPointF()
        xs = [p.x for p in points]
        ys = [p.y for p in points]
        return correction(
            QRectF(
                QPointF(min(xs) - pad, min(ys) - pad),
                QPointF(max(xs) + pad, max(ys) + pad),
            )
        )

    def _update_hold_shape_adjustment(self, pos: QPointF) -> bool:
        if (
            self._current_stroke is None
            or self._current_item is None
            or not self._hold_shape_recognized
            or self._hold_shape_points is None
            or self._hold_shape_center is None
            or self._hold_reference_vector is None
        ):
            return False
        self._hold_last_adjust_pos = QPointF(pos)
        to_vector = QPointF(
            pos.x() - self._hold_shape_center.x(),
            pos.y() - self._hold_shape_center.y(),
        )
        if getattr(self, "_hold_initial_pos", None) is not None:
            dist = math.hypot(
                pos.x() - self._hold_initial_pos.x(),
                pos.y() - self._hold_initial_pos.y(),
            )
            if dist < 12.0:
                if not self._is_near_original:
                    self._is_near_original = True
                    if self._has_moved_since_recognition:
                        self._snap_timer.start(1000)

                if self._is_snapped or not self._has_moved_since_recognition:
                    to_vector = self._hold_reference_vector
            else:
                self._has_moved_since_recognition = True
                self._is_snapped = False
                if self._is_near_original:
                    self._is_near_original = False
                    self._snap_timer.stop()

        to_vector = self._snap_hold_rotation(to_vector)
        transformed = self._transform_shape_points(
            self._hold_shape_points,
            self._hold_shape_center,
            self._hold_reference_vector,
            to_vector,
        )
        shift = self._page_bounds_shift(
            transformed, max(self._current_stroke.base_width, 0.4) / 2.0 + 2.0
        )
        if abs(shift.x()) > 1e-6 or abs(shift.y()) > 1e-6:
            for point in transformed:
                point.x += shift.x()
                point.y += shift.y()
        self._current_stroke.points = transformed
        # Banked so a later selection-rotate carries on from the angle the
        # shape was left at instead of calling it zero.
        self._current_stroke.rotation = round(
            self._hold_turn_degrees(to_vector) % 360.0, 6
        )
        self._current_item.update_path()
        return True

    @staticmethod
    def _trim_dwell_tail(
        points: list[Point], anchor: QPointF | None, radius: float
    ) -> list[Point]:
        """Drop the samples the pen shed while resting on the hold.

        Those samples are tremor, but they are neither few nor small: they pile
        up at one end of the stroke, and the recogniser weights points by index,
        so the blob reads as a burst of turning right where a shape's corner or
        closure is judged.  Trimming back to the first resting sample is what
        makes hold-to-snap classify the same for a stylus as for a mouse.
        """
        if anchor is None or len(points) < 6:
            return points
        idx = len(points) - 1
        # A long enough rest can shed more samples than the shape itself has;
        # the floor is only there so a genuinely tiny stroke keeps a body.
        floor = max(6, int(len(points) * 0.25))
        while idx > floor and math.hypot(
            points[idx - 1].x - anchor.x(), points[idx - 1].y - anchor.y()
        ) <= radius:
            idx -= 1
        return points if idx >= len(points) - 1 else points[: idx + 1]

    def _apply_recognized_shape(self, pos: QPointF) -> bool:
        if (
            self._current_stroke is None
            or self._current_item is None
            or not self._shape_recognition_active
            or self._hold_shape_recognized
        ):
            return False

        recognized = self._recognized_shape_for_tool(
            recognize_shape(
                self._trim_dwell_tail(
                    self._current_stroke.points,
                    self._hold_anchor_pos,
                    self._hold_dwell_radius(),
                )
            )
        )
        if recognized is None:
            return False

        shape, points = recognized
        if not points:
            return False

        center = self._point_center(points)
        reference_vector = QPointF(pos.x() - center.x(), pos.y() - center.y())
        if math.hypot(reference_vector.x(), reference_vector.y()) <= 1e-3:
            reference_vector = QPointF(1.0, 0.0)

        self._current_stroke.shape = shape
        self._current_stroke.points = self._copy_points(points)
        self._hold_shape_points = self._copy_points(points)
        self._hold_shape_center = center
        self._hold_shape_principal = principal_angle(shape, points)
        self._hold_reference_vector = reference_vector
        self._hold_initial_pos = pos
        self._hold_shape_recognized = True
        self._has_moved_since_recognition = False
        self._is_snapped = True
        self._is_near_original = True
        self._hold_timer.stop()
        # Leaving freehand preview for shape adjustment: restore the tight
        # bounds so adjustment moves repaint only the shape, not the frozen
        # page-sized preview bounds.  The device cache stays off, though —
        # what follows is a drag that rebuilds the shape's geometry every
        # frame, so the cache would re-render the whole item into a fresh
        # pixmap each time, and that pixmap grows with the shape until the
        # driver hands back a surface it has to tear into fragments.
        self._preview_timer.stop()
        self._preview_dirty = False
        self._set_ink_overlay(False)
        self._current_item.end_preview()
        self._current_item.begin_transform_preview()
        self._current_item.update_path()
        _bypass_render_buffer(self.scene, "shape-adjust", True)
        return True

    def _on_snap_timeout(self) -> None:
        if self._hold_shape_recognized and self._is_near_original:
            self._is_snapped = True
            if self._last_input_pos is not None:
                self._update_hold_shape_adjustment(self._last_input_pos)

    def _on_hold_recognition_timeout(self) -> None:
        if (
            self._current_stroke is None
            or self._current_item is None
            or self._last_input_pos is None
            or not self._shape_recognition_active
        ):
            return
        if self._apply_recognized_shape(self._last_input_pos):
            self._complete_charge_ring()
            return
        # Nothing matched yet.  The hold is still on, and the ink still grows,
        # so keep looking instead of waiting for the pen to move again.
        if not self._hold_shape_recognized:
            self._hold_searching = True
            self._hold_timer.start(self._HOLD_RETRY_MSEC)
            self._charge_timer.start()

    def _reset_input_state(self) -> None:
        self._preview_timer.stop()
        self._preview_dirty = False
        self._set_ink_overlay(False)  # while there is still an item to give back
        if self._current_item is not None:
            try:
                # Last stop for a hold-adjust drag, whether it ended on a
                # release or was abandoned.  Runs once the geometry is final so
                # the size guard weighs the rect the item will actually keep.
                self._current_item.end_transform_preview()
            except RuntimeError:
                pass  # the scene took the item with it
        _bypass_render_buffer(self.scene, "shape-adjust", False)
        self._current_stroke = None
        self._current_item = None
        self._shape_recognition_active = False
        self._last_input_pos = None
        self._ruler_snap_active = False
        self._smoothed_pos = None
        self._smoothed_pressure = None
        self._clear_hold_state()

    @staticmethod
    def _shift_active(modifiers: KeyboardModifiers) -> bool:
        return bool(modifiers & Qt.KeyboardModifier.ShiftModifier)  # type: ignore[operator]

    def _should_enable_recognition(self, modifiers: KeyboardModifiers) -> bool:
        if self.shape_recognition_mode == "off":
            return False
        if self.shape_recognition_mode == "auto":
            return True
        return self._shift_active(modifiers)

    def _recognized_shape_for_tool(
        self, recognized: tuple[str, list[Point]] | None
    ) -> tuple[str, list[Point]] | None:
        if recognized is None:
            return None
        if self.tool_name == "highlighter" and recognized[0] != "line":
            return None
        return recognized

    def on_press(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        # A press with a stroke already in flight means a release went missing.
        # The ink is real either way, so it lands rather than being abandoned
        # in the scene — and it lands before the early returns below, which
        # would otherwise drop it on the way out.
        if self._current_stroke is not None:
            self._commit_current_stroke()
        if self.scene.current_page is None:
            self._reset_input_state()
            return
        half_width = max(self.width * 0.5, 0.5)
        if not self.scene.is_inside_page_bounds(pos, margin=half_width):
            self._reset_input_state()
            return
        self._current_stroke = Stroke(
            color=self.color,
            base_width=self.width,
            tool=self.tool_name,
            line_style=self.line_style,
        )
        self._clear_hold_state()
        self._shape_recognition_active = self._should_enable_recognition(modifiers)
        self._view_scale = self._current_view_scale()
        snapped_start = self.scene.snap_point_to_ruler_edge(pos)
        if snapped_start is not None:
            self._ruler_snap_active = True
            pos = snapped_start
        else:
            self._ruler_snap_active = False
        pressure = self._smooth_pressure(pressure)
        pos = self._smooth_position(pos)
        self._ensure_scene_rect_for_point(pos)
        self._append_point(pos, pressure)
        self._last_input_pos = pos
        self._current_item = StrokeItem(self._current_stroke)
        # Match the reload path: default ink follows the active theme at draw
        # time, so a black stroke in dark mode shows white immediately instead
        # of flipping only after a reload.
        self._current_item.set_theme_mode(self.scene.theme_is_dark)
        self.scene.addItem(self._current_item)
        page_bounds_getter = getattr(self.scene, "page_bounds_rect", None)
        page_bounds = page_bounds_getter() if callable(page_bounds_getter) else None
        self._current_item.begin_preview(page_bounds)
        self._set_ink_overlay(True)
        self._preview_dirty = False
        self._preview_timer.start()
        self._hold_anchor_pos = QPointF(pos)
        self._arm_hold_timer()

    def on_move(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        if self._current_stroke is None or self._last_input_pos is None:
            return
        was_active = self._shape_recognition_active
        self._shape_recognition_active = self._should_enable_recognition(modifiers)
        if not self._shape_recognition_active and not self._hold_shape_recognized:
            self._stop_hold_timer()
        if self._ruler_snap_active:
            projected = self.scene.project_point_to_ruler_edge(pos)
            if projected is not None:
                pos = projected
        pos = self._smooth_position(pos)
        pressure = self._smooth_pressure(pressure)
        # Shift let go and taken again used to write the whole stroke off:
        # letting go set a flag that nothing cleared until the pen came up, so
        # the rest of the stroke could not snap however long it was held. The
        # countdown just restarts from wherever the pen is when shift returns.
        if (
            self._shape_recognition_active
            and not was_active
            and not self._hold_shape_recognized
        ):
            self._hold_anchor_pos = QPointF(pos)
            self._arm_hold_timer()
        if self._distance(self._last_input_pos, pos) < self._effective_min_move_distance():
            if self._hold_shape_recognized:
                self._update_hold_shape_adjustment(pos)
            return
        if self._hold_shape_recognized:
            self._last_input_pos = pos
            self._update_hold_shape_adjustment(pos)
            return
        self._refresh_hold_dwell(pos)
        self._ensure_scene_rect_for_point(pos)
        half_width = max(self.width * 0.5, 0.5)
        clipped = self.scene.clip_segment_to_page_bounds(
            self._last_input_pos, pos, margin=half_width
        )
        self._last_input_pos = pos
        if clipped is None:
            return
        clipped_start, clipped_end = clipped
        self._append_point(clipped_start, pressure)
        self._append_point(clipped_end, pressure)
        self._preview_dirty = True

    def on_release(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        if self._current_stroke is None:
            return

        self._stop_hold_timer()  # the pen is up; nothing more can be held

        if self._ruler_snap_active:
            projected = self.scene.project_point_to_ruler_edge(pos)
            if projected is not None:
                pos = projected
        pos = self._smooth_position(pos)
        pressure = self._smooth_pressure(pressure)
        self._ensure_scene_rect_for_point(pos)

        # Once a shape has been recognised the stroke's points *are* the shape,
        # so the lift touches neither of them.  Appending the nib's last
        # position to a "line" — which renders points[0] → points[-1] — swings
        # the whole line to wherever the pen left the glass, and pushes a stray
        # vertex into every closed form.  The shape is not re-derived either
        # unless the pen genuinely dragged it: the lift sample often lands a
        # few pixels out, and on its own that reads as the start of a resize.
        #
        # Keyed on the shape rather than on _hold_shape_recognized because the
        # two can come apart — a second press, a tool swap mid-stroke, anything
        # that clears the hold state leaves a snapped shape with the flag down.
        # This branch used to answer that by assigning ``shape = None``, which
        # is what handed the squiggle back after it had already snapped.
        if self._current_stroke.shape is not None:
            if self._hold_shape_recognized and self._has_moved_since_recognition:
                self._update_hold_shape_adjustment(pos)
        elif self._last_input_pos is not None:
            half_width = max(self.width * 0.5, 0.5)
            clipped = self.scene.clip_segment_to_page_bounds(
                self._last_input_pos, pos, margin=half_width
            )
            if clipped is not None:
                clipped_start, clipped_end = clipped
                self._append_point(clipped_start, pressure)
                self._append_point(clipped_end, pressure)

        self._commit_current_stroke()

    def _commit_current_stroke(self) -> None:
        """Land the in-flight stroke on the page, or take it off the scene.

        Split out of ``on_release`` because a release is not the only way a
        stroke ends.  A second press arriving mid-stroke — a synthesized mouse
        press behind an ignored tablet event is the usual source — and a tool
        swap under a stylus side button both used to walk away from the item:
        it stayed in the scene looking finished, but was never appended to
        ``page.strokes`` and never registered, so it could not be undone,
        erased or selected — and was gone at the next reload.
        """
        if self._current_stroke is None:
            self._reset_input_state()
            return
        item = self._current_item
        if item is None:
            self._reset_input_state()
            return

        self._set_ink_overlay(False)
        self._preview_timer.stop()
        self._preview_dirty = False
        item.end_preview()
        item.update_path()

        page = self.scene.current_page
        if page is not None and not self._current_stroke.is_empty():
            from ..media_item_graphics import MediaGraphicsItem

            stroke_rect = item.sceneBoundingRect()
            best_media = None
            max_area = 0.0
            scene_items = getattr(self.scene, "items", None)
            if callable(scene_items):
                for media_item in scene_items(stroke_rect):
                    if isinstance(media_item, MediaGraphicsItem):
                        intersect = media_item.sceneBoundingRect().intersected(
                            stroke_rect
                        )
                        area = intersect.width() * intersect.height()
                        if area > max_area:
                            max_area = area
                            best_media = media_item

            stroke_area = stroke_rect.width() * stroke_rect.height()
            if best_media is not None and max_area > stroke_area * 0.5:
                for pt in self._current_stroke.points:
                    local_pt = best_media.mapFromScene(QPointF(pt.x, pt.y))
                    pt.x = local_pt.x()
                    pt.y = local_pt.y()
                self._current_stroke.parent_uid = best_media.media_item.uid
                item.setParentItem(best_media)
                # Ensure the item itself is at (0,0) relative to parent,
                # since model points are now parent-relative.
                item.setPos(0, 0)
                item.update_path()

            page.strokes.append(self._current_stroke)
            self.scene.register_item(STROKE, item)
            self.scene.push_command(
                AddItems(
                    [Entry(STROKE, self._current_stroke, len(page.strokes) - 1)],
                    text="Draw stroke",
                )
            )
        else:
            self.scene.removeItem(item)

        self._reset_input_state()
