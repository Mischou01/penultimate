"""What every canvas tool shares: the CanvasTool contract, ToolType, and the
helpers more than one tool uses."""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from enum import Enum, auto
from typing import TYPE_CHECKING, Any, TypeAlias

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QGraphicsItem

from ..text_box_item import TextBoxItem

if TYPE_CHECKING:
    from PySide6.QtGui import QCursor

    from ..canvas_scene import CanvasScene


KeyboardModifiers: TypeAlias = Qt.KeyboardModifier


class ToolType(Enum):
    PEN = auto()
    HIGHLIGHTER = auto()
    ERASER = auto()
    SELECT = auto()
    TEXT = auto()
    RULER = auto()
    LASER = auto()
    FRAME = auto()  # presentation frame editing; not offered in the toolbar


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


# ─── Shared by more than one tool ────────────────────────────────────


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
