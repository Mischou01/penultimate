"""Two pages side by side, and the seam that says which one you are writing on.

A pane is a whole canvas — its own scene, its own view, its own page — so the
second one is as editable as the first. The window keeps a list of them and
treats the active one as *the* canvas (``MainWindow._scene`` and ``._view`` are
properties over this list), which is what lets every handler in the app go on
addressing one canvas while there are two on screen.

The frame exists for one reason: with two identical canvases up, the toolbar,
undo and the page menus all act on exactly one of them, and nothing else on
screen says which. A hairline of accent along the top of the active pane does,
without costing a pixel of canvas when the split is closed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QSplitter, QSplitterHandle, QVBoxLayout, QWidget

from ..core.canvas_scene import CanvasScene
from ..core.canvas_view import CanvasView

# Thick enough to read at a glance, thin enough that reserving it in both
# panes costs nothing — it is always laid out, only sometimes painted.
MARKER_H = 2

# Thick enough to read as "here", off the canvas edge so it never sits over ink.
DROP_BORDER_W = 3


class _DropGlow(QWidget):
    """The outline that says a dragged selection would land in this pane.

    A child laid over the canvas rather than a border on the frame: the frame
    paints before its children, so anything it drew would end up under the
    view. Transparent to the pointer, so the drag it is describing goes on
    reaching the canvas underneath.
    """

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self._accent = QColor("#d97757")

    def set_accent(self, accent: QColor) -> None:
        self._accent = QColor(accent)
        self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        painter = QPainter(self)
        pen = QPen(self._accent, DROP_BORDER_W)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        inset = DROP_BORDER_W / 2.0
        painter.drawRect(QRectF(self.rect()).adjusted(inset, inset, -inset, -inset))
        painter.end()


class PaneFrame(QWidget):
    """One canvas, with a strip along the top that lights when it is active."""

    def __init__(self, view: CanvasView, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("canvasPaneFrame")
        self._active = False
        self._split = False
        self._drop_target = False
        self._drop_glow: _DropGlow | None = None
        self._accent = QColor("#d97757")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, MARKER_H, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(view)

    def set_active(self, active: bool) -> None:
        if active != self._active:
            self._active = active
            self.update()

    def set_split(self, split: bool) -> None:
        """One pane is never "the active one" — nothing to choose between."""
        if split != self._split:
            self._split = split
            self.update()

    def set_accent(self, accent: QColor) -> None:
        self._accent = QColor(accent)
        self.update()

    def set_drop_target(self, target: bool) -> None:
        """Ink is being dragged over this pane and would land here if let go."""
        if target == self._drop_target:
            return
        self._drop_target = target
        if not target:
            if self._drop_glow is not None:
                self._drop_glow.hide()
            return
        if self._drop_glow is None:
            self._drop_glow = _DropGlow(self)
        self._drop_glow.set_accent(self._accent)
        self._drop_glow.setGeometry(self.rect())
        self._drop_glow.raise_()
        self._drop_glow.show()

    def resizeEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(a0)
        if self._drop_glow is not None and self._drop_glow.isVisible():
            self._drop_glow.setGeometry(self.rect())

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if not (self._split and self._active):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.fillRect(
            QRectF(0, 0, self.width(), MARKER_H), self._accent
        )
        painter.end()


class _SeamHandle(QSplitterHandle):
    """A painted line, so two white sheets side by side still read as two."""

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.splitter().seam_color)
        painter.end()


class CanvasSplit(QSplitter):
    """The splitter the panes sit in; its handle is the seam between them."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.seam_color = QColor("#8a8678")

    def set_seam_color(self, color: QColor) -> None:
        self.seam_color = QColor(color)
        for index in range(1, self.count()):
            self.handle(index).update()

    def createHandle(self) -> QSplitterHandle:  # noqa: N802 (Qt override)
        return _SeamHandle(self.orientation(), self)


@dataclass
class CanvasPane:
    """A canvas and everything autosave needs to know about it on its own.

    The save bookkeeping is per pane, not per window: with two pages open, one
    global "what we last wrote" would have each tick decide the other pane's
    page had changed and rewrite it, and one global dirty flag would rewrite
    both for an edit made in one.
    """

    scene: CanvasScene
    view: CanvasView
    frame: PaneFrame
    dirty: bool = False
    # Narrower than ``dirty``: a page can need writing without having been
    # edited — a menu, a notebook rename — and only a real edit is allowed to
    # move its modified_at. Declared here, not conjured by the page load, so a
    # pane that has not opened anything yet still answers the question.
    edited: bool = False
    saved_page_token: tuple | None = field(default=None, repr=False)


def make_pane(parent: QWidget | None = None) -> CanvasPane:
    scene = CanvasScene()
    view = CanvasView(scene)
    view.setObjectName("canvasPane")
    frame = PaneFrame(view, parent)
    frame.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
    return CanvasPane(scene=scene, view=view, frame=frame)
