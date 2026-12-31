"""Where a feature is, as a small drawing of the window.

For the features that are about the window rather than the page: the part that
matters is in the accent colour, the rest is an outline. All of them are drawn
in one 480 × 300 space.
"""

from __future__ import annotations

import math
from collections.abc import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen

from .gesture_demo import Colours, _font, _ink_pen, _keycap, _menu, _tip, _with_alpha

W, H = 480.0, 300.0
_WINDOW = QRectF(0, 0, W, H)


class _Pen:
    """The strokes every picture is made of."""

    def __init__(self, p: QPainter, c: Colours) -> None:
        self.p, self.c = p, c

    def box(self, rect: QRectF, lit: bool = False, radius: float = 10, fill: float = -1) -> None:
        colour = self.c.accent if lit else self.c.ink
        self.p.setPen(QPen(_with_alpha(colour, 0.9 if lit else 0.16), 1.6 if lit else 1.2))
        if fill < 0:
            fill = 0.14 if lit else 0.0
        self.p.setBrush(self.c.paper if fill == 0 else _over(self.c.paper, colour, fill))
        self.p.drawRoundedRect(rect, radius, radius)

    def lines(self, x: float, y: float, width: float, count: int, lit: int = -1, step: float = 16) -> None:
        self.p.setPen(Qt.PenStyle.NoPen)
        for i in range(count):
            colour = _with_alpha(self.c.accent, 0.75) if i == lit else _with_alpha(self.c.ink, 0.16)
            self.p.setBrush(colour)
            part = (1.0, 0.82, 0.93, 0.6)[i % 4]
            self.p.drawRoundedRect(QRectF(x, y + i * step, width * part, 6), 3, 3)

    def words(self, rect: QRectF, text: str, size: float = 13, bold: bool = False,
              lit: bool = False, align=Qt.AlignmentFlag.AlignCenter) -> None:
        self.p.setFont(_font(size, bold))
        self.p.setPen(self.c.accent if lit else self.c.ink)
        self.p.drawText(rect, align | Qt.AlignmentFlag.AlignVCenter, text)

    def dot(self, x: float, y: float, r: float, lit: bool = False) -> None:
        self.p.setPen(Qt.PenStyle.NoPen)
        self.p.setBrush(self.c.accent if lit else _over(self.c.paper, self.c.ink, 0.22))
        self.p.drawEllipse(QPointF(x, y), r, r)

    def line(self, *points: tuple[float, float], lit: bool = False, width: float = 2.2) -> None:
        self.p.setPen(_ink_pen(self.c.accent if lit else _with_alpha(self.c.ink, 0.3), width))
        self.p.setBrush(Qt.BrushStyle.NoBrush)
        self.p.drawPolyline([QPointF(*point) for point in points])

    def arrow(self, a: tuple[float, float], b: tuple[float, float]) -> None:
        self.line(a, b, lit=True)
        angle = math.atan2(b[1] - a[1], b[0] - a[0])
        for turn in (2.6, -2.6):
            self.line((b[0] + 9 * math.cos(angle + turn), b[1] + 9 * math.sin(angle + turn)), b, lit=True)

    def menu(self, rect: QRectF, rows: list[str], active: int) -> None:
        _menu(self.p, rect, rows, active, self.c, 1.0)

    def pointer(self, x: float, y: float) -> None:
        _tip(self.p, QPointF(x, y), self.c.accent, 0.4)

    # Parts of the window
    def window(self, sidebar: bool = False, lit_sidebar: bool = False, page: bool = True) -> None:
        self.box(_WINDOW, radius=14, fill=0.03)
        if page:
            self.box(QRectF(150 if sidebar else 90, 58, 300, 242), radius=2)
            self.lines(170 if sidebar else 112, 84, 220, 5)
        if sidebar:
            self.box(QRectF(12, 12, 120, 276), lit_sidebar)
        self.toolbar()

    def toolbar(self, lit: int = -1) -> None:
        self.box(QRectF(150, 12, 260, 32), radius=12)
        for i in range(7):
            self.dot(172 + i * 36, 28, 6.5, i == lit)

    def tree(self, lit: int = -1) -> None:
        for i in range(6):
            nested = i not in (0, 3)
            self.p.setPen(Qt.PenStyle.NoPen)
            self.p.setBrush(self.c.accent if i == lit else _over(self.c.paper, self.c.ink, 0.25 if nested else 0.45))
            self.p.drawRoundedRect(QRectF(40 if nested else 26, 34 + i * 26, 74 if nested else 60, 7), 3.5, 3.5)


