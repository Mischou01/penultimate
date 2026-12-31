"""One picture per command for the palette's left column.

Line art in the app's own hand — the same monoline the tool icons are drawn in
(``toolbar.tool_icon``), one stroke weight, one colour, no fills. Every glyph
draws inside a 16x16 box the caller has already translated to.

Keyed on the id the action already has in ``core/shortcuts.py`` (or the extra's
uid, or the settings category), so a row wears a picture of *what it does* — a
list for the list commands, a printer for print. A family name is the fallback,
which is what a shortcut added to the registry without a glyph of its own gets
until someone draws it one.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen

Glyph = Callable[[QPainterPath], None]


# ── shared parts ─────────────────────────────────────────────────────
def _plus(path: QPainterPath, cx: float, cy: float, arm: float = 1.9) -> None:
    path.moveTo(cx - arm, cy)
    path.lineTo(cx + arm, cy)
    path.moveTo(cx, cy - arm)
    path.lineTo(cx, cy + arm)


def _lens(path: QPainterPath, cx: float = 6.9, cy: float = 6.9, r: float = 4.5) -> None:
    """A magnifier: the glass, and the handle leaving its lower right."""
    path.addEllipse(QPointF(cx, cy), r, r)
    path.moveTo(cx + r * 0.71, cy + r * 0.71)
    path.lineTo(13.9, 13.9)


def _rows(path: QPainterPath, ys: tuple[float, ...], x0: float, x1: float) -> None:
    for y in ys:
        path.moveTo(x0, y)
        path.lineTo(x1, y)


def _dot(path: QPainterPath, cx: float, cy: float, r: float = 0.5) -> None:
    """A stroked speck — at this weight it reads as a solid dot."""
    path.addEllipse(QPointF(cx, cy), r, r)


def _sheet(path: QPainterPath, x=3.5, y=2.0, w=9.5, h=12.0, fold=4.0) -> None:
    """A page with the corner turned down."""
    path.moveTo(x + w - fold, y)
    path.lineTo(x, y)
    path.lineTo(x, y + h)
    path.lineTo(x + w, y + h)
    path.lineTo(x + w, y + fold)
    path.lineTo(x + w - fold, y)
    path.lineTo(x + w - fold, y + fold)
    path.lineTo(x + w, y + fold)


def _screen(path: QPainterPath, x=2.0, y=2.5, w=12.0, h=8.5) -> None:
    path.addRoundedRect(QRectF(x, y, w, h), 1.6, 1.6)


def _play(path: QPainterPath, x=5.4, cy=7.4, w=6.0, h=8.0) -> None:
    path.moveTo(x, cy - h / 2)
    path.lineTo(x + w, cy)
    path.lineTo(x, cy + h / 2)
    path.lineTo(x, cy - h / 2)


def _pen(path: QPainterPath) -> None:
    """A pen held at the angle the pen tool's own icon holds one."""
    path.moveTo(2.2, 13.8)
    path.lineTo(3.4, 10.2)
    path.lineTo(10.4, 3.2)
    path.lineTo(12.8, 5.6)
    path.lineTo(5.8, 12.6)
    path.lineTo(2.2, 13.8)
    path.moveTo(9.0, 4.6)  # the collar above the nib
    path.lineTo(11.4, 7.0)


def _brackets(path: QPainterPath, m: float = 2.6, arm: float = 3.6) -> None:
    """Corner brackets — the toolbar's own fullscreen mark."""
    for vx, sx in ((m, 1), (16 - m, -1)):
        for vy, sy in ((m, 1), (16 - m, -1)):
            path.moveTo(vx + sx * arm, vy)
            path.lineTo(vx, vy)
            path.lineTo(vx, vy + sy * arm)


# ── editing ──────────────────────────────────────────────────────────
def _undo(path: QPainterPath) -> None:
    """An arrow that runs back the way it came and turns down."""
    path.moveTo(3.7, 6.3)
    path.lineTo(9.2, 6.3)
    # The arc begins exactly where the line ends — arcTo draws a segment from
    # the current point to the arc's start, so anywhere else leaves a stub.
    path.arcTo(QRectF(6.0, 6.3, 6.4, 6.4), 90.0, -180.0)
    path.moveTo(6.7, 3.3)  # the head, on the end it came back to
    path.lineTo(3.7, 6.3)
    path.lineTo(6.7, 9.3)


