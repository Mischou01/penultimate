"""Frame editing: the canvas tool that runs while the presentation panel is open.

Drag empty canvas to create a frame, drag a frame to move it, drag a handle to
resize. Frames snap to the screen's aspect ratio (hold Shift for free-form) so
each one fills the projector exactly — a deck, not a Prezi swoop.

Like :class:`SelectTool`, this hit-tests by hand rather than using item flags:
:class:`~..core.canvas_view.CanvasView` routes presses straight to the active
tool, so frame items never see mouse events themselves.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QCursor

from .frame_item import FrameItem
from .tools import CanvasTool, KeyboardModifiers, ToolType

if TYPE_CHECKING:
    from .canvas_scene import CanvasScene

# A frame smaller than roughly a quarter-viewport cannot fill the screen under
# the presentation zoom cap, so creation and resizing both stop here.
MIN_FRAME_SIZE = 200.0
_HANDLE_TOLERANCE_PX = 10.0
# Below this drag distance a press reads as a click, not a new frame.
_CREATE_THRESHOLD_PX = 12.0

_RESIZE_CURSORS = {
    "nw": Qt.CursorShape.SizeFDiagCursor,
    "se": Qt.CursorShape.SizeFDiagCursor,
    "ne": Qt.CursorShape.SizeBDiagCursor,
    "sw": Qt.CursorShape.SizeBDiagCursor,
    "n": Qt.CursorShape.SizeVerCursor,
    "s": Qt.CursorShape.SizeVerCursor,
    "e": Qt.CursorShape.SizeHorCursor,
    "w": Qt.CursorShape.SizeHorCursor,
}


class FrameTool(CanvasTool):
    """Create, move and resize frames. Reports every change to *on_changed*."""

    tool_type = ToolType.FRAME

    def __init__(
        self,
        scene: CanvasScene,
        *,
        aspect: float,
        on_changed: Callable[[], None],
        on_create: Callable[[QRectF], object],
        on_select: Callable[[object | None], None],
    ) -> None:
        super().__init__(scene)
        self._aspect = aspect if aspect > 1e-6 else 16 / 9
        self._on_changed = on_changed
        self._on_create = on_create
        self._on_select = on_select

        self._mode: str | None = None  # "create" | "move" | "resize"
        self._item: FrameItem | None = None
        self._handle: str | None = None
        self._anchor = QPointF()  # drag origin, or the pinned corner on resize
        self._grab_offset = QPointF()
        self._cursor: Qt.CursorShape = Qt.CursorShape.CrossCursor

    # ── lookup ───────────────────────────────────────────────────────
    def _frames(self) -> list[FrameItem]:
        return [i for i in self.scene.items() if isinstance(i, FrameItem)]

    def _tolerance(self) -> float:
        return _HANDLE_TOLERANCE_PX / self._current_view_scale()

    def _hit(self, pos: QPointF) -> tuple[FrameItem | None, str | None]:
        """The frame under *pos* and, if any, the handle being touched.

        Topmost first, so overlapping frames pick the one drawn on top.
        """
        items = sorted(self._frames(), key=lambda i: i.zValue(), reverse=True)
        tolerance = self._tolerance()
        for item in items:  # handles win over bodies, on every frame
            handle = item.handle_at(pos, tolerance)
            if handle is not None:
                return item, handle
        for item in items:
            if item.scene_rect().contains(pos):
                return item, None
        return None, None

    # ── geometry ─────────────────────────────────────────────────────
    def _snapped_rect(self, anchor: QPointF, corner: QPointF, free: bool) -> QRectF:
        """A rect from *anchor* to *corner*, forced to the screen aspect unless
        *free*. The larger axis wins, so the frame tracks the drag."""
        dx = corner.x() - anchor.x()
        dy = corner.y() - anchor.y()
        if not free:
            width, height = abs(dx), abs(dy)
            if width / self._aspect >= height:
                height = width / self._aspect
            else:
                width = height * self._aspect
            dx = width if dx >= 0 else -width
            dy = height if dy >= 0 else -height
        return QRectF(anchor, anchor + QPointF(dx, dy)).normalized()

    def _resized_rect(self, pos: QPointF, free: bool) -> QRectF:
        """Resize by dragging *self._handle* toward *pos*.

        Corner handles keep the opposite corner pinned and re-snap the aspect;
        edge handles are always free-form — snapping them would drag the two
        sides the user is not touching.
        """
        item = self._item
        assert item is not None and self._handle is not None
        rect = QRectF(item.scene_rect())
        handle = self._handle

        if handle in ("nw", "ne", "se", "sw"):
            return self._snapped_rect(self._anchor, pos, free)

        if handle == "n":
            rect.setTop(min(pos.y(), rect.bottom() - MIN_FRAME_SIZE))
        elif handle == "s":
            rect.setBottom(max(pos.y(), rect.top() + MIN_FRAME_SIZE))
        elif handle == "w":
            rect.setLeft(min(pos.x(), rect.right() - MIN_FRAME_SIZE))
        elif handle == "e":
            rect.setRight(max(pos.x(), rect.left() + MIN_FRAME_SIZE))
        return rect.normalized()

    @staticmethod
    def _is_free(modifiers: KeyboardModifiers) -> bool:
        return bool(modifiers & Qt.KeyboardModifier.ShiftModifier)

    # ── input ────────────────────────────────────────────────────────
    def on_press(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        item, handle = self._hit(pos)

        if item is not None and handle is not None:
            self._mode, self._item, self._handle = "resize", item, handle
            rect = item.scene_rect()
            # Pin the corner opposite the one being dragged.
            self._anchor = {
                "nw": rect.bottomRight(),
                "ne": rect.bottomLeft(),
                "se": rect.topLeft(),
                "sw": rect.topRight(),
            }.get(handle, rect.topLeft())
            return

        if item is not None:
            self._mode, self._item, self._handle = "move", item, None
            self._grab_offset = pos - item.scene_rect().topLeft()
            self._on_select(item.frame)
            return

        # Empty canvas: start a new frame, and deselect until it exists.
        self._mode, self._item, self._handle = "create", None, None
        self._anchor = pos
        self._on_select(None)

    def on_move(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        free = self._is_free(modifiers)

        if self._mode == "create":
            rect = self._snapped_rect(self._anchor, pos, free)
            if self._item is None:
                if rect.width() < _CREATE_THRESHOLD_PX / self._current_view_scale():
                    return
                created = self._on_create(rect)
                if not isinstance(created, FrameItem):
                    return
                self._item = created
                self._on_select(created.frame)
            self._item.set_rect(rect)
            self._on_changed()
            return

        if self._mode == "move" and self._item is not None:
            rect = self._item.scene_rect()
            rect.moveTopLeft(pos - self._grab_offset)
            self._item.set_rect(rect)
            self._on_changed()
            return

        if self._mode == "resize" and self._item is not None:
            self._item.set_rect(self._resized_rect(pos, free))
            self._on_changed()
            return

        self._update_hover_cursor(pos)

    def on_release(
        self, pos: QPointF, pressure: float, modifiers: KeyboardModifiers
    ) -> None:
        item = self._item
        if item is not None:
            if self._mode in ("create", "resize"):
                self._enforce_minimum(item)
            self._on_changed()

        self._mode = None
        self._item = None
        self._handle = None
        self._update_hover_cursor(pos)

    def _enforce_minimum(self, item: FrameItem) -> None:
        """Grow a too-small frame, once, on release.

        Clamping live would fight a drag that starts small and grows, and the
        frame grows *away from the pinned corner* so the one the user is not
        dragging stays where they put it.
        """
        rect = item.scene_rect()
        if rect.width() >= MIN_FRAME_SIZE and rect.height() >= MIN_FRAME_SIZE:
            return
        width = max(rect.width(), MIN_FRAME_SIZE)
        height = max(rect.height(), MIN_FRAME_SIZE)
        if self._mode == "create":  # keep the snapped shape
            width = max(width, height * self._aspect)
            height = width / self._aspect
        x = rect.left() if self._anchor.x() <= rect.left() else rect.right() - width
        y = rect.top() if self._anchor.y() <= rect.top() else rect.bottom() - height
        item.set_rect(QRectF(x, y, width, height))

    def _update_hover_cursor(self, pos: QPointF) -> None:
        item, handle = self._hit(pos)
        if handle is not None:
            cursor = _RESIZE_CURSORS.get(handle, Qt.CursorShape.SizeAllCursor)
        elif item is not None:
            cursor = Qt.CursorShape.SizeAllCursor
        else:
            cursor = Qt.CursorShape.CrossCursor
        self._cursor = cursor

    def get_cursor(self) -> QCursor | Qt.CursorShape | None:
        return self._cursor
