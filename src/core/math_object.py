"""Inline equation rendering for a text box's QTextDocument.

An equation lives in the document as a single object-replacement character
carrying a :class:`QTextImageFormat` named ``eqn:<id>``. Because it is
*technically* an image the structure round-trips through ``toHtml`` /
``setHtml`` for free as ``<img src="eqn:id">``; the actual model is held in a
per-text-box registry and serialised separately.

Qt's own way of drawing such a character as something other than a bitmap is a
``QTextObjectInterface``, and that door is shut: Qt reaches the interface by
casting a QObject sideways onto a second C++ base class, and a Python class
bound by shiboken only ever has the one, so the cast comes back null and the
character renders as a broken-image placeholder. The two halves of what that
interface did are therefore split apart here:

* **Room** is reserved by giving each ``eqn:<id>`` marker a *transparent* image
  the size the formula needs. Qt's stock image handler measures it and lays the
  line out around it, which is the same arithmetic it applied to
  ``intrinsicSize`` before.
* **The formula** is painted over the finished layout by :meth:`MathPainter.draw`,
  as vectors, so it stays sharp at any zoom and prints at full resolution.

Sizing through a resource rather than through the format's own width/height
keeps every edit out of the document: a keystroke inside a formula changes what
it measures, and rewriting a char format for that would land on the undo stack
and mark the page dirty for a change the text itself never saw. The format is
rewritten only when a formula crosses between shallow and deep, which changes
how its marker has to be aligned (see :func:`alignment_for`).

Text boxes don't use real inline images (media are separate scene items), so
taking the ``eqn:`` namespace over is safe.
"""

from __future__ import annotations

import math
import re
from typing import Iterator, Protocol

from PySide6.QtCore import QRectF, Qt, QUrl
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QPainter,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextFormat,
)

from . import text_dpi
from .math_layout import HIGHLIGHT_ALPHA, LBox, ShowMark, paint_box
from .readable_ink import luminance, readable_text

EQN_SCHEME = "eqn:"
# Horizontal breathing room so a formula never touches the text beside it.
PAD = 1.0

_IMAGE_RESOURCE = QTextDocument.ResourceType.ImageResource
# What an inline object — each equation marker — is in the block's text.
_OBJECT_CHAR = "\ufffc"


_BASELINE = QTextCharFormat.VerticalAlignment.AlignBaseline
_MIDDLE = QTextCharFormat.VerticalAlignment.AlignMiddle


def alignment_for(box: LBox, font: QFont) -> QTextCharFormat.VerticalAlignment:
    """How the marker for *box* should sit in its line.

    ``AlignBaseline`` gives the object the font's own descent and lets its
    height stand entirely above the baseline, so a formula no deeper than the
    text reserves exactly what it draws: lines holding ``λ`` or ``m²`` keep
    the spacing of the prose around them, even with no prose on the line.
    Only ``AlignMiddle`` can reserve more depth than the font has, at the cost
    of centring — so a fraction takes that, and the extra leading with it.

    A formula may dip into the empty band above the capitals of the line
    below before it counts as deep, which keeps a plain subscript on the
    baseline too.
    """
    fm = text_dpi.metrics(font)
    slack = max(0.0, fm.ascent() - fm.capHeight()) / 2.0
    return _BASELINE if box.descent <= fm.descent() + slack else _MIDDLE


def _middle_offset(font: QFont) -> float:
    """How far above the baseline Qt centres an ``AlignMiddle`` inline object.

    ``resizeInlineObject`` gives the object ``ascent = (h + xHeight/2) / 2`` and
    ``descent = (h - xHeight/2) / 2``, off *integer* font metrics — so the offset
    is a quarter of the rounded x-height, and the object's own metrics are what
    grow the line box around it.
    """
    return QFontMetrics(font, text_dpi.layout_device()).xHeight() / 4.0


