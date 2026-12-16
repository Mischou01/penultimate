"""Record what the desktop writes when a selection is moved or scaled, for the
phone's lasso (android/format/.../model/Arrange.kt).

``spec/fixtures/selection_edits.json`` holds one page built here (ink, text
boxes, a card with ink and text on it, a turned card with ink on it) and, per
case, what was selected, the drag, and the page the desktop's own selection
overlay leaves behind. The drag runs through ``SelectionOverlayItem`` in an
offscreen scene, so the rules are the desktop's: what rides along with a card,
how a shift is put into a card's coordinates, what a scale does to a lone box
or card and what it leaves alone in a group.

    .venv/bin/python spec/make_selection_golden.py
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.device import set_this_device  # noqa: E402

# Pages record the device that edited them: never the machine that ran this.
set_this_device({"kind": "laptop", "name": "Spec laptop"})

OUT = Path(__file__).resolve().parent / "fixtures" / "selection_edits.json"

NOW = 1764300000.25  # what a moved box or card is stamped with


def _page():
    from src.model.media_item import MediaItem
    from src.model.page import Page
    from src.model.stroke import Point, Stroke
    from src.model.text_box import TextBox

    def stroke(uid, pts, parent=None):
        return Stroke(uid=uid, color="#1f5fa8", base_width=2.5, created_at=1764000000.0,
                      points=[Point(x, y, 0.8, i * 0.01) for i, (x, y) in enumerate(pts)],
                      parent_uid=parent)

    page = Page(uid="5e1ec7ed0001", title="Lasso", created_at=1764000000.0, modified_at=1764000000.0)
    card = MediaItem(uid="ca7d00000001", kind="image", x=300.25, y=400.5, width=240.0, height=180.0,
                     created_at=1764000000.0, modified_at=1764000000.0)
    turned = MediaItem(uid="ca7d00000002", kind="image", x=700.0, y=120.0, width=200.0, height=150.0,
                       rotation=30.0, created_at=1764000000.0, modified_at=1764000000.0)
    page.media_items = [card, turned]
    page.strokes = [
        stroke("a00000000001", [(100.1, 200.2), (130.7, 215.3), (160.05, 190.9)]),
        stroke("b00000000002", [(90.0, 260.0), (150.5, 262.25)]),
        stroke("c00000000003", [(20.5, 30.25), (60.0, 70.125), (90.75, 40.0)], parent=card.uid),
        stroke("d00000000004", [(10.0, 10.0), (50.0, 30.0)], parent=turned.uid),
    ]
    page.text_boxes = [
        TextBox(uid="7e0000000001", x=120.5, y=320.25, width=180.0, height=40.0, html="<p>free</p>",
                auto_width=False, created_at=1764000000.0, modified_at=1764000000.0),
        TextBox(uid="7e0000000002", x=30.0, y=110.5, width=120.0, height=30.0, html="<p>on the card</p>", auto_width=False,
                parent_uid=card.uid, created_at=1764000000.0, modified_at=1764000000.0),
    ]
    return page


CASES = [
    {"name": "ink, a free box and a card with what is on it", "select": ["a00000000001", "7e0000000001", "ca7d00000001"],
     "move": [37.5, -12.25]},
    {"name": "ink and a box on a card, without the card", "select": ["c00000000003", "7e0000000002"],
     "move": [10.1, 20.3]},
    {"name": "ink on a turned card", "select": ["d00000000004"], "move": [15.0, 5.0]},
    {"name": "a group grown from a corner", "select": ["a00000000001", "b00000000002", "7e0000000001"],
     "scale": ["se", 1.5]},
    {"name": "a lone card shrunk", "select": ["ca7d00000001"], "scale": ["se", 0.8]},
    {"name": "a lone box widened", "select": ["7e0000000001"], "scale": ["e", 1.25]},
]


def build() -> dict:
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtWidgets import QApplication

    from src.core import note_font
    from src.core.canvas_scene import CanvasScene
    from src.core.tools import SelectionOverlayItem

    app = QApplication.instance() or QApplication([])
    # The boxes name no font, and their height is part of what is recorded: the
    # app's own face, not whichever one the machine that runs this has.
    note_font.register()
    font = app.font()
    font.setFamily("Adwaita Sans")
    app.setFont(font)
    real_time = time.time
    time.time = lambda: NOW
    try:
        before = _page().to_dict()
        out = []
        # Kept until the end: a scene collected mid-loop takes items Python still holds with it.
        alive = []
        for case in CASES:
            page = _page()
            scene = CanvasScene()
            scene.load_page(page)
            by_uid = {m.uid: m for m in [*page.strokes, *page.text_boxes, *page.media_items]}
            kinds = {**{s.uid: "stroke" for s in page.strokes}, **{t.uid: "text" for t in page.text_boxes},
                     **{m.uid: "media" for m in page.media_items}}
            items = [scene.item_for(kinds[u], by_uid[u]) for u in case["select"]]
            for item in items:
                item.setSelected(True)
            overlay = SelectionOverlayItem()
            scene.addItem(overlay)
            alive.append((scene, overlay, items))
            overlay.set_targets(items)
            record = dict(case)
            if "move" in case:
                start = overlay.mapToScene(overlay._bounds.center())
                assert overlay.start_interaction(start), case["name"]
                overlay.update_interaction(start + QPointF(*case["move"]), Qt.KeyboardModifier.NoModifier)
            else:
                mode, factor = case["scale"]
                handle = overlay.mapToScene(overlay._handles[mode].center())
                assert overlay.start_interaction(handle), case["name"]
                pivot = overlay._scene_pivot
                overlay.update_interaction(
                    QPointF(pivot.x() + (handle.x() - pivot.x()) * factor, pivot.y() + (handle.y() - pivot.y()) * factor),
                    Qt.KeyboardModifier.NoModifier,
                )
                record["pivot"] = [pivot.x(), pivot.y()]
                record["factor"] = overlay._current_scale[0]
            overlay.end_interaction()
            scene.sync_text_items_to_model()
            record["after"] = page.to_dict()
            out.append(record)
        # As read back from the file: tuples become lists.
        return json.loads(json.dumps({"now": NOW, "before": before, "cases": out}))
    finally:
        time.time = real_time


def main() -> None:
    OUT.write_text(json.dumps(build(), indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