def _redo(path: QPainterPath) -> None:
    """Undo, mirrored: the same journey the other way."""
    path.moveTo(12.3, 6.3)
    path.lineTo(6.8, 6.3)
    path.arcTo(QRectF(3.6, 6.3, 6.4, 6.4), 90.0, 180.0)
    path.moveTo(9.3, 3.3)
    path.lineTo(12.3, 6.3)
    path.lineTo(9.3, 9.3)


def _bullet_list(path: QPainterPath) -> None:
    for y in (4.4, 8.0, 11.6):
        _dot(path, 3.2, y)
        path.moveTo(6.4, y)
        path.lineTo(13.6, y)


def _numbered_list(path: QPainterPath) -> None:
    path.moveTo(2.2, 4.0)  # a 1
    path.lineTo(3.5, 3.0)
    path.lineTo(3.5, 6.8)
    path.moveTo(2.2, 10.2)  # a 2
    path.cubicTo(2.4, 8.4, 5.3, 8.6, 4.9, 10.4)
    path.cubicTo(4.7, 11.5, 2.6, 11.9, 2.2, 13.2)
    path.lineTo(5.1, 13.2)
    _rows(path, (4.9, 11.6), 7.2, 13.8)


def _checklist(path: QPainterPath) -> None:
    path.moveTo(2.4, 4.6)  # ticked
    path.lineTo(3.8, 6.0)
    path.lineTo(6.4, 2.9)
    path.addRoundedRect(QRectF(2.4, 9.0, 4.0, 4.0), 0.9, 0.9)  # and not
    _rows(path, (4.6, 11.0), 8.4, 13.6)


def _ink_as_text(path: QPainterPath) -> None:
    """Handwriting on the top line, set as type on the two below it."""
    path.moveTo(2.6, 5.0)
    path.cubicTo(4.2, 1.6, 5.6, 6.6, 7.2, 4.2)
    path.cubicTo(8.6, 2.0, 10.4, 6.4, 13.4, 3.4)
    _rows(path, (9.4, 13.0), 2.6, 13.4)


# ── file ─────────────────────────────────────────────────────────────
def _book(path: QPainterPath, x=3.6, y=2.6, w=9.0, h=10.8, spine=2.4) -> None:
    path.addRect(QRectF(x, y, w, h))
    path.moveTo(x + spine, y)
    path.lineTo(x + spine, y + h)


def _new_notebook(path: QPainterPath) -> None:
    _book(path, 2.0, 3.4, 8.2, 9.8, 2.2)
    _plus(path, 12.6, 4.4, 2.0)


def _new_page(path: QPainterPath) -> None:
    _sheet(path, 2.2, 2.2, 8.2, 10.4, 3.4)
    _plus(path, 12.4, 11.4, 2.0)


def _new_section(path: QPainterPath) -> None:
    """A folder — a section is the drawer the pages live in — and a plus."""
    path.moveTo(2.0, 12.8)
    path.lineTo(2.0, 3.6)
    path.lineTo(5.8, 3.6)
    path.lineTo(7.0, 5.6)
    path.lineTo(11.2, 5.6)
    path.lineTo(11.2, 12.8)
    path.lineTo(2.0, 12.8)
    _plus(path, 12.9, 3.7, 1.9)


def _open(path: QPainterPath) -> None:
    """The same folder, its front leaning open."""
    path.moveTo(2.2, 12.9)
    path.lineTo(2.2, 3.5)
    path.lineTo(6.0, 3.5)
    path.lineTo(7.2, 5.5)
    path.lineTo(11.6, 5.5)
    path.lineTo(11.6, 7.4)
    path.moveTo(2.2, 12.9)
    path.lineTo(4.4, 7.4)
    path.lineTo(14.4, 7.4)
    path.lineTo(12.2, 12.9)
    path.lineTo(2.2, 12.9)


def _floppy(path: QPainterPath, x=2.6, y=2.6, w=10.8, h=10.8) -> None:
    path.addRoundedRect(QRectF(x, y, w, h), 1.5, 1.5)
    path.addRect(QRectF(x + 2.6, y, w - 5.2, h * 0.34))  # the shutter
    path.addRect(QRectF(x + 2.0, y + h * 0.58, w - 4.0, h * 0.42))  # the label


