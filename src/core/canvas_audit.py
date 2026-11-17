"""A standing check that everything the page holds is something you can see.

Ink has gone missing from the screen while staying in the page — back after a
restart — by more than one route (a pasted card stacked over it, a deleted card
taking its annotations out of the scene). In case there are more, every edit is
followed by a look at the scene, and anything off is written to canvas.log with
the steps that led up to it.
"""

from __future__ import annotations

import sys
from datetime import datetime
from typing import TYPE_CHECKING

from PySide6.QtCore import QTimer

from . import crash_guard
from .qt_compat import parent_item

if TYPE_CHECKING:
    from .canvas_scene import CanvasScene

_DELAY_MS = 2000
_MAX_LOG_BYTES = 256 * 1024
# The index is asked per item, which costs a BSP walk each; the newest ink is
# what has been seen to vanish.
_INDEX_CHECKED = 200


def log_path():
    return crash_guard.log_path().with_name("canvas.log")


def problems(scene: CanvasScene) -> list[str]:
    from .media_item_graphics import MediaGraphicsItem
    from .stroke_item import StrokeItem
    from .text_box_item import TextBoxItem
    from .tools.selection_overlay import SelectionOverlayItem

    page = scene.current_page
    if page is None:
        return []
    live: dict[str, object] = {}
    lifting = False
    for item in scene.items():
        if isinstance(item, StrokeItem):
            live[item.stroke.uid] = item
        elif isinstance(item, TextBoxItem):
            live[item.text_box.uid] = item
        elif isinstance(item, SelectionOverlayItem) and item.lifted is not None:
            lifting = True  # a move in flight holds its items transparent

    found: list[str] = []
    kinds = (("stroke", page.strokes), ("text", page.text_boxes))
    for kind, models in kinds:
        for n, model in enumerate(models):
            item = live.get(model.uid)
            what = f"{kind} {model.uid}"
            if item is None:
                found.append(f"{what}: in the page, not in the scene")
                continue
            # items(rect) skips hidden and transparent items, so the index is
            # only asked about ones that should show.
            showing = True
            if not item.isVisible():
                found.append(f"{what}: hidden")
                showing = False
            elif item.effectiveOpacity() < 0.01:
                showing = False
                if not lifting:
                    found.append(f"{what}: transparent")
            parent = parent_item(item)
            wants = getattr(model, "parent_uid", None)
            has = parent.media_item.uid if isinstance(parent, MediaGraphicsItem) else None
            if wants != has:
                found.append(f"{what}: parent {has}, model says {wants}")
            if (
                showing
                and kind == "stroke"
                and n >= len(models) - _INDEX_CHECKED
                and item not in scene.items(item.sceneBoundingRect())
            ):
                found.append(f"{what}: missing from the scene index")
    return found


def _write(text: str) -> None:
    path = log_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > _MAX_LOG_BYTES:
            path.unlink()
        with path.open("a", encoding="utf-8") as log:
            log.write(f"\n=== {datetime.now().isoformat(timespec='seconds')} ===\n")
            log.write(text)
    except OSError:
        pass


class CanvasAudit:
    """Runs :func:`problems` a moment after the scene settles; logs what's new."""

    def __init__(self, scene: CanvasScene) -> None:
        self._scene = scene
        self._reported: set[tuple[str, str]] = set()
        self._timer = QTimer()
        self._timer.setSingleShot(True)
        self._timer.setInterval(_DELAY_MS)
        self._timer.timeout.connect(self.run)

    def schedule(self) -> None:
        self._timer.start()

    def run(self) -> None:
        scene = self._scene
        page = scene.current_page
        if page is None or not scene.views():
            return  # thumbnails and exports build scenes nobody looks at
        if any(getattr(view, "_is_drawing", False) for view in scene.views()):
            self._timer.start()  # ~30 ms on a big page: not mid-stroke
            return
        try:
            found = problems(scene)
        except RuntimeError:
            return  # an item went away mid-walk; the next edit looks again
        new = [p for p in found if (page.uid, p) not in self._reported]
        if not new:
            return
        self._reported.update((page.uid, p) for p in new)
        undos, _redos = scene.history_labels()
        text = (
            f"page {page.uid}: {len(new)} problem(s), "
            f"{len(page.strokes)} strokes / {len(page.text_boxes)} text boxes / "
            f"{len(page.media_items)} media in the page\n"
            + "".join(f"  {p}\n" for p in new[:50])
            + (f"  ... and {len(new) - 50} more\n" if len(new) > 50 else "")
            + "  last steps, newest first: "
            + (", ".join(undos[:15]) or "(none)")
            + "\n"
        )
        _write(text)
        print(f"[canvas audit] {text}", file=sys.stderr, end="")
