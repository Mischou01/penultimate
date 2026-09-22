"""The canvas an item is on, typed.

Text boxes and the page header only ever live in a CanvasScene, but they are
built by canvas_scene.py, so they can't import CanvasScene to check. They ask
this instead of probing the scene with getattr for each method they call.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import QGraphicsItem

if TYPE_CHECKING:
    from .canvas_scene import CanvasScene


def canvas_of(item: QGraphicsItem) -> CanvasScene | None:
    """The CanvasScene *item* is on; None when it is detached, or on a bare
    QGraphicsScene as some tests use."""
    from .canvas_scene import CanvasScene

    scene = item.scene()
    return scene if isinstance(scene, CanvasScene) else None
