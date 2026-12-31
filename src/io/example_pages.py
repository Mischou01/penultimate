"""The two pages a new notebook opens on, made of ordinary ink and text.

Basics ▸ Write and draw, and More ▸ Sums, pictures and links. The labels that
say what to try are not part of them (see core/example_tips).

Strokes and text boxes here are dated 0, which the week's count and Your year
in ink skip, and which tells them apart from what the user adds. The pages'
two dates are equal, which is a page nobody has edited.
"""

from __future__ import annotations

import html as _html
import math
import time
import uuid
from pathlib import Path

from ..core.example_tips import HEIGHT as _LABEL_H
from ..core.example_tips import Tip
from ..core.math_model import from_latex
from ..core.text_measure import laid_out_height
from ..model.figure import figure_stroke
from ..model.media_item import MediaItem
from ..model.notebook import Notebook
from ..model.page import NEW_PAGE_LAYOUT, Page
from ..model.section import Section
from ..model.stroke import Point, Stroke
from ..model.text_box import TextBox

_PICTURE = Path(__file__).parent.parent / "assets" / "example_mountains.png"
_WIDTH = 620.0
_P = (
    ' style="margin-top:0px; margin-bottom:0px; margin-left:0px;'
    ' margin-right:0px; -qt-block-indent:0; text-indent:0px;"'
)

# In the shapes' own units, from the design board.
_HELLO = (
    "24 66 40 44 50 20 44 12 34 6 30 44 28 74 32 56 42 44 50 48 56 54 46 72 58 72 72 70 84 56 "
    "82 48 76 40 66 54 70 66 76 78 92 68 102 52 112 32 114 14 106 12 98 14 94 50 100 66 106 76 "
    "118 62 126 46 134 26 134 12 126 12 118 16 116 54 122 68 130 76 138 64 146 52 158 42 168 54 "
    "162 68 154 78 142 70 148 56 154 48 168 54 180 48"
)
_SCRIBBLE = (
    "392 62 404 30 412 30 412 62 414 80 426 30 430 34 436 40 428 78 440 66 450 40 456 26 458 44 "
    "458 70 466 74 474 48 482 26 488 40 484 62 486 78 500 50 506 36"
)
_CROWN = "168 54 138 56 134 28 154 24 158 4 186 6 186 24 204 30 198 56 168 54"
_HOUSE = (
    [(20, 84), (20, 44), (62, 12), (104, 44), (104, 84)],
    [(52, 84), (52, 58), (72, 58), (72, 84)],
    [(168, 84), (168, 52)],
    [(4, 85), (254, 84)],
)


