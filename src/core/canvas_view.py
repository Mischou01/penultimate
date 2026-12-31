"""Canvas view — the interactive widget that captures input.

Handles:
  • Tablet events (stylus pressure, eraser end detection)
  • Mouse fallback (pressure = 1.0)
  • Pan (middle-click drag or Space+drag)
  • Zoom (Ctrl+scroll or pinch gesture)
  • Forwarding events to the active CanvasTool
"""

from __future__ import annotations

import os
import sys
import time
import math
import traceback
import warnings
from typing import Any, Callable, cast

# Opt-in cursor diagnostics: run with CURSOR_DEBUG=1 to trace which branch
# _apply_tool_cursor takes and whether the canvas is receiving stylus hover
# events. Used to diagnose the pen-only "cursor stuck after toolbar click" bug.
_CURSOR_DEBUG = bool(os.environ.get("CURSOR_DEBUG"))

# The zoom preview's frozen frame is rescaled on every frame of a burst. Qt's
# smooth scaler is threaded, so it wins on latency and loses badly on CPU: a
# 3420x2000 frame at scale 1.15 costs 12.5 ms of CPU across ~5 cores to arrive
# in 2.24 ms, against 3.35 ms on one core to arrive in 3.36. The frame is a
# stand-in that lives ~130 ms and is replaced by a real render, so a
# millisecond of latency buys back four fifths of the cost. Set
# PENULTIMATE_ZOOM_PREVIEW_SMOOTH=1 for the old blit.
_SMOOTH_ZOOM_PREVIEW = os.environ.get("PENULTIMATE_ZOOM_PREVIEW_SMOOTH") == "1"

# How far past a page's edge the view may scroll — both sides of a fixed-width
# page — as a fraction of the window. A whole window of it — what every page
# used to get — is most of the sideways travel on an A4 spent over nothing.
#
# Not a taste value: it is the least slack that still lets an anchored zoom
# land, measured against test_zoom_anchoring's fitting-page case (a wheel step
# with the pointer 60% of the way to the edge). Below 0.3 that correction
# starts hitting the wall and the zoom slips towards the middle — the bug
# whose fix this whole mechanism exists for. It buys back ~70% of the wander;
# raising it gives the rest back.
_BOUNDED_SLACK_FRACTION = 0.3
# How long a zero-pressure pen press must go without pressure before it is
# taken for the barrel button rather than a tip touch whose first sample read
# none. A tip's pressure follows within a sample or two.
_BARREL_CONFIRM_S = 0.08


def _cdebug(msg: str) -> None:
    """Print a trace line — but note who has to do the guarding.

    ``msg`` is already a finished string by the time this is called, so every
    f-string and every Qt call inside it runs whether the trace is on or not.
    Call sites on the hover and tablet paths must therefore sit inside
    ``if _CURSOR_DEBUG:`` themselves; only the cold ones can call directly.
    """
    if _CURSOR_DEBUG:
        print(f"[cursor] {msg}", flush=True)

from PySide6.QtCore import (
    QAbstractAnimation,
    QChildEvent,
    QEasingCurve,
    QEvent,
    QLineF,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QCursor,
    QEventPoint,
    QImage,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QNativeGestureEvent,
    QPainter,
    QPixmap,
    QPointingDevice,
    QRegion,
    QTabletEvent,
    QTouchEvent,
    QTransform,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsView,
    QScrollBar,
    QToolTip,
    QWidget,
)

from . import feature_use, motion
from .qt_compat import is_deleted

from . import glass_tooltip, paint_stats
from .canvas_scene import CANVAS_COPY_MIME, CanvasScene
from .paste_ghost import PasteGhost
from .pan_coalescer import PanCoalescer
from .render_buffer import ViewportRenderBuffer
from .smooth_scroll import attach_smooth_scrolling
from .page_header_item import PageHeaderItem
from .page_metadata_item import PageMetadataItem
from .pdf_text_overlay import describe_link
from .text_box_item import TextBoxItem, text_box_at
from .stroke_item import StrokeItem
from .media_item_graphics import MediaGraphicsItem
from .tools import (
    CanvasTool,
    PenTool,
    SelectTool,
    TextTool,
    place_caret_in_text_box,
    text_click_tolerance,
)
from ..model.page import RulerStyle


class _PointerTargetWatch(QObject):
    """Tracks whether the pointer is on the canvas or on some other widget.

    The tool cursor is an *application-wide* override (see
    CanvasView._set_override_cursor), so it keeps showing over toolbars,
    sliders and menus unless something takes it back down — and Qt's leave
    events can't do that job here. A panel stacked over the canvas is a
    *child* of the viewport, so moving onto it leaves neither view nor
    viewport, and the stylus fires no enter/leave events at all. Watching the
    app's own delivery is the one signal both devices share: whoever receives
    an Enter or a tablet event is who the pointer is over.
    """

    _WATCHED = frozenset(
        {
            QEvent.Type.Enter,
            QEvent.Type.TabletMove,
            QEvent.Type.TabletPress,
            QEvent.Type.TabletRelease,
        }
    )

    def __init__(self, view: "CanvasView"):
        super().__init__(view)
        self._view: "CanvasView | None" = view
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
            # Shutdown pushes hundreds of ChildRemoved/Destroy events through the
            # application filters while the widget tree is half-torn-down, and a
            # filter installed on the app outlives the view it points at. Reading
            # the view from in here then dereferences freed C++ memory — a
            # segfault, not a catchable Python error. Detach at both points where
            # the view is still whole: the quit that precedes teardown, and the
            # view's own destroyed() (emitted before its children, us included,
            # are deleted).
            app.aboutToQuit.connect(self._detach)
        view.destroyed.connect(self._detach)

    def _detach(self) -> None:
        self._view = None
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)

    def eventFilter(self, obj, event):
        view = self._view
        if view is None:
            return False
        try:
            if event.type() not in self._WATCHED:
                return False
            if is_deleted(view):
                self._detach()
            elif not isinstance(obj, QWidget):
                # QGraphicsView forwards Enter on to the scene, which owns no
                # pointer of its own — only widgets say where the pointer is.
                pass
            elif obj is view.viewport() or obj is view:
                if event.type() == QEvent.Type.Enter:
                    view._pointer_entered_canvas()
                else:
                    # A tablet event carries the pen's own position, and the
                    # view's tabletEvent re-applies the cursor from it — reading
                    # QCursor.pos() here would fight it with the mouse's.
                    view._pointer_over_canvas = True
            else:
                view._pointer_left_canvas()
        except Exception as exc:
            # Nothing may escape a Qt virtual: it aborts the process. Shutdown
            # is the expected case — Python objects emptied while Qt still
            # delivers — and only then does the watch let go. It used to let go
            # on any error from the cursor code it calls, and for the pen, which
            # sends no leave events, it is the only thing that takes the tool
            # cursor down: one stray exception left the pen cursor over the
            # toolbar and sidebar for the rest of the session.
            if sys.is_finalizing() or is_deleted(view):
                self._view = None
            else:
                warnings.warn(
                    "cursor watch: " + "".join(traceback.format_exception(exc, limit=-4)),
                    RuntimeWarning,
                    stacklevel=1,
                )
        return False