def _over(paper: QColor, colour: QColor, amount: float) -> QColor:
    return QColor(*(round(a + (b - a) * amount) for a, b in zip(
        (paper.red(), paper.green(), paper.blue()), (colour.red(), colour.green(), colour.blue()))))


def _pen_buttons(d: _Pen) -> None:
    d.p.save()
    d.p.translate(200, 150)
    d.p.rotate(-38)
    d.box(QRectF(-150, -15, 280, 30), radius=13)
    d.box(QRectF(-104, -8, 62, 16), True, 8, 0.7)
    d.line((-150, -9), (-182, 0), (-150, 9))
    d.p.restore()
    d.menu(QRectF(300, 96, 150, 116), ["Eraser", "Select", "Highlighter", "Laser"], 1)


def _tool_order(d: _Pen) -> None:
    d.window()
    d.box(QRectF(40, 96, 400, 70), radius=22)
    for i, x in enumerate((80, 144, 208, 336, 400)):
        d.dot(x, 131, 14)
    d.box(QRectF(246, 78, 52, 52), True, 16, 0.25)
    d.dot(272, 104, 14, True)
    d.arrow((288, 184), (208, 184))
    d.pointer(284, 118)


def _sidebar(d: _Pen) -> None:
    d.window(sidebar=True, lit_sidebar=True)
    d.tree(1)


def _nest(d: _Pen) -> None:
    d.window(sidebar=True)
    d.tree()
    d.box(QRectF(20, 102, 104, 24), True, 8)
    d.box(QRectF(52, 176, 104, 26), True, 8, 0.35)
    d.arrow((104, 170), (84, 132))


def _palette(d: _Pen) -> None:
    d.window()
    d.box(QRectF(110, 66, 260, 176), True, 14, 0.06)
    d.words(QRectF(128, 72, 230, 34), "split", 15, align=Qt.AlignmentFlag.AlignLeft)
    d.line((111, 108), (369, 108), width=1.2)
    d.box(QRectF(118, 116, 244, 32), True, 7)
    d.words(QRectF(130, 116, 224, 32), "Split the canvas in two", align=Qt.AlignmentFlag.AlignLeft)
    d.lines(132, 176, 190, 3, step=20)


def _split(d: _Pen) -> None:
    d.box(_WINDOW, radius=14, fill=0.03)
    d.box(QRectF(14, 56, 220, 230), radius=6)
    d.box(QRectF(246, 56, 220, 230), True, 6, 0.06)
    d.lines(34, 84, 170, 6)
    d.lines(266, 84, 170, 9)
    d.toolbar()


def _files(d: _Pen) -> None:
    d.window(page=False)
    d.box(QRectF(90, 58, 300, 242), radius=2)
    d.lines(112, 140, 150, 6)
    d.words(QRectF(112, 66, 200, 26), "Lecture 1", 18, True, align=Qt.AlignmentFlag.AlignLeft)
    d.box(QRectF(112, 98, 34, 20), True, 10, 0.4)
    d.box(QRectF(286, 58, 180, 200), True, 14, 0.05)
    for i, name in enumerate(("slides.pdf", "diagram.png", "Reading list")):
        d.box(QRectF(300, 78 + i * 54, 30, 34), radius=6, fill=0.12)
        d.words(QRectF(340, 78 + i * 54, 120, 34), name, 13, align=Qt.AlignmentFlag.AlignLeft)


def _graph(d: _Pen) -> None:
    d.box(_WINDOW, radius=14, fill=0.03)
    nodes = [(240, 150, 17), (130, 90, 11), (150, 220, 12), (330, 80, 12), (370, 190, 14), (270, 250, 9), (70, 160, 8)]
    for a, b in ((0, 1), (0, 2), (0, 3), (0, 4), (4, 5), (1, 6), (3, 4)):
        d.line(nodes[a][:2], nodes[b][:2], width=1.8)
    for i, node in enumerate(nodes):
        d.dot(*node, i == 0)


def _right_click(row: str, others: list[str]) -> Callable[[_Pen], None]:
    def draw(d: _Pen) -> None:
        d.window(sidebar=True)
        d.tree(1)
        rows = [*others, row]
        d.menu(QRectF(92, 70, 210, 8 + 28 * len(rows)), rows, len(rows) - 1)
        d.pointer(84, 63)
    return draw