def _curve(numbers: str) -> list[tuple[float, float]]:
    """A chain of cubic curves: a start, then three points for each."""
    values = [float(n) for n in numbers.split()]
    points = list(zip(values[::2], values[1::2]))
    out = [points[0]]
    for i in range(1, len(points) - 2, 3):
        a, (b, c, d) = points[i - 1], points[i : i + 3]
        for step in range(1, 11):
            t = step / 10
            weights = ((1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t**3)
            out.append(tuple(sum(w * p[k] for w, p in zip(weights, (a, b, c, d))) for k in (0, 1)))
    return out


def _dense(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Points every few units, as a pen leaves them, so corners stay corners."""
    out = [points[0]]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        n = max(1, round(math.hypot(x1 - x0, y1 - y0) / 5))
        out += [(x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n) for i in range(1, n + 1)]
    return out


def _ink(points, dx: float, dy: float, *, color: str = "#000000", width: float = 2.6, **more) -> Stroke:
    return Stroke(
        points=[Point(x + dx, y + dy, 1.0) for x, y in points],
        color=color, base_width=width, created_at=0.0, **more,
    )


def _heading(text: str) -> str:
    return (
        f'<h3{_P[:-1]} font-size:16pt; font-weight:700;">'
        f'<span style=" font-size:16pt; font-weight:700;">{_html.escape(text)}</span></h3>'
    )


def _para(text: str, *, raw: bool = False) -> str:
    words = text if raw else _html.escape(text)
    return f'<p{_P}><span style=" font-size:12pt;">{words}</span></p>'


def _link(page: Page) -> str:
    return f'<a href="page:{page.uid}">[[{_html.escape(page.title)}]]</a>'


class _Writer:
    """Puts things on a page from the top down."""

    def __init__(self, page: Page) -> None:
        self.page = page
        self.x = page.content_anchor_x()[0] - _WIDTH / 2
        self.y = page.content_top_y()
        self.tips: list[Tip] = []

    def text(self, *html: str, gap: float = 8.0) -> TextBox:
        box = self.box("".join(html), self.x, self.y, _WIDTH)
        self.y += box.height + gap
        return box

    def box(self, html: str, x: float, y: float, width: float, **more) -> TextBox:
        box = TextBox(
            x=x, y=y, width=width, height=0.0, html=html, auto_width=False,
            created_at=0.0, modified_at=0.0, **more,
        )
        box.height = laid_out_height(box, 12.0) or 24.0 * max(1, html.count("</p>"))
        self.page.text_boxes.append(box)
        return box

    def tip(self, kind: str, *, x: float | None = None, y: float | None = None, **more) -> None:
        """A label, at the left on a line of its own unless told where."""
        self.tips.append(
            Tip(kind, self.page.uid, self.x if x is None else x, self.y if y is None else y, **more)
        )
        if y is None:
            self.y += _LABEL_H + 26.0


def _new_page(title: str, stamp: float) -> Page:
    return Page(title=title, layout=NEW_PAGE_LAYOUT, created_at=stamp, modified_at=stamp)


def _write_and_draw(page: Page, more: Page, pen: bool) -> list[Tip]:
    w = _Writer(page)
    move = (
        "Slide a finger to move around the page, and pinch to zoom."
        if pen
        else "Scroll to move around the page. Hold Ctrl and scroll to zoom."
    )
    w.text(_para(f"{move} Your work is saved as you go."), gap=20)

    w.text(_heading("Write"), _para(
        "Handwriting and typed text go anywhere on the page. It gets longer as you fill it."))
    page.strokes.append(_ink(_curve(_HELLO), w.x - 16, w.y + 4, width=3.0))
    area = (w.x + 206, w.y + 14, _WIDTH - 210, 66)
    w.y += 98
    w.tip("write", area=area)
    w.y -= 6
    top = w.y
    field = w.box("", w.x + 8, top + 5, 250, hint="Type here")
    area = (w.x, top, 270.0, 44.0)
    w.y = top + 44 + 14
    w.tip("type", area=area, ref=field.uid)

    w.text(_heading("Erase and undo"), _para(
        "The eraser removes the strokes it touches. Undo brings them back."))
    for line in _HOUSE:
        page.strokes.append(_ink(_dense(line), w.x, w.y))
    page.strokes.append(_ink(_curve(_CROWN), w.x, w.y))
    scribble = _ink(_curve(_SCRIBBLE), w.x - 60, w.y, width=3.0)
    page.strokes.append(scribble)
    w.y += 100
    w.tip("rub", ref=scribble.uid)

    held = "Hold the pen still" if pen else "Keep the button down and hold still"
    w.text(_heading("Draw clean shapes"), _para(
        f"{held} at the end of a stroke, and a rough shape turns into a clean one."))
    top, wide, tall, step = w.y + 6, 148.0, 72.0, 236.0
    for i, word in enumerate(("Read", "Take notes", "Review")):
        x = w.x + i * step
        if i < 2:
            page.strokes.append(
                figure_stroke("rectangle", x, top, wide, tall, base_width=2.6, created_at=0.0))
            start, tip_x, mid = x + wide + 8, x + step - 8, top + tall / 2
            page.strokes.append(_ink(_dense([(start, mid), (tip_x, mid)]), 0, 0))
            page.strokes.append(
                _ink(_dense([(tip_x - 11, mid - 8), (tip_x, mid), (tip_x - 11, mid + 8)]), 0, 0))
        label = w.box(_para(word).replace("<p", '<p align="center"', 1), x + 8, top, wide - 16)
        label.y = top + (tall - label.height) / 2
    area = (w.x + 2 * step, top, wide, tall)
    w.y = top + tall + 16
    w.tip("shape", area=area)

    w.text(_para(f"Pages can link to each other. Click to go on to {_link(more)}", raw=True))
    return w.tips


def _sums_pictures_links(page: Page, own: Page | None) -> list[Tip]:
    w = _Writer(page)
    w.text(_heading("Type sums and equations"), _para(
        "A calculation gets its result when it ends with =. A backslash starts an "
        "equation, such as \\sqrt or \\frac."))
    top = w.y + 6
    field = w.box("", w.x + 8, top + 5, 250, hint="12 * 4 =")
    eid = uuid.uuid4().hex[:8]
    w.box(
        _para(f'<img src="eqn:{eid}" />', raw=True), w.x + 320, top + 2, 220,
        equations={eid: from_latex(r"c=\sqrt{a^2+b^2}").to_dict()},
    )
    area = (w.x, top, 270.0, 44.0)
    w.y = top + 44 + 14
    # Under the strip that shows the formula's LaTeX while it is edited.
    w.tip("formula", x=w.x + 320, y=w.y + 14)
    w.tip("sum", area=area, ref=field.uid)
    w.y += 8

    w.text(_heading("Add pictures and PDFs"), _para(
        "Paste a picture or drop a file on the page. What you write on it moves with it."))
    picture = MediaItem(
        kind="image", x=w.x, y=w.y + 6, width=270.0, height=180.0,
        source_name="mountains.png", asset_bytes=_PICTURE.read_bytes(),
        created_at=0.0, modified_at=0.0,
    )
    page.media_items.append(picture)
    ring = [
        (152 + 27 * math.cos(a), 35 + 23 * math.sin(a))
        for a in (math.radians(-60 + 380 * i / 40) for i in range(41))
    ]
    for line in (ring, _dense([(124, 37), (76, 28)])):
        page.strokes.append(_ink(line, 0, 0, color="#b3261e", width=3.0, parent_uid=picture.uid))
    w.y += 180 + 20
    w.tip("picture", ref=picture.uid, home=(picture.x, picture.y))

    w.text(_heading("Link pages"), _para("A link leads to its page even after the page is renamed."))
    top = w.y + 4
    field = w.box("", w.x + 8, top + 5, 250, hint="Type @ here")
    area = (w.x, top, 270.0, 44.0)
    w.y = top + 44 + 14
    w.tip("link", area=area, ref=field.uid)

    w.text(_heading("Find everything else in the Guide"), _para(
        "It lists every feature and shows how each one works. F1 opens it too."))
    w.tip("guide")

    away = (
        "When you no longer need Basics and More, right-click each one in the sidebar "
        "and choose Delete Section…"
    )
    if own is None:
        w.text(_heading("When you are done here"), _para(away))
    else:
        w.text(_heading("Start your own notes"), _para(
            f"Section 1 has an empty page for you. {away}"))
        w.tip("own")
    return w.tips


def add_example_pages(
    notebook: Notebook, *, pen: bool, own: Page | None = None
) -> tuple[list[Tip], list[Section]]:
    """Put the two pages first in *notebook*. Returns their labels and sections.

    *own* is the new notebook's empty page, which the last of them lead to.
    """
    # Older than the empty page, so the Start page offers that one first.
    stamp = own.modified_at - 1.0 if own is not None else time.time()
    basics = _new_page("Write and draw", stamp)
    more = _new_page("Sums, pictures and links", stamp)
    tips = _write_and_draw(basics, more, pen) + _sums_pictures_links(more, own)
    if own is not None:
        tips.append(Tip("add", own.uid, own.content_anchor_x()[0], own.content_top_y() + 24))
    sections = [Section(title="Basics", pages=[basics]), Section(title="More", pages=[more])]
    notebook.sections[:0] = sections
    notebook.touch()
    return tips, sections