def _save(path: QPainterPath) -> None:
    _floppy(path)


def _save_as(path: QPainterPath) -> None:
    """Saved, under another name: the same disk, and a second one begun."""
    _floppy(path, 1.6, 4.0, 9.0, 9.6)
    _plus(path, 12.6, 3.6, 2.0)


def _export(path: QPainterPath) -> None:
    """Out of the notebook: an arrow rising out of an open tray."""
    path.moveTo(2.8, 9.2)
    path.lineTo(2.8, 13.4)
    path.lineTo(13.2, 13.4)
    path.lineTo(13.2, 9.2)
    path.moveTo(8.0, 11.2)
    path.lineTo(8.0, 2.6)
    path.moveTo(5.2, 5.4)
    path.lineTo(8.0, 2.6)
    path.lineTo(10.8, 5.4)


def _import(path: QPainterPath) -> None:
    """The same tray, the arrow coming in."""
    path.moveTo(2.8, 9.2)
    path.lineTo(2.8, 13.4)
    path.lineTo(13.2, 13.4)
    path.lineTo(13.2, 9.2)
    path.moveTo(8.0, 2.6)
    path.lineTo(8.0, 11.2)
    path.moveTo(5.2, 8.4)
    path.lineTo(8.0, 11.2)
    path.lineTo(10.8, 8.4)


def _print(path: QPainterPath) -> None:
    path.moveTo(4.6, 5.4)  # the sheet going in
    path.lineTo(4.6, 2.4)
    path.lineTo(11.4, 2.4)
    path.lineTo(11.4, 5.4)
    path.addRoundedRect(QRectF(2.2, 5.4, 11.6, 5.2), 1.4, 1.4)
    path.addRect(QRectF(4.6, 9.2, 6.8, 4.4))  # and the one coming out
    _dot(path, 11.6, 7.6, 0.45)


# ── view & zoom ──────────────────────────────────────────────────────
def _zoom_in(path: QPainterPath) -> None:
    _lens(path)
    _plus(path, 6.9, 6.9, 2.2)


def _zoom_out(path: QPainterPath) -> None:
    _lens(path)
    path.moveTo(4.7, 6.9)
    path.lineTo(9.1, 6.9)


def _zoom_reset(path: QPainterPath) -> None:
    """Back to true size: the glass with nothing done to it."""
    _lens(path)
    path.addEllipse(QPointF(6.9, 6.9), 1.4, 1.4)


def _graph_view(path: QPainterPath) -> None:
    """Three notes and the links between them."""
    nodes = ((4.0, 4.6), (12.2, 6.0), (7.4, 12.6))
    for cx, cy in nodes:
        path.addEllipse(QPointF(cx, cy), 1.8, 1.8)
    path.moveTo(5.7, 5.0)
    path.lineTo(10.4, 5.7)
    path.moveTo(4.9, 6.2)
    path.lineTo(6.6, 11.0)
    path.moveTo(11.4, 7.6)
    path.lineTo(8.4, 11.2)


def _graph_plotter(path: QPainterPath) -> None:
    path.moveTo(2.8, 2.2)
    path.lineTo(2.8, 13.2)
    path.lineTo(13.8, 13.2)
    path.moveTo(4.2, 11.4)
    path.cubicTo(6.6, 11.6, 6.6, 3.6, 9.0, 3.6)
    path.cubicTo(11.2, 3.6, 11.4, 8.0, 13.4, 8.0)


def _fullscreen(path: QPainterPath) -> None:
    _brackets(path)


# ── navigation ───────────────────────────────────────────────────────
def _find(path: QPainterPath) -> None:
    _lens(path)


def _palette(path: QPainterPath) -> None:
    """A prompt waiting for a name."""
    path.addRoundedRect(QRectF(1.8, 3.4, 12.4, 9.2), 1.8, 1.8)
    path.moveTo(4.4, 6.4)
    path.lineTo(6.6, 8.0)
    path.lineTo(4.4, 9.6)
    path.moveTo(7.8, 9.8)
    path.lineTo(11.4, 9.8)


