"""An answer put on the page: a text box, with its maths as real equations.

The words go through the same markdown-to-html path the MCP server writes
with, so an answer inserted here and a note an assistant appended read back
alike. Each ``$…$`` becomes an equation object the editor can open — not a
picture of one — which is the point of putting it on the page at all.
"""

from __future__ import annotations

import re
import uuid

from ...mcp_server import _box_height, _paragraphs
from ...model.text_box import TextBox
from ..math_model import from_latex

_MATH = re.compile(r"\$\$(.+?)\$\$|\\\[(.+?)\\\]|\\\((.+?)\\\)|(?<![\\$\w])\$(?!\s)([^$\n]+?)(?<!\s)\$(?!\d)", re.DOTALL)
_TOKEN = "QXEQN{}Q"
_BULLET = re.compile(r"^(\s*)[-*]\s+", re.MULTILINE)


def answer_box(markdown: str, x: float, y: float, width: float = 480.0) -> TextBox:
    equations: dict[str, dict] = {}
    names: list[str] = []

    def lift(match: re.Match) -> str:
        source = next(g for g in match.groups() if g is not None).strip()
        try:
            tree = from_latex(source)
        except Exception:
            return match.group(0)
        eid = uuid.uuid4().hex[:8]
        equations[eid] = tree.to_dict()
        names.append(eid)
        token = _TOKEN.format(len(names) - 1)
        display = match.group(1) is not None or match.group(2) is not None
        return f"\n{token}\n" if display else token

    text = _MATH.sub(lift, markdown.strip())
    text = _BULLET.sub(lambda m: f"{m.group(1)}• ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    # A display equation already sits on its own line; the blank one the
    # markdown put after it would become an empty paragraph.
    text = re.sub(r"(QXEQN\d+Q)\n\n", r"\1\n", text)
    html = _paragraphs(text)
    for index, eid in enumerate(names):
        html = html.replace(_TOKEN.format(index), f'<img src="eqn:{eid}" />')
    box = TextBox(
        x=x,
        y=y,
        width=width,
        height=0.0,
        html=html,
        auto_width=False,
        equations=equations,
    )
    box.height = _box_height(box)
    return box