def _templates(d: _Pen) -> None:
    d.window(sidebar=True)
    d.tree()
    d.box(QRectF(24, 252, 72, 26), radius=9)
    d.words(QRectF(24, 252, 72, 26), "+ Page", 12)
    d.box(QRectF(98, 252, 24, 26), True, 9, 0.4)
    d.line((105, 268), (110, 262), (115, 268), lit=True)
    d.menu(QRectF(98, 122, 190, 120), ["Plain page", "Meeting notes", "Lecture", "All Templates…"], 1)


def _start(lit_todos: bool) -> Callable[[_Pen], None]:
    def draw(d: _Pen) -> None:
        d.box(_WINDOW, radius=14, fill=0.03)
        d.box(QRectF(24, 60, 140, 200), not lit_todos)
        d.lines(40, 80, 108, 4)
        d.box(QRectF(176, 60, 140, 200))
        for i in range(4):
            d.box(QRectF(190, 78 + i * 44, 112, 34), radius=7, fill=0.06)
        d.box(QRectF(328, 60, 130, 200), lit_todos)
        for i in range(4):
            d.box(QRectF(342, 80 + i * 30, 14, 14), lit_todos and i == 0, 4, 0.7 if lit_todos and i == 0 else -1)
            d.lines(364, 84 + i * 30, 76, 1)
        d.words(QRectF(24, 18, 300, 30), "Today", 18, True, align=Qt.AlignmentFlag.AlignLeft)
    return draw


def _search(d: _Pen) -> None:
    d.window()
    d.box(QRectF(100, 60, 280, 40), True, 14, 0.06)
    d.words(QRectF(118, 60, 220, 40), "vapour", 15, align=Qt.AlignmentFlag.AlignLeft)
    d.box(QRectF(100, 108, 280, 148), radius=14)
    for i, name in enumerate(("The water cycle", "slides.pdf", "Lecture 1")):
        d.words(QRectF(118, 114 + i * 46, 240, 24), name, 13, i == 0, align=Qt.AlignmentFlag.AlignLeft)
        d.lines(118, 138 + i * 46, 200, 1)


def _frames(d: _Pen) -> None:
    d.window(page=False)
    d.lines(40, 92, 90, 4)
    d.lines(180, 180, 90, 4)
    d.box(QRectF(28, 74, 126, 88), True, 4, 0.05)
    d.box(QRectF(166, 164, 126, 88), True, 4, 0.05)
    d.words(QRectF(32, 78, 18, 18), "1", 12, True, True)
    d.words(QRectF(170, 168, 18, 18), "2", 12, True, True)
    d.box(QRectF(330, 58, 136, 228), radius=14)
    for i in range(3):
        d.box(QRectF(346, 76 + i * 62, 104, 50), radius=6, fill=0.1)


def _present(d: _Pen) -> None:
    d.box(_WINDOW, True, 14, 0.05)
    d.lines(90, 90, 300, 5, step=28)
    for i in range(4):
        d.dot(210 + i * 20, 272, 4.5, i == 0)


def _rehearse(d: _Pen) -> None:
    _present(d)
    d.box(QRectF(330, 20, 130, 44), True, 14, 0.3)
    d.words(QRectF(330, 20, 130, 44), "1:24 / 2:00", 15, True)


def _second(d: _Pen) -> None:
    d.box(QRectF(0, 50, 220, 160), True, 8, 0.05)
    d.lines(34, 86, 150, 5, step=20)
    d.words(QRectF(0, 220, 220, 26), "Audience")
    d.box(QRectF(250, 50, 230, 160), radius=8)
    d.lines(266, 76, 96, 4, step=20)
    d.box(QRectF(380, 58, 92, 144), radius=8, fill=0.06)
    d.words(QRectF(380, 62, 92, 26), "12:40", 14, True)
    d.box(QRectF(390, 92, 72, 40), radius=4, fill=0.12)
    d.lines(390, 146, 70, 3)
    d.words(QRectF(250, 220, 230, 26), "You")


def _sync(d: _Pen) -> None:
    d.box(QRectF(30, 90, 170, 110), radius=10)
    d.lines(52, 116, 120, 4)
    d.box(QRectF(16, 204, 198, 10), radius=5, fill=0.2)
    d.box(QRectF(360, 70, 84, 160), radius=14)
    d.lines(374, 98, 56, 6)
    d.arrow((226, 134), (338, 134))
    d.arrow((338, 164), (226, 164))