def _sidebar(path: QPainterPath) -> None:
    """The window with its left column standing open."""
    path.addRoundedRect(QRectF(1.8, 3.0, 12.4, 10.0), 1.6, 1.6)
    path.moveTo(6.2, 3.0)
    path.lineTo(6.2, 13.0)
    _rows(path, (6.2, 8.4, 10.6), 3.1, 4.9)


def _next_page(path: QPainterPath) -> None:
    path.moveTo(4.8, 3.2)
    path.lineTo(9.6, 8.0)
    path.lineTo(4.8, 12.8)
    path.moveTo(11.6, 3.2)
    path.lineTo(11.6, 12.8)


def _prev_page(path: QPainterPath) -> None:
    path.moveTo(11.2, 3.2)
    path.lineTo(6.4, 8.0)
    path.lineTo(11.2, 12.8)
    path.moveTo(4.4, 3.2)
    path.lineTo(4.4, 12.8)


def _close_tab(path: QPainterPath) -> None:
    """The tab, with the cross that shuts it standing in it."""
    path.moveTo(2.4, 13.6)
    path.lineTo(2.4, 4.4)
    path.lineTo(13.6, 4.4)
    path.lineTo(13.6, 13.6)
    path.moveTo(6.0, 7.0)
    path.lineTo(10.0, 11.0)
    path.moveTo(10.0, 7.0)
    path.lineTo(6.0, 11.0)


def _split_view(path: QPainterPath) -> None:
    """Two panes, side by side, with the seam between them."""
    path.addRoundedRect(QRectF(1.6, 3.4, 5.8, 9.2), 1.3, 1.3)
    path.addRoundedRect(QRectF(8.6, 3.4, 5.8, 9.2), 1.3, 1.3)


def _start_page(path: QPainterPath) -> None:
    path.addRoundedRect(QRectF(2.2, 3.4, 11.6, 10.4), 1.5, 1.5)
    path.moveTo(2.2, 6.4)
    path.lineTo(13.8, 6.4)
    path.moveTo(5.4, 2.2)
    path.lineTo(5.4, 4.4)
    path.moveTo(10.6, 2.2)
    path.lineTo(10.6, 4.4)
    _dot(path, 8.0, 10.2, 1.0)  # today


def _year_in_ink(path: QPainterPath) -> None:
    """A line of ink over the hours it was written in — the recap's own pictures."""
    path.moveTo(2.4, 4.6)
    path.cubicTo(4.4, 1.8, 6.0, 6.4, 8.0, 4.0)
    path.cubicTo(9.8, 2.0, 11.4, 5.8, 13.6, 3.4)
    for x, top in ((3.4, 10.4), (6.4, 8.0), (9.4, 11.4), (12.4, 9.0)):
        path.moveTo(x, 14.0)
        path.lineTo(x, top)


# ── tools ────────────────────────────────────────────────────────────
def _highlighter(path: QPainterPath) -> None:
    """A chisel nib, and the band it just laid down."""
    path.moveTo(4.4, 9.6)
    path.lineTo(9.8, 3.0)
    path.lineTo(12.8, 5.6)
    path.lineTo(7.4, 12.2)
    path.lineTo(4.4, 9.6)
    path.moveTo(2.6, 14.2)
    path.lineTo(12.0, 14.2)


def _highlight_text(path: QPainterPath) -> None:
    """A line of text with a band laid over its middle words."""
    path.moveTo(2.4, 8.0)
    path.lineTo(4.6, 8.0)
    path.addRoundedRect(QRectF(6.0, 5.4, 5.2, 5.2), 1.0, 1.0)
    path.moveTo(12.6, 8.0)
    path.lineTo(13.6, 8.0)
    path.moveTo(2.4, 13.0)
    path.lineTo(10.6, 13.0)


def _eraser(path: QPainterPath) -> None:
    """A block on its side, with the seam across it."""
    path.moveTo(2.4, 9.6)
    path.lineTo(8.6, 3.4)
    path.lineTo(13.0, 7.8)
    path.lineTo(6.8, 14.0)
    path.lineTo(2.4, 9.6)
    path.moveTo(5.5, 6.5)
    path.lineTo(9.9, 10.9)