def _reserved_height(box: LBox, font: QFont) -> float:
    """Intrinsic height that keeps the formula's line tall enough to hold it.

    A line takes its height from the tallest thing on it, so it is tempting to
    reserve nothing and lean on the text alongside — an ordinary inline formula
    is exactly as tall as the font, and line spacing would stay untouched. But
    an equation can end up on a line with no text at all: a paragraph of its
    own, or a wrap that lands a run of equations together. Such a line draws
    *no* metrics from the font, so an object that reserves nothing collapses it
    to a few pixels and the formula lands across the line above.

    Centring means reserving above the baseline reserves as much below it; that
    slack under the line is the price of ``AlignMiddle``.
    """
    offset = _middle_offset(font)
    return 2.0 * max(box.ascent - offset, box.descent + offset, 0.0)


def spacer_size(
    box: LBox, font: QFont, alignment: QTextCharFormat.VerticalAlignment
) -> tuple[int, int]:
    """Pixel size of the blank the document must leave for *box*, as a marker
    with *alignment* places it.

    Whole pixels because Qt rounds an inline image's size anyway, and rounded
    *up* because the reservation is what stops a formula from spilling onto the
    line above — a fraction short is a fraction too few. Never zero: a
    zero-sized image is a null one, and Qt draws its broken-image icon for that.
    """
    if alignment == _MIDDLE:
        height = _reserved_height(box, font)
    elif alignment == _BASELINE:
        height = box.ascent + text_dpi.metrics(font).descent()
    else:
        # Anything else stands the object on the baseline with no depth.
        height = box.ascent
    return max(1, math.ceil(box.width + 2 * PAD)), max(1, math.ceil(height))


def equation_name(eqid: str) -> str:
    return EQN_SCHEME + eqid


def equation_id_of(fmt: QTextFormat) -> str | None:
    """Extract the equation id from an image format, if it is one of ours."""
    name = fmt.toImageFormat().name()
    if name.startswith(EQN_SCHEME):
        return name[len(EQN_SCHEME) :]
    return None


def typing_format(fmt: QTextCharFormat) -> QTextCharFormat:
    """*fmt* as it should reach text typed beside an equation.

    Qt hands text typed next to an inline object that object's own format, so
    whatever followed a formula came out tagged as an image with its marker's
    vertical alignment — which then rode on, line after line, as the format
    of everything typed afterwards.
    """
    if equation_id_of(fmt) is None:
        return fmt
    text = QTextCharFormat(fmt)
    for prop in (
        QTextFormat.Property.ObjectType,
        QTextFormat.Property.ImageName,
        QTextFormat.Property.ImageWidth,
        QTextFormat.Property.ImageHeight,
        QTextFormat.Property.TextVerticalAlignment,
    ):
        text.clearProperty(prop)
    return text


def equation_font(fmt: QTextFormat) -> QFont:
    return fmt.toCharFormat().font()


def iter_equations(
    doc: QTextDocument, within: QRectF | None = None
) -> Iterator[tuple[str, int, QTextCharFormat]]:
    """Every equation in *doc*, as ``(id, position, char format)``; only those
    in blocks laid out across *within*, when given.

    Blocks without an object character are passed over on their text alone:
    walking every fragment of a long box made each keystroke and each repaint
    cost in proportion to everything else written in it.
    """
    layout = doc.documentLayout() if within is not None else None
    block = doc.begin()
    while block.isValid():
        if _OBJECT_CHAR in block.text() and (
            layout is None or layout.blockBoundingRect(block).intersects(within)
        ):
            yield from _block_equations(block)
        block = block.next()


def _block_equations(block) -> Iterator[tuple[str, int, QTextCharFormat]]:
    it = block.begin()
    while not it.atEnd():
        frag = it.fragment()
        if frag.isValid():
            fmt = frag.charFormat()
            if fmt.isImageFormat():
                eqid = equation_id_of(fmt)
                if eqid is not None:
                    yield eqid, frag.position(), fmt
        it += 1


