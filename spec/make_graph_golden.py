"""Record the desktop's graph view, for android/format/.../graph/.

``spec/fixtures/graph.json`` holds the dots and lines ``ui/graph_view.py`` makes
of the fixture notebook and of a few made-up pages, and where its simulation
puts a small graph from fixed starting places: as it unfolds, with a dot held,
with the tags hidden, and at rest. Where dots start out is each app's own.

    QT_QPA_PLATFORM=offscreen .venv/bin/python spec/make_graph_golden.py
"""

from __future__ import annotations

import json
import math
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

HERE = Path(__file__).resolve().parent
NOTEBOOK = HERE / "fixtures" / "notebook"
OUT = HERE / "fixtures" / "graph.json"

# uid, title, tags, links, text boxes as html.
PAGES = [
    ("p1", "Kurven", ["mathe"], [["page", "p2"], ["section", "s"], ["page", "gone"]], ["<p>siehe [[ Übung 3 ]] und [[Kurven]]</p>"]),
    ("p2", "Übung 3", [], [], ["<p>#mathe #größe_2, [[<b>Kur</b>ven]]</p>", "<p>[[nirgends]] #x² [[]] # frei</p>"]),
    ("p3", "Kurven", ["mathe", ""], [["page", "p3"]], ["<p>#a-b [[Kurven]]</p><p>[[Übung 3]] [[Übung 3]]</p>"]),
]

# kind, depth; then the lines between them by index.
NODES = [("section", 0), ("section", 1), ("section", 2), *[("page", 0)] * 7, ("tag", 0), ("tag", 0)]
EDGES = [
    (0, 1, "hierarchy"), (1, 2, "hierarchy"), (0, 3, "hierarchy"), (0, 4, "hierarchy"), (0, 5, "hierarchy"), (1, 6, "hierarchy"),
    (1, 7, "hierarchy"), (2, 8, "hierarchy"), (2, 9, "hierarchy"), (3, 8, "wikilink"), (4, 5, "wikilink"), (6, 0, "wikilink"),
    (3, 10, "tag-link"), (7, 10, "tag-link"), (9, 11, "tag-link"),
]
START = [(round(math.cos(i * 2.4) * (40 + 30 * i), 3), round(math.sin(i * 2.4) * (40 + 30 * i), 3)) for i in range(len(NODES))]


def _described(scene) -> dict:
    return {
        "nodes": sorted([n.uid, n.title, n.node_type, n.depth, n.degree, round(n.radius, 9)] for n in scene.nodes),
        "edges": sorted([e.src.uid, e.dst.uid, e.kind] for e in scene.edges),
    }


def _simulated() -> list[dict]:
    from PySide6.QtCore import QPointF

    from src.core.theme import build as build_theme_of
    from src.ui.graph_view import GraphNode, GraphScene, build_theme

    theme = build_theme(build_theme_of(dark=False))
    scene = GraphScene()
    for i, (kind, depth) in enumerate(NODES):
        node = GraphNode(str(i), str(i), kind, theme)
        node.depth = depth
        node.setPos(*START[i])
        scene.add_node(node)
    for a, b, kind in EDGES:
        scene.add_edge(scene.nodes[a], scene.nodes[b], kind)
    scene.snapshot_edges()
    scene.finalize()

    out = []

    def run(label: str, most: int) -> None:
        steps = 0
        while steps < most and scene.alpha() > 0:
            scene.step()
            steps += 1
        out.append({"after": label, "steps": steps, "at": [[round(n.pos().x(), 6), round(n.pos().y(), 6)] for n in scene.nodes]})

    run("start", 1)
    run("unfolding", 40)
    held = scene.nodes[4]
    scene.begin_drag(held)
    held.setPos(QPointF(300.0, -220.0))
    run("held", 50)
    scene.end_drag(held)
    run("let go", 20)
    scene.set_visibility(True, False, True)
    run("rest", 2000)
    return out


def build() -> dict:
    from PySide6.QtWidgets import QApplication

    from src.io.file_io import load_workspace
    from src.model.notebook import Notebook
    from src.model.page import Page
    from src.model.section import Section
    from src.ui.graph_view import GraphWindow

    _app = QApplication.instance() or QApplication([])
    window = GraphWindow()
    window.scene.set_physics_enabled(False)

    notebook = load_workspace(NOTEBOOK)
    for section in notebook.sections:
        for page in section.pages:
            page.load_content(str(NOTEBOOK))
    window.build_graph(notebook, str(NOTEBOOK))
    fixture = _described(window.scene)

    made = [
        {"uid": uid, "title": title, "tags": tags, "links": [{"kind": k, "uid": u} for k, u in links],
         "text_boxes": [{"uid": f"{uid}-{i}", "html": html} for i, html in enumerate(boxes)]}
        for uid, title, tags, links, boxes in PAGES
    ]
    section = Section(uid="s", title="Made up")
    section.pages = [Page.from_dict(p) for p in made]
    window.build_graph(Notebook(sections=[section]), "")

    return {
        "notebook": fixture,
        "pages": made,
        "made": _described(window.scene),
        "layout": {"nodes": NODES, "edges": EDGES, "start": START, "runs": _simulated()},
    }


if __name__ == "__main__":
    OUT.write_text(json.dumps(build(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}")
