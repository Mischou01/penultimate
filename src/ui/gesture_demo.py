"""Short animations of a gesture, for Show me and Try it, and for the Guide's
pictures. They are painted on a card above the page: nothing is added to the
note.

Each one shows what the app really does, step by step: where a button is in
the toolbar, which menu a right-click opens, which key finishes the job.
Every demo is drawn in one 300 × 150 space scaled to wherever it lands, with
``t`` running from 0 to 1 over the demo; :data:`HOLD` is the finished gesture.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import NamedTuple

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from ..core import motion
from ..core.glass_popup import paint_glass, radius_for
from ..core.island import paint_shadow
from ..core.theme import SANS, Theme, build
from .guide_content import FIRST_STEPS, feature

W, H = 300.0, 150.0
HOLD = 0.8
HIGHLIGHTER = QColor("#ffdd00")  # the highlighter's default colour
FILL_ALPHA = 70 / 255  # how a filled shape is tinted (StrokeItem.FILL_ALPHA)


@dataclass(frozen=True)
class Demo:
    kind: str
    text: str = ""  # what is typed, or the keys pressed
    result: str = ""  # what it turns into

    @property
    def duration_ms(self) -> int:
        return 1500 if self.kind == "keys" else 3000


_DEMOS = {
    "write": Demo("write"),
    "shape_snap": Demo("shape"),
    "partial_eraser": Demo("erase"),
    "fill": Demo("fill"),
    "pdf_highlight": Demo("highlight"),
    "equations": Demo("equation", "\\frac"),
    "calculations": Demo("calc", "12 × 4 =", " 48"),
    "table_numbers": Demo("table", "0 10 20", "30 40"),
    "spellcheck": Demo("spell", "recieve", "receive"),
}
_CHORD = re.compile(r"^(?:(?:Ctrl|Alt|Shift)\+)*(?:F\d{1,2}|[A-Z\\])$")
# Their key is the palette, not the feature.
_KEY_IS_ELSEWHERE = frozenset({"import", "year_in_ink"})


def demo_for(uid: str) -> Demo | None:
    if uid in _DEMOS:
        return _DEMOS[uid]
    found = feature(uid)
    key = found.key if found else next((s.key for s in FIRST_STEPS if s.uid == uid), "")
    if uid not in _KEY_IS_ELSEWHERE and _CHORD.match(key):
        return Demo("keys", key)
    return None


def title_for(uid: str) -> str:
    found = feature(uid)
    if found is not None:
        return found.title
    return next((s.title for s in FIRST_STEPS if s.uid == uid), "")


def envelope(t: float) -> float:
    """Opacity over a run: in quickly, out at the end."""
    return max(0.0, min(1.0, t / 0.05, (1.0 - t) / 0.1))


class Colours(NamedTuple):
    ink: QColor
    accent: QColor
    chip: QColor  # a key cap's face
    paper: QColor  # what a menu is made of


# ── Pieces ───────────────────────────────────────────────────────────


def _span(t: float, a: float, b: float) -> float:
    return max(0.0, min(1.0, (t - a) / (b - a)))


def _ease(x: float) -> float:
    return 4 * x**3 if x < 0.5 else 1 - (-2 * x + 2) ** 3 / 2


def _lerp(a: QPointF, b: QPointF, f: float) -> QPointF:
    return a + (b - a) * f


def _with_alpha(colour: QColor, alpha: float) -> QColor:
    c = QColor(colour)
    c.setAlphaF(c.alphaF() * max(0.0, min(1.0, alpha)))
    return c


def _ink_pen(ink: QColor, width: float = 3.2) -> QPen:
    pen = QPen(ink, width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def _polyline(points: list[QPointF], fraction: float) -> tuple[QPainterPath, QPointF]:
    count = max(1, round(fraction * (len(points) - 1)))
    path = QPainterPath(points[0])
    for point in points[1:count + 1]:
        path.lineTo(point)
    return path, points[count]


def _tip(p: QPainter, at: QPointF, accent: QColor, press: float = 0.0) -> None:
    """The pen or pointer, with a ring going out when it presses."""
    if press:
        p.setPen(QPen(_with_alpha(accent, 1 - press), 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(at, 6 + 10 * press, 6 + 10 * press)
    p.setPen(QPen(QColor(255, 255, 255, 230), 2))
    p.setBrush(accent)
    p.drawEllipse(at, 5.0, 5.0)


def _font(size: float, bold: bool = False) -> QFont:
    font = QFont(SANS)
    font.setPixelSize(round(size))
    if bold:
        font.setWeight(QFont.Weight.DemiBold)
    return font


def _keycap(p: QPainter, rect: QRectF, label: str, down: float, c: Colours,
            alpha: float = 1.0) -> None:
    rect = rect.translated(0, 2 * down)
    p.setPen(QPen(_with_alpha(c.ink, 0.18 * alpha), 1.2))
    p.setBrush(_with_alpha(c.chip, alpha))
    p.drawRoundedRect(rect, 9, 9)
    if down:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_with_alpha(c.accent, down * alpha))
        p.drawRoundedRect(rect, 9, 9)
    p.setPen(QColor(255, 255, 255) if down > 0.5 else _with_alpha(c.ink, alpha))
    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)


def _menu(p: QPainter, rect: QRectF, rows: list[str], active: int, c: Colours,
          alpha: float) -> list[QRectF]:
    """A small menu with *active* lit, as the app's glass menus look."""
    if alpha <= 0:
        return []
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(_with_alpha(c.ink, 0.10 * alpha))
    p.drawRoundedRect(rect.translated(0, 2), 9, 9)
    p.setPen(QPen(_with_alpha(c.ink, 0.16 * alpha), 1))
    p.setBrush(_with_alpha(c.paper, alpha))
    p.drawRoundedRect(rect, 9, 9)
    p.setFont(_font(14))
    height = (rect.height() - 8) / len(rows)
    places = []
    for i, row in enumerate(rows):
        place = QRectF(rect.left() + 4, rect.top() + 4 + i * height, rect.width() - 8, height)
        places.append(place)
        if i == active:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_with_alpha(c.accent, 0.2 * alpha))
            p.drawRoundedRect(place, 6, 6)
        p.setPen(_with_alpha(c.ink, alpha))
        p.drawText(place.adjusted(10, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, row)
    return places


def _caret(p: QPainter, at: QPointF, t: float, c: Colours) -> None:
    if int(t * 9) % 2 == 0 and t < 0.9:
        p.setPen(QPen(c.accent, 2))
        p.drawLine(at, at + QPointF(0, 26))


def _typed(text: str, t: float, a: float, b: float) -> str:
    return text[:round(len(text) * _span(t, a, b))]


# ── The demos ────────────────────────────────────────────────────────


def _write(p, demo, t, c: Colours) -> None:
    loops = 6
    turn = loops * 2 * math.pi
    points = []
    for i in range(241):
        u = turn * i / 240
        x = 34 + 232 * (u - 1.5 * math.sin(u)) / turn
        y = 78 - 20 * math.cos(u) * (0.85 + 0.25 * math.sin(0.9 * u + 1)) + 5 * math.sin(0.35 * u)
        points.append(QPointF(x, y))
    drawn = _ease(_span(t, 0.04, 0.7))
    path, end = _polyline(points, drawn)
    p.setPen(_ink_pen(c.ink))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(path)
    if 0 < drawn < 1:
        _tip(p, end, c.accent)


def _rough_rect() -> list[QPointF]:
    corners = [QPointF(72, 38), QPointF(228, 34), QPointF(232, 114), QPointF(68, 118), QPointF(74, 42)]
    points = []
    for a, b in zip(corners, corners[1:]):
        for i in range(30):
            points.append(_lerp(a, b, i / 30))
    points.append(corners[-1])
    return [pt + QPointF(1.8 * math.sin(i * 0.23), 1.8 * math.cos(i * 0.19)) for i, pt in enumerate(points)]


def _shape(p, demo, t, c: Colours) -> None:
    """Draw, keep the pen still while the ring fills, and the box comes clean."""
    points = _rough_rect()
    drawn = _ease(_span(t, 0.03, 0.42))
    snap = _span(t, 0.62, 0.72)
    path, end = _polyline(points, drawn)
    p.setBrush(Qt.BrushStyle.NoBrush)
    if snap < 1:
        p.setPen(_ink_pen(_with_alpha(c.ink, 1 - snap)))
        p.drawPath(path)
    if snap > 0:
        p.setPen(_ink_pen(_with_alpha(c.ink, snap)))
        p.drawRect(QRectF(70, 36, 160, 80))
    hold = _span(t, 0.44, 0.62)
    if 0 < hold and snap < 1:
        ring = QPen(_with_alpha(c.accent, 1 - snap), 2.6)
        ring.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(ring)
        p.drawArc(QRectF(end.x() - 12, end.y() - 12, 24, 24), 90 * 16, -round(360 * 16 * hold))
    if 0 < drawn and snap < 1:
        _tip(p, end, _with_alpha(c.accent, 1 - snap))


def _wave() -> list[QPointF]:
    return [QPointF(40 + 2.2 * i, 78 + 14 * math.sin(i * 0.09)) for i in range(101)]


def _erase(p, demo, t, c: Colours) -> None:
    """The partial eraser takes only the part of the stroke it passes over."""
    move = _ease(_span(t, 0.12, 0.6))
    centre = QPointF(150, 18 + 118 * move)
    gone = _span(t, 0.36, 0.46)
    stroke = QPainterPath(_wave()[0])
    for point in _wave()[1:]:
        stroke.lineTo(point)
    outside = QPainterPath()
    outside.addRect(QRectF(0, 0, W, H))
    inside = QPainterPath()
    inside.addRect(QRectF(136, 0, 28, H))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.save()
    p.setClipPath(outside.subtracted(inside))
    p.setPen(_ink_pen(c.ink))
    p.drawPath(stroke)
    p.setClipPath(inside)
    p.setPen(_ink_pen(_with_alpha(c.ink, 1 - gone)))
    p.drawPath(stroke)
    p.restore()
    if 0 < move < 1:
        p.setPen(QPen(_with_alpha(c.ink, 0.45), 1.4))
        p.setBrush(_with_alpha(c.paper, 0.9))
        p.drawEllipse(centre, 13.0, 13.0)


def _fill_button(p: QPainter, rect: QRectF, on: float, c: Colours, alpha: float) -> None:
    """The toolbar's Fill button: a square with a tinted inside, and its arrow."""
    if on:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_with_alpha(c.accent, 0.22 * on * alpha))
        p.drawRoundedRect(rect, 8, 8)
    square = QRectF(rect.left() + 9, rect.center().y() - 8, 16, 16)
    p.setPen(QPen(_with_alpha(c.ink, alpha), 1.6))
    p.setBrush(_with_alpha(c.accent, 0.45 * alpha))
    p.drawRoundedRect(square, 3, 3)
    _chevron(p, QPointF(rect.right() - 10, rect.center().y()), c, alpha)