def _select(path: QPainterPath) -> None:
    """The marquee, dashed the way the select tool's own icon dashes it.

    Not corner brackets: those are the toolbar's fullscreen mark, and two rows
    of this list wearing the same picture is the thing the glyphs are for.
    """
    # Two dashes a side with a wide gap between: finer dashes than this fill
    # in at 16 px and the marquee comes out a plain box. The stroke inside is
    # what keeps it from reading as the fullscreen brackets.
    for at in (2.4, 13.6):
        for a, b in ((2.4, 6.2), (9.8, 13.6)):
            path.moveTo(a, at)
            path.lineTo(b, at)
            path.moveTo(at, a)
            path.lineTo(at, b)
    path.moveTo(5.2, 10.4)
    path.cubicTo(6.4, 5.6, 9.6, 10.4, 10.8, 5.6)


def _text(path: QPainterPath) -> None:
    """The text tool's own T."""
    path.moveTo(3.4, 4.0)
    path.lineTo(12.6, 4.0)
    path.moveTo(8.0, 4.0)
    path.lineTo(8.0, 13.0)
    path.moveTo(5.8, 13.0)
    path.lineTo(10.2, 13.0)


def _laser(path: QPainterPath) -> None:
    """The dot and its comet tail — the laser tool's own icon, in outline."""
    path.addEllipse(QPointF(10.2, 5.4), 2.2, 2.2)
    path.moveTo(8.6, 7.0)
    path.cubicTo(6.2, 9.4, 5.4, 10.4, 2.8, 13.4)
    path.moveTo(12.4, 2.6)  # the glint off it
    path.lineTo(13.6, 1.8)
    path.moveTo(13.4, 5.4)
    path.lineTo(14.6, 5.4)


def _voice(path: QPainterPath) -> None:
    """A microphone on its stand."""
    path.addRoundedRect(QRectF(6.0, 1.8, 4.0, 7.6), 2.0, 2.0)
    path.moveTo(3.6, 7.6)
    path.arcTo(QRectF(3.6, 2.8, 8.8, 8.8), 180.0, 180.0)
    path.moveTo(8.0, 12.0)
    path.lineTo(8.0, 14.2)


# ── studio ───────────────────────────────────────────────────────────
def _sparkle(path: QPainterPath) -> None:
    """A four-pointed spark, and a small one beside it."""
    for cx, cy, r, w in ((7.0, 8.5, 5.6, 1.3), (12.6, 3.6, 2.2, 0.55)):
        path.moveTo(cx, cy - r)
        path.quadTo(cx + w, cy - w, cx + r, cy)
        path.quadTo(cx + w, cy + w, cx, cy + r)
        path.quadTo(cx - w, cy + w, cx - r, cy)
        path.quadTo(cx - w, cy - w, cx, cy - r)


def _flashcards(path: QPainterPath) -> None:
    """Two cards, one fanned behind the other."""
    path.addRoundedRect(QRectF(2.2, 4.6, 9.4, 7.4), 1.4, 1.4)
    path.moveTo(5.0, 4.6)
    path.lineTo(5.6, 2.4)
    path.lineTo(14.2, 4.2)
    path.lineTo(12.6, 11.4)
    path.lineTo(11.6, 11.2)


def _explain(path: QPainterPath) -> None:
    """A speech bubble with a spark in it."""
    path.addRoundedRect(QRectF(1.8, 2.4, 12.4, 8.8), 3.0, 3.0)
    path.moveTo(4.6, 11.2)
    path.lineTo(4.0, 14.0)
    path.lineTo(7.4, 11.2)
    path.moveTo(8.0, 4.4)
    path.lineTo(8.0, 9.2)
    path.moveTo(5.6, 6.8)
    path.lineTo(10.4, 6.8)


def _summarize(path: QPainterPath) -> None:
    """Lines of text, each shorter than the one above."""
    for y, end in ((3.5, 13.5), (6.5, 11.5), (9.5, 9.0), (12.5, 6.5)):
        path.moveTo(2.5, y)
        path.lineTo(end, y)


# ── presentation ─────────────────────────────────────────────────────
def _frames(path: QPainterPath) -> None:
    """The screen, and the deck of frames feeding it."""
    _screen(path, 2.0, 1.8, 12.0, 7.4)
    for x in (1.8, 6.3, 10.8):
        path.addRect(QRectF(x, 11.0, 3.4, 3.0))