_EQN_IMG = re.compile(r'<img src="' + re.escape(EQN_SCHEME) + r'([^"]+)"[^>]*>')
_SPAN_STYLE = re.compile(r'<span style="([^"]*)">x</span>')


def equation_html(doc: QTextDocument) -> str:
    """``doc.toHtml()``, keeping each equation's size, colour and font.

    Qt writes no character style for an image, so a formula set to 12pt came
    back at the box's size on the next load. Wrapped in a span, the marker
    inherits the style again when the html is read.
    """
    html = doc.toHtml()
    styles = {eqid: _char_style(doc, fmt) for eqid, _pos, fmt in iter_equations(doc)}
    if not any(styles.values()):
        return html

    def wrap(m: re.Match) -> str:
        style = styles.get(m.group(1))
        return f'<span style="{style}">{m.group(0)}</span>' if style else m.group(0)

    return _EQN_IMG.sub(wrap, html)


def _char_style(doc: QTextDocument, fmt: QTextCharFormat) -> str:
    """The span style Qt would write for text in *fmt*, against *doc*'s defaults."""
    probe = QTextDocument()
    probe.setDefaultFont(doc.defaultFont())
    plain = QTextCharFormat()
    plain.merge(fmt.toCharFormat())
    plain.clearProperty(QTextFormat.Property.ObjectType)
    plain.clearProperty(QTextFormat.Property.ImageName)
    plain.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignNormal)
    QTextCursor(probe).insertText("x", plain)
    m = _SPAN_STYLE.search(probe.toHtml())
    return m.group(1).strip() if m else ""


def mark_shower(ink: QColor) -> ShowMark:
    """How picked colours in a formula are drawn beside *ink*: as the words'
    colours are (:mod:`readable_ink`), so a dark red still reads on the dark
    page."""
    dark = luminance(ink) > 0.4

    def show(color: str | None, mark: str | None) -> tuple[QColor | None, QColor | None]:
        pen = readable_text(QColor(color), dark, ink) if color else None
        band = None
        if mark:
            band = QColor(mark)
            band.setAlpha(HIGHLIGHT_ALPHA)
        return pen, band

    return show


class MathHost(Protocol):
    """What the equation renderer needs from the hosting text box."""

    def equation_box(self, eqid: str, font: QFont) -> LBox | None:
        """The formula *eqid* laid out in *font*, or None if it has no model."""
        ...

    def active_math_editor(self) -> "MathDecorator | None": ...

    def math_ink_color(self) -> QColor: ...

    def record_equation_geometry(
        self, eqid: str, box: LBox, ox: float, baseline_y: float
    ) -> None: ...


class MathDecorator(Protocol):
    """The slice of the edit controller the renderer draws on top of a box."""

    equation_id: str

    def draw_decorations(
        self, painter: QPainter, ox: float, baseline_y: float, box: LBox
    ) -> None: ...


def _cursor_x(line, rel: int) -> float:
    """``QTextLine.cursorToX`` without its second, out-parameter return value."""
    x = line.cursorToX(rel)
    return float(x[0] if isinstance(x, (tuple, list)) else x)


def placement(doc: QTextDocument, pos: int) -> tuple[float, float] | None:
    """Where the formula at *pos* draws: its left edge and its baseline.

    Both are read off the laid-out line rather than reconstructed from the
    object's own padding. Qt sizes the line box from everything sharing the line
    — other equations, taller runs of text — so any offset a formula works out
    on its own is a guess that a neighbour can invalidate. The line knows, so
    ask it.
    """
    block = doc.findBlock(pos)
    if not block.isValid():
        return None
    layout = block.layout()
    if layout is None:
        return None
    rel = pos - block.position()
    line = layout.lineForTextPosition(rel)
    if not line.isValid():
        return None
    # Not layout.position(): inside a table cell that is relative to the cell.
    origin = doc.documentLayout().blockBoundingRect(block).topLeft()
    # Leading edge by coordinate rather than by index: on a right-to-left line
    # the object sits to the *left* of the cursor position that follows it.
    left = min(_cursor_x(line, rel), _cursor_x(line, rel + 1))
    return origin.x() + left + PAD, origin.y() + line.y() + line.ascent()


