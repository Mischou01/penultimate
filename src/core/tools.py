"""Canvas tools — Pen, Eraser, Lasso Select.

Each tool is a strategy object that receives input events forwarded
from the CanvasView and manipulates the CanvasScene accordingly.
"""

from __future__ import annotations

import contextlib
import math
import time
from abc import ABC, abstractmethod
from dataclasses import replace
from enum import Enum, auto
from typing import Any, TYPE_CHECKING, TypeAlias

from PySide6.QtCore import QPointF, QRect, QRectF, QTimer, Qt
from PySide6.QtGui import (
    QColor,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QTextCursor,
    QTransform,
)
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsSceneMouseEvent,
    QGraphicsPathItem,
    QStyleOptionGraphicsItem,
    QWidget,
)

from .media_item_graphics import MediaGraphicsItem
from .text_box_item import TextBoxItem, text_box_at
from .page_header_item import PageHeaderItem
from ..model.stroke import Point, Stroke
from .restyle import highlight_color, highlight_range
from .stroke_item import StrokeItem, theme_ink
from .undo import MEDIA, STROKE, TEXT, AddItems, ChangeItems, Entry, Patch, RemoveItems

if TYPE_CHECKING:
    from PySide6.QtGui import QCursor

    from .canvas_scene import CanvasScene


KeyboardModifiers: TypeAlias = Qt.KeyboardModifier


def _count_label(count: int) -> str:
    return "item" if count == 1 else f"{count} items"


def _wrap_180(degrees: float) -> float:
    """Signed distance form of an angle: (-180, 180]."""
    return (degrees + 180.0) % 360.0 - 180.0


def _remove_overlay_item(
    scene: Any, item: QGraphicsItem | None, pad: float = 0.0
) -> None:
    """Take a transient item out of the scene and scrub the pixels it left.

    ``removeItem`` on its own can leave an item's pixels in the viewport
    buffer, from where they blit back into view on the next pan.  *pad* covers
    items whose scene rect understates their footprint on screen.
    """
    if item is None:
        return
    try:
        dirty = item.sceneBoundingRect().adjusted(-pad, -pad, pad, pad)
        remove = getattr(scene, "removeItem", None)
        if callable(remove):
            remove(item)
        repaint = getattr(scene, "repaint_vacated", None)
        if callable(repaint):
            repaint(dirty)
    except RuntimeError:  # the scene already took the C++ side down
        pass


def _describe_entries(entries: list[Entry], verb: str) -> str:
    return f"{verb} {_count_label(len(entries))}"


def _bypass_render_buffer(scene: Any, key: str, active: bool) -> None:
    """Ask the views to render live for the duration of a drag.

    A transform drag mutates the scene every frame, so the render buffer would
    re-render itself — margin included — for content the user is still moving.
    Cheaper to skip it and paint the viewport directly; see CanvasView's
    begin_render_bypass.  Best-effort: a scene with plain QGraphicsViews attached
    simply has nothing to bypass.
    """
    get_views = getattr(scene, "views", None)
    if not callable(get_views):
        return
    try:
        views = get_views()
    except RuntimeError:  # the scene's C++ side is already gone
        return
    name = "begin_render_bypass" if active else "end_render_bypass"
    for view in views:
        fn = getattr(view, name, None)
        if callable(fn):
            fn(key)


class ToolType(Enum):
    PEN = auto()
    HIGHLIGHTER = auto()
    ERASER = auto()
    SELECT = auto()
    TEXT = auto()
    RULER = auto()
    LASER = auto()
    FRAME = auto()  # presentation frame editing; not offered in the toolbar


# ─── Clicking into text ──────────────────────────────────────────────
#
# Shared by the text tool, the select tool's double-click and the view's own
# routing, so "which box did I just click, and where in it" has one answer
# everywhere instead of three that disagree at the edges.

_TEXT_CLICK_TOLERANCE_PX = 9.0


def text_click_tolerance(scene: Any) -> float:
    """The click slop around a text box, in scene units at the current zoom."""
    views = scene.views() if hasattr(scene, "views") else []
    if not views:
        return _TEXT_CLICK_TOLERANCE_PX
    transform = views[0].transform()
    scale = (
        math.hypot(transform.m11(), transform.m12())
        + math.hypot(transform.m21(), transform.m22())
    ) * 0.5
    if scale <= 1e-6:
        return _TEXT_CLICK_TOLERANCE_PX
    return _TEXT_CLICK_TOLERANCE_PX / scale


def place_caret_in_text_box(item: TextBoxItem, pos: QPointF) -> None:
    """Open *item* for editing with the caret at scene point *pos*."""
    local_pos = item.mapFromScene(pos)
    # An equation is a live model behind an image glyph, so clicking one puts
    # the caret back inside it rather than beside it.
    if item.reopen_math_at(local_pos):
        return
    # Re-opening a session that is already open would re-baseline the undo
    # bookend, turning one visit to the box into two history steps.
    if not item.is_editing():
        item.begin_editing()
    layout = item.document().documentLayout()
    offset = layout.hitTest(local_pos, Qt.HitTestAccuracy.ExactHit)
    if offset < 0:
        # Past the end of a line, or in the box's own padding: FuzzyHit is what
        # makes a click "anywhere on the box" still land somewhere sensible.
        offset = layout.hitTest(local_pos, Qt.HitTestAccuracy.FuzzyHit)
    if offset >= 0:
        cursor = item.textCursor()
        cursor.setPosition(offset)
        item.setTextCursor(cursor)


# ─── Base class ──────────────────────────────────────────────────────