def _present_start(path: QPainterPath) -> None:
    """Play, from the front of the deck."""
    path.moveTo(3.0, 3.4)
    path.lineTo(3.0, 11.4)
    _play(path, 5.2, 7.4, 6.4, 8.0)


def _present_here(path: QPainterPath) -> None:
    """Play, from where you are standing in it."""
    _play(path, 4.6, 6.6, 6.4, 8.0)
    _rows(path, (13.4,), 2.4, 13.6)
    _dot(path, 7.8, 13.4, 1.1)


def _present_rehearse(path: QPainterPath) -> None:
    """A stopwatch: the talk, timed."""
    path.addEllipse(QPointF(8.0, 9.0), 5.2, 5.2)
    path.moveTo(6.6, 2.0)
    path.lineTo(9.4, 2.0)
    path.moveTo(8.0, 2.0)
    path.lineTo(8.0, 3.8)
    path.moveTo(8.0, 9.0)
    path.lineTo(10.2, 6.8)


# ── the doors that have no shortcut ──────────────────────────────────
def _keyboard(path: QPainterPath) -> None:
    path.addRoundedRect(QRectF(1.4, 4.2, 13.2, 7.6), 1.5, 1.5)
    for x in (4.2, 8.0, 11.8):
        _dot(path, x, 6.9, 0.6)
    path.moveTo(4.8, 9.8)
    path.lineTo(11.2, 9.8)


def _trash(path: QPainterPath) -> None:
    path.moveTo(2.6, 4.6)
    path.lineTo(13.4, 4.6)
    path.moveTo(6.2, 4.6)
    path.lineTo(6.2, 2.6)
    path.lineTo(9.8, 2.6)
    path.lineTo(9.8, 4.6)
    path.moveTo(3.9, 4.6)
    path.lineTo(4.7, 13.6)
    path.lineTo(11.3, 13.6)
    path.lineTo(12.1, 4.6)


def _history(path: QPainterPath) -> None:
    """A clock, its hands at the last time this page was itself."""
    path.addEllipse(QPointF(8.0, 8.0), 5.7, 5.7)
    path.moveTo(8.0, 4.4)
    path.lineTo(8.0, 8.0)
    path.lineTo(10.8, 9.4)


def _templates(path: QPainterPath) -> None:
    """A page already laid out: a heading, and two columns under it."""
    path.addRoundedRect(QRectF(2.6, 1.9, 10.8, 12.2), 1.4, 1.4)
    path.moveTo(2.6, 5.8)
    path.lineTo(13.4, 5.8)
    path.moveTo(8.0, 5.8)
    path.lineTo(8.0, 14.1)


def _snapshot(path: QPainterPath) -> None:
    path.addRoundedRect(QRectF(1.8, 4.4, 12.4, 8.8), 1.6, 1.6)
    path.moveTo(5.6, 4.4)
    path.lineTo(6.6, 2.6)
    path.lineTo(9.4, 2.6)
    path.lineTo(10.4, 4.4)
    path.addEllipse(QPointF(8.0, 8.8), 2.6, 2.6)


def _publish(path: QPainterPath) -> None:
    """A globe: the notebook, out where anyone can read it."""
    path.addEllipse(QPointF(8.0, 8.0), 5.7, 5.7)
    path.addEllipse(QRectF(5.2, 2.3, 5.6, 11.4))  # the meridian
    path.moveTo(2.5, 8.0)
    path.lineTo(13.5, 8.0)


def _copy(path: QPainterPath) -> None:
    """One notebook, and the copy laid over it."""
    path.addRoundedRect(QRectF(2.2, 2.2, 8.4, 8.4), 1.3, 1.3)
    path.addRoundedRect(QRectF(5.4, 5.4, 8.4, 8.4), 1.3, 1.3)


def _contents(path: QPainterPath) -> None:
    """A paperclip: what is attached to the page."""
    path.moveTo(12.6, 7.4)
    path.lineTo(7.9, 12.1)
    path.cubicTo(5.2, 14.6, 1.6, 11.0, 4.2, 8.4)
    path.lineTo(9.2, 3.4)
    path.cubicTo(11.0, 1.8, 13.4, 4.2, 11.7, 6.0)
    path.lineTo(7.0, 10.7)
    path.cubicTo(6.0, 11.5, 4.9, 10.4, 5.7, 9.4)
    path.lineTo(9.8, 5.3)