def _chevron(p: QPainter, at: QPointF, c: Colours, alpha: float) -> None:
    p.setPen(_ink_pen(_with_alpha(c.ink, 0.6 * alpha), 1.4))
    p.drawPolyline([at + QPointF(-3.5, -1.5), at + QPointF(0, 2), at + QPointF(3.5, -1.5)])


def _fill(p, demo, t, c: Colours) -> None:
    """Select a closed shape: the Fill button turns up in the toolbar, after
    the colour, and pressing it tints the inside in the shape's own colour."""
    bar = QRectF(84, 6, 132, 36)
    swatch = QRectF(bar.left() + 6, bar.top() + 4, 56, 28)
    button = QRectF(bar.left() + 68, bar.top() + 4, 56, 28)
    p.setPen(QPen(_with_alpha(c.ink, 0.14), 1))
    p.setBrush(_with_alpha(c.paper, 0.95))
    p.drawRoundedRect(bar, 12, 12)
    p.setPen(QPen(_with_alpha(c.ink, 0.25), 1))
    p.setBrush(c.ink)
    p.drawRoundedRect(QRectF(swatch.left() + 9, swatch.center().y() - 9, 18, 18), 5, 5)
    _chevron(p, QPointF(swatch.right() - 12, swatch.center().y()), c, 1.0)

    centre, radius = QPointF(150, 96), 38.0
    points = [centre + QPointF(radius * math.sin(a), -radius * math.cos(a))
              for a in (2 * math.pi * i / 120 for i in range(121))]
    drawn = _ease(_span(t, 0.03, 0.26))
    path, end = _polyline(points, drawn)
    filled = _span(t, 0.62, 0.7)
    if filled:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_with_alpha(c.ink, FILL_ALPHA * filled))
        p.drawEllipse(centre, radius, radius)
    p.setPen(_ink_pen(c.ink))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(path)

    chosen = _span(t, 0.36, 0.42)
    if chosen:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_with_alpha(c.accent, 0.08 * chosen))
        box = QRectF(centre.x() - radius - 8, centre.y() - radius - 8, 2 * radius + 16, 2 * radius + 16)
        p.drawRect(box)
        pen = QPen(_with_alpha(c.accent, chosen), 2.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        arm = 10.0
        for corner, dx, dy in ((box.topLeft(), 1, 1), (box.topRight(), -1, 1),
                               (box.bottomLeft(), 1, -1), (box.bottomRight(), -1, -1)):
            p.drawLine(corner, corner + QPointF(arm * dx, 0))
            p.drawLine(corner, corner + QPointF(0, arm * dy))
        _fill_button(p, button, _span(t, 0.58, 0.62), c, chosen)

    if 0 < drawn < 1:
        _tip(p, end, c.accent)
    elif 0.28 <= t < 0.7:
        # Tap the shape with the select tool, then over to Fill and press it.
        on_shape = centre + QPointF(radius * 0.7, -radius * 0.7)
        travel = _ease(_span(t, 0.44, 0.56))
        at = _lerp(on_shape, QPointF(button.left() + 17, button.center().y()), travel)
        press = _span(t, 0.32, 0.4) if t < 0.44 else _span(t, 0.57, 0.66)
        _tip(p, at, c.accent, press)


def _highlight(p, demo, t, c: Colours) -> None:
    """A highlighter stroke on a PDF's text lands on the words, not the pen's path."""
    sweep = _ease(_span(t, 0.12, 0.6))
    if sweep:
        band = QRectF(48, 64, 200 * sweep, 22)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_with_alpha(HIGHLIGHTER, 0.5))
        p.drawRoundedRect(band, 4, 4)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(_with_alpha(c.ink, 0.35))
    for y, width in ((40, 196), (71, 200), (102, 150)):
        for x, w in ((52, width * 0.34), (52 + width * 0.38, width * 0.62)):
            p.drawRoundedRect(QRectF(x, y, w, 8), 4, 4)
    if 0 < sweep < 1:
        _tip(p, QPointF(48 + 200 * sweep, 75 + 4 * math.sin(sweep * 9)), c.accent)


