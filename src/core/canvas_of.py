"""The canvas an item is on, typed.

Text boxes, strokes and the page header only ever live in a CanvasScene, but
canvas_scene.py imports them, so they can't import CanvasScene to check. They
ask this instead of probing the scene with getattr for each method they call.
The tools and the selection handles use it too: in the app their scene is a
CanvasScene, but tests drive them on a bare QGraphicsScene. A tool holds its
scene rather than sitting in one, so it asks ``as_canvas``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import QGraphicsItem, QGraphicsScene

if TYPE_CHECKING:
    from .canvas_scene import CanvasScene


def canvas_of(item: QGraphicsItem) -> CanvasScene | None:
    """The CanvasScene *item* is on; None when it is detached, or on a bare
    QGraphicsScene as some tests use."""
    return as_canvas(item.scene())


def as_canvas(scene: QGraphicsScene | None) -> CanvasScene | None:
    """*scene* if it is a CanvasScene, else None."""
    from .canvas_scene import CanvasScene

    return scene if isinstance(scene, CanvasScene) else None