def _open_outside(path: QPainterPath) -> None:
    """An arrow leaving its box: opens in another app."""
    path.moveTo(7.0, 3.4)
    path.lineTo(3.0, 3.4)
    path.lineTo(3.0, 13.0)
    path.lineTo(12.6, 13.0)
    path.lineTo(12.6, 9.0)
    path.moveTo(9.2, 2.6)
    path.lineTo(13.4, 2.6)
    path.lineTo(13.4, 6.8)
    path.moveTo(13.4, 2.6)
    path.lineTo(7.6, 8.4)


def _done(path: QPainterPath) -> None:
    path.moveTo(3.2, 8.4)
    path.lineTo(6.6, 11.8)
    path.lineTo(12.8, 4.6)


def _guide(path: QPainterPath) -> None:
    """A flag: where to start."""
    path.moveTo(3.8, 2.2)
    path.lineTo(3.8, 14.0)
    path.moveTo(3.8, 3.2)
    path.lineTo(12.8, 3.2)
    path.lineTo(10.8, 6.2)
    path.lineTo(12.8, 9.2)
    path.lineTo(3.8, 9.2)


# ── settings doors ───────────────────────────────────────────────────
def _appearance(path: QPainterPath) -> None:
    """A drop of colour."""
    path.moveTo(8.0, 2.0)
    path.cubicTo(11.6, 6.2, 13.2, 8.2, 13.2, 10.0)
    path.cubicTo(13.2, 12.7, 10.9, 14.2, 8.0, 14.2)
    path.cubicTo(5.1, 14.2, 2.8, 12.7, 2.8, 10.0)
    path.cubicTo(2.8, 8.2, 4.4, 6.2, 8.0, 2.0)


def _canvas(path: QPainterPath) -> None:
    """The dot grid the canvas is ruled in."""
    for y in (4.0, 8.0, 12.0):
        for x in (4.0, 8.0, 12.0):
            _dot(path, x, y, 0.45)


def _sliders(path: QPainterPath) -> None:
    """Two sliders, each with its knob at a different stop."""
    for y, knob in ((5.5, 10.0), (10.5, 6.0)):
        path.moveTo(2.5, y)
        path.lineTo(13.5, y)
        path.addEllipse(QPointF(knob, y), 1.9, 1.9)


def _saving(path: QPainterPath) -> None:
    """A shield: what backups and history are for."""
    path.moveTo(8.0, 2.0)
    path.lineTo(13.2, 4.2)
    path.lineTo(13.2, 8.4)
    path.cubicTo(13.2, 11.4, 10.8, 13.2, 8.0, 14.2)
    path.cubicTo(5.2, 13.2, 2.8, 11.4, 2.8, 8.4)
    path.lineTo(2.8, 4.2)
    path.lineTo(8.0, 2.0)


def _help(path: QPainterPath) -> None:
    """A ringed question mark, without the fussy tail."""
    path.addEllipse(QPointF(8.0, 8.0), 5.8, 5.8)
    path.moveTo(6.2, 6.3)
    path.cubicTo(6.6, 4.4, 9.6, 4.4, 9.8, 6.3)
    path.cubicTo(10.0, 8.0, 8.0, 8.0, 8.0, 9.8)
    _dot(path, 8.0, 11.7, 0.5)


def _speck(path: QPainterPath) -> None:
    """The fallback: a row that belongs to nothing still lines up."""
    _dot(path, 8.0, 8.0, 2.2)


# What a row wears, keyed on the id it already has. A family name answers for
# anything not named here, so a new shortcut is never blank.
# ── devices: which one a version of a page came from ────────────────
def _device_phone(path: QPainterPath) -> None:
    path.addRoundedRect(QRectF(4.8, 1.6, 6.4, 12.8), 1.6, 1.6)
    path.moveTo(7.2, 12.1)
    path.lineTo(8.8, 12.1)


def _device_tablet(path: QPainterPath) -> None:
    path.addRoundedRect(QRectF(2.4, 1.8, 11.2, 12.4), 1.6, 1.6)
    path.moveTo(7.2, 12.0)
    path.lineTo(8.8, 12.0)