def _equation(p, demo, t, c: Colours) -> None:
    """\\ starts an equation, a list of commands follows the typing, and
    Space builds the one typed."""
    p.setFont(_font(26))
    metrics = p.fontMetrics()
    left, baseline = 86.0, 50.0
    shown = _typed(demo.text, t, 0.05, 0.34)
    built = _span(t, 0.56, 0.64)
    p.setPen(_with_alpha(c.ink, 1 - built))
    p.drawText(QPointF(left, baseline), shown)
    listed = (_span(t, 0.12, 0.16) - _span(t, 0.5, 0.54)) * (len(shown) >= 2)
    rows = ["\\frac", "\\forall"] if len(shown) < 4 else ["\\frac"]
    _menu(p, QRectF(left, baseline + 10, 104, 8 + 26 * len(rows)), rows, 0, c, listed)
    p.setFont(_font(13, bold=True))
    space = _span(t, 0.44, 0.48) - _span(t, 0.56, 0.6)
    _keycap(p, QRectF(206, 104, 64, 26), "Space", space, c, _span(t, 0.38, 0.44) * (1 - built))
    if built:
        p.setPen(QPen(_with_alpha(c.ink, built), 2.2))
        p.drawLine(QPointF(128, 75), QPointF(172, 75))
        p.setPen(QPen(_with_alpha(c.ink, 0.4 * built), 1.4, Qt.PenStyle.DashLine))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(137, 40, 26, 28), 4, 4)
        p.drawRoundedRect(QRectF(137, 82, 26, 28), 4, 4)
    p.setFont(_font(26))
    at = QPointF(150, 42) if built > 0.5 else QPointF(left + metrics.horizontalAdvance(shown) + 2, baseline - 22)
    _caret(p, at, t, c)


