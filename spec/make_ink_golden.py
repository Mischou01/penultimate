"""Record what the desktop writes after ink is drawn on and erased from a
page, for the phone's write path (android/format/.../model/Ink.kt
``Stroke.create``, ``Page.withStrokes``/``stamped``, io/PageFile.kt).

``spec/fixtures/ink_edits.json`` holds, per case, a fixture page, the strokes
taken off it, the strokes added (one drawn onto a media card), the edit time,
and the exact text ``save_page`` writes for the result.

    .venv/bin/python spec/make_ink_golden.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.device import set_this_device  # noqa: E402

# Pages record the device that edited them: never the machine that ran this.
set_this_device({"kind": "laptop", "name": "Spec laptop"})

HERE = Path(__file__).resolve().parent
NOTEBOOK = HERE / "fixtures" / "notebook"
OUT = HERE / "fixtures" / "ink_edits.json"

CASES = [
    {
        "page": "Mathe/59d7882b7cec.page",
        "remove": ["acc5e5fb1f93", "1a03a8da47b8"],
        "add": [
            {
                "uid": "a1b2c3d4e5f6", "color": "#000000", "base_width": 2.5, "tool": "pen",
                "created_at": 1764150000.123456, "parent_uid": None,
                "points": [[120.5, 300.25, 1.0, 0.0], [121.75, 301.0, 0.37, 0.016], [130.0, 310.125, 0.5, 0.1]],
            },
            {
                "uid": "0f9e8d7c6b5a", "color": "#c0392b", "base_width": 4.0, "tool": "pen",
                "created_at": 1764150002.5, "parent_uid": "75d6e42a9855",
                "points": [[10.0, 20.0, 1.0, 0.0]],
            },
        ],
        "modified_at": 1764150003.75,
    },
    {
        "page": "Analysis/a8ff2d6d0365.page",
        "remove": [],
        "add": [
            {
                "uid": "123456abcdef", "color": "#1f5fa8", "base_width": 2.5, "tool": "pen",
                "created_at": 1764150100.0, "parent_uid": None,
                "points": [[0.1, 1e-05, 1.0, 0.0], [-3.5, 2.0, 0.999, 1.5]],
            },
        ],
        "modified_at": 1764150101.0,
    },
]


def build() -> dict:
    from src.model.page import Page
    from src.model.stroke import Point, Stroke

    out = []
    for case in CASES:
        page = Page.from_dict(json.loads((NOTEBOOK / case["page"]).read_text(encoding="utf-8")))
        page.strokes = [s for s in page.strokes if s.uid not in case["remove"]]
        for s in case["add"]:
            stroke = Stroke(
                uid=s["uid"], color=s["color"], base_width=s["base_width"], tool=s["tool"],
                parent_uid=s["parent_uid"], created_at=s["created_at"],
            )
            stroke.points = [Point(*p) for p in s["points"]]
            page.strokes.append(stroke)
        page.modified_at = case["modified_at"]
        out.append({
            "page": case["page"],
            "remove": case["remove"],
            "add": case["add"],
            "modified_at": case["modified_at"],
            "written": json.dumps(page.to_dict(), separators=(",", ":")),
        })
    return {"cases": out}


def main() -> None:
    OUT.write_text(json.dumps(build(), indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