def _device_laptop(path: QPainterPath) -> None:
    path.addRoundedRect(QRectF(3.2, 3.4, 9.6, 7.0), 1.0, 1.0)
    path.moveTo(1.4, 12.8)
    path.lineTo(14.6, 12.8)


def _device_desktop(path: QPainterPath) -> None:
    path.addRoundedRect(QRectF(1.8, 2.2, 12.4, 8.6), 1.2, 1.2)
    path.moveTo(8.0, 10.8)
    path.lineTo(8.0, 13.6)
    path.moveTo(5.4, 13.6)
    path.lineTo(10.6, 13.6)


GLYPHS: dict[str, Glyph] = {
    "device-phone": _device_phone,
    "device-tablet": _device_tablet,
    "device-laptop": _device_laptop,
    "device-desktop": _device_desktop,
    # editing
    "undo": _undo,
    "redo": _redo,
    "redo_alt": _redo,
    "bullet_list": _bullet_list,
    "numbered_list": _numbered_list,
    "checklist": _checklist,
    "highlight_text": _highlight_text,
    "copy_ink_as_text": _ink_as_text,
    # file
    "new": _new_notebook,
    "new_page": _new_page,
    "new_section": _new_section,
    "open": _open,
    "save": _save,
    "save_as": _save_as,
    "export_pdf": _export,
    "print": _print,
    # view & zoom
    "zoom_in": _zoom_in,
    "zoom_out": _zoom_out,
    "zoom_reset": _zoom_reset,
    "graph_view": _graph_view,
    "graph_plotter": _graph_plotter,
    "toggle_fullscreen": _fullscreen,
    # navigation
    "find": _find,
    "command_palette": _palette,
    "toggle_sidebar": _sidebar,
    "next_page": _next_page,
    "prev_page": _prev_page,
    "close_tab": _close_tab,
    "split_view": _split_view,
    "start_page": _start_page,
    # tools
    "tool_pen": _pen,
    "tool_highlighter": _highlighter,
    "tool_eraser": _eraser,
    "tool_select": _select,
    "tool_text": _text,
    "tool_laser": _laser,
    "voice_orb": _voice,
    # studio
    "studio_toggle": _sparkle,
    "studio_review": _flashcards,
    "studio_explain": _explain,
    "studio_flashcards": _flashcards,
    "studio_summarize": _summarize,
    "ai": _sparkle,
    "studio": _sparkle,
    # presentation
    "presentation_panel": _frames,
    "present_start": _present_start,
    "present_here": _present_here,
    "present_rehearse": _present_rehearse,
    # the doors with no shortcut of their own
    "shortcuts": _keyboard,
    "templates": _templates,
    "save_template": _templates,
    "trash": _trash,
    "history": _history,
    "contents": _contents,
    "snapshot": _snapshot,
    "publish": _publish,
    "export_copy": _copy,
    "import": _import,
    "year_in_ink": _year_in_ink,
    "guide": _guide,
    # the Files & links rows
    "open_outside": _open_outside,
    "save_copy": _import,
    "web": _publish,
    "page": _sheet,
    "section": _book,
    "done": _done,
    # settings pages
    "appearance": _appearance,
    "writing": _pen,
    "canvas": _canvas,
    "features": _sliders,
    "saving": _saving,
    "about": _help,
    # shortcut families, for rows with no glyph of their own
    "tools": _sliders,
    "help": _help,
    # families, for anything the registry grows that has no picture yet
    "editing": _text,
    "file": _sheet,
    "view & zoom": _find,
    "navigation": _next_page,
    "presentation": _frames,
    "notebook": _book,
    "settings": _sliders,
    "preferences": _sliders,
}


def paint_glyph(
    painter: QPainter,
    box: QRectF,
    key: str,
    color: QColor,
    family: str = "",
) -> None:
    """Draw *key*'s glyph, centred in *box*, falling back to its *family*."""
    draw = GLYPHS.get(key.strip().lower())
    if draw is None:
        draw = GLYPHS.get(family.strip().lower(), _speck)
    path = QPainterPath()
    draw(path)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.translate(box.center().x() - 8.0, box.center().y() - 8.0)
    painter.setPen(
        QPen(
            color,
            1.45,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
    )
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)
    painter.restore()