class CanvasTool(ABC):
    """Abstract base for all canvas tools."""

    tool_type: ToolType

    def __init__(self, scene: CanvasScene):
        self.scene = scene
        self._cursor_cache: QCursor | None = None
        self._cursor_cache_key: tuple | None = None

    def _current_view_scale(self) -> float:
        views = self.scene.views() if hasattr(self.scene, "views") else []
        if not views:
            return 1.0
        t = views[0].transform()
        sx = math.hypot(t.m11(), t.m12())
        sy = math.hypot(t.m21(), t.m22())
        scale = (sx + sy) * 0.5
        return scale if scale > 1e-6 else 1.0

    def deactivate(self) -> None:
        return

    def on_view_scale_changed(self) -> None:
        """The view zoomed; refit anything the tool sizes in screen pixels."""
        return

    # ── Transient chrome, drawn by the view rather than owned by the scene ──
    #
    # The view keeps a rendered copy of the static page and blits it, which is
    # several times cheaper than rendering the page again.  Anything living in
    # the scene invalidates that copy the moment it moves, so a tool whose
    # gesture only drags chrome of its own draws it here instead: the page
    # underneath keeps blitting and the chrome is painted over the top.  It
    # also keeps that chrome out of exports and page renders, which only ever
    # wanted the page.

    def requires_live_render(self) -> bool:
        """True while this tool's gesture is changing the page beneath it."""
        return True

    def paint_overlay(self, painter: QPainter, rect: QRectF) -> None:
        """Draw the tool's own chrome above the page, in scene coordinates."""
        return

    def _view(self) -> Any | None:
        views = self.scene.views() if hasattr(self.scene, "views") else []
        return views[0] if views else None

    def _repaint_scene_rect(self, rect: QRectF) -> None:
        """Repaint just *rect* (scene units) — the overlay's footprint."""
        view = self._view()
        if view is None or rect.isNull():
            return
        viewport = view.viewport()
        if viewport is None:
            return
        # Pen widths are given in device pixels and antialiasing bleeds a little
        # past them, so the mapped rect is grown rather than trusted exactly.
        viewport.update(view.mapFromScene(rect).boundingRect().adjusted(-3, -3, 3, 3))

    def _cursor_key(self, dpr: float) -> tuple | None:
        """Everything that changes the cursor pixmap. None = no custom cursor."""
        return None

    def _build_cursor(self, dpr: float) -> QCursor:
        raise NotImplementedError

    def get_cursor(self) -> QCursor | Qt.CursorShape | None:
        """Return the tool cursor, rebuilding the pixmap only when it changes.

        Called on every hover event, and the *identity* of what comes back is
        what CanvasView tests before re-pushing the application override
        cursor — handing out a fresh QCursor per call makes that override pop
        and re-push at tablet event rate, which flashes the OS cursor through.
        """
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        dpr = float(app.devicePixelRatio()) if app is not None else 1.0
        key = self._cursor_key(dpr)
        if key is None:
            return None
        if key != self._cursor_cache_key or self._cursor_cache is None:
            self._cursor_cache = self._build_cursor(dpr)
            self._cursor_cache_key = key
        return self._cursor_cache

    @abstractmethod
    def on_press(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None: ...

    @abstractmethod
    def on_move(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None: ...

    @abstractmethod
    def on_release(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None: ...

    def on_double_click(self, pos: QPointF, modifiers: KeyboardModifiers) -> None:
        return


# ─── Pen Tool ────────────────────────────────────────────────────────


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
    # A recognised rectangle keeps the angle it was drawn at, except this close
    # to a quarter turn: nobody draws a "straight" box within a couple of
    # degrees by hand, so that residual tilt is a wobble, not an intent.
    _ORIENTATION_SNAP_DEG = 7.0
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
        from PySide6.QtGui import QPixmap, QCursor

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
    def _min_area_rect(
        samples: list[tuple[float, float]],
    ) -> tuple[float, float, float, float, float, float] | None:
        """Tightest enclosing box as ``(cx, cy, ux, uy, half_u, half_v)``.

        Rotating calipers over the convex hull: a minimum-area rectangle always
        shares a side with a hull edge, so trying each edge in turn is exact.
        PCA is no substitute here — on a square the covariance is isotropic and
        its principal axis is whichever way the sampling noise leans.

        The frame is canonical: ``u`` is whichever of the box's four side
        directions lies within 45° of the canvas +x axis, so a box's angle is
        stable to read (and an upright one reports 0) rather than depending on
        which hull edge happened to win the tie.

        ``None`` when the samples are degenerate (collinear or coincident),
        which leaves the caller its axis-aligned fallback.
        """
        pts = sorted(set(samples))
        if len(pts) < 3:
            return None

        def hull_half(seq: list[tuple[float, float]]) -> list[tuple[float, float]]:
            out: list[tuple[float, float]] = []
            for px, py in seq:
                while len(out) >= 2:
                    (ax, ay), (bx, by) = out[-2], out[-1]
                    if (bx - ax) * (py - ay) - (by - ay) * (px - ax) > 0.0:
                        break
                    out.pop()
                out.append((px, py))
            return out

        hull = hull_half(pts)[:-1] + hull_half(pts[::-1])[:-1]
        if len(hull) < 3:
            return None

        best: tuple[float, float, float, float, float, float] | None = None
        best_area = float("inf")
        for idx, (ax, ay) in enumerate(hull):
            bx, by = hull[(idx + 1) % len(hull)]
            ex = bx - ax
            ey = by - ay
            edge_len = math.hypot(ex, ey)
            if edge_len <= 1e-9:
                continue
            ex /= edge_len
            ey /= edge_len
            us = [x * ex + y * ey for x, y in hull]
            vs = [y * ex - x * ey for x, y in hull]
            u_min, u_max = min(us), max(us)
            v_min, v_max = min(vs), max(vs)
            area = (u_max - u_min) * (v_max - v_min)
            if area < best_area:
                best_area = area
                cu = (u_min + u_max) * 0.5
                cv = (v_min + v_max) * 0.5
                best = (
                    cu * ex - cv * ey,
                    cu * ey + cv * ex,
                    ex,
                    ey,
                    (u_max - u_min) * 0.5,
                    (v_max - v_min) * 0.5,
                )
        if best is None:
            return None

        cx, cy, ux, uy, half_u, half_v = best
        angle = math.atan2(uy, ux)
        quarter = round(angle / (math.pi * 0.5))
        if quarter % 2:  # u and v traded places
            half_u, half_v = half_v, half_u
        angle -= quarter * math.pi * 0.5
        return (cx, cy, math.cos(angle), math.sin(angle), half_u, half_v)

    @staticmethod
    def _simplify_points_for_recognition(points: list[Point]) -> list[Point]:
        if len(points) <= 3:
            return points

        min_step = 1.6
        deduped: list[Point] = [points[0]]
        for point in points[1:]:
            last = deduped[-1]
            if math.hypot(point.x - last.x, point.y - last.y) >= min_step:
                deduped.append(point)
            else:
                deduped[-1] = point

        if len(deduped) <= 3:
            return deduped

        max_samples = 128
        if len(deduped) <= max_samples:
            return deduped

        stride = max(1, math.ceil(len(deduped) / max_samples))
        sampled = [deduped[0]]
        for idx in range(stride, len(deduped) - 1, stride):
            sampled.append(deduped[idx])
        sampled.append(deduped[-1])
        return sampled

    @staticmethod
    def _smooth_points_for_recognition(points: list[Point]) -> list[Point]:
        point_count = len(points)
        if point_count < 5:
            return points
        if point_count <= 8:
            return points

        side_weight = 0.25
        if point_count <= 20:
            side_weight = 0.2
        center_weight = 1.0 - (2.0 * side_weight)

        smoothed = [points[0]]
        for idx in range(1, point_count - 1):
            prev = points[idx - 1]
            cur = points[idx]
            nxt = points[idx + 1]
            smoothed.append(
                Point(
                    prev.x * side_weight + cur.x * center_weight + nxt.x * side_weight,
                    prev.y * side_weight + cur.y * center_weight + nxt.y * side_weight,
                    cur.pressure,
                    cur.timestamp,
                )
            )
        smoothed.append(points[-1])
        return smoothed

    @staticmethod
    def _resample_by_arc_length(
        points: list[Point], count: int
    ) -> list[tuple[float, float]]:
        """Evenly redistribute *count* samples along the path by arc length.

        Endpoints are preserved exactly; this strips the speed-dependent point
        clustering of raw input so a spline through the result follows the drawn
        trajectory without inheriting its jitter."""
        if count < 2 or len(points) < 2:
            return [(p.x, p.y) for p in points]
        cumulative = [0.0]
        for i in range(1, len(points)):
            cumulative.append(
                cumulative[-1]
                + math.hypot(points[i].x - points[i - 1].x, points[i].y - points[i - 1].y)
            )
        total = cumulative[-1]
        if total <= 1e-9:
            return [(points[0].x, points[0].y), (points[-1].x, points[-1].y)]
        out: list[tuple[float, float]] = []
        step = total / (count - 1)
        seg = 0
        for k in range(count):
            target = total if k == count - 1 else k * step
            while seg < len(points) - 2 and cumulative[seg + 1] < target:
                seg += 1
            seg_len = cumulative[seg + 1] - cumulative[seg]
            ratio = 0.0 if seg_len <= 1e-12 else (target - cumulative[seg]) / seg_len
            x = points[seg].x + (points[seg + 1].x - points[seg].x) * ratio
            y = points[seg].y + (points[seg + 1].y - points[seg].y) * ratio
            out.append((x, y))
        return out

    @staticmethod
    def _polyline_length(points: list[Point]) -> float:
        return sum(
            math.hypot(points[i].x - points[i - 1].x, points[i].y - points[i - 1].y)
            for i in range(1, len(points))
        )

    @staticmethod
    def _taubin_smooth(
        nodes: list[tuple[float, float]],
        passes: int,
        lam: float = 0.55,
        mu: float = -0.58,
    ) -> list[tuple[float, float]]:
        """Shrink-free low-pass smoothing of an open polyline (endpoints pinned).

        A plain moving average drags an arc toward its chord, flattening the very
        curvature we want to keep. Taubin's λ/μ pair (a positive smoothing step
        followed by a negative 'un-shrink' step) strips high-frequency wobble and
        local hiccups while preserving the overall trajectory, so the result reads
        as a clean curve rather than a slightly-less-jittery one."""
        if len(nodes) < 5:
            return nodes
        pts = list(nodes)
        for _ in range(passes):
            for factor in (lam, mu):
                updated = [pts[0]]
                for i in range(1, len(pts) - 1):
                    lx = (pts[i - 1][0] + pts[i + 1][0]) * 0.5 - pts[i][0]
                    ly = (pts[i - 1][1] + pts[i + 1][1]) * 0.5 - pts[i][1]
                    updated.append((pts[i][0] + factor * lx, pts[i][1] + factor * ly))
                updated.append(pts[-1])
                pts = updated
        return pts

    @classmethod
    def _smooth_curve_control_points(
        cls, points: list[Point], diagonal: float
    ) -> list[tuple[float, float]]:
        """Sparse, smooth control points for a beautified freehand curve.

        Arc-length resampling to a handful of nodes plus shrink-free Taubin
        smoothing keeps the curve's overall path while erasing hand-wobble and
        local hiccups — the renderer then draws a centripetal Catmull-Rom spline
        through these nodes."""
        path_len = cls._polyline_length(points)
        spacing = max(9.0, diagonal * 0.07)
        count = int(round(path_len / spacing)) + 1
        count = max(4, min(count, 40))
        sampled = cls._resample_by_arc_length(points, count)
        # More nodes = finer sampling = more high-frequency content to wash out,
        # so scale the iteration count with node density (bounded).
        passes = max(4, min(10, len(sampled) // 3))
        return cls._taubin_smooth(sampled, passes)

    @staticmethod
    def _trim_trailing_hook_for_recognition(points: list[Point]) -> list[Point]:
        if len(points) < 10:
            return points

        xs = [point.x for point in points]
        ys = [point.y for point in points]
        diagonal = math.hypot(max(xs) - min(xs), max(ys) - min(ys))
        if diagonal <= 1e-6:
            return points

        start = points[0]
        end = points[-1]
        end_to_start = math.hypot(end.x - start.x, end.y - start.y)
        window = max(6, min(len(points) // 5, 20))
        scan_start = len(points) - window - 1

        best_idx = -1
        best_dist = float("inf")
        for idx in range(scan_start, len(points) - 1):
            point = points[idx]
            dist = math.hypot(point.x - start.x, point.y - start.y)
            if dist < best_dist:
                best_dist = dist
                best_idx = idx

        if best_idx <= 0:
            return points

        hook_path_len = 0.0
        for idx in range(best_idx + 1, len(points)):
            a = points[idx - 1]
            b = points[idx]
            hook_path_len += math.hypot(b.x - a.x, b.y - a.y)

        close_threshold = max(15.0, diagonal * 0.22)
        hook_len_threshold = max(20.0, diagonal * 0.26)
        if (
            best_dist <= close_threshold
            and end_to_start > best_dist * 1.2
            and hook_path_len <= hook_len_threshold
        ):
            return points[: best_idx + 1]

        return points

    def _preprocess_points_for_recognition(self, points: list[Point]) -> list[Point]:
        prepped = self._simplify_points_for_recognition(points)
        if len(prepped) < 3:
            return prepped
        prepped = self._trim_trailing_hook_for_recognition(prepped)
        prepped = self._smooth_points_for_recognition(prepped)
        return prepped

    @staticmethod
    def _rdp_simplify(points: list[Point], epsilon: float) -> list[Point]:
        if len(points) <= 2:
            return points

        def distance_to_segment(point: Point, start: Point, end: Point) -> float:
            dx = end.x - start.x
            dy = end.y - start.y
            denom = dx * dx + dy * dy
            if denom <= 1e-12:
                return math.hypot(point.x - start.x, point.y - start.y)
            t = ((point.x - start.x) * dx + (point.y - start.y) * dy) / denom
            t = max(0.0, min(1.0, t))
            proj_x = start.x + dx * t
            proj_y = start.y + dy * t
            return math.hypot(point.x - proj_x, point.y - proj_y)

        max_dist = 0.0
        max_idx = -1
        for idx in range(1, len(points) - 1):
            dist = distance_to_segment(points[idx], points[0], points[-1])
            if dist > max_dist:
                max_dist = dist
                max_idx = idx

        if max_idx <= 0 or max_dist <= epsilon:
            return [points[0], points[-1]]

        left = PenTool._rdp_simplify(points[: max_idx + 1], epsilon)
        right = PenTool._rdp_simplify(points[max_idx:], epsilon)
        return left[:-1] + right

    @staticmethod
    def _total_abs_turn(points: list[Point], *, closed: bool) -> float:
        if len(points) < 3:
            return 0.0

        vectors: list[tuple[float, float]] = []
        for idx in range(1, len(points)):
            dx = points[idx].x - points[idx - 1].x
            dy = points[idx].y - points[idx - 1].y
            if math.hypot(dx, dy) > 1e-6:
                vectors.append((dx, dy))
        if closed:
            dx = points[0].x - points[-1].x
            dy = points[0].y - points[-1].y
            if math.hypot(dx, dy) > 1e-6:
                vectors.append((dx, dy))

        if len(vectors) < 2:
            return 0.0

        total = 0.0
        count = len(vectors)
        limit = count if closed else count - 1
        for idx in range(limit):
            v1x, v1y = vectors[idx]
            v2x, v2y = vectors[(idx + 1) % count]
            cross = v1x * v2y - v1y * v2x
            dot = v1x * v2x + v1y * v2y
            total += abs(math.atan2(cross, dot))
        return total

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

    # Open shapes: the angle is the one their two ends make.
    _DIRECTIONAL_SHAPES = {"line", "arrow", "double_arrow", "curved_arrow", "curve"}

    @classmethod
    def _shape_principal_angle(cls, shape: str, points: list[Point]) -> float:
        """Which way the freshly recognised shape points, in canvas degrees.

        Snapping the *turn* alone would only line up shapes that came out
        axis-aligned; a line snapped at 37° would go to 127°, not upright.
        Adding this in makes "on an axis" mean the canvas's axes for
        everything.

        A triangle is deliberately absent: its vertices are ordered by angle
        about the centroid, so "vertex 0" is one of three arbitrary choices and
        a quarter-turn latch on it would land somewhere unrelated to its base.
        """
        if len(points) < 2:
            return 0.0
        if shape in cls._DIRECTIONAL_SHAPES:
            tail, head = points[0], points[-1]
        elif shape == "rectangle":
            tail, head = points[0], points[1]  # one side of the box
        elif shape == "ellipse":
            # Vertex 0 sits on one end of the major axis and the opposite
            # vertex on the other; the ring's closing duplicate is not a vertex.
            tail, head = points[(len(points) - 1) // 2], points[0]
        else:
            return 0.0
        return math.degrees(math.atan2(head.y - tail.y, head.x - tail.x))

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
            self._recognize_shape(
                self._current_stroke,
                self._trim_dwell_tail(
                    self._current_stroke.points,
                    self._hold_anchor_pos,
                    self._hold_dwell_radius(),
                ),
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
        self._hold_shape_principal = self._shape_principal_angle(shape, points)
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
            from .media_item_graphics import MediaGraphicsItem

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

    def _recognize_shape(
        self, stroke: Stroke, points: list[Point] | None = None
    ) -> tuple[str, list[Point]] | None:
        raw_points = stroke.points if points is None else points
        if len(raw_points) < 3:
            return None

        dense_points = self._preprocess_points_for_recognition(raw_points)
        if len(dense_points) < 3:
            return None

        start = dense_points[0]
        end = dense_points[-1]
        raw_start = raw_points[0]
        raw_end = raw_points[-1]
        chord = math.hypot(end.x - start.x, end.y - start.y)
        path_len = 0.0
        for i in range(1, len(dense_points)):
            dx = dense_points[i].x - dense_points[i - 1].x
            dy = dense_points[i].y - dense_points[i - 1].y
            path_len += math.hypot(dx, dy)

        xs = [p.x for p in dense_points]
        ys = [p.y for p in dense_points]
        x_min, x_max = min(xs), max(xs)
        y_min, y_max = min(ys), max(ys)
        w = x_max - x_min
        h = y_max - y_min
        diagonal = math.hypot(w, h)
        if diagonal < 8.0:
            return None

        close_dist = math.hypot(end.x - start.x, end.y - start.y)
        close_threshold = max(17.0, diagonal * 0.24)
        is_closed = close_dist <= close_threshold
        if not is_closed and chord > 1e-6:
            line_ratio = path_len / chord
            if line_ratio >= 2.0 and close_dist <= max(28.0, diagonal * 0.32):
                is_closed = True

        avg_pressure = sum(p.pressure for p in raw_points) / len(raw_points)
        t0 = raw_points[0].timestamp
        t1 = raw_points[-1].timestamp

        def wrap_distance(a: int, b: int, size: int) -> int:
            d = abs(a - b)
            return min(d, size - d)

        def resample_closed_path(
            poly_points: list[Point], sample_count: int
        ) -> list[tuple[float, float]]:
            if len(poly_points) < 3 or sample_count < 3:
                return []

            vertices = [(point.x, point.y) for point in poly_points]
            if (
                len(vertices) >= 2
                and math.hypot(
                    vertices[0][0] - vertices[-1][0],
                    vertices[0][1] - vertices[-1][1],
                )
                <= 1e-6
            ):
                vertices = vertices[:-1]
            if len(vertices) < 3:
                return []

            segment_lengths: list[float] = []
            cumulative = [0.0]
            for idx in range(len(vertices)):
                x0, y0 = vertices[idx]
                x1, y1 = vertices[(idx + 1) % len(vertices)]
                length = math.hypot(x1 - x0, y1 - y0)
                segment_lengths.append(length)
                cumulative.append(cumulative[-1] + length)
            total_length = cumulative[-1]
            if total_length <= 1e-6:
                return []

            step = total_length / sample_count
            samples: list[tuple[float, float]] = []
            seg_idx = 0
            for k in range(sample_count):
                target = k * step
                while (
                    seg_idx < len(segment_lengths) - 1
                    and cumulative[seg_idx + 1] < target
                ):
                    seg_idx += 1
                seg_len = segment_lengths[seg_idx]
                start_d = cumulative[seg_idx]
                ratio = 0.0 if seg_len <= 1e-12 else (target - start_d) / seg_len
                x0, y0 = vertices[seg_idx]
                x1, y1 = vertices[(seg_idx + 1) % len(vertices)]
                samples.append((x0 + (x1 - x0) * ratio, y0 + (y1 - y0) * ratio))
            return samples

        def circular_smooth(values: list[float], window: int) -> list[float]:
            if not values:
                return []
            radius = max(0, window // 2)
            if radius == 0:
                return values[:]
            size = len(values)
            out: list[float] = []
            for idx in range(size):
                total = 0.0
                count = 0
                for off in range(-radius, radius + 1):
                    total += values[(idx + off) % size]
                    count += 1
                out.append(total / count)
            return out

        def strong_peak_indices(values: list[float]) -> list[int]:
            size = len(values)
            if size < 3:
                return []
            mean_value = sum(values) / size
            std_value = math.sqrt(
                sum((value - mean_value) ** 2 for value in values) / size
            )
            lookaround = max(3, size // 12)
            min_sep = max(6, size // 7)
            prominence_threshold = max(mean_value * 0.08, std_value * 0.8)

            candidates: list[tuple[float, int]] = []
            for idx in range(size):
                prev_v = values[(idx - 1) % size]
                curr_v = values[idx]
                next_v = values[(idx + 1) % size]
                if not (curr_v > prev_v and curr_v >= next_v):
                    continue

                left_min = min(
                    values[(idx - off) % size] for off in range(1, lookaround + 1)
                )
                right_min = min(
                    values[(idx + off) % size] for off in range(1, lookaround + 1)
                )
                prominence = curr_v - max(left_min, right_min)
                if prominence >= prominence_threshold:
                    candidates.append((prominence, idx))

            candidates.sort(reverse=True)
            selected: list[int] = []
            for _, idx in candidates:
                if all(wrap_distance(idx, prev, size) >= min_sep for prev in selected):
                    selected.append(idx)
            selected.sort()
            return selected

        def build_closed_shape_points(
            vertices: list[tuple[float, float]],
        ) -> list[Point]:
            if not vertices:
                return []
            out: list[Point] = []
            count = len(vertices)
            duration = t1 - t0
            for idx, (x, y) in enumerate(vertices):
                out.append(Point(x, y, avg_pressure, t0 + duration * (idx / count)))
            first_x, first_y = vertices[0]
            out.append(Point(first_x, first_y, avg_pressure, t1))
            return out

        def make_rectangle_vertices(
            samples: list[tuple[float, float]],
        ) -> list[tuple[float, float]]:
            # Built on the tightest enclosing box rather than the axis-aligned
            # one, which used to stand every tilted rectangle upright.  The
            # ellipse branch below has always kept its drawn angle (it rides the
            # principal axes); this is the same promise for corners.
            fit = self._min_area_rect(samples)
            if fit is None:
                fit = (
                    (x_min + x_max) / 2.0,
                    (y_min + y_max) / 2.0,
                    1.0,
                    0.0,
                    w / 2.0,
                    h / 2.0,
                )
            cx, cy, ux, uy, half_u, half_v = fit

            angle = math.degrees(math.atan2(uy, ux))
            residual = angle - round(angle / 90.0) * 90.0
            if abs(residual) <= self._ORIENTATION_SNAP_DEG:
                angle -= residual
            ux = math.cos(math.radians(angle))
            uy = math.sin(math.radians(angle))
            vx, vy = -uy, ux

            # Snap a near-square box to a perfect square, mirroring the
            # ellipse→circle snap below.  Measured along the box's own sides,
            # so a tilted square reads as square.
            longer = max(half_u, half_v)
            if longer > 0 and (longer - min(half_u, half_v)) / longer <= 0.18:
                half_u = half_v = (half_u + half_v) / 2.0

            return [
                (
                    cx + su * half_u * ux + sv * half_v * vx,
                    cy + su * half_u * uy + sv * half_v * vy,
                )
                for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1))
            ]

        closed_path_len = path_len + close_dist

        if not is_closed and chord > 1e-6:
            line_ratio = path_len / chord if chord > 0 else float("inf")
            if line_ratio <= 1.08 and path_len >= 24.0:
                max_dev = 0.0
                for p in dense_points:
                    max_dev = max(max_dev, self._distance_to_line(p, start, end))
                if max_dev <= max(3.2, diagonal * 0.04):
                    return (
                        "line",
                        [
                            Point(
                                raw_start.x,
                                raw_start.y,
                                raw_start.pressure,
                                raw_start.timestamp,
                            ),
                            Point(
                                raw_end.x,
                                raw_end.y,
                                raw_end.pressure,
                                raw_end.timestamp,
                            ),
                        ],
                    )

            arrow = self._recognize_arrow(
                dense_points, diagonal, avg_pressure, t0, t1
            )
            if arrow is not None:
                return arrow

            axes = self._recognize_axes(
                dense_points, diagonal, avg_pressure, t0, t1
            )
            if axes is not None:
                return axes

            # Smoothed freehand curve: beautify a deliberate open curve while
            # keeping the drawn shape. The min-deviation rejects what was
            # essentially a straight line; the turn limit rejects scribbles/loops
            # and is measured on the *smoothed* control points so hand-wobble
            # can't inflate it past the threshold.
            if path_len >= 30.0 and 1.02 <= line_ratio <= 4.0:
                max_dev = max(
                    self._distance_to_line(p, start, end) for p in dense_points
                )
                if max_dev >= max(3.0, diagonal * 0.03):
                    control = self._smooth_curve_control_points(dense_points, diagonal)
                    if len(control) >= 2:
                        duration = t1 - t0
                        denom = max(1, len(control) - 1)
                        control_points = [
                            Point(x, y, avg_pressure, t0 + duration * (i / denom))
                            for i, (x, y) in enumerate(control)
                        ]
                        open_turn = self._total_abs_turn(
                            control_points, closed=False
                        ) / (2.0 * math.pi)
                        if open_turn <= 1.25:
                            return ("curve", control_points)
            return None

        if w < 12.0 or h < 12.0:
            return None

        closed_points = (
            dense_points[:-1]
            if len(dense_points) >= 4 and close_dist <= max(12.0, diagonal * 0.08)
            else dense_points
        )
        if len(closed_points) < 4:
            return None

        axis_bbox_perimeter = 2.0 * (w + h)
        if axis_bbox_perimeter <= 1e-6:
            return None
        if closed_path_len / axis_bbox_perimeter > 2.75:
            return None

        turn_complexity = self._total_abs_turn(closed_points, closed=True) / (
            2.0 * math.pi
        )

        resampled_world = resample_closed_path(closed_points, 64)
        if len(resampled_world) != 64:
            return None

        center_x = sum(x for x, _ in resampled_world) / len(resampled_world)
        center_y = sum(y for _, y in resampled_world) / len(resampled_world)

        cov_xx = 0.0
        cov_xy = 0.0
        cov_yy = 0.0
        for x, y in resampled_world:
            dx = x - center_x
            dy = y - center_y
            cov_xx += dx * dx
            cov_xy += dx * dy
            cov_yy += dy * dy
        inv_n = 1.0 / len(resampled_world)
        cov_xx *= inv_n
        cov_xy *= inv_n
        cov_yy *= inv_n

        trace = cov_xx + cov_yy
        det = cov_xx * cov_yy - cov_xy * cov_xy
        discr = max(0.0, 0.25 * trace * trace - det)
        eig1 = 0.5 * trace + math.sqrt(discr)

        if abs(cov_xy) > 1e-9:
            ux = eig1 - cov_yy
            uy = cov_xy
        elif cov_xx >= cov_yy:
            ux, uy = 1.0, 0.0
        else:
            ux, uy = 0.0, 1.0
        norm_u = math.hypot(ux, uy)
        if norm_u <= 1e-12:
            return None
        ux /= norm_u
        uy /= norm_u
        vx = -uy
        vy = ux

        local_points: list[tuple[float, float]] = []
        extent_x = 0.0
        extent_y = 0.0
        for x, y in resampled_world:
            dx = x - center_x
            dy = y - center_y
            lx = dx * ux + dy * uy
            ly = dx * vx + dy * vy
            local_points.append((lx, ly))
            extent_x = max(extent_x, abs(lx))
            extent_y = max(extent_y, abs(ly))

        if extent_x <= 1e-6 or extent_y <= 1e-6:
            return None

        normalized: list[tuple[float, float]] = [
            (lx / extent_x, ly / extent_y) for lx, ly in local_points
        ]
        radial = [math.hypot(nx, ny) for nx, ny in normalized]
        radial = circular_smooth(radial, 5)
        mean_r = sum(radial) / len(radial)
        if mean_r <= 1e-6:
            return None
        std_r = math.sqrt(sum((r - mean_r) ** 2 for r in radial) / len(radial))
        flatness = std_r / mean_r
        amplitude = (max(radial) - min(radial)) / mean_r

        def from_normalized(nx: float, ny: float) -> tuple[float, float]:
            lx = nx * extent_x
            ly = ny * extent_y
            return (
                center_x + lx * ux + ly * vx,
                center_y + lx * uy + ly * vy,
            )

        peak_indices = strong_peak_indices(radial)

        signed_area = 0.0
        sample_count = len(normalized)
        for idx in range(sample_count):
            x0, y0 = normalized[idx]
            x1, y1 = normalized[(idx + 1) % sample_count]
            signed_area += (x0 * y1) - (x1 * y0)
        normalized_fill_ratio = abs(0.5 * signed_area) / 4.0

        if turn_complexity > 3.4 and not (
            flatness <= 0.11
            and amplitude <= 0.14
            and normalized_fill_ratio >= 0.66
            and len(peak_indices) <= 6
        ):
            return None

        peak_gap_cv: float | None = None
        if len(peak_indices) == 3:
            sorted_peaks = sorted(peak_indices)
            cyclic_gaps = [
                sorted_peaks[1] - sorted_peaks[0],
                sorted_peaks[2] - sorted_peaks[1],
                sample_count - sorted_peaks[2] + sorted_peaks[0],
            ]
            mean_gap = sum(cyclic_gaps) / len(cyclic_gaps)
            if mean_gap > 1e-9:
                std_gap = math.sqrt(
                    sum((gap - mean_gap) ** 2 for gap in cyclic_gaps) / len(cyclic_gaps)
                )
                peak_gap_cv = std_gap / mean_gap

        if len(peak_indices) == 4 and amplitude >= 0.2 and turn_complexity <= 1.9:
            return (
                "rectangle",
                build_closed_shape_points(make_rectangle_vertices(resampled_world)),
            )

        if (
            len(peak_indices) == 3
            and normalized_fill_ratio >= 0.72
            and turn_complexity <= 1.9
            and amplitude >= 0.18
            and flatness >= 0.15
            and peak_gap_cv is not None
            and peak_gap_cv >= 0.20
        ):
            return (
                "rectangle",
                build_closed_shape_points(make_rectangle_vertices(resampled_world)),
            )

        if (
            len(peak_indices) == 3
            and amplitude >= 0.24
            and flatness >= 0.14
            and normalized_fill_ratio <= 0.66
            and turn_complexity <= 2.05
            and (peak_gap_cv is None or peak_gap_cv <= 0.35)
        ):
            tri_vertices = [resampled_world[idx] for idx in peak_indices]
            tri_cx = sum(x for x, _ in tri_vertices) / 3.0
            tri_cy = sum(y for _, y in tri_vertices) / 3.0
            tri_vertices.sort(key=lambda p: math.atan2(p[1] - tri_cy, p[0] - tri_cx))
            return ("triangle", build_closed_shape_points(tri_vertices))

        ellipse_primary = (
            flatness <= 0.14
            and amplitude <= 0.33
            and len(peak_indices) <= 4
            and turn_complexity <= 2.55
            and normalized_fill_ratio >= 0.65
        )
        ellipse_fallback = (
            flatness <= 0.25
            and amplitude <= 0.42
            and len(peak_indices) <= 7
            and turn_complexity <= 3.05
            and normalized_fill_ratio >= 0.60
            and not (len(peak_indices) >= 4 and amplitude >= 0.22)
        )
        ellipse_high_turn_smooth = (
            turn_complexity <= 6.2
            and flatness <= 0.035
            and amplitude <= 0.08
            and normalized_fill_ratio >= 0.70
            and len(peak_indices) <= 2
        )

        if ellipse_primary or ellipse_fallback or ellipse_high_turn_smooth:
            diff = abs(extent_x - extent_y)
            max_extent = max(extent_x, extent_y)
            if max_extent > 0 and (diff / max_extent) <= 0.15:
                avg_extent = (extent_x + extent_y) / 2.0
                extent_x = avg_extent
                extent_y = avg_extent

            ellipse_vertices: list[tuple[float, float]] = []
            segments = 64
            for idx in range(segments):
                angle = (2.0 * math.pi * idx) / segments
                ellipse_vertices.append(
                    from_normalized(math.cos(angle), math.sin(angle))
                )
            return ("ellipse", build_closed_shape_points(ellipse_vertices))

        return None

    @staticmethod
    def _distance_to_line(p: Point, a: Point, b: Point) -> float:
        dx = b.x - a.x
        dy = b.y - a.y
        denom = math.hypot(dx, dy)
        if denom <= 1e-6:
            return math.hypot(p.x - a.x, p.y - a.y)
        return abs(dy * p.x - dx * p.y + b.x * a.y - b.y * a.x) / denom

    @staticmethod
    def _peel_arrowhead(
        verts: list[Point], min_shaft: float
    ) -> tuple[int, int] | None:
        """Peel a 1–2 barb arrowhead off the END of *verts*.

        Returns ``(tip_index, barb_count)`` for the smallest split where
        ``verts[tip_index:]`` is a valid head — short segments folding back
        against the shaft's *local* end direction — and ``verts[:tip_index + 1]``
        is a shaft of at least *min_shaft* path length.  Using the local end
        direction rather than the global tail→tip chord is what lets a *curved*
        shaft's head be found: the barbs fold back from the end tangent, which on
        a bent shaft points nowhere near the chord.  ``None`` if there's no head.
        """
        n = len(verts)
        # The head is at most three trailing vertices: barb, return-to-tip, barb.
        for tip_idx in range(max(1, n - 4), n - 1):
            shaft = verts[: tip_idx + 1]
            shaft_len = PenTool._polyline_length(shaft)
            if shaft_len < min_shaft:
                continue
            tip = verts[tip_idx]
            fx = tip.x - verts[tip_idx - 1].x
            fy = tip.y - verts[tip_idx - 1].y
            flen = math.hypot(fx, fy)
            if flen <= 1e-6:
                continue
            fx /= flen
            fy /= flen
            # A barb is identified by *folding back*, not by length: on a curved
            # shaft the head is small next to the long arc, so a length-scaled
            # floor would wrongly swallow it. min_barb only fends off tiny
            # pen-lift hooks; return_tol skips the near-tip return of a V head.
            min_barb = max(9.0, 0.05 * shaft_len)
            return_tol = max(14.0, 0.12 * shaft_len)
            barb_count = 0
            valid = True
            for hv in verts[tip_idx + 1:]:
                bx = hv.x - tip.x
                by = hv.y - tip.y
                blen = math.hypot(bx, by)
                if blen > 0.65 * shaft_len:
                    valid = False
                    break  # spills past the head ⇒ wrong tip, not an arrowhead
                cos_fwd = (bx * fx + by * fy) / blen if blen > 1e-6 else 1.0
                # ~10°–67° off the reverse axis ⇒ cos ∈ [-0.985, -0.40]; rejects
                # the gentler splay of ✓ / V / L corners and a straight backtrack.
                if -0.985 <= cos_fwd <= -0.40 and blen >= min_barb:
                    barb_count += 1
                elif blen <= return_tol:
                    continue  # near-tip return between two barbs, or a tiny hook
                else:
                    valid = False
                    break  # long & non-folding ⇒ shaft, not part of the head
            if valid and 1 <= barb_count <= 2:
                return tip_idx, barb_count
        return None

    def _recognize_arrow(
        self,
        points: list[Point],
        diagonal: float,
        avg_pressure: float,
        t0: float,
        t1: float,
    ) -> tuple[str, list[Point]] | None:
        """Detect a single-stroke arrow from an open path.

        RDP-simplify, then peel an arrowhead off the END of the stroke (1–2 barbs
        folding back from the shaft's local end direction).  If the START carries
        a head too and the shaft between them is straight ⇒ ``"double_arrow"``.
        Otherwise a straight shaft ⇒ ``"arrow"`` and a bent one ⇒
        ``"curved_arrow"`` (smoothed shaft control points; head synthesised at the
        last point).  Returns ``None`` when it isn't arrow-shaped so ambiguous
        strokes fall through to curve recognition.
        """
        if len(points) < 3:
            return None
        epsilon = max(2.0, diagonal * 0.045)
        verts = PenTool._rdp_simplify(points, epsilon)
        n = len(verts)
        if n < 3:
            return None
        min_shaft = max(26.0, diagonal * 0.22)

        def make_points(coords: list[tuple[float, float]]) -> list[Point]:
            m = len(coords)
            denom = max(1, m - 1)
            return [
                Point(x, y, avg_pressure, t0 + (t1 - t0) * (i / denom))
                for i, (x, y) in enumerate(coords)
            ]

        end = self._peel_arrowhead(verts, min_shaft)
        if end is None:
            return None
        end_tip = end[0]

        # A head at the START as well ⇒ candidate double arrow (peel the reversed
        # list, then map the tip index back into the original orientation).
        start = self._peel_arrowhead(list(reversed(verts)), min_shaft)
        start_tip = (n - 1 - start[0]) if start is not None else 0
        if start is not None and start_tip >= end_tip:
            start = None
            start_tip = 0

        tail = verts[start_tip]
        tip = verts[end_tip]
        shaft_verts = verts[start_tip : end_tip + 1]
        if len(shaft_verts) < 2:
            return None
        chord = math.hypot(tip.x - tail.x, tip.y - tail.y)
        max_dev = (
            max(self._distance_to_line(v, tail, tip) for v in shaft_verts)
            if chord > 1e-6
            else 0.0
        )
        straight = max_dev <= max(3.5, self._polyline_length(shaft_verts) * 0.06)

        if start is not None and straight:
            return ("double_arrow", make_points([(tail.x, tail.y), (tip.x, tip.y)]))
        if straight:
            return ("arrow", make_points([(tail.x, tail.y), (tip.x, tip.y)]))

        # Curved single arrow: head at the end, shaft is the (curved) run from the
        # drawn start to the tip.  A spurious start-head on a curved shaft is
        # ignored — double curved arrows aren't something people draw in one go.
        shaft_verts = verts[: end_tip + 1]
        turn = self._total_abs_turn(shaft_verts, closed=False) / (2.0 * math.pi)
        if turn > 1.1:
            return None
        tip_dense = min(
            range(len(points)),
            key=lambda i: math.hypot(points[i].x - tip.x, points[i].y - tip.y),
        )
        shaft_dense = points[: tip_dense + 1]
        if len(shaft_dense) < 3:
            return None
        sxs = [p.x for p in shaft_dense]
        sys = [p.y for p in shaft_dense]
        shaft_diag = math.hypot(max(sxs) - min(sxs), max(sys) - min(sys))
        control = self._smooth_curve_control_points(shaft_dense, shaft_diag)
        if len(control) < 2:
            return None
        control[-1] = (tip.x, tip.y)  # crisp head anchor for the synthesised barbs
        return ("curved_arrow", make_points(control))

    def _recognize_axes(
        self,
        points: list[Point],
        diagonal: float,
        avg_pressure: float,
        t0: float,
        t1: float,
    ) -> tuple[str, list[Point]] | None:
        """Detect a single-stroke L-corner and snap it to coordinate axes.

        An L drawn in one stroke reduces to three RDP vertices — two arms meeting
        at a ~right angle.  Arms are snapped to the nearest screen axis when they
        are roughly axis-aligned (the usual case for a coordinate frame), else
        orthogonalised at the drawn orientation, and each gets an arrowhead at its
        far tip.  Returned points are ``[armA_tip, origin, armB_tip]``.
        """
        epsilon = max(2.5, diagonal * 0.05)
        verts = PenTool._rdp_simplify(points, epsilon)
        if len(verts) != 3:
            return None
        a, corner, b = verts[0], verts[1], verts[2]

        ax, ay = a.x - corner.x, a.y - corner.y
        bx, by = b.x - corner.x, b.y - corner.y
        la = math.hypot(ax, ay)
        lb = math.hypot(bx, by)
        if min(la, lb) < max(26.0, diagonal * 0.28):
            return None
        if max(la, lb) > 4.0 * min(la, lb):
            return None  # one tiny arm → an arrow/line, not an L

        cos_corner = (ax * bx + ay * by) / (la * lb)
        # ~65°–115° corner (cos ≈ ±0.42); tighter than that and it's not an L.
        if abs(cos_corner) > 0.42:
            return None

        def snap_to_axis(vx: float, vy: float) -> tuple[float, float] | None:
            angle = math.atan2(vy, vx)
            snapped = round(angle / (math.pi / 2.0)) * (math.pi / 2.0)
            delta = abs(math.atan2(math.sin(angle - snapped), math.cos(angle - snapped)))
            if delta <= math.radians(24.0):
                return (math.cos(snapped), math.sin(snapped))
            return None

        snap_a = snap_to_axis(ax, ay)
        snap_b = snap_to_axis(bx, by)
        if (
            snap_a is not None
            and snap_b is not None
            and abs(snap_a[0] * snap_b[0] + snap_a[1] * snap_b[1]) < 0.1
        ):
            dir_a = snap_a
            dir_b = snap_b
        else:
            # Keep arm A as drawn; orthogonalise arm B toward the side it was drawn.
            dir_a = (ax / la, ay / la)
            perp = (-dir_a[1], dir_a[0])
            if perp[0] * bx + perp[1] * by < 0.0:
                perp = (-perp[0], -perp[1])
            dir_b = perp

        arm_a = (corner.x + dir_a[0] * la, corner.y + dir_a[1] * la)
        arm_b = (corner.x + dir_b[0] * lb, corner.y + dir_b[1] * lb)
        return (
            "axes",
            [
                Point(arm_a[0], arm_a[1], avg_pressure, t0),
                Point(corner.x, corner.y, avg_pressure, (t0 + t1) / 2.0),
                Point(arm_b[0], arm_b[1], avg_pressure, t1),
            ],
        )


class HighlighterTool(PenTool):
    """Translucent ink — or, in "text" mode, a highlight laid on typed words.

    Text mode draws nothing: a drag across a text box marks the characters it
    passed over (a click, the word under it), and marking text that already
    wears this colour takes the highlight off again.
    """

    tool_type = ToolType.HIGHLIGHTER
    MODES = ("freehand", "text")

    def __init__(
        self,
        scene: CanvasScene,
        color: str = "#FFFF00",
        width: float = 14.0,
        line_style: str = "solid",
        shape_recognition_mode: str = "auto",
        stabilization_strength: float = 0.2,
        pressure_smoothing_strength: float = 0.2,
        mode: str = "freehand",
    ):
        super().__init__(
            scene,
            color=color,
            width=width,
            tool_name="highlighter",
            line_style=line_style,
            shape_recognition_mode=shape_recognition_mode,
            stabilization_strength=stabilization_strength,
            pressure_smoothing_strength=pressure_smoothing_strength,
        )
        self.mode = mode if mode in self.MODES else "freehand"
        self._text_box: TextBoxItem | None = None
        self._text_anchor = 0
        self._text_end = 0
        self._text_painted = QRectF()

    # ── Text mode ────────────────────────────────────────────────────

    @staticmethod
    def _text_offset(box: TextBoxItem, pos: QPointF) -> int:
        layout = box.document().documentLayout()
        hit = layout.hitTest(box.mapFromScene(pos), Qt.HitTestAccuracy.FuzzyHit)
        return max(0, hit)

    @staticmethod
    def _range_rects(box: TextBoxItem, start: int, end: int) -> list[QRectF]:
        """Where characters [start, end) sit, one rect per line, in box coords."""
        doc = box.document()
        rects: list[QRectF] = []
        block = doc.findBlock(start)
        while block.isValid() and block.position() < end:
            origin = doc.documentLayout().blockBoundingRect(block).topLeft()
            layout = block.layout()
            lo, hi = start - block.position(), end - block.position()
            for index in range(layout.lineCount()):
                line = layout.lineAt(index)
                a = max(lo, line.textStart())
                b = min(hi, line.textStart() + line.textLength())
                if a >= b:
                    continue
                x1, x2 = line.cursorToX(a)[0], line.cursorToX(b)[0]
                rects.append(
                    QRectF(x1, line.y(), x2 - x1, line.height()).translated(origin)
                )
            block = block.next()
        return rects

    def _text_marked(self) -> tuple[int, int]:
        a, b = self._text_anchor, self._text_end
        return min(a, b), max(a, b)

    def _repaint_text_mark(self) -> None:
        box = self._text_box
        rect = QRectF()
        if box is not None:
            for r in self._range_rects(box, *self._text_marked()):
                rect = rect.united(box.mapRectToScene(r))
        self._repaint_scene_rect(rect.united(self._text_painted))
        self._text_painted = rect

    def get_cursor(self) -> QCursor | Qt.CursorShape | None:
        if self.mode == "text":
            return Qt.CursorShape.IBeamCursor
        return super().get_cursor()

    def requires_live_render(self) -> bool:
        # The mark is chrome painted over a page that is not changing.
        return self.mode != "text" and super().requires_live_render()

    def paint_overlay(self, painter: QPainter, rect: QRectF) -> None:
        box = self._text_box
        if self.mode != "text":
            super().paint_overlay(painter, rect)
            return
        if box is None:
            return
        painter.save()
        painter.setTransform(box.sceneTransform(), True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(highlight_color(self.color))
        for r in self._range_rects(box, *self._text_marked()):
            painter.drawRect(r)
        painter.restore()

    def on_press(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        if self.mode != "text":
            super().on_press(pos, pressure, modifiers)
            return
        box = text_box_at(self.scene, pos, text_click_tolerance(self.scene))
        self._text_box = box
        if box is not None:
            self._text_anchor = self._text_end = self._text_offset(box, pos)

    def on_move(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        if self.mode != "text":
            super().on_move(pos, pressure, modifiers)
            return
        if self._text_box is not None:
            self._text_end = self._text_offset(self._text_box, pos)
            self._repaint_text_mark()

    def on_release(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        if self.mode != "text":
            super().on_release(pos, pressure, modifiers)
            return
        box = self._text_box
        if box is None:
            return
        self._text_end = self._text_offset(box, pos)
        start, end = self._text_marked()
        if start == end:
            cursor = QTextCursor(box.document())
            cursor.setPosition(start)
            cursor.select(QTextCursor.SelectionType.WordUnderCursor)
            start, end = cursor.selectionStart(), cursor.selectionEnd()
        self._text_box = None
        self._repaint_text_mark()
        if start < end:
            highlight_range(self.scene, box, start, end, self.color)

    def deactivate(self) -> None:
        if self._text_box is not None:
            self._text_box = None
            self._repaint_text_mark()
        super().deactivate()

    def _build_cursor(self, dpr: float) -> QCursor:
        from PySide6.QtGui import QPixmap, QCursor

        size = max(4, min(int(self.width), 24))

        pm = QPixmap(int(size * dpr), int(size * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        c = QColor(self._ink_color())
        c.setAlpha(150)
        painter.setBrush(c)
        painter.drawRect(0, 0, size, size)
        painter.end()
        return QCursor(pm, size // 2, size // 2)


# ─── Eraser Tool ─────────────────────────────────────────────────────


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
        from PySide6.QtGui import QPixmap, QCursor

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


# ─── Lasso Select Tool ──────────────────────────────────────────────


class SelectTool(CanvasTool):
    tool_type = ToolType.SELECT
    _AREA_STROKE_MIN_INSIDE_RATIO = 0.18
    _AREA_BOX_MIN_INSIDE_POINTS = 5
    _AREA_MEDIA_MIN_INSIDE_POINTS = 7

    def __init__(self, scene: CanvasScene, select_style: str = "lasso"):
        super().__init__(scene)
        self._select_style = (
            select_style
            if select_style in {"lasso", "rectangle", "ellipse"}
            else "lasso"
        )
        self._lasso_points: list[QPointF] = []
        self._lasso_active = False
        self._lasso_painted = QRectF()  # footprint of the last repaint we asked for
        self._lasso_min_x = self._lasso_max_x = 0.0
        self._lasso_min_y = self._lasso_max_y = 0.0
        self._overlay: SelectionOverlayItem | None = None
        self._transforming = False
        self._click_tolerance_px = 9.0
        self._clicked_media_candidate: MediaGraphicsItem | None = None

    def get_cursor(self) -> QCursor | Qt.CursorShape | None:
        return Qt.CursorShape.ArrowCursor

    # ── Lasso outline, painted by the view ───────────────────────────

    def requires_live_render(self) -> bool:
        """Only a transform drag moves the page; drawing a lasso does not."""
        return self._transforming

    _LASSO_PEN_MARGIN = 2.0  # scene units: half the pen, plus its antialiasing

    def paint_overlay(self, painter: QPainter, rect: QRectF) -> None:
        if not (self._lasso_active and self._lasso_points):
            return
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(
            QPen(self.scene.selection_outline_color, 1.5, Qt.PenStyle.DashLine)
        )
        painter.drawPath(self._selection_path(self._select_style, self._lasso_points))

    def _lasso_rect(self) -> QRectF:
        points = self._lasso_points
        if not (self._lasso_active and points):
            return QRectF()
        if self._select_style == "lasso":
            rect = QRectF(
                self._lasso_min_x,
                self._lasso_min_y,
                self._lasso_max_x - self._lasso_min_x,
                self._lasso_max_y - self._lasso_min_y,
            )
        else:
            rect = QRectF(points[0], points[-1]).normalized()
        margin = self._LASSO_PEN_MARGIN
        return rect.adjusted(-margin, -margin, margin, margin)

    def _repaint_lasso(self) -> None:
        """Repaint where the outline is now *and* where it just was."""
        rect = self._lasso_rect()
        dirty = rect.united(self._lasso_painted)
        self._lasso_painted = rect
        self._repaint_scene_rect(dirty)

    def _begin_lasso(self, pos: QPointF) -> None:
        # A press without its release — palm rejection, a stylus button, a tool
        # switch mid-drag — would otherwise leave the previous outline on screen,
        # where nothing owns it and nothing ever takes it back off.
        self._remove_lasso_visual()
        self._lasso_points = [pos]
        self._lasso_active = True
        self._lasso_min_x = self._lasso_max_x = pos.x()
        self._lasso_min_y = self._lasso_max_y = pos.y()
        self._repaint_lasso()

    def _extend_lasso(self, pos: QPointF) -> None:
        self._lasso_points.append(pos)
        x = pos.x()
        y = pos.y()
        if x < self._lasso_min_x:
            self._lasso_min_x = x
        if x > self._lasso_max_x:
            self._lasso_max_x = x
        if y < self._lasso_min_y:
            self._lasso_min_y = y
        if y > self._lasso_max_y:
            self._lasso_max_y = y

    def _scene_click_tolerance(self) -> float:
        views = self.scene.views()
        if not views:
            return self._click_tolerance_px
        transform = views[0].transform()
        scale_x = math.hypot(transform.m11(), transform.m12())
        scale_y = math.hypot(transform.m21(), transform.m22())
        scale = (scale_x + scale_y) * 0.5
        if scale <= 1e-6:
            return self._click_tolerance_px
        return self._click_tolerance_px / scale

    def on_view_scale_changed(self) -> None:
        overlay = self._overlay_alive()
        if overlay is not None:
            overlay.refresh_view_scale()

    def _overlay_alive(self) -> SelectionOverlayItem | None:
        if self._overlay is None:
            return None
        try:
            self._overlay.isVisible()
        except RuntimeError:
            self._overlay = None
            return None
        return self._overlay

    def _remove_lasso_visual(self) -> None:
        if not self._lasso_active:
            return
        self._lasso_active = False
        self._repaint_lasso()

    def _ensure_overlay(self) -> SelectionOverlayItem:
        overlay = self._overlay_alive()
        if overlay is None:
            self._overlay = SelectionOverlayItem()
            self.scene.addItem(self._overlay)
            return self._overlay
        return overlay

    def _sync_overlay(self) -> None:
        selected = [
            item
            for item in self.scene.selectedItems()
            if isinstance(item, (StrokeItem, TextBoxItem, MediaGraphicsItem))
        ]
        overlay = self._overlay_alive()
        if not selected:
            if overlay is not None:
                try:
                    overlay.hide()
                except RuntimeError:
                    self._overlay = None
            return
        overlay = self._ensure_overlay()
        overlay.set_targets(selected)
        overlay.show()

    def _clear_selection_visuals(self) -> None:
        self.scene.clearSelection()
        overlay = self._overlay_alive()
        if overlay is not None:
            try:
                overlay.hide()
            except RuntimeError:
                self._overlay = None

    def deactivate(self) -> None:
        self._remove_lasso_visual()
        overlay = self._overlay_alive()
        if overlay is not None:
            try:
                # A drag holds its result on the items and only writes it back
                # to the models on release, so an interrupted one (switching
                # tools with the pen still down) has to be closed out here or
                # the move is lost on the next save.
                if self._transforming:
                    overlay.end_interaction()
                _remove_overlay_item(self.scene, overlay)
            except RuntimeError:
                pass
            self._overlay = None
        self._lasso_points.clear()
        self._transforming = False

    @staticmethod
    def _selection_path(style: str, points: list[QPointF]) -> QPainterPath:
        path = QPainterPath()
        if not points:
            return path
        if style == "rectangle":
            rect = QRectF(points[0], points[-1]).normalized()
            path.addRect(rect)
            return path
        if style == "ellipse":
            rect = QRectF(points[0], points[-1]).normalized()
            path.addEllipse(rect)
            return path
        path.moveTo(points[0])
        for point in points[1:]:
            path.lineTo(point)
        return path

    @staticmethod
    def _is_click_like(points: list[QPointF], tolerance: float) -> bool:
        if len(points) < 2:
            return True

        min_x = points[0].x()
        max_x = min_x
        min_y = points[0].y()
        max_y = min_y
        travel = 0.0
        prev = points[0]
        for point in points[1:]:
            travel += math.hypot(point.x() - prev.x(), point.y() - prev.y())
            min_x = min(min_x, point.x())
            max_x = max(max_x, point.x())
            min_y = min(min_y, point.y())
            max_y = max(max_y, point.y())
            prev = point

        bbox_diagonal = math.hypot(max_x - min_x, max_y - min_y)
        return travel <= tolerance * 1.5 and bbox_diagonal <= tolerance * 1.5

    def on_press(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        # A press that reaches this tool is a request to select something, so
        # any editing session a double-click opened ends here. (A press *inside*
        # the editing box never gets this far — the view routes it straight to
        # the caret — so the box is never both selected and typeable.)
        active_text = getattr(self.scene, "active_text_item", lambda: None)()
        if active_text is not None and active_text.is_editing():
            self.scene.finalize_active_text_item(clear_selection=True)

        overlay = self._overlay_alive()
        if (
            overlay is not None
            and overlay.isVisible()
            and overlay.start_interaction(pos)
        ):
            self._transforming = True
            self._lasso_points.clear()
            self._remove_lasso_visual()
            return

        hit = self._best_click_item(pos, self._scene_click_tolerance())
        if isinstance(hit, (StrokeItem, TextBoxItem)):
            if not hit.isSelected():
                self._clear_selection_visuals()
                hit.setSelected(True)
            self._sync_overlay()
            overlay = self._overlay_alive()
            if overlay is not None and overlay.start_interaction(pos):
                self._transforming = True
            self._lasso_points.clear()
            self._remove_lasso_visual()
            return

        if isinstance(hit, MediaGraphicsItem):
            if hit.isSelected():
                # Already selected, start moving/transforming
                self._sync_overlay()
                overlay = self._overlay_alive()
                if overlay is not None and overlay.start_interaction(pos):
                    self._transforming = True
                self._lasso_points.clear()
                self._remove_lasso_visual()
                return
            else:
                # UNSELECTED media item: defer selection to on_release so we can start a lasso here.
                self._clicked_media_candidate = hit

        self._clear_selection_visuals()
        self._begin_lasso(pos)

    def refresh_handles(self) -> None:
        """Refit the handles to a selection that has changed size."""
        self._sync_overlay()

    def has_selection(self) -> bool:
        """Something is selected and wearing handles right now.

        Asked of the overlay rather than the scene's selection flags: items keep
        those flags after a tool switch has taken the handles away, so the flags
        alone would claim a selection the user can no longer see or grab.
        """
        overlay = self._overlay_alive()
        return overlay is not None and overlay.isVisible()

    def settle_gesture(self) -> None:
        """Say so if a gesture has just ended with nothing left selected.

        Only ever at the *end* of one. `on_press` empties the selection before
        starting a fresh lasso, so anything that acted the moment the selection
        went empty would pull the rug from under a drag just beginning.
        """
        if not self.has_selection():
            self.scene.selection_emptied.emit()

    def is_moving_selection(self) -> bool:
        """A selection is being dragged bodily right now (not resized/turned)."""
        overlay = self._overlay_alive()
        return bool(
            self._transforming
            and overlay is not None
            and overlay.interaction_mode() == "move"
        )

    def abandon_drag(self) -> None:
        """Let go of the drag in flight and leave the page as it was."""
        overlay = self._overlay_alive()
        if overlay is not None:
            overlay.abort_interaction()
        self._transforming = False

    def on_double_click(self, pos: QPointF, modifiers: KeyboardModifiers) -> None:
        tolerance = self._scene_click_tolerance()
        hit = self._best_click_item(pos, tolerance)
        if not isinstance(hit, TextBoxItem):
            # _best_click_item answers by stacking order, so ink drawn across
            # the words wins the point even though double-clicking a stroke
            # does nothing. Ask text directly before giving up on it.
            hit = text_box_at(self.scene, pos, tolerance) or hit
        if isinstance(hit, TextBoxItem):
            # Double-clicking a text box drops the caret in so you can type
            # right away, mirroring the text tool.
            self._transforming = False
            self._lasso_points.clear()
            self._remove_lasso_visual()
            self._clear_selection_visuals()
            place_caret_in_text_box(hit, pos)
            # There is now a caret in a text box, which is the text tool's
            # mode — so make that the honest state of the toolbar. Requested
            # last so the swap (and this tool's deactivate) lands on a session
            # that is already open; switching *to* the text tool is the one
            # case set_tool leaves the editor alone.
            self.scene.tool_change_requested.emit(ToolType.TEXT)
            return
        if isinstance(hit, MediaGraphicsItem):
            # If we double-clicked on a background item, force start area selection
            self._clear_selection_visuals()
            self._begin_lasso(pos)
            self._transforming = False

    def on_move(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        overlay = self._overlay_alive()
        if self._transforming and overlay is not None:
            overlay.update_interaction(pos, modifiers)
            return
        if not self._lasso_points:
            return
        self._extend_lasso(pos)
        if self._lasso_active:
            self._repaint_lasso()

    def on_release(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        overlay = self._overlay_alive()
        if self._transforming and overlay is not None:
            overlay.end_interaction()
            self._transforming = False
            self._sync_overlay()
            self.settle_gesture()
            return
        if not self._lasso_points:
            self._sync_overlay()
            self.settle_gesture()
            return
        self._extend_lasso(pos)
        tolerance = self._scene_click_tolerance()
        if self._is_click_like(self._lasso_points, tolerance):
            self._clear_selection_visuals()
            # Use candidate from on_press if it was a pure click
            hit = self._clicked_media_candidate or self._nearest_item_for_click(
                pos, tolerance
            )
            if isinstance(hit, (StrokeItem, TextBoxItem, MediaGraphicsItem)):
                hit.setSelected(True)
            self._remove_lasso_visual()
            self._lasso_points.clear()
            self._sync_overlay()
            self._clicked_media_candidate = None
            self.settle_gesture()
            return

        self._clicked_media_candidate = None
        select_path = self._selection_path(self._select_style, self._lasso_points)
        if self._select_style == "lasso" and len(self._lasso_points) >= 3:
            select_path.closeSubpath()

        for item in self.scene.items(
            select_path,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            QTransform(),
        ):
            if type(item).__name__ == "PdfTextOverlayItem":
                item = item.parentItem()
            if isinstance(
                item, (StrokeItem, TextBoxItem, MediaGraphicsItem)
            ) and self._item_matches_area_selection(item, select_path):
                item.setSelected(True)

        # Remove lasso visual
        self._remove_lasso_visual()
        self._lasso_points.clear()
        self._sync_overlay()
        self.settle_gesture()

    def _best_click_item(
        self, pos: QPointF, tolerance: float
    ) -> StrokeItem | TextBoxItem | MediaGraphicsItem | None:
        search_rect = QRectF(
            pos.x() - tolerance,
            pos.y() - tolerance,
            tolerance * 2.0,
            tolerance * 2.0,
        )
        precise_hits: list[StrokeItem | TextBoxItem] = []
        fallback_media: MediaGraphicsItem | None = None

        for item in self.scene.items(
            search_rect,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            QTransform(),
        ):
            if type(item).__name__ == "PdfTextOverlayItem":
                item = item.parentItem()
            if isinstance(item, (StrokeItem, TextBoxItem)):
                precise_hits.append(item)
            elif isinstance(item, MediaGraphicsItem) and fallback_media is None:
                fallback_media = item

        for item in precise_hits:
            if item.shape().contains(item.mapFromScene(pos)):
                if isinstance(item, TextBoxItem):
                    # Stacking order picked this one; among overlapping boxes
                    # the smaller is the one being pointed at.
                    return text_box_at(self.scene, pos) or item
                return item

        nearest_precise = self._nearest_precise_item_for_click(pos, tolerance)
        if nearest_precise is not None:
            return nearest_precise
        return fallback_media

    def _nearest_item_for_click(
        self, pos: QPointF, tolerance: float
    ) -> StrokeItem | TextBoxItem | MediaGraphicsItem | None:
        hit = self._best_click_item(pos, tolerance)
        if hit is not None:
            return hit
        return self._nearest_precise_item_for_click(pos, tolerance)

    def _nearest_precise_item_for_click(
        self, pos: QPointF, tolerance: float
    ) -> StrokeItem | TextBoxItem | MediaGraphicsItem | None:
        search_rect = QRectF(
            pos.x() - tolerance,
            pos.y() - tolerance,
            tolerance * 2.0,
            tolerance * 2.0,
        )
        for item in self.scene.items(
            search_rect,
            Qt.ItemSelectionMode.IntersectsItemShape,
            Qt.SortOrder.DescendingOrder,
            QTransform(),
        ):
            if type(item).__name__ == "PdfTextOverlayItem":
                item = item.parentItem()
            if isinstance(item, (StrokeItem, TextBoxItem)):
                return item

        nearest: StrokeItem | TextBoxItem | MediaGraphicsItem | None = None
        best_distance = float("inf")
        for item in self.scene.items(search_rect):
            if type(item).__name__ == "PdfTextOverlayItem":
                item = item.parentItem()
            if not isinstance(item, (StrokeItem, TextBoxItem)):
                continue
            center = item.sceneBoundingRect().center()
            distance = math.hypot(center.x() - pos.x(), center.y() - pos.y())
            if distance < best_distance:
                best_distance = distance
                nearest = item
        return nearest

    def _item_matches_area_selection(
        self,
        item: StrokeItem | TextBoxItem | MediaGraphicsItem,
        select_path: QPainterPath,
    ) -> bool:
        if isinstance(item, StrokeItem):
            return self._stroke_matches_area_selection(item, select_path)
        return self._box_item_matches_area_selection(item, select_path)

    def _stroke_matches_area_selection(
        self, item: StrokeItem, select_path: QPainterPath
    ) -> bool:
        points = [
            item.mapToScene(QPointF(point.x, point.y)) for point in item.stroke.points
        ]
        if not points:
            return False

        inside = sum(1 for point in points if select_path.contains(point))
        if inside <= 0:
            return False
        if len(points) <= 3:
            return True
        return (inside / len(points)) >= self._AREA_STROKE_MIN_INSIDE_RATIO

    def _box_item_matches_area_selection(
        self,
        item: TextBoxItem | MediaGraphicsItem,
        select_path: QPainterPath,
    ) -> bool:
        rect = item.boundingRect()
        if rect.isNull() or rect.isEmpty():
            return False

        sample_points = [
            rect.topLeft(),
            QPointF(rect.center().x(), rect.top()),
            rect.topRight(),
            QPointF(rect.right(), rect.center().y()),
            rect.bottomRight(),
            QPointF(rect.center().x(), rect.bottom()),
            rect.bottomLeft(),
            QPointF(rect.left(), rect.center().y()),
            rect.center(),
        ]
        inside = sum(
            1 for point in sample_points if select_path.contains(item.mapToScene(point))
        )
        threshold = (
            self._AREA_MEDIA_MIN_INSIDE_POINTS
            if isinstance(item, MediaGraphicsItem)
            else self._AREA_BOX_MIN_INSIDE_POINTS
        )
        if inside >= threshold:
            return True
        return select_path.contains(item.sceneBoundingRect().center())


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
        if self._interacting and self._mode == "rotate":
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
        for handle_rect in self._handles.values():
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
        scene = self.scene()
        if scene is not None:
            scene_obj: Any = scene
            outline = QColor(getattr(scene_obj, "selection_outline_color", outline))
            handle_fill = QColor(
                getattr(scene_obj, "selection_handle_fill_color", handle_fill)
            )
            handle_border = QColor(
                getattr(scene_obj, "selection_handle_border_color", handle_border)
            )
            guide = QColor(getattr(scene_obj, "selection_guide_color", guide))

        is_rotating = self._mode == "rotate" and self._interacting

        if not is_rotating:
            painter.setPen(self._screen_pen(outline, 1.4, style=Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(self._bounds)

            painter.setPen(self._screen_pen(handle_border, 1.1))
            painter.setBrush(handle_fill)
            for handle_rect in self._handles.values():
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
            data["rotation"] = float(getattr(item.stroke, "rotation", 0.0))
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
        scene_obj = self.scene()
        if scene_obj is None:
            return
        clamp = getattr(scene_obj, "clamp_selection_items_to_page_bounds", None)
        if callable(clamp):
            clamp(list(self._targets))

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

    def start_interaction(self, scene_pos: QPointF) -> bool:
        pos = self.mapFromScene(scene_pos)
        self._mode = None
        if self._delete_button.contains(pos):
            scene_obj = self.scene()
            if scene_obj is not None:
                scene_any: Any = scene_obj
                delete_selected = getattr(scene_any, "delete_selected_items", None)
                if callable(delete_selected):
                    delete_selected(list(self._targets))
            self._targets = []
            self.hide()
            self._mode = "delete"
            self._interacting = False
            return True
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
        self._interacting = True
        _bypass_render_buffer(self.scene(), "selection-drag", True)
        return True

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
        if not self._interacting or self._mode != "rotate":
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
            self._apply_transform()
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

            scene_obj = self.scene()
            correction = getattr(scene_obj, "page_bounds_correction", None)
            if callable(correction):
                scene_group_rect = self._start_overlay_scene_transform.mapRect(
                    self._start_bounds
                )
                scene_group_rect.translate(dx, dy)
                nudge = correction(scene_group_rect)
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

        sx, sy = self._scale_factors(local_pos_at_start)
        self._current_scale = (sx, sy)
        self._apply_transform(scale_x=sx, scale_y=sy)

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
            if was == "rotate":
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

    _MODE_VERBS = {"move": "Move", "rotate": "Rotate"}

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
                    "rotation": float(getattr(item.stroke, "rotation", 0.0)),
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
        scene_obj: Any = self.scene()
        page = getattr(scene_obj, "current_page", None)
        if page is None or mode is None or mode == "delete" or not self._before:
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
        scene_obj.push_command(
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

    def _apply_transform(self, scale_x: float = 1.0, scale_y: float = 1.0) -> None:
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


class TextTool(CanvasTool):
    tool_type = ToolType.TEXT

    def get_cursor(self) -> QCursor | Qt.CursorShape | None:
        return Qt.CursorShape.IBeamCursor

    def on_press(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        # Containment only: a click that lands beside a box is asking for a
        # new box there, so the slop a double-click gets would be wrong here.
        item = text_box_at(self.scene, pos)
        if item is not None:
            # With the text tool up, one click on a box means "type here" —
            # asking for a second one only to place a caret is the whole
            # reason boxes felt uneditable.
            active = self.scene.active_text_item()
            if active is not None and active is not item:
                self.scene.finalize_active_text_item(clear_selection=True)
            place_caret_in_text_box(item, pos)
            return
        self.scene.finalize_active_text_item(clear_selection=True)
        self.scene.add_text_box(pos)

    def on_double_click(self, pos: QPointF, modifiers: KeyboardModifiers) -> None:
        item = text_box_at(self.scene, pos, text_click_tolerance(self.scene))
        if item is not None:
            place_caret_in_text_box(item, pos)
            return
        header = self.scene.itemAt(pos, QTransform())
        if isinstance(header, PageHeaderItem):
            header.begin_editing()

    def on_move(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        return

    def on_release(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        return