class MathPainter:
    """Reserves room for a document's inline equations, and paints them."""

    def __init__(self, host: MathHost) -> None:
        self._host = host

    def reserve(
        self, doc: QTextDocument, at: int | None = None
    ) -> tuple[
        list[int], list[tuple[int, QTextCharFormat.VerticalAlignment]], bool
    ]:
        """Refresh the blank each equation stands in — only the one at
        position *at*, when given: a keystroke in a formula changes no other.

        Returns the document positions whose size actually changed, so the
        caller can relayout only those, the markers whose alignment no
        longer suits their formula (see :func:`alignment_for`) with the one
        they want, and whether any blank got wider. Sizes follow the alignment
        a marker has *now*, so a marker the caller leaves as it is still gets
        the room it needs.

        Compared against the resource already in the document rather than
        against a remembered size: ``setHtml`` empties a document's resources,
        and a cache that outlived one would leave the marker with no image at
        all — which draws as a broken-image icon.
        """
        moved: list[int] = []
        misaligned: list[tuple[int, QTextCharFormat.VerticalAlignment]] = []
        widened = False
        if at is None:
            found = iter_equations(doc)
        else:
            found = (e for e in _block_equations(doc.findBlock(at)) if e[1] == at)
        for eqid, pos, fmt in found:
            font = equation_font(fmt)
            box = self._host.equation_box(eqid, font)
            if box is None:
                # A marker whose model did not survive — html composed by hand,
                # or a save that lost its equations. It draws as nothing, but it
                # still needs *an* image: Qt's answer to a missing one is to
                # paint its broken-image icon in the middle of the sentence.
                size = (1, 1)
            else:
                aligned = fmt.verticalAlignment()
                wanted = alignment_for(box, font)
                if aligned != wanted:
                    misaligned.append((pos, wanted))
                size = text_dpi.image_size(*spacer_size(box, font, aligned))
            url = QUrl(equation_name(eqid))
            current = doc.resource(_IMAGE_RESOURCE, url)
            if isinstance(current, QImage) and (
                current.width(),
                current.height(),
            ) == size:
                continue
            widened = widened or not isinstance(current, QImage) or (
                size[0] > current.width()
            )
            blank = QImage(size[0], size[1], QImage.Format.Format_ARGB32_Premultiplied)
            blank.fill(Qt.GlobalColor.transparent)
            doc.addResource(_IMAGE_RESOURCE, url, blank)
            moved.append(pos)
        return moved, misaligned, widened

    def draw(
        self, painter: QPainter, doc: QTextDocument, within: QRectF | None = None
    ) -> None:
        """Paint the equations over the already-laid-out document — those in
        blocks across *within*, when given."""
        editor = self._host.active_math_editor()
        ink = self._host.math_ink_color()
        show = mark_shower(ink)
        for eqid, pos, fmt in iter_equations(doc, within):
            box = self._host.equation_box(eqid, equation_font(fmt))
            if box is None:
                continue
            where = placement(doc, pos)
            if where is None:
                continue
            ox, baseline_y = where

            # Remember where this equation drew (item coords) so a double-click
            # can be mapped onto the slot under the pointer.
            self._host.record_equation_geometry(eqid, box, ox, baseline_y)

            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            pen = painter.pen()
            pen.setColor(ink)
            painter.setPen(pen)
            if editor is not None and editor.equation_id == eqid:
                editor.draw_decorations(painter, ox, baseline_y, box)
            paint_box(box, painter, ox, baseline_y, show)
            painter.restore()