def _calc(p, demo, t, c: Colours) -> None:
    """End a sum with = and its answer waits in grey; Tab writes it in."""
    p.setFont(_font(26))
    metrics = p.fontMetrics()
    left = (W - metrics.horizontalAdvance(demo.text + demo.result)) / 2
    baseline = 70.0
    shown = _typed(demo.text, t, 0.05, 0.42)
    p.setPen(c.ink)
    p.drawText(QPointF(left, baseline), shown)
    ghost = _span(t, 0.46, 0.52)
    taken = _span(t, 0.66, 0.7)
    if ghost:
        p.setPen(_with_alpha(c.ink, ghost * (0.35 + 0.65 * taken)))
        p.drawText(QPointF(left + metrics.horizontalAdvance(demo.text), baseline), demo.result)
        p.setFont(_font(13, bold=True))
        down = _span(t, 0.58, 0.62) - _span(t, 0.7, 0.74)
        _keycap(p, QRectF(125, 96, 50, 26), "Tab", down, c, ghost)
    end = demo.text + demo.result if taken else shown
    p.setFont(_font(26))
    _caret(p, QPointF(left + metrics.horizontalAdvance(end) + 2, baseline - 22), t, c)


def _table(p, demo, t, c: Colours) -> None:
    """Three numbers in a table row, and the rest of the run is suggested."""
    typed, ghost = demo.text.split(), demo.result.split()
    cells = typed + ghost
    width, top, height = 50.0, 36.0, 40.0
    left = (W - width * len(cells)) / 2
    p.setPen(QPen(_with_alpha(c.ink, 0.35), 1.2))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRect(QRectF(left, top, width * len(cells), height))
    for i in range(1, len(cells)):
        p.drawLine(QPointF(left + width * i, top), QPointF(left + width * i, top + height))
    p.setFont(_font(20))
    count = len(typed) * _span(t, 0.05, 0.42)
    shown = _span(t, 0.46, 0.52)
    taken = _span(t, 0.66, 0.7)
    for i, text in enumerate(cells):
        cell = QRectF(left + width * i, top, width, height)
        if i < len(typed):
            if i < count:
                p.setPen(c.ink)
                p.drawText(cell, Qt.AlignmentFlag.AlignCenter, text[:max(1, round((count - i) * len(text)))])
        elif shown:
            p.setPen(_with_alpha(c.ink, shown * (0.35 + 0.65 * taken)))
            p.drawText(cell, Qt.AlignmentFlag.AlignCenter, text)
    p.setFont(_font(13, bold=True))
    down = _span(t, 0.58, 0.62) - _span(t, 0.7, 0.74)
    _keycap(p, QRectF(125, 98, 50, 26), "Tab", down, c, shown)
    index = min(len(typed) - 1, int(count)) if not taken else len(cells) - 1
    p.setFont(_font(20))
    caret = QPointF(left + width * index + width / 2 + p.fontMetrics().horizontalAdvance(cells[index]) / 2 + 2, top + 8)
    if int(t * 9) % 2 == 0 and t < 0.9:
        p.setPen(QPen(c.accent, 2))
        p.drawLine(caret, caret + QPointF(0, 24))