def _export(d: _Pen) -> None:
    d.box(QRectF(50, 60, 140, 186), radius=4)
    d.lines(70, 90, 100, 8)
    d.arrow((206, 152), (266, 152))
    for i, name in enumerate(("PDF", "PNG", "SVG", "Web page")):
        d.box(QRectF(290, 60 + i * 48, 130, 38), i == 0)
        d.words(QRectF(290, 60 + i * 48, 130, 38), name, 14, True)


def _import(d: _Pen) -> None:
    for i, name in enumerate(("Xournal++", "Another notebook")):
        d.box(QRectF(20, 84 + i * 66, 160, 50), True)
        d.words(QRectF(20, 84 + i * 66, 160, 50), name, 14, True)
    d.arrow((196, 142), (258, 142))
    d.box(QRectF(280, 30, 170, 240))
    for i in range(6):
        nested = i not in (0, 3)
        d.lines(320 if nested else 300, 60 + i * 32, 110, 1)


def _plotter(d: _Pen) -> None:
    d.box(_WINDOW, radius=14, fill=0.03)
    d.line((40, 160), (440, 160), width=1.4)
    d.line((240, 30), (240, 280), width=1.4)
    d.line(*[(x, 160 - 80 * math.sin((x - 240) / 42)) for x in range(44, 440, 4)], lit=True, width=3)
    d.words(QRectF(280, 30, 180, 30), "y = sin x", 17, True, True)


def _studio(d: _Pen) -> None:
    d.window()
    d.box(QRectF(290, 58, 176, 228), True, 14, 0.05)
    for i, name in enumerate(("Summarize", "Explain", "Flashcards", "Quiz")):
        d.box(QRectF(306, 78 + i * 48, 144, 36), radius=10, fill=0.06)
        d.words(QRectF(306, 78 + i * 48, 144, 36), name, 14)


def _year(d: _Pen) -> None:
    d.box(QRectF(130, 0, 220, 300), True, 18, 0.1)
    for i, tall in enumerate((38, 60, 30, 74, 52, 96, 66, 44, 82, 58, 110, 70)):
        d.box(QRectF(152 + i * 15, 236 - tall, 9, tall), radius=4, fill=0.0 if i != 10 else 0.9, lit=i == 10)
    d.words(QRectF(130, 34, 220, 44), "Your year in ink", 17, True)


_PICTURES: dict[str, Callable[[_Pen], None]] = {
    "pen_buttons": _pen_buttons, "tool_order": _tool_order,
    "sidebar": _sidebar, "nest_sections": _nest, "command_palette": _palette,
    "split_view": _split, "files_links": _files, "graph_view": _graph,
    "page_history": _right_click("Page History…", ["Rename", "Duplicate Page", "Move to"]),
    "publish": _right_click("Publish to Web…", ["Page History…", "Print or Export…"]),
    "templates": _templates, "start_page": _start(False), "todos": _start(True),
    "search": _search, "frames": _frames, "present": _present, "rehearse": _rehearse,
    "second_screen": _second, "sync": _sync, "export": _export, "import": _import,
    "plotter": _plotter, "ai_studio": _studio, "year_in_ink": _year,
}


def pictured() -> set[str]:
    return set(_PICTURES)


def paint(p: QPainter, uid: str, rect: QRectF, colours: Colours, key: str = "") -> None:
    """*uid*'s picture fitted into *rect*, over the key that opens it."""
    draw = _PICTURES.get(uid)
    if draw is None:
        return
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    total = H + (62 if key else 0)
    scale = min(rect.width() / W, rect.height() / total)
    p.translate(rect.center())
    p.scale(scale, scale)
    p.translate(-W / 2, -total / 2)
    clip = QPainterPath()
    clip.addRoundedRect(_WINDOW.adjusted(-2, -2, 2, 2), 14, 14)
    p.save()
    p.setClipPath(clip)
    draw(_Pen(p, colours))
    p.restore()
    if key:
        p.setFont(_font(14, bold=True))
        # "Ctrl++" is Ctrl and the plus key.
        parts = [part or "+" for part in key.replace("++", "+\0").split("+")]
        parts = ["+" if part == "\0" else part for part in parts]
        widths = [max(36.0, p.fontMetrics().horizontalAdvance(part) + 22) for part in parts]
        x = (W - sum(widths) - 8 * (len(parts) - 1)) / 2
        for part, width in zip(parts, widths):
            _keycap(p, QRectF(x, H + 24, width, 34), part, 0.0, colours)
            x += width + 8
    p.restore()