class CanvasView(QGraphicsView):
    """Main drawing surface."""

    _pen_noted = False  # a pen has touched the canvas this launch

    # QGraphicsView's own constructor can call scrollContentsBy before __init__
    # gets to assign it, and an AttributeError raised inside a Qt override takes
    # the process down rather than propagating. An immutable class-level default
    # so the override always has something to read.
    _render_buffer: ViewportRenderBuffer | None = None

    zoom_changed = Signal(float)
    # str channel ("eraser" | "middle" | "right") while a stylus side button /
    # eraser end is held, None when released. Carries object to allow None.
    stylus_hold_changed = Signal(object)
    # A fly_to has put the view where it was asked to. Fires for every landing,
    # including the ones that needed no animation, but never for a flight that
    # was interrupted — an overlay reading the canvas behind it wants to know
    # the view has settled, and an interrupted flight is followed by another.
    flight_finished = Signal()
    # Files let go over the canvas: the paths, and where in the scene they
    # landed. The window decides what a path is worth inserting.
    files_dropped = Signal(object, QPointF)  # list[Path], scene position
    # An image pasted from outside (a screenshot), and where it should land.
    image_pasted = Signal(QImage, QPointF)
    # A paste is being aimed (the ghost follows the pointer) or no longer is.
    paste_placement_changed = Signal(bool)

    def __init__(self, scene: CanvasScene, parent=None):
        super().__init__(scene, parent)
        self._scene = scene
        self._tool: CanvasTool = PenTool(scene)

        # View config
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        # Every frame repaints the whole viewport — see "Trusting the display
        # stack" below. The render buffer is what makes that affordable.
        self.setViewportUpdateMode(
            QGraphicsView.ViewportUpdateMode.FullViewportUpdate
        )
        self._render_buffer = ViewportRenderBuffer(self)
        scene.changed.connect(self._on_scene_changed)
        # Without this Qt inflates every update rect by 2 device px to be safe
        # around antialiased edges; item bounding rects here already carry
        # their own AA padding (StrokeItem pads ±2 scene units).
        self.setOptimizationFlag(
            QGraphicsView.OptimizationFlag.DontAdjustForAntialiasing, True
        )
        # Every zoom that should follow the pointer says so itself, with the
        # position the event carried — see _zoom_anchored. Qt's AnchorUnderMouse
        # cannot be trusted to do it here: it anchors on the last point a *mouse
        # move* reached QGraphicsView with, and this canvas suppresses those
        # while the stylus is live, so a pen user's zoom flew off to wherever
        # the mouse last was — and a pane the split has just created has never
        # seen one at all. Centre anchoring is what is left for the callers with
        # no pointer behind them (Ctrl+±, framing a page), and what they want.
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        # Resize anchor stays on the view *centre*, not under the mouse. On
        # Wayland the window can get nudged by a pixel mid-interaction (toolbar
        # size-hint / compositor resize fight); AnchorUnderMouse would re-anchor
        # the scene to the moving cursor on each of those, yanking content around
        # and rubber-banding pans/zooms. Centre anchoring keeps it stable.
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        # Files from the desktop land on the canvas where they were let go.
        # The view answers for them rather than the scene: QGraphicsView only
        # forwards a drop to items that asked for one, and the drop we want is
        # on the page itself.
        self.setAcceptDrops(True)
        # Internal state
        self._title_frame: tuple[int, int] | None = None
        # A link the button went down on: where it leads, and where that was.
        self._pressed_link: tuple[tuple[str, str], QPointF] | None = None
        self._is_drawing = False
        self._is_panning = False
        self._stylus_hold_channel: str | None = None
        self._phantom_left_hold = False
        self._phantom_press_at: float | None = None
        self._last_pan_pos = QPointF()
        self._pan_residual = QPointF()
        self._zoom_factor = 1.0
        self._max_zoom = self._MAX_ZOOM
        self._space_held = False
        self._paste_anchor: tuple[str | None, QPointF] | None = None
        # The copy being aimed by the pointer; the next tap puts it down.
        self._placing: PasteGhost | None = None
        self._place_drop: Callable[[Any], None] | None = None
        # Where the press that is sizing a figure came down (view pixels).
        self._place_from: QPointF | None = None
        self._ghost_rect = QRectF()
        self._ghost_guides: list[QLineF] = []
        # Where a finger came down while placing: lifted near there, it's a tap.
        self._place_touch_start: QPointF | None = None
        self._paste_cascade = 0

        # Eased flights to a scene rect (presentation). State lives in _flight
        # so the animation is connected once rather than re-wired per flight.
        self._flight: tuple[float, QPointF, float, QPointF] | None = None
        self._fly_anim = QVariantAnimation(self)
        self._fly_anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._fly_anim.valueChanged.connect(self._on_fly_tick)
        # finished() only fires when an animation runs to its end, so a flight
        # cancelled part-way stays silent — which is what callers want.
        self._fly_anim.finished.connect(self.flight_finished)
        # Viewport pixels along the right edge a flight leaves clear, for a
        # panel standing there (the presenter's notes).
        self._flight_inset_right = 0
        self._dragging_ruler_center = False
        self._dragging_ruler_rotation = False
        self._ruler_drag_offset = QPointF()
        self._ruler_rotation_start_angle = 0.0
        self._ruler_rotation_start_mouse_angle = 0.0
        self._hovering_ruler_handle = False
        self._hovering_ruler_rotation_handle = False
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents, True)
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_TabletTracking, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TabletTracking, True)
        self.setMouseTracking(True)

        # Eased wheel scrolling (Ctrl+wheel zoom and touchpad deltas pass through).
        self._smooth_scroller = attach_smooth_scrolling(
            self, px_per_notch=90.0, smoothing=0.22
        )
        # Asked, on every wheel, pinch and touch that is not over a panel,
        # whether some open card is holding the canvas still anyway. The host
        # installs it; see set_navigation_guard.
        self._navigation_guard: Callable[[], bool] | None = None
        # The on-page button a press came down on — see _page_button_at.
        self._armed_button: tuple[str, int] | None = None
        self._armed_slop_px = 0.0
        self._button_touch_start: QPointF | None = None
        # A selection dragged off this canvas — see set_selection_handoff.
        self._selection_handoff: Callable[[CanvasView, QPoint], bool] | None = None
        self._selection_hover: Callable[[CanvasView, QPoint | None], None] | None = None
        self._selection_left_canvas = False
        # Installed *after* the scroller so it is asked first: filters run in
        # reverse order of installation, and this one's whole job is to get
        # there before anything starts scrolling the canvas (see eventFilter).
        self.viewport().installEventFilter(self)

        # Pan deltas arrive per input event (120-240 Hz stylus/touch), but each
        # scrollbar write costs a backing-store blit + strip repaint; coalesce
        # them to one write per display frame. PENULTIMATE_PAN_COALESCE=0
        # restores the per-event path.
        self._pan_coalescer = PanCoalescer(
            self,
            self._apply_pan,
            enabled=os.environ.get("PENULTIMATE_PAN_COALESCE") != "0",
        )

        # This view scrolls over its own extent rather than the scene's — see
        # _sync_scrollable_extent — so it has to be told when the scene's moves.
        scene.sceneRectChanged.connect(lambda _r: self._sync_scrollable_extent())
        self._sync_scrollable_extent()

        # Zoom bursts: freeze one true frame at burst start, blit it rescaled
        # per step, and render for real only once the gesture has settled.
        # Transforms stay live — only painting is intercepted (see paintEvent).
        self._zoom_preview: QPixmap | None = None
        self._zoom_preview_transform: QTransform | None = None
        self._zoom_settle = QTimer(self)
        self._zoom_settle.setSingleShot(True)
        self._zoom_settle.setInterval(self._ZOOM_PREVIEW_SETTLE_MS)
        self._zoom_settle.timeout.connect(self._end_zoom_preview)

        self._ignore_touch_while_pen_active = True
        self._touch_active = False
        self._touch_last_point_ids: tuple[int, ...] = ()
        self._touch_last_center_view_pos: QPointF | None = None
        self._touch_pinch_distance: float | None = None
        self._touch_pinch_reference: float | None = None
        self._touch_pinch_anchor_distance: float | None = None
        self._touch_pinch_active = False
        self._touch_ruler_drag = False
        # Touch point id -> when it last moved. Outlives gestures on purpose:
        # a ghost's age must carry over into the next one.
        self._touch_point_moved_at: dict[int, float] = {}
        self._tablet_stroke_active = False
        self._last_tablet_activity_ts = 0.0
        self._last_cursor_view_pos: QPoint | None = None
        self._override_active = False
        self._last_override_cursor: QCursor | Qt.CursorShape | None = None

        # On native Wayland the compositor owns the stylus cursor and Qt can
        # neither restyle nor hide it (verified: even a blank QCursor leaves the
        # OS tablet dot on screen), so the override cursor can't show a per-tool
        # pen cursor. Instead we paint the tool glyph ourselves in drawForeground
        # at the pen's hover position; the unavoidable OS dot then sits at its
        # centre like a brush reticle. On xcb the override cursor works, so this
        # is skipped there to avoid doubling the (real, working) hardware cursor.
        from PySide6.QtWidgets import QApplication as _QApp

        _app = _QApp.instance()
        self._pen_ring_enabled = _app is not None and _app.platformName() != "xcb"
        self._pen_ring_pos: QPointF | None = None
        self._pen_ring_visible = False

        # Gate for the app-wide override cursor: it may only be pushed while the
        # pointer really is on the canvas.
        self._pointer_over_canvas = False
        self._pointer_watch = _PointerTargetWatch(self)

        if _CURSOR_DEBUG:
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance()
            plat = app.platformName() if app is not None else "?"
            _cdebug(f"startup: Qt platform = {plat!r}")

    _TABLET_MOUSE_SUPPRESS_WINDOW_SEC = 0.14
    _TABLET_TOUCH_SUPPRESS_WINDOW_SEC = 0.38
    _MAX_TOUCH_PINCH_STEP = 1.15
    _MIN_TOUCH_PINCH_STEP = 1 / 1.15
    # Pinch tuning.  Finger separation is a noisy signal — a digitiser reading
    # two fingertips wanders a couple of pixels while the hand is still, and a
    # hand that is panning splays a little as it travels.  Feeding that raw into
    # a frame-to-frame ratio makes the scale random-walk, which reads as "it
    # zooms a bit whenever I pan".  Every constant below exists to separate a
    # deliberate pinch from that background.
    #
    # Weight of each new separation reading in the smoothed one.
    _TOUCH_PINCH_SMOOTHING = 0.55
    # How far separation must break away from its reference before any zoom.
    _TOUCH_PINCH_ACTIVATION_THRESHOLD_PX = 12.0
    # How fast that reference creeps toward the fingers while the pinch is
    # dormant.  Drift slower than roughly threshold x relax per event can never
    # accumulate into an activation; a real pinch outruns it within a frame or
    # two.  Measuring against a creeping reference rather than the previous
    # frame is what lets a *slow* pinch zoom at all.
    _TOUCH_PINCH_REFERENCE_RELAX = 0.08
    # Below this a change in separation is indistinguishable from noise, so it
    # is banked rather than applied — the anchor stays put and the next frame
    # measures against it, which keeps slow pinches smooth instead of filtered.
    _TOUCH_PINCH_MIN_STEP_PX = 0.6
    # A single-frame ratio outside this band means the touch points were
    # reordered or one was dropped, not that the hand moved that fast.
    _TOUCH_PINCH_SANE_RATIO = (0.5, 2.0)
    _TOUCH_PAN_DEADZONE_PX = 2.5
    # A point Qt still reports but which has not moved for this long is a
    # finger whose lift never arrived, not a finger. See _live_touch_points.
    _TOUCH_GHOST_STILL_SEC = 3.0
    # Upper zoom bound.  Past ~400% the live-drawing repaint area grows fast for
    # little benefit, so it's capped here (clamps both ctrl+scroll and pinch).
    # Presenting raises it via set_max_zoom: nobody draws while a small frame is
    # filling the screen, so the repaint cost that motivates the cap isn't paid.
    _MAX_ZOOM = 4.0
    PRESENTATION_MAX_ZOOM = 8.0
    # How long after the last wheel notch / pinch step the preview blit keeps
    # standing in for real rendering. Long enough to bridge a burst, short
    # enough that content sharpens as soon as the fingers pause.
    _ZOOM_PREVIEW_SETTLE_MS = 130
    # Predefined zoom levels — evenly spaced perceptually (~1.2–1.35× per step).
    # Ctrl+scroll snaps to these; pinch/gesture still interpolates continuously.
    _ZOOM_STOPS = [
        0.10, 0.15, 0.20, 0.25, 0.33, 0.50, 0.75,
        1.00, 1.25, 1.50, 2.00, 2.50, 3.00, 4.00,
    ]

    def _scene_distance_for_pixels(self, pixels: float) -> float:
        transform = self.transform()
        scale_x = (transform.m11() ** 2 + transform.m12() ** 2) ** 0.5
        scale_y = (transform.m21() ** 2 + transform.m22() ** 2) ** 0.5
        scale = (scale_x + scale_y) * 0.5
        if scale <= 1e-6:
            return pixels
        return pixels / scale

    # Grab radius for the ruler handles, per input device. A fingertip covers
    # far more screen than a mouse hotspot and lands with less precision, and
    # the stylus sits between the two.
    _RULER_GRAB_PX_MOUSE = 16.0
    _RULER_GRAB_PX_PEN = 22.0
    _RULER_GRAB_PX_TOUCH = 30.0

    def _should_start_ruler_center_drag(
        self, scene_pos: QPointF, grab_px: float = _RULER_GRAB_PX_MOUSE
    ) -> bool:
        tolerance = self._scene_distance_for_pixels(grab_px)
        return self._scene.is_near_ruler_center(scene_pos, tolerance)

    def _should_start_ruler_rotation_drag(
        self, scene_pos: QPointF, grab_px: float = _RULER_GRAB_PX_MOUSE
    ) -> bool:
        tolerance = self._scene_distance_for_pixels(grab_px)
        return self._scene.is_near_ruler_rotation_handle(scene_pos, tolerance)

    def _ruler_drag_active(self) -> bool:
        return self._dragging_ruler_center or self._dragging_ruler_rotation

    def _begin_ruler_drag(
        self, scene_pos: QPointF, grab_px: float = _RULER_GRAB_PX_MOUSE
    ) -> bool:
        """Grab a ruler handle at ``scene_pos``. True if a drag started.

        Shared by mouse, stylus and touch: the handles are the ruler's only
        affordance, so every device that can reach the canvas has to be able
        to take hold of them.
        """
        if self._should_start_ruler_center_drag(scene_pos, grab_px):
            center = self._scene.ruler_center_point()
            if center is not None:
                self._dragging_ruler_center = True
                self._ruler_drag_offset = scene_pos - center
                self._scene.set_ruler_handle_state(hovered=True, active=True)
                return True
        elif self._should_start_ruler_rotation_drag(scene_pos, grab_px):
            center = self._scene.ruler_center_point()
            page = self._scene.current_page
            if center is not None and page is not None:
                self._dragging_ruler_rotation = True
                self._ruler_rotation_start_angle = page.ruler_angle_deg
                self._ruler_rotation_start_mouse_angle = math.degrees(
                    math.atan2(scene_pos.y() - center.y(), scene_pos.x() - center.x())
                )
                self._scene.set_ruler_rotation_handle_state(hovered=True, active=True)
                return True
        return False

    def _update_ruler_drag(
        self, scene_pos: QPointF, modifiers: Qt.KeyboardModifier
    ) -> bool:
        if self._dragging_ruler_center:
            self._scene.set_ruler_center(scene_pos - self._ruler_drag_offset)
            return True

        if self._dragging_ruler_rotation:
            center = self._scene.ruler_center_point()
            if center is not None:
                current_angle = math.degrees(
                    math.atan2(scene_pos.y() - center.y(), scene_pos.x() - center.x())
                )
                new_angle = (
                    self._ruler_rotation_start_angle
                    + current_angle
                    - self._ruler_rotation_start_mouse_angle
                ) % 360.0
                if modifiers & Qt.KeyboardModifier.ShiftModifier:
                    new_angle = round(new_angle / 15.0) * 15.0
                self._scene.set_ruler_angle(new_angle)
            return True

        return False

    def _end_ruler_drag(self, scene_pos: QPointF | None = None) -> bool:
        if not self._ruler_drag_active():
            return False
        self._dragging_ruler_center = False
        self._dragging_ruler_rotation = False
        self._scene.set_ruler_handle_state(active=False)
        self._scene.set_ruler_rotation_handle_state(active=False)
        self._update_ruler_handle_hover(scene_pos)
        return True

    def _update_ruler_handle_hover(self, scene_pos: QPointF | None) -> None:
        if (
            self._dragging_ruler_center
            or self._dragging_ruler_rotation
            or self._is_panning
            or self._space_held
        ):
            if self._hovering_ruler_handle:
                self._hovering_ruler_handle = False
                self._scene.set_ruler_handle_state(hovered=False)
            if self._hovering_ruler_rotation_handle:
                self._hovering_ruler_rotation_handle = False
                self._scene.set_ruler_rotation_handle_state(hovered=False)
            return

        hovering_center = False
        hovering_rotation = False
        if scene_pos is not None:
            tolerance = self._scene_distance_for_pixels(14.0)
            hovering_center = self._scene.is_near_ruler_center(scene_pos, tolerance)
            if not hovering_center:
                hovering_rotation = self._scene.is_near_ruler_rotation_handle(
                    scene_pos, tolerance
                )

        if hovering_center != self._hovering_ruler_handle:
            self._hovering_ruler_handle = hovering_center
            self._scene.set_ruler_handle_state(hovered=hovering_center)

        if hovering_rotation != self._hovering_ruler_rotation_handle:
            self._hovering_ruler_rotation_handle = hovering_rotation
            self._scene.set_ruler_rotation_handle_state(hovered=hovering_rotation)

        if hovering_center or hovering_rotation:
            self._set_viewport_cursor(Qt.CursorShape.OpenHandCursor)
        elif not self._is_panning and not self._space_held:
            self._apply_tool_cursor()

    # ── Public API ───────────────────────────────────────────────────

    def _set_override_cursor(self, cursor: QCursor | Qt.CursorShape) -> None:
        # The stylus does not warp the X pointer, so the displayed cursor stays
        # stuck on whatever widget owns the pointer (e.g. a just-clicked toolbar
        # button) and viewport().setCursor() never shows. An application-wide
        # override cursor bypasses pointer-over-window tracking, so the canvas
        # cursor shows for the pen regardless. Restored in _clear_override_cursor.
        from PySide6.QtWidgets import QApplication

        if not self._pointer_over_canvas:
            # An override painted while the pointer is on a toolbar, slider or
            # menu covers that widget's own cursor. Callers reach here from tool
            # and width changes made *from* those controls, carrying the last
            # canvas position — so where the pointer is has to be the gate, not
            # where it last was.
            self._clear_override_cursor()
            return
        self._sync_override_state()
        # get_cursor() returns a cached instance and CursorShape values are enum
        # singletons, so identity is stable while the tool/width/colour are
        # unchanged — skip the churn of re-pushing the same cursor every hover.
        if self._override_active and cursor is self._last_override_cursor:
            return
        qcursor = cursor if isinstance(cursor, QCursor) else QCursor(cursor)
        if self._override_active:
            # changeOverrideCursor edits the override-stack top in place, but Qt's
            # Wayland backend does not re-send that to the stylus cursor surface,
            # so the pen cursor sticks on whatever was first set (it never updates
            # after a toolbar tool switch). A restore+set pops and re-pushes,
            # forcing the compositor to adopt the new cursor. Everywhere else
            # prefer changeOverrideCursor: the pop leaves the stack empty for an
            # instant, and the OS cursor underneath flashes through that gap.
            if self._pen_ring_enabled:
                QApplication.restoreOverrideCursor()
                QApplication.setOverrideCursor(qcursor)
            else:
                QApplication.changeOverrideCursor(qcursor)
        else:
            QApplication.setOverrideCursor(qcursor)
            self._override_active = True
        self._last_override_cursor = cursor

    def _sync_override_state(self) -> None:
        """Re-read Qt's override stack; ``_override_active`` only mirrors it.

        The mirror is what decides between pushing a cursor and editing the one
        already on the stack, and it goes stale whenever something else pops the
        stack from under us (a modal, a drag, teardown). From then on every call
        edits an entry that isn't there — changeOverrideCursor on an empty stack
        is a silent no-op — and the canvas cursor stops changing for good. This
        is the only way back, so it runs on every push.
        """
        from PySide6.QtWidgets import QApplication

        if self._override_active and QApplication.overrideCursor() is None:
            self._override_active = False
            self._last_override_cursor = None

    def _clear_override_cursor(self) -> None:
        if not self._override_active:
            return
        from PySide6.QtWidgets import QApplication

        QApplication.restoreOverrideCursor()
        self._override_active = False
        self._last_override_cursor = None

    def refresh_cursor(self) -> None:
        """Rebuild and re-push the tool cursor (theme change, tool restyle)."""
        self._last_override_cursor = None
        self._apply_tool_cursor()

    def _set_viewport_cursor(self, cursor: QCursor | Qt.CursorShape | None) -> None:
        """setCursor the viewport, but only when the cursor actually changed.

        Hover handlers run once per input event, so re-setting the same cursor
        means a window-system round trip 200× a second under the stylus. The
        check reads the widget's real state rather than a remembered value:
        QGraphicsView sets this cursor itself for items that declare one, and
        a stale cache would make us skip putting the tool cursor back.
        None = unset.
        """
        vp = self.viewport()
        if cursor is None:
            vp.unsetCursor()
            return
        if vp.testAttribute(Qt.WidgetAttribute.WA_SetCursor) and vp.cursor() == cursor:
            return
        vp.setCursor(cursor)

    def _pointer_entered_canvas(self) -> None:
        """The pointer is back on the canvas: re-arm the gate and the cursor.

        Enter re-opens the gate but carries no movement, so on its own it leaves
        the override cursor down until the pointer next moves — which is why the
        tool cursor could come back missing after a toolbar click or a menu, and
        stay missing for a stylus that hovers without moving.
        """
        if self._pointer_over_canvas:
            return
        self._pointer_over_canvas = True
        viewport = self.viewport()
        if viewport is None:
            return
        # Enter is a mouse event, so the global pointer position is live here;
        # _last_cursor_view_pos is wherever we were before leaving.
        self._last_cursor_view_pos = viewport.mapFromGlobal(QCursor.pos())
        self._apply_tool_cursor(self._last_cursor_view_pos)

    def _pointer_left_canvas(self) -> None:
        """The pointer is over another widget: hand the cursor back to it."""
        if not (self._pointer_over_canvas or self._override_active):
            return
        self._pointer_over_canvas = False
        self._clear_override_cursor()
        self._set_pen_ring(None, False)

    def _note_pointer_at(self, view_pos: QPoint) -> bool:
        """Record where the pointer is, and answer whether that is the canvas.

        The gate used to be *asserted* by whichever handler was running, but a
        handler running is not the same thing as the pointer being over the
        canvas. A widget that takes the mouse keeps receiving moves long after
        the pointer has left it, so pressing on the page and dragging onto the
        toolbar re-armed the gate from off-viewport coordinates and pushed the
        tool cursor over the whole application — which is precisely what an
        app-wide override does when nothing takes it back down.

        Derived from the position instead, so every caller is right by
        construction rather than by remembering to check.
        """
        viewport = self.viewport()
        if viewport is None or not viewport.rect().contains(view_pos):
            self._pointer_left_canvas()
            return False
        self._last_cursor_view_pos = view_pos
        self._pointer_over_canvas = True
        if self._placing is not None:
            self._move_ghost()
        return True

    def viewportEvent(self, event: QEvent | None) -> bool:  # noqa: N802 (Qt override)
        """Keep the tool cursor from spreading to the panels stacked on us.

        A floating panel is a *child of the viewport* — that is how it comes to
        sit over the canvas — and a widget that declares no cursor of its own
        wears its parent's. So every panel that happened not to set one showed
        the pen or eraser bitmap across its labels, sliders and background.

        Done here, once, where the child arrives: the alternative is a line in
        each panel, and that list only grows. Four of the thirteen had it, and
        the nine that didn't were simply the ones nobody thought of. A panel
        that wants its own cursor still sets one and is left alone.
        """
        if isinstance(event, QTouchEvent):
            # Claimed here, where fingers arrive, Qt synthesises no mouse from
            # them: a finger navigates under every tool, and only the pen,
            # mouse and touchpad use it.
            return self._handle_touch_event(event)
        if isinstance(event, QChildEvent) and event.type() == QEvent.Type.ChildAdded:
            child = event.child()
            if isinstance(child, QWidget) and not child.testAttribute(
                Qt.WidgetAttribute.WA_SetCursor
            ):
                child.setCursor(Qt.CursorShape.ArrowCursor)
        return super().viewportEvent(event)

    def tool_tip_at(self, view_pos: QPoint) -> str:
        """Where a PDF link goes, shown while the select tool can follow it."""
        if not isinstance(self._tool, SelectTool):
            return ""
        link = self._tool.over_pdf_link(self.mapToScene(view_pos))
        return describe_link(link) if link is not None else ""

    def _apply_tool_cursor(self, view_pos: QPoint | None = None) -> None:
        if self._is_panning or self._space_held:
            self._clear_override_cursor()
            self._set_viewport_cursor(Qt.CursorShape.OpenHandCursor)
            return

        if view_pos is None:
            view_pos = self._last_cursor_view_pos
        if view_pos is None:
            view_pos = self.viewport().mapFromGlobal(QCursor.pos())
        scene_pos = self.mapToScene(view_pos)

        if not self._scene.is_inside_page_bounds(scene_pos):
            if _CURSOR_DEBUG:  # underMouse() is a live widget query, per hover
                _cdebug(
                    f"apply_tool_cursor: outside bounds -> Arrow "
                    f"(under_mouse={self.viewport().underMouse()})"
                )
            self._clear_override_cursor()
            self._set_viewport_cursor(Qt.CursorShape.ArrowCursor)
            return

        cursor = self._tool.get_cursor()
        if isinstance(self._tool, SelectTool):
            if self._tool.over_pdf_link(scene_pos) is not None:
                cursor = Qt.CursorShape.PointingHandCursor
            elif self._tool.over_pdf_text(scene_pos):
                cursor = Qt.CursorShape.IBeamCursor
        if isinstance(self._tool, TextTool | SelectTool):
            # The box being typed in has controls of its own (table column
            # lines, the row handle), and the select tool's override would
            # hide the cursor they set.
            box = self._scene.active_text_item()
            if box is not None and box.is_editing():
                chrome = box.chrome_cursor(box.mapFromScene(scene_pos))
                if chrome is not None:
                    cursor = chrome
        if _CURSOR_DEBUG:
            _cdebug(
                f"apply_tool_cursor: {type(self._tool).__name__} "
                f"cursor={'custom' if cursor is not None else 'unset'} "
                f"under_mouse={self.viewport().underMouse()}"
            )
        if cursor is not None:
            self._set_viewport_cursor(cursor)
            # TextTool: don't use the app-wide override cursor so that
            # QGraphicsItem cursors (e.g. the table dropdown button) can show
            # through. The override is only needed for drawing tools where the
            # stylus doesn't move the X pointer.
            if not isinstance(self._tool, TextTool):
                self._set_override_cursor(cursor)
            else:
                self._clear_override_cursor()
        else:
            self._set_viewport_cursor(None)
            self._clear_override_cursor()

    # ── Painted pen cursor (Wayland: compositor won't let us set/hide it) ────

    _PEN_RING_HALF = 26  # dirty-rect half-size around the glyph (logical px)

    def _pen_ring_dirty_rect(self) -> QRect | None:
        pos = self._pen_ring_pos
        if pos is None:
            return None
        h = self._PEN_RING_HALF
        return QRect(int(pos.x()) - h, int(pos.y()) - h, 2 * h, 2 * h)

    def _pen_ring_visible_at(self, scene_pos: QPointF) -> bool:
        return (
            self._scene.is_inside_page_bounds(scene_pos)
            and not self._space_held
            and not self._is_panning
            and not self._hovering_ruler_handle
            and not self._hovering_ruler_rotation_handle
        )

    def _set_pen_ring(self, view_pos: QPointF | None, visible: bool) -> None:
        """Move/show/hide the painted pen glyph, repainting only its footprint."""
        if not self._pen_ring_enabled:
            return
        old = self._pen_ring_dirty_rect() if self._pen_ring_visible else None
        self._pen_ring_pos = view_pos
        self._pen_ring_visible = bool(visible and view_pos is not None)
        new = self._pen_ring_dirty_rect() if self._pen_ring_visible else None
        vp = self.viewport()
        if old is not None:
            vp.update(old)
        if new is not None and new != old:
            vp.update(new)

    def drawForeground(self, painter: QPainter, rect) -> None:
        super().drawForeground(painter, rect)
        # The active tool's transient chrome (laser trail, lasso outline) is
        # painted here rather than kept in the scene, so it rides over a buffer
        # blit instead of invalidating it — see CanvasTool.paint_overlay.
        self._tool.paint_overlay(painter, rect)
        if self._placing is not None:
            painter.save()
            painter.resetTransform()
            self._placing.paint(
                painter,
                self._ghost_rect,
                self._scene.selection_outline_color,
                self._ghost_guides,
            )
            painter.restore()
        if not (self._pen_ring_enabled and self._pen_ring_visible):
            return
        pos = self._pen_ring_pos
        if pos is None:
            return
        cursor = self._tool.get_cursor()
        if not isinstance(cursor, QCursor):
            return
        pm = cursor.pixmap()
        if pm.isNull():
            return
        hot = cursor.hotSpot()
        # resetTransform: draw the glyph in viewport pixels at the pen position,
        # a fixed size regardless of zoom (matching how OS cursors behave).
        painter.save()
        painter.resetTransform()
        painter.drawPixmap(QPointF(pos.x() - hot.x(), pos.y() - hot.y()), pm)
        painter.restore()

    def set_tool(self, tool: CanvasTool) -> None:
        if not isinstance(tool, TextTool):
            self._scene.finalize_active_text_item(clear_selection=True)
        self._tool.deactivate()
        self._tool = tool
        self.cancel_paste_placement()
        # The new tool is not the one that carried a selection off this canvas,
        # so nothing is being offered anywhere — take the highlight back down.
        if self._selection_left_canvas:
            self._selection_left_canvas = False
            if self._selection_hover is not None:
                self._selection_hover(self, None)
        self._apply_tool_cursor()

    def current_tool(self) -> CanvasTool:
        """The tool object this canvas is driving right now."""
        return self._tool

    def set_ignore_touch_while_pen_active(self, enabled: bool) -> None:
        self._ignore_touch_while_pen_active = bool(enabled)

    def _should_suppress_touch_for_tablet_activity(self) -> bool:
        return self._ignore_touch_while_pen_active and self._tablet_recently_active()

    @staticmethod
    def _touch_distance(a: QPointF, b: QPointF) -> float:
        dx = a.x() - b.x()
        dy = a.y() - b.y()
        return (dx * dx + dy * dy) ** 0.5

    def _pan_by_view_delta(self, delta: QPointF, *, immediate: bool = False) -> None:
        # A direct scroll must override any eased wheel scroll still settling,
        # or the SmoothScroller timer fights this and snaps the view back.
        self._smooth_scroller.cancel()
        if paint_stats.ENABLED:
            paint_stats.count("pan_events")
        # `immediate` is for callers that need the transform updated before
        # their next line runs (zoom anchor correction); queued deltas flush
        # first so panning never lands out of order.
        if immediate or not self._pan_coalescer.enabled:
            self._pan_coalescer.flush_now()
            self._apply_pan(delta)
        else:
            self._pan_coalescer.add(delta)

    def _apply_pan(self, delta: QPointF) -> None:
        # Scrollbars are integer-valued; accumulate the truncated sub-pixel part
        # so slow drags (<1px per event) still move instead of registering zero.
        self._pan_residual += delta
        dx = int(self._pan_residual.x())
        dy = int(self._pan_residual.y())
        if dx == 0 and dy == 0:
            return
        self._pan_residual -= QPointF(dx, dy)
        if paint_stats.ENABLED:
            paint_stats.count("pan_flushes")
        h_scroll = cast(QScrollBar, self.horizontalScrollBar())
        v_scroll = cast(QScrollBar, self.verticalScrollBar())
        h_scroll.setValue(h_scroll.value() - dx)
        v_scroll.setValue(v_scroll.value() - dy)

    def _mark_tablet_activity(self, stroke_active: bool | None = None) -> None:
        self._last_tablet_activity_ts = time.monotonic()
        if stroke_active is not None:
            self._tablet_stroke_active = stroke_active

    def _clear_tablet_activity_state(self) -> None:
        self._tablet_stroke_active = False
        self._last_tablet_activity_ts = 0.0
        self._is_drawing = False

    def _is_mouse_synthesized(self, event: QMouseEvent) -> bool:
        return event.source() != Qt.MouseEventSource.MouseEventNotSynthesized

    def _suppress_mouse_for_tablet_activity(self, event: QMouseEvent) -> bool:
        if not self._is_mouse_synthesized(event):
            return False
        if self._tablet_stroke_active:
            return True
        return (
            time.monotonic() - self._last_tablet_activity_ts
            <= self._TABLET_MOUSE_SUPPRESS_WINDOW_SEC
        )

    def _reset_touch_state(self) -> None:
        # The gesture is over: the final sub-frame pan delta lands now instead
        # of one trailing timer tick later.
        self._pan_coalescer.flush_now()
        self._touch_active = False
        self._touch_last_point_ids: tuple[int, ...] = ()
        self._touch_last_center_view_pos = None
        self._reset_pinch_tracking()
        if self._touch_ruler_drag:
            self._touch_ruler_drag = False
            self._end_ruler_drag()
        # Only a finger's own press: the pen may be holding a button down
        # while palm rejection sends every touch through here.
        if self._button_touch_start is not None:
            self._button_touch_start = None
            self._release_page_button(None)

    def _reset_pinch_tracking(self) -> None:
        self._touch_pinch_distance = None
        self._touch_pinch_reference = None
        self._touch_pinch_anchor_distance = None
        self._touch_pinch_active = False

    def _pinch_zoom_step(self, distance: float) -> float | None:
        """Fold one finger-separation reading into a zoom factor, or ``None``.

        The reading is smoothed, held against a reference that creeps along
        with slow drift, and only released as scale once it has clearly broken
        away.  Two fingers that are merely panning never clear that bar, so the
        canvas follows them without also changing size.
        """
        if distance <= 1e-3:
            self._reset_pinch_tracking()
            return None

        smoothed = self._touch_pinch_distance
        if smoothed is None:
            self._touch_pinch_distance = distance
            self._touch_pinch_reference = distance
            return None

        smoothed += (distance - smoothed) * self._TOUCH_PINCH_SMOOTHING
        self._touch_pinch_distance = smoothed

        if not self._touch_pinch_active:
            reference = self._touch_pinch_reference
            if reference is None:
                self._touch_pinch_reference = smoothed
                return None
            if abs(smoothed - reference) < self._TOUCH_PINCH_ACTIVATION_THRESHOLD_PX:
                self._touch_pinch_reference = reference + (
                    (smoothed - reference) * self._TOUCH_PINCH_REFERENCE_RELAX
                )
                return None
            # Zooming on the crossing frame would pay out the whole dead band
            # as one visible jump — and starting from the *smoothed* value pays
            # out its lag over the frames after, so the canvas keeps zooming
            # after the fingers have stopped.  Resync to the truth and take the
            # first factor from here: crossing the bar costs no scale at all.
            self._touch_pinch_active = True
            self._touch_pinch_distance = distance
            self._touch_pinch_anchor_distance = distance
            return None

        anchor = self._touch_pinch_anchor_distance
        if anchor is None or anchor <= 1e-3:
            self._touch_pinch_anchor_distance = smoothed
            return None
        if abs(smoothed - anchor) < self._TOUCH_PINCH_MIN_STEP_PX:
            # Leave the anchor where it is so the next frame measures against
            # it: a pinch too slow to clear the floor in one frame accumulates
            # instead of being filtered away a sub-noise step at a time.
            return None

        ratio = smoothed / anchor
        low, high = self._TOUCH_PINCH_SANE_RATIO
        if not low <= ratio <= high:
            self._touch_pinch_distance = distance
            self._touch_pinch_anchor_distance = distance
            return None
        self._touch_pinch_anchor_distance = smoothed
        return ratio

    def _pan_to_touch_anchor(self, position: QPointF, *, immediate: bool) -> None:
        """Pan by the travel since the last anchor, once it clears the deadzone.

        The anchor only advances when the delta is actually spent, so movement
        under the deadzone banks up and lands later rather than being thrown
        away — otherwise a slow drag moves the fingers and not the canvas.
        """
        last = self._touch_last_center_view_pos
        if last is None:
            self._touch_last_center_view_pos = position
            return
        delta = position - last
        if self._touch_distance(QPointF(), delta) < self._TOUCH_PAN_DEADZONE_PX:
            return
        self._pan_by_view_delta(delta, immediate=immediate)
        self._touch_last_center_view_pos = position

    def _tablet_recently_active(self) -> bool:
        if self._tablet_stroke_active:
            return True
        if self._last_tablet_activity_ts <= 0.0:
            return False
        return (
            time.monotonic() - self._last_tablet_activity_ts
            <= self._TABLET_TOUCH_SUPPRESS_WINDOW_SEC
        )

    def _touch_view_pos(self, point) -> QPointF:
        """Where a touch point is on the viewport.

        Never ``position()``: QGraphicsView shows a TouchBegin to the scene
        first, and the scene rewrites every point into the local coordinates of
        the items under the finger before the event climbs back up to here. So
        only a gesture's first event came in wrong — a stroke started wherever
        those local numbers pointed and was joined to the finger by a straight
        line, and a tap never landed near its own lift.
        """
        return QPointF(self.viewport().mapFromGlobal(point.globalPosition()))

    def _live_touch_points(self, event: QTouchEvent) -> list:
        """The points of *event* that are fingers on the glass right now.

        Leaves out lifted fingers, and ghosts: a finger whose release never
        reached Qt (lost to a popup's or another window's grab) stays in every
        touch event after it, standing still. One real finger then reads as a
        pinch against it, so the page pans at half speed and zooms as it goes,
        until something makes Qt flush its touch points. An event only comes
        when some point changed, so a point that has sat still this long while
        others moved is not a finger.
        """
        now = time.monotonic()
        moved_at = self._touch_point_moved_at
        if event.type() == QEvent.Type.TouchCancel:
            moved_at.clear()
        points = []
        for point in event.points():
            pid = point.id()
            # QEventPoint.State, never Qt.TouchPointState: PySide6 enums of
            # different classes never compare equal, so that spelling matched
            # nothing and a lifted finger was still counted as down.
            state = point.state()
            if state == QEventPoint.State.Released:
                moved_at.pop(pid, None)
                continue
            if state != QEventPoint.State.Stationary or pid not in moved_at:
                moved_at[pid] = now
            if now - moved_at[pid] < self._TOUCH_GHOST_STILL_SEC:
                points.append(point)
        return points

    def _handle_touch_event(self, event: QTouchEvent) -> bool:
        points = self._live_touch_points(event)
        event_type = event.type()

        if self._should_suppress_touch_for_tablet_activity():
            self._reset_touch_state()
            event.accept()
            return True

        if event_type == QEvent.Type.TouchCancel:
            self._reset_touch_state()
            event.accept()
            return True

        if event_type == QEvent.Type.TouchBegin:
            if self._navigation_held():
                # Unclaimed, so Qt turns the finger into a mouse press: a tap
                # on the card works its buttons and a tap beside it dismisses
                # it, as a click would, instead of panning under the glass.
                event.ignore()
                return False
            # A finger that lands on a ruler handle drags the ruler; without
            # this the single-finger pan swallows the gesture and
            # the handles are reachable by mouse only.
            if len(points) == 1 and self._begin_ruler_drag(
                self._scene_pos(points[0].position()), self._RULER_GRAB_PX_TOUCH
            ):
                self._touch_ruler_drag = True

        if self._placing is not None:
            self._track_placing_tap(event)
        elif not self._touch_ruler_drag:
            self._track_button_tap(event)
        if not points:
            self._reset_touch_state()
            event.accept()
            return True

        # Re-asserted on every event, not just TouchBegin: this flag is what
        # keeps the mouse Qt synthesises from these fingers away from the tool,
        # and palm rejection engaging as the stylus comes near resets it
        # mid-gesture.
        self._touch_active = True

        point_count = len(points)
        # Which fingers, not just how many: one dropped as a ghost while
        # another lands would otherwise pan by the jump between them.
        point_ids = tuple(sorted(p.id() for p in points))
        if point_ids != self._touch_last_point_ids:
            self._touch_last_point_ids = point_ids
            self._touch_last_center_view_pos = None
            self._reset_pinch_tracking()
            # A second finger turns the gesture into a pan/pinch: let go of the
            # ruler rather than dragging it from an averaged centre.
            if point_count != 1 and self._touch_ruler_drag:
                self._touch_ruler_drag = False
                self._end_ruler_drag()
            event.accept()
            return True

        if self._touch_ruler_drag and point_count == 1:
            self._update_ruler_drag(
                self._scene_pos(points[0].position()), Qt.KeyboardModifier.NoModifier
            )
            self._touch_last_center_view_pos = points[0].position()
            if event_type in {QEvent.Type.TouchEnd, QEvent.Type.TouchCancel}:
                self._reset_touch_state()
            event.accept()
            return True

        if point_count >= 2:
            p0 = points[0].position()
            p1 = points[1].position()
            center = QPointF((p0.x() + p1.x()) * 0.5, (p0.y() + p1.y()) * 0.5)
            step = self._pinch_zoom_step(self._touch_distance(p0, p1))

            # Pan and pinch run together rather than one excluding the other.
            # Treating them as modes meant one accidental spread latched the
            # whole gesture into zoom-only for as long as the fingers stayed
            # down: the canvas simply stopped following them.  Panning by the
            # centroid on every frame costs nothing when the fingers really are
            # pinching (the centroid barely moves) and is exactly right when
            # they aren't.  A pinch in the same frame anchors its zoom on the
            # current transform, so the pan has to have landed by then.
            self._pan_to_touch_anchor(center, immediate=step is not None)

            if step is not None:
                self._apply_zoom_factor(step, anchor_view_pos=center)
        else:
            # A finger on a button it may yet tap holds the page still.
            if self._button_touch_start is None:
                self._pan_to_touch_anchor(points[0].position(), immediate=False)
            self._reset_pinch_tracking()

        if event_type in {QEvent.Type.TouchEnd, QEvent.Type.TouchCancel}:
            self._reset_touch_state()

        event.accept()
        return True

    @property
    def zoom_level(self) -> float:
        return self._zoom_factor

    def set_max_zoom(self, factor: float | None) -> None:
        """Raise the zoom ceiling; ``None`` restores the drawing default."""
        self._max_zoom = self._MAX_ZOOM if factor is None else max(1.0, float(factor))
        if self._zoom_factor > self._max_zoom:
            self.zoom_to(self._max_zoom)

    def _sync_scrollable_extent(self) -> None:
        """Keep somewhere to scroll to, whatever the page is and however far out.

        QGraphicsView reads a scene smaller than the viewport as "no scrolling
        needed": it centres the scene and gives both scrollbars an empty range.
        Nothing can move the canvas after that — and a zoom anchored on the
        pointer works precisely by putting the page off-centre, so on any page
        that fits it degraded, silently, into zooming about the middle. Half a
        window is where that bites first, which is why the second pane of a
        split was the half that got it wrong.

        So the view scrolls over its own extent instead: the scene's rect with
        a viewport of slack all round, measured in scene units so it stays a
        viewport's worth at every magnification. The scene is not told and does
        not care — its rect still says where the page and its content are, which
        is what everything else asks it for.

        A side of the page that has an edge gets far less than that. Sideways,
        A4, A5, Letter, Legal and the A4/A5 columns that repeat downwards
        forever have two, and a screen of slack past an edge meant most of the
        sideways travel there was over nothing at all. Those get only what the
        scrolling itself needs — see _edge_slack — measured from the paper, not
        from the scene rect: that already carries a margin of its own, and the
        two stacked left half a window of blank past the edge on a narrow pane.

        The same holds the other way up, which is what an edge *means*: a sheet
        has a top and a bottom. Semi-Infinite has a left and a top at the
        origin and nothing opposite them, so it gets no slack there at all —
        its corner, and the title in it, stay in the window's corner at every
        zoom (see _axis_reach). Infinite, open on all four sides, is left as it
        was.
        """
        viewport = self.viewport()
        if viewport is None or self._zoom_factor <= 0:
            return
        scene_rect = self._scene.sceneRect()
        view_w = viewport.width() / self._zoom_factor
        view_h = viewport.height() / self._zoom_factor
        left_edge, right_edge = self._scene.horizontal_edges()
        top_edge, bottom_edge = self._scene.vertical_edges()
        left, right = self._axis_reach(
            scene_rect.left(), scene_rect.right(), left_edge, right_edge, view_w
        )
        top, bottom = self._axis_reach(
            scene_rect.top(), scene_rect.bottom(), top_edge, bottom_edge, view_h
        )
        extent = scene_rect.adjusted(0.0, 0.0, 0.0, 0.0)  # a copy, reshaped
        extent.setLeft(left)
        extent.setRight(right)
        extent.setTop(top)
        extent.setBottom(bottom)
        if extent != self.sceneRect():
            self.setSceneRect(extent)

    @classmethod
    def _axis_reach(
        cls,
        scene_low: float,
        scene_high: float,
        edge_low: float | None,
        edge_high: float | None,
        view_span: float,
    ) -> tuple[float, float]:
        """How far the view may travel on one axis, in scene units.

        Edges on both sides means the paper's own span decides, so a sheet
        smaller than the window still has somewhere to scroll (see
        :meth:`_edge_slack`). A single edge — Semi-Infinite's left and top — is
        a hard stop, the way OneNote pins a page's corner to the window's: the
        open side's window of slack already keeps the range non-empty, so
        nothing needs a margin past the edge, and a zoom that would pull the
        paper away from it is held there instead.
        """
        if edge_low is not None and edge_high is not None:
            slack = cls._edge_slack(edge_high - edge_low, view_span)
            return edge_low - slack, edge_high + slack
        low = scene_low - view_span if edge_low is None else min(edge_low, scene_low)
        high = (
            scene_high + view_span if edge_high is None else max(edge_high, scene_high)
        )
        return low, high

    @staticmethod
    def _edge_slack(page_span: float, view_span: float) -> float:
        """How far past a page's own edges its view may scroll, in scene units.

        Enough that there is always *some* range on the axis — a scene narrower
        than the viewport is the case QGraphicsView answers by centring it and
        emptying the scrollbar, which is what silently turned zoom-to-cursor
        into zoom-about-the-middle — plus the margin an anchored zoom pans
        into. Held to a fraction of the screen rather than the whole of it, so
        the paper stays substantially in the window at every magnification.
        """
        margin = view_span * _BOUNDED_SLACK_FRACTION
        return max(margin, (view_span - page_span) / 2.0 + margin)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        # The window keeps settling after a page is framed (launch, a notebook
        # switch) and the resize anchor is the centre, which would carry the
        # title down the window. Until the view is moved, it stays framed.
        framed = self._title_frame is not None and self._title_frame == (
            self.horizontalScrollBar().value(),
            self.verticalScrollBar().value(),
        )
        super().resizeEvent(event)
        self._sync_scrollable_extent()
        if framed:
            self.scroll_to_title()
        else:
            self._title_frame = None

    def zoom_to(self, factor: float) -> None:
        factor = max(0.1, min(factor, self._max_zoom))
        scale = factor / self._zoom_factor
        self.scale(scale, scale)
        self._zoom_factor = factor
        # Before anything reacts to the new magnification: the slack is a
        # viewport wide *at this zoom*, and zooming out is what shrinks it below
        # one, which is the case that used to leave nothing to scroll.
        self._sync_scrollable_extent()
        self.zoom_changed.emit(self._zoom_factor)
        self._tool.on_view_scale_changed()
        # Zoom rescales the device pixmap each stroke's cache would allocate;
        # re-evaluate the DeviceCoordinateCache/NoCache choice once it settles.
        self._scene.schedule_stroke_simplification()

    # ── Trusting the display stack ───────────────────────────────────
    #
    # Partial updates are correct here — the damage Qt computes provably covers
    # every pixel that changes, at every zoom and devicePixelRatio.  What is not
    # guaranteed is that the stack *below* Qt keeps the pixels outside that
    # damage.  Qt's xcb backend holds the window's pixels in an X pixmap and
    # touches it two ways that both assume the rest of it stays intact: a
    # partial ``xcb_shm_put_image`` for a repaint, and — for a pan —
    # ``xcb_copy_area`` shifting the still-valid pixels sideways *within the
    # same drawable*.  Under Xwayland that pixmap lives on the GPU and both go
    # through glamor, so a driver that gets an overlapping self-copy or a
    # recycled buffer wrong replays stale content: trails of the selection box
    # on a rotate, torn bands on a pan.  Nothing the app can detect from inside.
    #
    # So the canvas stopped relying on either.  Every frame repaints the whole
    # viewport, and a pan never asks for the server-side blit.  What used to
    # make that expensive was re-rendering the scene each time; the render
    # buffer removes that, leaving one pixmap blit per frame.  Same bargain
    # Xournal++ and the GTK4 note apps strike, and the reason "redraw
    # everything" is the cheap option for them.
    #
    # The buffer is an optimisation, never a correctness dependency: when it
    # declines a frame (a gesture mutating the scene, an unusual transform, no
    # memory budget) the view simply renders live — still whole-viewport.

    def _on_scene_changed(self, regions) -> None:
        if self._render_buffer is not None:
            # A whole-scene update arrives as the scene rect, but the buffer
            # also holds what lies outside it: the surround of a sheet, or
            # what a page that reached further left there before a format
            # change shrank the scene.
            whole = self._scene.sceneRect()
            if any(region.contains(whole) for region in regions):
                self._render_buffer.invalidate(None)
                return
            # Qt reports a box under edit whole for each keystroke; the box
            # knows which lines it actually repainted.
            item = self._scene.focusItem()
            if isinstance(item, TextBoxItem) and item.is_editing():
                regions = item.edit_damage.narrow(regions)
            self._render_buffer.invalidate(regions)

    def set_render_buffer_enabled(self, enabled: bool) -> None:
        """Turn the buffer off to fall back on live whole-viewport rendering."""
        if self._render_buffer is not None:
            self._render_buffer.set_enabled(enabled)
        viewport = self.viewport()
        if viewport is not None:
            viewport.update()

    def scrollContentsBy(self, dx: int, dy: int) -> None:  # noqa: N802 (Qt override)
        """Pan without the server-side blit.

        QGraphicsView reaches for ``viewport()->scroll()`` unless the update mode
        is FullViewportUpdate, which is exactly the ``xcb_copy_area`` we are
        declining — so the mode set in __init__ is load-bearing, not a
        performance knob.
        """
        super().scrollContentsBy(dx, dy)
        self._scene.resume_stroke_simplification()

    def begin_render_bypass(self, key: str) -> None:
        """Render live, not from the buffer, until *key* is released.

        For gestures that mutate the scene every frame: re-rendering the
        buffer's margin for content the user is still moving is pure waste.
        Keyed rather than counted so a gesture whose item is torn down mid-drag
        can only ever leak its own hold, and so a repeated begin is a no-op.
        """
        if self._render_buffer is not None:
            self._render_buffer.begin_bypass(key)

    def end_render_bypass(self, key: str) -> None:
        if self._render_buffer is not None:
            self._render_buffer.end_bypass(key)
        viewport = self.viewport()
        if viewport is not None:
            viewport.update()

    def _live_render_required(self) -> bool:
        """Gestures the view can see for itself, asked per frame rather than hooked.

        A pull like this cannot leak a hold the way paired begin/end calls can,
        which matters because several of these states are cleared from more than
        one place.
        """
        if self._is_drawing or self._tablet_stroke_active:
            # Ink must never land on a blit.  But a gesture that changes nothing
            # under itself — the laser trail, a lasso being dragged — has no
            # such claim, and those two spend the whole gesture re-rendering a
            # page that is not moving.
            if self._tool.requires_live_render():
                return True
        if self._fly_anim.state() == QAbstractAnimation.State.Running:
            return True
        # Typing is not on this list: a keystroke or a caret blink redraws only
        # the box's rectangle into the buffer, where rendering live redrew
        # every stroke on the page for each one.
        page = self._scene.current_page
        return page is not None and page.ruler_style != RulerStyle.OFF

    # ── Flight (presentation) ────────────────────────────────────────

    def fly_to(
        self, rect: QRectF, duration_ms: int = 620, animate: bool = True
    ) -> None:
        """Ease the view until *rect* fills the viewport.

        Zoom is interpolated geometrically — linear interpolation of a scale
        factor reads as a lurch at one end and a crawl at the other.
        """
        if rect.isEmpty():
            return
        self._smooth_scroller.cancel()  # or the eased scroller fights the flight
        self._end_zoom_preview()  # a flight must render live, not blit
        self._fly_anim.stop()

        target_zoom, target_center = self._flight_target(rect)
        if not animate:
            self._apply_flight(target_zoom, target_center)
            self.flight_finished.emit()
            return

        start_zoom = self._zoom_factor
        start_center = self.mapToScene(self.viewport().rect().center())
        if (
            abs(math.log(target_zoom / start_zoom)) < 1e-3
            and (target_center - start_center).manhattanLength() < 1.0
        ):
            self.flight_finished.emit()  # already there is still arriving
            return

        self._flight = (start_zoom, start_center, target_zoom, target_center)
        motion.timed(self._fly_anim, duration_ms)
        self._fly_anim.setStartValue(0.0)
        self._fly_anim.setEndValue(1.0)
        self._fly_anim.start()

    def cancel_flight(self) -> None:
        self._fly_anim.stop()

    def is_flying(self) -> bool:
        return self._fly_anim.state() == QAbstractAnimation.State.Running

    def _on_fly_tick(self, value) -> None:
        if self._flight is None:
            return
        start_zoom, start_center, target_zoom, target_center = self._flight
        t = float(value)
        self._apply_flight(
            start_zoom * ((target_zoom / start_zoom) ** t),
            start_center + (target_center - start_center) * t,
        )

    def set_flight_inset(self, right: int) -> None:
        """Fly rects into the viewport less *right* pixels on its right edge."""
        self._flight_inset_right = max(0, int(right))

    def _flight_target(self, rect: QRectF) -> tuple[float, QPointF]:
        viewport = self.viewport().rect()
        inset = min(self._flight_inset_right, viewport.width() // 2)
        fit = min(
            (viewport.width() - inset) / rect.width(),
            viewport.height() / rect.height(),
        )
        zoom = max(0.1, min(fit, self._max_zoom))
        # The flight centres the viewport; the rect belongs in the middle of
        # what the inset leaves, half the inset to the left of that.
        return zoom, rect.center() + QPointF(inset / 2 / zoom, 0.0)

    def _apply_flight(self, zoom: float, center: QPointF) -> None:
        # NoAnchor: AnchorUnderMouse would re-anchor each step to wherever the
        # pointer happens to sit and pull the flight off course.
        previous = self.transformationAnchor()
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.zoom_to(zoom)
        self.centerOn(center)
        self.setTransformationAnchor(previous)

    def _zoom_by_stops(
        self, zoom_in: bool, anchor_view_pos: QPointF | None = None
    ) -> None:
        self._begin_zoom_preview()
        self._zoom_anchored(self._next_zoom_stop(zoom_in), anchor_view_pos)

    def _next_zoom_stop(self, zoom_in: bool) -> float:
        stops = self._ZOOM_STOPS
        current = self._zoom_factor
        if zoom_in:
            return next((s for s in stops if s > current * 1.001), stops[-1])
        return next((s for s in reversed(stops) if s < current * 0.999), stops[0])

    def _zoom_anchored(self, target: float, anchor_view_pos: QPointF | None) -> None:
        """Zoom to *target*, leaving the scene under *anchor_view_pos* still.

        Measured rather than delegated: read the scene point under the anchor,
        zoom however the view likes, then pan by however far that point moved.
        Exact whatever the transform anchor did, which is what lets each pane
        answer for its own pointer instead of sharing one guess about the mouse.
        """
        if anchor_view_pos is None:
            self.zoom_to(target)
            return
        anchor_scene_pos = self._scene_pos(anchor_view_pos)
        self.zoom_to(target)
        # Deferring this pan would paint one frame zoomed about the wrong point;
        # it must land with the transform change it corrects for.
        self._pan_by_view_delta(
            anchor_view_pos - self._view_pos(anchor_scene_pos), immediate=True
        )

    def scroll_to_start(self) -> None:
        """Scroll as far up and left as the page lets the view go.

        On Semi-Infinite that is the page's own corner, title and all, in the
        window's corner — where OneNote opens a page. Without it a page opened
        wherever the last one had been scrolled to.
        """
        self._smooth_scroller.cancel()
        for bar in (self.horizontalScrollBar(), self.verticalScrollBar()):
            bar.setValue(bar.minimum())

    def scroll_to_title(self) -> None:
        """Put the page's title near the top of the window, on its own axis.

        For the layouts open upwards: centred on the origin, the title landed
        halfway down the window, and without any framing a page opened wherever
        the last one had been scrolled to.
        """
        page = self._scene.current_page
        if page is None:
            return
        self._smooth_scroller.cancel()
        x, _centered = page.content_anchor_x()
        half_height = self.viewport().height() * 0.5 / self._zoom_factor
        self.centerOn(QPointF(x, half_height))
        self._title_frame = (
            self.horizontalScrollBar().value(),
            self.verticalScrollBar().value(),
        )

    def center_on_page(self) -> None:
        bounds = self._scene.page_bounds_rect()
        if bounds is None or bounds.isEmpty():
            return
        self.zoom_to(1.0)
        self.centerOn(bounds.center())

    def fit_to_page(self, margin_px: float = 24.0) -> None:
        """Zoom so the whole sheet is visible, then centre it.

        Used when switching to a fixed-size layout: at 1.0 an A4 sheet is
        taller than most viewports, so centring alone leaves it cropped.
        """
        bounds = self._scene.page_bounds_rect()
        if bounds is None or bounds.isEmpty():
            return
        viewport = self.viewport().rect()
        avail_w = max(1.0, viewport.width() - 2.0 * margin_px)
        avail_h = max(1.0, viewport.height() - 2.0 * margin_px)
        # bounds is in scene units and the sheet is axis-aligned, so the fit
        # factor is just the tighter of the two ratios.
        self.zoom_to(min(avail_w / bounds.width(), avail_h / bounds.height()))
        self.centerOn(bounds.center())

    def _scene_pos(self, posf: QPointF) -> QPointF:
        """Map a sub-pixel viewport position to the scene without rounding.

        ``mapToScene`` only accepts an integer ``QPoint``, which quantizes the
        stylus' sub-pixel precision to whole device pixels and stair-steps slow
        strokes.  Inverting the viewport transform preserves the fractional
        coordinate the tablet actually reported.
        """
        inv, ok = self.viewportTransform().inverted()
        return inv.map(posf) if ok else self.mapToScene(posf.toPoint())

    def _view_pos(self, scene_pos: QPointF) -> QPointF:
        """The inverse of :meth:`_scene_pos`, and sub-pixel for the same reason.

        ``mapFromScene`` rounds to a whole device pixel, which is half a pixel
        of drift per zoom step for the anchor correction to accumulate.
        """
        return self.viewportTransform().map(scene_pos)

    # ── Tablet events (stylus) ───────────────────────────────────────

    def _update_stylus_hold(self, event: QTabletEvent) -> None:
        """Track held stylus side buttons / the eraser end as a hold channel.

        Evaluated on every tablet event: buttons() covers both hover presses
        and press-before-touch, pointerType() covers pens whose second button
        flips the tool to an eraser pointer instead of sending a button.
        Changes are deferred while a stroke is in flight — switching tools
        mid-stroke would orphan it — and re-evaluated on the next event.
        """
        etype = event.type()
        if (
            etype == QEvent.Type.TabletPress
            and event.button() == Qt.MouseButton.LeftButton
            and event.pointerType() == QPointingDevice.PointerType.Pen
            and event.pressure() == 0.0
        ):
            # This pen's barrel button reaches us as a *left* press while
            # hovering (XWayland emulation). So, now and then, does a tip touch
            # whose first sample reads no pressure; taking that for the button
            # turned a stroke into a select drag that moved the ink under it.
            self._phantom_press_at = time.monotonic()
        elif (
            etype == QEvent.Type.TabletRelease
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self._phantom_left_hold = False
            self._phantom_press_at = None
        elif (
            self._phantom_press_at is not None
            and time.monotonic() - self._phantom_press_at >= _BARREL_CONFIRM_S
        ):
            self._phantom_press_at = None
            self._phantom_left_hold = True

        if event.pointerType() == QPointingDevice.PointerType.Eraser:
            channel = "eraser"
        elif event.buttons() & Qt.MouseButton.MiddleButton:
            channel = "middle"
        elif event.buttons() & Qt.MouseButton.RightButton:
            channel = "right"
        elif self._phantom_left_hold:
            channel = "barrel"
        else:
            channel = None
        if channel == self._stylus_hold_channel or self._is_drawing:
            return
        self._stylus_hold_channel = channel
        _cdebug(f"stylus hold channel -> {channel}")
        self.stylus_hold_changed.emit(channel)

    def _overlay_under(self, view_pos: QPoint) -> QWidget | None:
        """The floating panel the pen is over, if any.

        Overlays (the presentation island, the minimap, find …) are children of
        the viewport, so an unhandled tablet event on one of them propagates
        *up* to this view — which would then accept it as canvas input, draw
        under the panel, and leave Qt with no unhandled event to synthesise the
        mouse press the panel's buttons are actually listening for. Hence: if a
        widget is sitting over that point, the pen never reached the canvas.

        Not every overlay is a viewport child, though. The voice orb hangs off
        the *window* so its animation cannot dirty the viewport, which made it
        invisible to the check below and left it unpressable by pen — the tap
        became ink under the orb instead. So window-level floating panels are
        asked for too, excluding this view and anything inside it, since a point
        over plain canvas legitimately resolves to the viewport.
        """
        viewport = self.viewport()
        if viewport is None:
            return None
        found = viewport.childAt(viewport.mapFrom(self, view_pos))
        if found is not None:
            return found

        window = self.window()
        if window is None:
            return None
        # mapTo, not window.mapFrom: mapFrom translates *out of* an ancestor's
        # coordinates, and the window is this view's ancestor, not the other way
        # round. Asked backwards it hands the point back unchanged, so the
        # window was being asked what sits at a canvas-local point read as a
        # window one — and answered with the sidebar and the toolbar, which is
        # what made a column and a band of live canvas swallow every press.
        candidate = window.childAt(self.mapTo(window, view_pos))
        if candidate is None or candidate is self or self.isAncestorOf(candidate):
            return None
        return candidate

    def tabletEvent(self, a0: QTabletEvent | None) -> None:  # noqa: C901
        if a0 is None:
            return
        if not CanvasView._pen_noted and a0.type() == QEvent.Type.TabletPress:
            CanvasView._pen_noted = True  # once a launch: a hint waits on it
            feature_use.note("pen_input")
        # Is the pen on paper, or on a panel floating over it?  Asked only
        # while nothing is in flight: once a stroke or a ruler drag has begun,
        # the canvas owns the pen until it comes up.  Dropping the moves — and
        # far worse, the release — because the pen wandered across a panel left
        # the tool still holding an unfinished stroke, and the release that
        # would have landed it never arrived.
        if (
            not self._is_drawing
            and not self._ruler_drag_active()
            and self._place_from is None
        ):
            if self._overlay_under(a0.position().toPoint()) is not None:
                self._pointer_left_canvas()  # the pen is not on paper
                a0.ignore()  # leave it unhandled: Qt turns it into a mouse event
                return
        # A pen tap on a toolbar button leaves its tooltip floating: the stylus
        # never delivers the leave event that would dismiss it. While the pen is
        # over the canvas no toolbar tooltip should show, so kill any stray one.
        QToolTip.hideText()
        glass_tooltip.hide_now()
        view_pos = a0.position().toPoint()
        self._note_pointer_at(view_pos)
        pos = self._scene_pos(a0.position())
        pressure = a0.pressure()

        etype = a0.type()
        if _CURSOR_DEBUG:  # ~200 events/s; the enum lookups are not free
            _cdebug(
                f"tabletEvent: {etype.name} drawing={self._is_drawing} "
                f"button={a0.button()!r} buttons={a0.buttons()!r} "
                f"pointer={a0.pointerType()!r}"
            )
        self._update_stylus_hold(a0)
        # Side-button presses/releases are tool modifiers, never strokes.
        # That includes the barrel button's phantom zero-pressure left press.
        if etype in (QEvent.Type.TabletPress, QEvent.Type.TabletRelease) and (
            a0.button() != Qt.MouseButton.LeftButton
            or (
                etype == QEvent.Type.TabletPress
                and (self._phantom_left_hold or self._phantom_press_at is not None)
            )
        ):
            a0.accept()
            return
        if etype == QEvent.Type.TabletPress and self._placing is not None:
            self._press_placed(a0.position())
            a0.accept()
            return
        if etype == QEvent.Type.TabletRelease and self._place_from is not None:
            self._drop_placed_paste(a0.position(), a0.modifiers())
            a0.accept()
            return
        if etype == QEvent.Type.TabletPress:
            self._end_zoom_preview()  # ink must never land on a frozen frame
            self._apply_tool_cursor(view_pos)
            self._set_pen_ring(a0.position(), False)  # hidden while drawing
            self._mark_tablet_activity(stroke_active=True)
            # The ruler handles come first: a pen tap on one moves the ruler
            # rather than inking, exactly as a click does.
            self._pen_down(pos, pressure, a0.modifiers())
            a0.accept()
        elif etype == QEvent.Type.TabletMove:
            if self._ruler_drag_active():
                if self._phantom_left_hold and pressure <= 0.0:
                    # Barrel-button pens report the lift as a pressure edge and
                    # never send the release that would otherwise end the drag.
                    self._end_ruler_drag(pos)
                    self._mark_tablet_activity(stroke_active=False)
                else:
                    self._mark_tablet_activity(stroke_active=True)
                    self._update_ruler_drag(pos, a0.modifiers())
                a0.accept()
                return
            if self._phantom_press_at is not None and pressure > 0.0:
                # The tip after all: its pressure came before the button could
                # be confirmed, so this is where the stroke begins.
                self._phantom_press_at = None
                self._end_zoom_preview()
                self._set_pen_ring(a0.position(), False)
                self._mark_tablet_activity(stroke_active=True)
                self._pen_down(pos, pressure, a0.modifiers())
                a0.accept()
                return
            # While the barrel button holds left at the X level, tip contact
            # sends no press/release events — only a pressure edge.
            pen_is_down = self._is_drawing or self._armed_button is not None
            if self._phantom_left_hold and pen_is_down != (pressure > 0.0):
                if pressure > 0.0:
                    self._end_zoom_preview()
                    self._set_pen_ring(a0.position(), False)
                    self._mark_tablet_activity(stroke_active=True)
                    self._pen_down(pos, pressure, a0.modifiers())
                else:
                    if self._is_drawing:
                        self._tool.on_release(pos, pressure, a0.modifiers())
                        self._is_drawing = False
                    self._release_page_button(pos)
                    self._mark_tablet_activity(stroke_active=False)
                a0.accept()
                return
            if self._armed_button is not None:
                pass  # held on a button: neither ink nor a hovering pen
            elif self._is_drawing:
                self._mark_tablet_activity(stroke_active=True)
                self._tool.on_move(pos, pressure, a0.modifiers())
                self._track_selection_handoff(a0.globalPosition().toPoint())
            else:
                self._mark_tablet_activity(stroke_active=False)
                self._update_ruler_handle_hover(pos)
                self._apply_tool_cursor(view_pos)
                self._set_pen_ring(a0.position(), self._pen_ring_visible_at(pos))
            a0.accept()
        elif etype == QEvent.Type.TabletRelease:
            if self._is_drawing:
                if self._hand_off_selection(a0.globalPosition().toPoint()):
                    pass  # the other canvas has it now; nothing lands here
                else:
                    self._tool.on_release(pos, pressure, a0.modifiers())
                self._is_drawing = False
            self._end_ruler_drag(pos)
            self._release_page_button(pos)
            self._mark_tablet_activity(stroke_active=False)
            self._apply_tool_cursor(view_pos)
            self._set_pen_ring(a0.position(), self._pen_ring_visible_at(pos))
            a0.accept()
        else:
            super().tabletEvent(a0)

    # ── Buttons on the page ──────────────────────────────────────────
    #
    # The chips under the title and the add-sheet button are pressed the same
    # way by the mouse, the pen and a finger, whatever the tool: coming down on
    # one arms it, and lifting while still on it fires it. So a pen never inks
    # a button, and a finger that turns out to be panning never trips one.

    _BUTTON_SLOP_PX_PEN = 6.0
    _BUTTON_SLOP_PX_TOUCH = 12.0
    # The add-sheet button is drawn in page units and shrinks with the zoom;
    # what answers a press is never smaller than this across.
    _BUTTON_MIN_PX = 32.0
    _BUTTON_TAP_SLOP_PX = 14.0  # further than this and a finger is panning

    def _page_button_at(
        self, scene_pos: QPointF, slop_px: float = 0.0
    ) -> tuple[str, int] | None:
        zoom = max(self._zoom_factor, 1e-6)
        slop = slop_px / zoom
        chips = self._scene.connections_row
        if chips is not None and chips.isVisible():
            index = chips.chip_at(chips.mapFromScene(scene_pos), slop)
            if index >= 0:
                return ("chip", index)
        index = self._scene.tip_at(scene_pos, slop)
        if index >= 0:
            return ("tip", index)
        rect = self._scene.add_page_button_rect()
        if rect is not None:
            grow = slop + max(0.0, (self._BUTTON_MIN_PX / zoom - rect.width()) / 2.0)
            if rect.adjusted(-grow, -grow, grow, grow).contains(scene_pos):
                return ("add-sheet", 0)
        return None

    def _arm_page_button(self, scene_pos: QPointF, slop_px: float = 0.0) -> bool:
        """Take a press that came down on a button. False: it is the tool's."""
        self._armed_button = key = self._page_button_at(scene_pos, slop_px)
        self._armed_slop_px = slop_px
        if key is None:
            return False
        self._scene.finalize_active_text_item(clear_selection=False)
        chips = self._scene.connections_row
        if key[0] == "chip" and chips is not None:
            chips.set_pressed(chips.mapFromScene(scene_pos), slop_px / self._zoom_factor)
        return True

    def _release_page_button(self, scene_pos: QPointF | None) -> bool:
        """End a press a button took, firing the button if it ends there too.

        *scene_pos* None lets go without firing. False: no button had it.
        """
        key, self._armed_button = self._armed_button, None
        if key is None:
            return False
        if key[0] == "text":
            if scene_pos is not None and self._text_chrome_at(scene_pos) == key[1]:
                # A tick later: it may open a menu, whose event loop would
                # strand the pen's own event.
                QTimer.singleShot(0, self, lambda: self._press_text_chrome(scene_pos))
            return True
        fire = (
            scene_pos is not None
            and self._page_button_at(scene_pos, self._armed_slop_px) == key
        )
        if key[0] == "chip":
            chips = self._scene.connections_row
            if fire and chips is not None:
                chips.activate_at(
                    chips.mapFromScene(scene_pos),
                    self._armed_slop_px / self._zoom_factor,
                )
            # Asked again: following a link has put another page's row here.
            chips = self._scene.connections_row
            if chips is not None:
                chips.set_pressed(None)
        elif key[0] == "tip":
            if fire:
                self._scene.press_tip(key[1])
        elif fire:
            at = self._view_pos(scene_pos).toPoint()
            self._open_add_sheet_menu(self.viewport().mapToGlobal(at))
        return True

    # ── Controls of the open table or matrix ─────────────────────────
    #
    # Asked for here rather than in the box's own press handler: the pen never
    # reaches that, a quick second click arrives there as a double-click, and
    # a bar that hangs over another box would have gone to that box.

    def _text_chrome_at(self, scene_pos: QPointF) -> int:
        box = self._scene.active_text_item()
        if box is None or not box.is_editing():
            return -1
        if not isinstance(self._tool, TextTool | SelectTool):
            return -1
        return box.chrome_at(box.mapFromScene(scene_pos))

    def _press_text_chrome(self, scene_pos: QPointF) -> bool:
        if self._text_chrome_at(scene_pos) < 0:
            return False
        box = self._scene.active_text_item()
        at = self.viewport().mapToGlobal(self._view_pos(scene_pos).toPoint())
        return box.press_chrome(box.mapFromScene(scene_pos), at)

    def _pen_down(
        self, pos: QPointF, pressure: float, modifiers: Qt.KeyboardModifier
    ) -> None:
        """The tip is on the page: the ruler's handles and the page's buttons
        take it before the tool does."""
        self._armed_button = None
        if self._begin_ruler_drag(pos, self._RULER_GRAB_PX_PEN):
            return
        if self._arm_page_button(pos, self._BUTTON_SLOP_PX_PEN):
            return
        chrome = self._text_chrome_at(pos)
        if chrome >= 0:
            self._armed_button = ("text", chrome)
            return
        self._is_drawing = True
        self._tool.on_press(pos, pressure, modifiers)

    def _track_button_tap(self, event: QTouchEvent) -> None:
        """A finger pans the page; one that lifts where it landed taps."""
        all_points = event.points()
        etype = event.type()
        if etype == QEvent.Type.TouchBegin:
            self._release_page_button(None)
            self._button_touch_start = None
            if len(all_points) == 1:
                at = self._touch_view_pos(all_points[0])
                if self._arm_page_button(
                    self._scene_pos(at), self._BUTTON_SLOP_PX_TOUCH
                ):
                    self._button_touch_start = at
            return
        start = self._button_touch_start
        if start is None:
            return
        at = self._touch_view_pos(all_points[0]) if len(all_points) == 1 else None
        if (
            at is None
            or etype == QEvent.Type.TouchCancel
            or (at - start).manhattanLength() > self._BUTTON_TAP_SLOP_PX
        ):
            self._button_touch_start = None
            self._release_page_button(None)
        elif etype == QEvent.Type.TouchEnd:
            self._button_touch_start = None
            self._release_page_button(self._scene_pos(at))

    def _open_add_sheet_menu(self, global_pos: QPoint) -> None:
        from .glass_menu import GlassMenu

        menu = GlassMenu(self)
        menu.aboutToHide.connect(menu.deleteLater)
        scene = self._scene

        def add_sheet_action(label: str, layout_value: str) -> None:
            menu.addAction(label).triggered.connect(
                lambda checked=False: scene.add_page_below_requested.emit(layout_value)
            )

        add_sheet_action("Add Sheet (Same Format)", "")
        menu.addSeparator()
        add_sheet_action("Add A4 Sheet", "a4")
        add_sheet_action("Add A5 Sheet", "a5")
        add_sheet_action("Add Letter Sheet", "letter")
        add_sheet_action("Add Legal Sheet", "legal")

        current_page = scene.current_page
        if current_page is not None:
            menu.addSeparator()
            if current_page.sheet_count > 1:
                menu.addAction("Remove Last Sheet").triggered.connect(
                    lambda checked=False: scene.remove_last_sheet_requested.emit()
                )
            else:
                menu.addAction("Delete This Page…").triggered.connect(
                    lambda checked=False: scene.delete_current_page_requested.emit()
                )
        # Shown, not exec'd: the tap that opens it may be a pen's or a finger's,
        # and a nested event loop inside either's event strands the gesture.
        menu.popup(global_pos)

    # ── Mouse fallback ───────────────────────────────────────────────

    def _overlay_under_click(self, event: QMouseEvent) -> QWidget | None:
        """_overlay_under for a mouse event, which is positioned in the viewport."""
        return self._overlay_under(
            self.viewport().mapTo(self, event.position().toPoint())
        )

    def mousePressEvent(self, event: QMouseEvent | None) -> None:  # noqa: C901
        if event is None:
            return
        # A press a floating panel makes no use of propagates *up* to this view,
        # which would take it for canvas input and ink under the panel — ink
        # nothing draws while the panel covers it, and that appears out of
        # nowhere the moment it is closed. The panel has already had this
        # event; the canvas is not next in line for it.
        if self._overlay_under_click(event) is not None:
            event.accept()
            return

        if _CURSOR_DEBUG:
            _cdebug(
                f"mousePress: button={event.button()!r} "
                f"synthesized={self._is_mouse_synthesized(event)}"
            )
        self._end_zoom_preview()  # ink must never land on a frozen frame
        # Hide any active completers on any click
        self._scene.hide_completers()
        
        if self._suppress_mouse_for_tablet_activity(event):
            event.accept()
            return
        if self._touch_active and self._is_mouse_synthesized(event):
            event.accept()
            return
        if self._placing is not None:
            if event.button() == Qt.MouseButton.LeftButton:
                self._press_placed(event.position())
            else:
                self.cancel_paste_placement()
            event.accept()
            return
        if self._space_held or event.button() == Qt.MouseButton.MiddleButton:
            self._is_panning = True
            self._last_pan_pos = event.position()
            self._pan_residual = QPointF()
            self._smooth_scroller.cancel()
            self._set_pen_ring(None, False)
            self._set_viewport_cursor(Qt.CursorShape.ClosedHandCursor)
            self._scene.set_ruler_handle_state(hovered=False, active=False)
            self._scene.set_ruler_rotation_handle_state(hovered=False, active=False)
            self._hovering_ruler_handle = False
            self._hovering_ruler_rotation_handle = False
            event.accept()
            return

        if event.button() == Qt.MouseButton.LeftButton:
            pos = self.mapToScene(event.position().toPoint())
            self._pressed_link = None

            if self._arm_page_button(pos):
                event.accept()
                return

            # Touch only reaches this handler as a synthesized press (the
            # touch handler itself claims fingers for pen tools), and it
            # deserves the same fat target it gets there.
            grab_px = (
                self._RULER_GRAB_PX_TOUCH
                if self._is_mouse_synthesized(event)
                else self._RULER_GRAB_PX_MOUSE
            )
            if self._begin_ruler_drag(pos, grab_px):
                self._set_viewport_cursor(Qt.CursorShape.ClosedHandCursor)
                event.accept()
                return
            if self._press_text_chrome(pos):
                event.accept()
                return
            item = self._scene.itemAt(pos, self.transform())
            if isinstance(item, TextBoxItem) and isinstance(
                self._tool, TextTool | SelectTool
            ):
                # A checklist box under the cursor toggles instead of being
                # selected/edited; drawing tools still draw over it.
                if item._checkbox_block_at(item.mapFromScene(pos)) is not None:
                    super().mousePressEvent(event)
                    if event.isAccepted():
                        return
            # A link or tag in a box that isn't being edited is followed, not
            # drawn over: the box takes the press before the tool does.
            if isinstance(item, TextBoxItem) and not item.is_editing():
                hit_pos = item.document().documentLayout().hitTest(
                    item.mapFromScene(pos), Qt.HitTestAccuracy.ExactHit
                )
                # On release, though: a press that turns into a drag is the
                # tool's, or a box holding only a link could never be moved.
                target = item._get_link_or_tag_at_pos(hit_pos)
                if target is not None and event.modifiers() == Qt.KeyboardModifier.NoModifier:
                    self._pressed_link = (target, event.position())
                    event.accept()
                    return

            if isinstance(item, PageHeaderItem | PageMetadataItem):
                active = self._scene.active_text_item()
                if active is not None:
                    self._scene.finalize_active_text_item(clear_selection=False)
                super().mousePressEvent(event)
                return
            # itemAt answers "what is on top", which loses a box under a
            # stroke and picks the widest of two overlapping boxes. Text
            # routing gets the better answer; the checkbox and link hits above
            # keep the literal one, since they need Qt to deliver the press.
            if isinstance(self._tool, TextTool | SelectTool):
                # Containment, not slop: a press just outside a box is the
                # text tool being asked for a new box there.
                box = text_box_at(self._scene, pos) or (
                    item if isinstance(item, TextBoxItem) else None
                )
            else:
                box = None  # drawing tools draw over text, they don't enter it

            # A box that is already open for editing keeps taking clicks as
            # caret placement, whichever tool opened it — the select tool's
            # double-click drops you into the very same editing session, so a
            # click inside it must move the caret, not raise selection handles.
            if box is not None and box.is_editing():
                if box is item:
                    super().mousePressEvent(event)
                    return
                # Qt would route this press by stacking order, straight past
                # the box the click resolved to, so move the caret ourselves.
                place_caret_in_text_box(box, pos)
                event.accept()
                return

            if isinstance(self._tool, TextTool) and box is not None:
                # on_press does the finalizing itself now, so that the box it
                # commits is the one this click actually resolved to.
                self._is_drawing = True
                self._tool.on_press(pos, 0.5, event.modifiers())
                event.accept()
                return

            pos = self._scene_pos(event.position())
            if self._hovering_ruler_handle:
                self._scene.set_ruler_handle_state(hovered=False, active=False)
                self._hovering_ruler_handle = False
                self._apply_tool_cursor()
            self._is_drawing = True
            self._tool.on_press(pos, 0.5, event.modifiers())
            event.accept()
            return

        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent | None) -> None:
        if event is None:
            return
        # As in mousePressEvent: a panel's own click is not the canvas's.
        if self._overlay_under_click(event) is not None:
            event.accept()
            return
        if self._suppress_mouse_for_tablet_activity(event):
            event.accept()
            return
        if self._touch_active and self._is_mouse_synthesized(event):
            event.accept()
            return

        if event.button() == Qt.MouseButton.LeftButton:
            pos = self.mapToScene(event.position().toPoint())
            if self._arm_page_button(pos):
                event.accept()
                return
            if self._press_text_chrome(pos):
                event.accept()
                return
            # Inside an open editing session the item's own handler is the
            # better one: it re-opens an equation under the cursor, and failing
            # that Qt selects the word — which is what a double-click in text
            # is for. The tools only need the click that *starts* a session.
            item = self._scene.itemAt(pos, self.transform())
            box = text_box_at(self._scene, pos, text_click_tolerance(self._scene))
            if (
                box is not None
                and box.is_editing()
                and isinstance(self._tool, TextTool | SelectTool)
                and box is item
            ):
                super().mouseDoubleClickEvent(event)
                return
            # The title opens itself and selects the word, under either tool.
            if isinstance(item, PageHeaderItem) and isinstance(
                self._tool, TextTool | SelectTool
            ):
                super().mouseDoubleClickEvent(event)
                return
            self._tool.on_double_click(pos, event.modifiers())
            event.accept()
            return

        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent | None) -> None:
        if event is None:
            return
        self._note_pointer_at(event.position().toPoint())
        if self._suppress_mouse_for_tablet_activity(event):
            self._apply_tool_cursor(event.position().toPoint())
            event.accept()
            return
        if self._touch_active and self._is_mouse_synthesized(event):
            event.accept()
            return
        if self._is_panning:
            delta = event.position() - self._last_pan_pos
            self._last_pan_pos = event.position()
            self._pan_by_view_delta(delta)
            event.accept()
            return

        if self._ruler_drag_active():
            pos = self.mapToScene(event.position().toPoint())
            self._update_ruler_drag(pos, event.modifiers())
            event.accept()
            return

        if self._pressed_link is not None:
            started = self._pressed_link[1]
            if (
                event.position() - started
            ).manhattanLength() < QApplication.startDragDistance():
                event.accept()
                return
            self._pressed_link = None
            self._is_drawing = True
            self._tool.on_press(self._scene_pos(started), 0.5, event.modifiers())

        if self._is_drawing:
            pos = self._scene_pos(event.position())
            self._tool.on_move(pos, 0.5, event.modifiers())
            self._track_selection_handoff(event.globalPosition().toPoint())
            event.accept()
            return

        # A genuine mouse hover reached here (synthesized-from-pen moves were
        # suppressed above): the mouse has its own working cursor, so drop the
        # painted pen glyph to avoid showing both.
        self._set_pen_ring(None, False)
        self._update_ruler_handle_hover(self.mapToScene(event.position().toPoint()))
        self._apply_tool_cursor(event.position().toPoint())

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent | None) -> None:
        if event is None:
            return
        if self._suppress_mouse_for_tablet_activity(event):
            event.accept()
            return
        if self._touch_active and self._is_mouse_synthesized(event):
            event.accept()
            return
        if (
            self._place_from is not None
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self._drop_placed_paste(event.position(), event.modifiers())
            event.accept()
            return
        if self._is_panning:
            self._is_panning = False
            self._pan_coalescer.flush_now()
            self._apply_tool_cursor()
            self._scene.set_ruler_handle_state(active=False)
            self._scene.set_ruler_rotation_handle_state(active=False)
            self._update_ruler_handle_hover(self.mapToScene(event.position().toPoint()))
            event.accept()
            return

        if self._ruler_drag_active() and event.button() == Qt.MouseButton.LeftButton:
            self._end_ruler_drag(self.mapToScene(event.position().toPoint()))
            event.accept()
            return

        if self._pressed_link is not None and event.button() == Qt.MouseButton.LeftButton:
            target, _started = self._pressed_link
            self._pressed_link = None
            event.accept()
            self._scene.request_navigation(*target)
            return

        if event.button() == Qt.MouseButton.LeftButton and self._release_page_button(
            self._scene_pos(event.position())
        ):
            event.accept()
            return

        if self._is_drawing and event.button() == Qt.MouseButton.LeftButton:
            if self._hand_off_selection(event.globalPosition().toPoint()):
                self._is_drawing = False
                event.accept()
                return
            pos = self._scene_pos(event.position())
            self._tool.on_release(pos, 0.5, event.modifiers())
            self._is_drawing = False
            event.accept()
            return

        super().mouseReleaseEvent(event)

    # ── A selection dragged off this canvas ──────────────────────────

    def set_selection_handoff(
        self,
        on_drop: Callable[[CanvasView, QPoint], bool] | None,
        on_hover: Callable[[CanvasView, QPoint | None], None] | None = None,
    ) -> None:
        """Offer selections dragged past this canvas' edge to *on_drop*.

        The pointer is grabbed for the whole drag, so a selection carried out
        of the viewport keeps arriving here — which is what makes dragging ink
        across the seam of a split into two panes something a canvas can hand
        over rather than something the window has to intercept. *on_hover* is
        told when the pointer crosses out and back, for the target highlight.
        """
        self._selection_handoff = on_drop
        self._selection_hover = on_hover

    def _selection_left_viewport(self, global_pos: QPoint) -> bool:
        """Is a bodily move of a selection in flight, out past our own edge?"""
        if self._selection_handoff is None:
            return False
        if not (
            isinstance(self._tool, SelectTool) and self._tool.is_moving_selection()
        ):
            return False
        viewport = self.viewport()
        return not viewport.rect().contains(viewport.mapFromGlobal(global_pos))

    def _track_selection_handoff(self, global_pos: QPoint) -> None:
        """Tell the host when the drag crosses out of this canvas, and back."""
        outside = self._selection_left_viewport(global_pos)
        if outside == self._selection_left_canvas:
            return
        self._selection_left_canvas = outside
        if self._selection_hover is not None:
            self._selection_hover(self, global_pos if outside else None)

    def _hand_off_selection(self, global_pos: QPoint) -> bool:
        """Let go outside: True once somebody else has taken the selection."""
        self._selection_left_canvas = False
        if not self._selection_left_viewport(global_pos):
            if self._selection_hover is not None:
                self._selection_hover(self, None)
            return False
        return bool(self._selection_handoff(self, global_pos))

    def abandon_selection_drag(self) -> None:
        """Drop the move in flight without recording it on this page."""
        if isinstance(self._tool, SelectTool):
            self._tool.abandon_drag()

    def refresh_selection_overlay(self) -> None:
        """Re-fit the selection handles to whatever is selected now."""
        if isinstance(self._tool, SelectTool):
            self._tool.refresh_handles()

    # ── Files dropped from outside ───────────────────────────────────

    @staticmethod
    def _dropped_paths(mime) -> list[str]:
        """Local files in *mime*, in the order they were dragged."""
        if mime is None or not mime.hasUrls():
            return []
        return [
            url.toLocalFile() for url in mime.urls() if url.isLocalFile()
        ]

    def _accept_file_drag(self, event) -> bool:
        if not self._dropped_paths(event.mimeData()):
            return False
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        return True

    def dragEnterEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if event is None or not self._accept_file_drag(event):
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if event is None or not self._accept_file_drag(event):
            super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if event is None:
            return
        paths = self._dropped_paths(event.mimeData())
        if not paths:
            super().dropEvent(event)
            return
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self.files_dropped.emit(paths, self._scene_pos(event.position()))

    # A repeat paste steps by one card corner, the same step a multi-file drop
    # cascades by.
    _PASTE_CASCADE = 28.0

    def _cascaded(self, at: QPointF) -> QPointF:
        """*at*, stepped clear of the copies already pasted onto that spot.

        The clipboard is not spent by a paste, so Ctrl+V twice over the same
        point would drop the second copy exactly onto the first: one picture to
        look at, two in the notebook, and the duplicate only found much later.
        Moving the mouse (or turning the page) is taken as meaning *there*, and
        starts the count again.
        """
        page = self._scene.current_page
        key = (page.uid if page is not None else None, at)
        anchor = self._paste_anchor
        if (
            anchor is not None
            and anchor[0] == key[0]
            and (anchor[1] - at).manhattanLength() < 1.0
        ):
            self._paste_cascade += 1
        else:
            self._paste_anchor = key
            self._paste_cascade = 0
        step = self._PASTE_CASCADE * self._paste_cascade
        return at + QPointF(step, step)

    @classmethod
    def clipboard_paste_kind(cls) -> str:
        """What a paste would put down, in words, or "" if nothing."""
        clipboard = QApplication.clipboard()
        mime = clipboard.mimeData() if clipboard is not None else None
        if mime is None:
            return ""
        if not mime.hasFormat(CANVAS_COPY_MIME):
            paths = cls._dropped_paths(mime)
            if paths:
                return "file" if len(paths) == 1 else "files"
            return "image" if mime.hasImage() else ""
        return "selection" if CanvasScene.copied_ghost() is not None else ""

    def _clipboard_ghost(self) -> PasteGhost | None:
        clipboard = QApplication.clipboard()
        mime = clipboard.mimeData() if clipboard is not None else None
        if mime is not None and not mime.hasFormat(CANVAS_COPY_MIME):
            paths = self._dropped_paths(mime)
            if paths:
                return PasteGhost.for_files(paths)
            image = mime.imageData() if mime.hasImage() else None
            if isinstance(image, QImage) and not image.isNull():
                return PasteGhost.for_image(image)
            return None
        return CanvasScene.copied_ghost()

    # ── Placing a paste by pointing ──────────────────────────────────
    #
    # For pasting without a keyboard: the copy hangs under the pen (or mouse)
    # as a see-through ghost, and the next tap puts one down there. One tap,
    # one copy — the tap after that is ink again.

    def start_paste_placement(self) -> bool:
        ghost = self._clipboard_ghost()
        if ghost is None:
            return False
        self.start_placement(ghost, self._paste)
        self.paste_placement_changed.emit(True)
        return True

    def start_placement(
        self, ghost: PasteGhost, drop: Callable[[Any], None]
    ) -> None:
        """Hang *ghost* under the pointer; the next tap calls *drop* with where.

        That is the point to centre it on, or the rect to fill for a ghost
        that stretches.
        """
        # What is about to be put down takes over from whatever was selected:
        # the old selection still wearing handles reads as the thing to place.
        self._scene.clearSelection()
        self.refresh_selection_overlay()
        self._placing = ghost
        self._place_drop = drop
        self._place_from = None
        self._ghost_rect = QRectF()
        self._move_ghost()

    def cancel_paste_placement(self) -> None:
        if self._placing is None:
            return
        self._placing = None
        self._place_drop = None
        self._place_from = None
        self._place_touch_start = None
        self._ghost_guides = []
        self.viewport().update(self._ghost_footprint(self._ghost_rect))
        self.paste_placement_changed.emit(False)

    def is_placing_paste(self) -> bool:
        return self._placing is not None

    def _move_ghost(self) -> None:
        """Re-centre the ghost on the pointer, or mid-view with none over us."""
        if self._placing is None:
            return
        viewport = self.viewport()
        centre = (
            QPointF(self._last_cursor_view_pos)
            if self._pointer_over_canvas and self._last_cursor_view_pos is not None
            else QPointF(viewport.rect().center())
        )
        to_view = self.viewportTransform()
        old = self._ghost_rect
        if self._place_from is not None:
            rect = self._stretched_rect(centre, QApplication.keyboardModifiers())
            self._ghost_rect = to_view.mapRect(rect)
            self._ghost_guides = []
        else:
            zoom = math.hypot(self.transform().m11(), self.transform().m12())
            at, guides = self._placement_at(centre)
            self._ghost_rect = self._placing.view_rect(to_view.map(at), zoom)
            self._ghost_guides = [to_view.map(line) for line in guides]
        for rect in (old, self._ghost_rect):
            if not rect.isNull():
                viewport.update(self._ghost_footprint(rect))

    # Close enough to the title's axis (or just under it) to be meant there.
    _PLACE_SNAP_PX = 18.0

    def _placement_at(self, view_pos: QPointF) -> tuple[QPointF, list[QLineF]]:
        """Where a placement aimed at *view_pos* lands, and the guides saying why."""
        zoom = math.hypot(self.transform().m11(), self.transform().m12()) or 1.0
        return self._scene.placement_snap(
            self._scene_pos(view_pos),
            self._placing.size,
            self._PLACE_SNAP_PX / zoom,
        )

    def _ghost_footprint(self, rect: QRectF) -> QRect:
        # The guides overshoot the card by the snap reach.
        margin = int(self._PLACE_SNAP_PX) + 4
        return rect.toAlignedRect().adjusted(-margin, -margin, margin, margin)

    def _press_placed(self, view_pos: QPointF) -> None:
        if self._placing is not None and self._placing.stretches:
            self._place_from = QPointF(view_pos)
            self._move_ghost()
        else:
            self._drop_placed_paste(view_pos)

    def _stretched_rect(
        self, view_pos: QPointF, modifiers: Qt.KeyboardModifier
    ) -> QRectF:
        """The scene rect a press at ``_place_from``, now at *view_pos*, gives."""
        ghost = self._placing
        start = view_pos if self._place_from is None else self._place_from
        if (view_pos - start).manhattanLength() <= self._PLACE_TAP_SLOP:
            ghost.reset_size()
            at, _ = self._placement_at(start)
            half = QPointF(ghost.size.width() / 2, ghost.size.height() / 2)
            return QRectF(at - half, ghost.size)
        return ghost.stretch(
            self._scene_pos(start),
            self._scene_pos(view_pos),
            bool(modifiers & Qt.KeyboardModifier.ShiftModifier),
        )

    def _drop_placed_paste(
        self,
        view_pos: QPointF,
        modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
    ) -> None:
        drop = self._place_drop
        if self._placing is None or drop is None:
            return
        if self._placing.stretches:
            where = self._stretched_rect(view_pos, modifiers)
        else:
            where, _ = self._placement_at(view_pos)
        self.cancel_paste_placement()
        drop(where)
        self.refresh_selection_overlay()

    def _track_placing_tap(self, event: QTouchEvent) -> None:
        """A finger has no hover: a tap is both the aim and the drop."""
        all_points = event.points()
        if event.type() == QEvent.Type.TouchBegin and len(all_points) == 1:
            self._place_touch_start = all_points[0].position()
            return
        start = self._place_touch_start
        if start is None:
            return
        if len(all_points) != 1:
            self._place_touch_start = None  # a pinch or pan, not a tap
            return
        at = all_points[0].position()
        if (at - start).manhattanLength() > self._PLACE_TAP_SLOP:
            self._place_touch_start = None
        elif event.type() == QEvent.Type.TouchEnd:
            self._place_touch_start = None
            self._drop_placed_paste(at)

    _PLACE_TAP_SLOP = 14.0

    def _paste(self, at: QPointF | None = None) -> None:
        """The canvas's own copy, unless a file or image was copied since.

        Whatever is pasted lands centred on *at*: by default under the pointer,
        or mid-view if it is away.
        """
        if at is None:
            viewport = self.viewport()
            local = viewport.mapFromGlobal(QCursor.pos())
            if not viewport.rect().contains(local):
                local = viewport.rect().center()
            at = self._scene_pos(QPointF(local))
        clipboard = QApplication.clipboard()
        mime = clipboard.mimeData() if clipboard is not None else None
        if mime is not None and not mime.hasFormat(CANVAS_COPY_MIME):
            paths = self._dropped_paths(mime)
            if paths:
                self.files_dropped.emit(paths, self._cascaded(at))
                return
            image = mime.imageData() if mime.hasImage() else None
            if isinstance(image, QImage) and not image.isNull():
                self.image_pasted.emit(image, self._cascaded(at))
                return
        self._scene.paste_copied_items(self._cascaded(at))

    # ── Zoom (scroll wheel) ──────────────────────────────────────────

    def _begin_zoom_preview(self) -> None:
        """Arm (or extend) the cheap-blit window around an interactive zoom.

        Must run *before* the transform changes: grab() captures one last true
        frame, and every paint until the settle fires is a rescale of those
        pixels.
        """
        if self._zoom_preview is None:
            self._zoom_preview = self.viewport().grab()
            self._zoom_preview_transform = QTransform(self.viewportTransform())
        self._zoom_settle.start()

    def _end_zoom_preview(self) -> None:
        """Interrupt any blit stand-in — the next paint must render live."""
        if self._zoom_preview is None:
            return
        self._zoom_settle.stop()
        self._zoom_preview = None
        self._zoom_preview_transform = None
        self.viewport().update()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        t0 = time.perf_counter() if paint_stats.ENABLED else 0.0
        if self._paint_zoom_preview():
            branch = "paint.blit"
        elif self._paint_from_buffer():
            branch = "paint.buffer"
        else:
            super().paintEvent(event)
            branch = "paint.live"
        if paint_stats.ENABLED:
            r = event.rect()
            paint_stats.record(branch, (time.perf_counter() - t0) * 1000.0)
            paint_stats.count("exposed_px", r.width() * r.height())

    def _paint_from_buffer(self) -> bool:
        """Blit the whole viewport from the render buffer, foreground drawn live."""
        buffer = self._render_buffer
        viewport = self.viewport()
        if buffer is None or viewport is None or self._live_render_required():
            return False
        painter = QPainter(viewport)
        try:
            if not buffer.paint(painter):
                return False
            # The buffer deliberately holds no foreground: the pen ring and the
            # ruler would otherwise be baked in at the position they had when it
            # was rendered and smear across the pan.
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setTransform(self.viewportTransform())
            self.drawForeground(
                painter, self.mapToScene(viewport.rect()).boundingRect()
            )
        finally:
            painter.end()
        return True

    def _paint_zoom_preview(self) -> bool:
        pm = self._zoom_preview
        captured = self._zoom_preview_transform
        if pm is None or captured is None:
            return False
        inverted, ok = captured.inverted()
        if not ok:
            return False
        # Map capture-time viewport coords to now: v = VT_now(VT_then⁻¹(v₀)).
        blit_transform = inverted * self.viewportTransform()
        p = QPainter(self.viewport())
        # Fill only what the rescaled frame won't cover; shrunk 1px so the fill
        # tucks under the frame's edge instead of leaving a stale ring.
        size = pm.deviceIndependentSize()
        covered = (
            blit_transform.mapRect(QRectF(0.0, 0.0, size.width(), size.height()))
            .toAlignedRect()
            .adjusted(1, 1, -1, -1)
        )
        uncovered = QRegion(self.viewport().rect()).subtracted(QRegion(covered))
        if not uncovered.isEmpty():
            p.setClipRegion(uncovered)
            p.fillRect(self.viewport().rect(), self._scene.surround_color())
            p.setClipping(False)
        p.setRenderHint(
            QPainter.RenderHint.SmoothPixmapTransform, _SMOOTH_ZOOM_PREVIEW
        )
        p.setTransform(blit_transform)
        p.drawPixmap(0, 0, pm)
        p.end()
        return True

    def set_navigation_guard(self, guard: Callable[[], bool] | None) -> None:
        """Install the host's answer to "is a card open right now?".

        While it says yes the canvas is a still backdrop: the wheel, a touchpad
        pinch and fingers all leave it where it is. See
        :meth:`_wheel_is_spoken_for` for why.
        """
        self._navigation_guard = guard

    def _navigation_held(self) -> bool:
        return self._navigation_guard is not None and self._navigation_guard()

    def _wheel_is_spoken_for(self, event: QWheelEvent) -> bool:
        """True when this wheel belongs to something other than the page.

        Over an open panel it is the panel's. The panels — search, history,
        trash, shortcuts, settings, presentation — are children of the viewport,
        so a list of theirs with nothing left to scroll ignores the wheel and Qt
        walks it up to us.

        Anywhere else it is nobody's, as long as a card an outside click would
        dismiss is open. Scrolling is a reflex, and the cards are glass: they
        hold one blurred snapshot of the canvas rather than reading it live, so
        panning the page slides it out from under a blur that stays put, and
        repaints the whole view to do it — the most expensive thing the app
        does, in service of a flick nobody meant as navigation. The cards that
        want the canvas to keep moving underneath them (the presentation
        authoring panel, the in-run toolbar) are left out of the host's list.
        """
        # childAt skips hidden and click-through children, so an overlay that is
        # merely painted over the canvas does not block anything.
        if self.viewport().childAt(event.position().toPoint()) is not None:
            return True
        return self._navigation_held()

    def eventFilter(self, a0, a1):  # noqa: N802 (Qt override)
        if (
            a1 is not None
            and a1.type() == QEvent.Type.Wheel
            and a0 is self.viewport()
            and isinstance(a1, QWheelEvent)
            and self._wheel_is_spoken_for(a1)
        ):
            a1.accept()
            return True
        return super().eventFilter(a0, a1)

    def wheelEvent(self, event: QWheelEvent | None) -> None:
        if event is None:
            return
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            if delta == 0:
                event.accept()
                return
            self._zoom_by_stops(delta > 0, event.position())
            event.accept()
            return

        # High-resolution trackpad scroll carries an exact pixelDelta. Pan by it
        # directly (same path as touch panning). QGraphicsView's default wheel
        # handling ignores pixelDelta and scrolls by the coarse angleDelta —
        # several lines per event — which at the trackpad's high event rate reads
        # as chunky jumping/tearing.
        pixel = event.pixelDelta()
        if not pixel.isNull():
            self._pan_by_view_delta(QPointF(pixel))
            event.accept()
            return

        super().wheelEvent(event)

    def event(self, event: QEvent | None) -> bool:
        if event is None:
            return False

        try:
            evt_type = event.type()
        except RecursionError:
            return super().event(event)

        if evt_type in (
            QEvent.Type.FocusOut,
            QEvent.Type.WindowDeactivate,
            QEvent.Type.TabletLeaveProximity,
        ):
            self._clear_tablet_activity_state()
            self._reset_touch_state()
            self._end_ruler_drag()
            self._pointer_left_canvas()

        if isinstance(event, QNativeGestureEvent):
            if event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
                if (
                    self._should_suppress_touch_for_tablet_activity()
                    or self._touch_active
                    or self._navigation_held()
                ):
                    event.accept()
                    return True
                # Not position(): Qt hands a touchpad gesture to the widget under
                # the pointer without mapping it there, so in a pane that does
                # not start at the window's corner the zoom anchored off to one
                # side of the fingers.
                anchor_view_pos = self.viewport().mapFromGlobal(event.globalPosition())
                self._apply_zoom_factor(1.0 + event.value(), anchor_view_pos)
                self._apply_tool_cursor(anchor_view_pos.toPoint())
                event.accept()
                return True
            # Two-finger panning is delivered as high-resolution wheel events
            # (handled in wheelEvent). The same motion ALSO emits Pan/Rotate
            # native gestures; if they reach QGraphicsView they trigger a second,
            # competing scroll that fights the wheel pan and makes it tear/jump.
            # Swallow every non-zoom native gesture so the wheel is the sole pan.
            event.accept()
            return True
        return super().event(event)

    def _apply_zoom_factor(
        self, factor: float, anchor_view_pos: QPointF | None = None
    ) -> None:
        if factor <= 0:
            return
        step = self._clamp_zoom_step(factor)
        if step is None:
            return
        self._begin_zoom_preview()
        self._zoom_anchored(self._zoom_factor * step, anchor_view_pos)

    def _clamp_zoom_step(self, factor: float) -> float | None:
        if factor <= 0:
            return None
        return max(self._MIN_TOUCH_PINCH_STEP, min(factor, self._MAX_TOUCH_PINCH_STEP))

    # ── Keyboard (Space for pan) ─────────────────────────────────────

    def _focused_item_is_active_text_editor(self) -> bool:
        focus_item = self._scene.focusItem()
        if isinstance(focus_item, TextBoxItem):
            return focus_item.is_editing()
        if isinstance(focus_item, PageHeaderItem):
            return focus_item.is_editing()
        return False

    def keyPressEvent(self, event: QKeyEvent | None) -> None:  # noqa: C901
        if event is None:
            return
        if self._focused_item_is_active_text_editor():
            if self._space_held:
                self._space_held = False
                self._apply_tool_cursor()
            super().keyPressEvent(event)
            return
        if event.key() == Qt.Key.Key_Escape and self._placing is not None:
            self.cancel_paste_placement()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and not event.isAutoRepeat():
            self._scene.finalize_active_text_item(clear_selection=True)
            # clearSelection only unsets the items' flag; the handles the user
            # is actually looking at live on the tool's overlay, which has to be
            # told or Escape leaves the selection visibly intact.
            if isinstance(self._tool, SelectTool):
                self._tool._sync_overlay()
                self._tool.settle_gesture()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = True
            self._set_viewport_cursor(Qt.CursorShape.OpenHandCursor)
            self._scene.set_ruler_handle_state(hovered=False, active=False)
            self._scene.set_ruler_rotation_handle_state(hovered=False, active=False)
            self._hovering_ruler_handle = False
            self._hovering_ruler_rotation_handle = False
            event.accept()
            return

        if event.matches(QKeySequence.StandardKey.Copy):
            pdf_text = (
                self._tool.selected_pdf_text()
                if isinstance(self._tool, SelectTool)
                else ""
            )
            if pdf_text:
                self._scene.copy_text_to_clipboard(pdf_text)
            else:
                self._scene.copy_selected_items()
            event.accept()
            return

        if event.matches(QKeySequence.StandardKey.Paste):
            self._paste()
            self.refresh_selection_overlay()
            event.accept()
            return

        if event.key() in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
            if self._scene.selectedItems():
                self._scene.delete_selected_items()
                if isinstance(self._tool, SelectTool):
                    self._tool._sync_overlay()
                event.accept()
                return

        if event.key() in (
            Qt.Key.Key_Up,
            Qt.Key.Key_Down,
            Qt.Key.Key_Left,
            Qt.Key.Key_Right,
        ):
            selected = self._scene.selectedItems()
            if selected:
                dx = 0.0
                dy = 0.0
                step = (
                    10.0
                    if event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                    else 1.0
                )
                if event.key() == Qt.Key.Key_Up:
                    dy = -step
                elif event.key() == Qt.Key.Key_Down:
                    dy = step
                elif event.key() == Qt.Key.Key_Left:
                    dx = -step
                elif event.key() == Qt.Key.Key_Right:
                    dx = step

                moved_any = False
                for item in selected:
                    if isinstance(item, StrokeItem):
                        item.translate_by(dx, dy)
                        moved_any = True
                    elif isinstance(item, TextBoxItem):
                        item.setPos(item.pos() + QPointF(dx, dy))
                        item.sync_to_model()
                        moved_any = True
                    elif isinstance(item, MediaGraphicsItem):
                        item.setPos(item.pos() + QPointF(dx, dy))
                        item.sync_to_model()
                        moved_any = True

                if moved_any:
                    self._scene.clamp_selection_items_to_page_bounds(selected)
                    if isinstance(self._tool, SelectTool):
                        self._tool._sync_overlay()
                event.accept()
                return

        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent | None) -> None:
        if event is None:
            return
        if self._focused_item_is_active_text_editor():
            if self._space_held and event.key() == Qt.Key.Key_Space:
                self._space_held = False
                self._apply_tool_cursor()
            super().keyReleaseEvent(event)
            return
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = False
            self._apply_tool_cursor()
            self._update_ruler_handle_hover(None)
            event.accept()
        else:
            super().keyReleaseEvent(event)

    def hideEvent(self, event) -> None:
        # Hidden under a tool page or a closing pane, the canvas owns no pointer;
        # the pen may not move again for a while to say so.
        self._pointer_left_canvas()
        super().hideEvent(event)

    def leaveEvent(self, event) -> None:
        self._pointer_left_canvas()
        self._scene.set_ruler_handle_state(hovered=False)
        self._scene.set_ruler_rotation_handle_state(hovered=False)
        self._hovering_ruler_handle = False
        self._hovering_ruler_rotation_handle = False
        super().leaveEvent(event)