def _spell(p, demo, t, c: Colours) -> None:
    """A word not in the dictionary is underlined; right-click it for the fix."""
    p.setFont(_font(26))
    metrics = p.fontMetrics()
    left, baseline = 96.0, 52.0
    fixed = _span(t, 0.68, 0.72)
    word = demo.result if fixed else _typed(demo.text, t, 0.05, 0.32)
    p.setPen(c.ink)
    p.drawText(QPointF(left, baseline), word)
    marked = _span(t, 0.36, 0.42) * (1 - fixed)
    if marked:
        squiggle = QPainterPath(QPointF(left, baseline + 7))
        width = metrics.horizontalAdvance(demo.text)
        for i in range(1, int(width / 3) + 1):
            squiggle.lineTo(left + 3 * i, baseline + 7 + (2 if i % 2 else -0.5))
        p.setPen(QPen(QColor(214, 64, 52, round(230 * marked)), 1.6))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(squiggle)
    if t < 0.36:
        _caret(p, QPointF(left + metrics.horizontalAdvance(word) + 2, baseline - 22), t, c)
    menu_alpha = _span(t, 0.5, 0.54) * (1 - _span(t, 0.66, 0.7))
    places = _menu(p, QRectF(left + 20, baseline + 14, 150, 66), [demo.result, "Add to Dictionary"],
                   0 if t > 0.58 else -1, c, menu_alpha)
    if 0.42 <= t < 0.72:
        on_word = QPointF(left + 40, baseline - 8)
        target = places[0].center() if places else on_word
        travel = _ease(_span(t, 0.56, 0.62))
        at = _lerp(on_word, target, travel)
        press = _span(t, 0.46, 0.52) if t < 0.56 else _span(t, 0.63, 0.7)
        _tip(p, at, c.accent, press)


def _keys(p, demo, t, c: Colours) -> None:
    p.setFont(_font(20, bold=True))
    metrics = p.fontMetrics()
    parts = demo.text.split("+") if demo.text != "+" else ["+"]
    widths = [max(48.0, metrics.horizontalAdvance(part) + 28) for part in parts]
    x = (W - sum(widths) - 12 * (len(parts) - 1)) / 2
    for i, (part, width) in enumerate(zip(parts, widths)):
        down = _span(t, 0.22 + 0.07 * i, 0.27 + 0.07 * i) - _span(t, 0.62, 0.68)
        _keycap(p, QRectF(x, 50, width, 48), part, down, c)
        x += width + 12


_PAINTERS: dict[str, Callable] = {
    "write": _write, "shape": _shape, "erase": _erase, "fill": _fill,
    "highlight": _highlight, "equation": _equation, "calc": _calc,
    "table": _table, "spell": _spell, "keys": _keys,
}


def paint(p: QPainter, demo: Demo, t: float, rect: QRectF, colours: Colours) -> None:
    """Draw *demo* at *t*, fitted into *rect*."""
    scale = min(rect.width() / W, rect.height() / H)
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.translate(rect.center())
    p.scale(scale, scale)
    p.translate(-W / 2, -H / 2)
    _PAINTERS[demo.kind](p, demo, t, colours)
    p.restore()


# ── On the page ──────────────────────────────────────────────────────


class GestureDemo(QWidget):
    """A card in the middle of the page that plays one demo and goes. Mouse
    and pen pass through it, and it never takes focus."""

    PAD = 14
    CARD = QSize(340, 196)
    STILL_MS = 1800  # Motion off: the finished gesture, held this long

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        for attribute in (
            Qt.WidgetAttribute.WA_TransparentForMouseEvents,
            Qt.WidgetAttribute.WA_NoSystemBackground,
            Qt.WidgetAttribute.WA_ShowWithoutActivating,
        ):
            self.setAttribute(attribute)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.resize(self.CARD + QSize(2 * self.PAD, 2 * self.PAD))
        self._theme: Theme = build(dark=False)
        self._demo: Demo | None = None
        self._title = ""
        self._t = 0.0
        self._then: Callable[[], None] | None = None
        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.valueChanged.connect(self._on_t)
        self._anim.finished.connect(self.finish)
        self._still = QTimer(self, singleShot=True, interval=self.STILL_MS)
        self._still.timeout.connect(self.finish)
        self.hide()

    def set_theme(self, theme: Theme) -> None:
        self._theme = theme
        self.update()

    def play(self, demo: Demo, title: str, centre: QPoint,
             then: Callable[[], None] | None = None) -> None:
        self.finish()  # a demo still playing hands over its action first
        self._demo, self._title, self._then = demo, title, then
        self.move(centre - QPoint(self.width() // 2, self.height() // 2))
        self.show()
        self.raise_()
        if motion.factor() == 0:
            self._t = HOLD
            self._still.start()
        else:
            # Not scaled by the Motion setting: it is shown at the speed of the gesture.
            self._anim.setDuration(demo.duration_ms)
            self._anim.start()
        self.update()

    def is_playing(self) -> bool:
        return self.isVisible()

    def finish(self) -> None:
        self._anim.stop()
        self._still.stop()
        self.hide()
        then, self._then = self._then, None
        if then is not None:
            then()

    def _on_t(self, value) -> None:
        self._t = float(value)
        self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if self._demo is None:
            return
        rect = QRectF(self.rect()).adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(1.0 if motion.factor() == 0 else envelope(self._t))
        theme = self._theme
        paint_shadow(p, rect, 18.0, theme.dark)
        base = QPainterPath()
        corner = radius_for(18.0)
        base.addRoundedRect(rect, corner, corner)
        p.fillPath(base, QColor(theme.card))
        paint_glass(p, rect.adjusted(0.5, 0.5, -0.5, -0.5), 18.0, None, theme.card_tint(212, 205), theme.dark)
        stage = rect.adjusted(14, 10, -14, -30)
        paint(p, self._demo, self._t, stage, colours_for(theme))
        p.setFont(_font(12))
        p.setPen(QColor(theme.muted))
        p.drawText(rect.adjusted(0, 0, 0, -12), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom,
                   self._title)


def colours_for(theme: Theme) -> Colours:
    return Colours(QColor(theme.text), QColor(theme.accent), QColor(theme.chip_fill), QColor(theme.card))
