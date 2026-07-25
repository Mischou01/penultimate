"""Inline equation object for a text box's QTextDocument.

An equation lives in the document as a single object-replacement character
carrying a :class:`QTextImageFormat` named ``eqn:<id>``. We register
:class:`MathObjectInterface` as the document's image handler so that character
is drawn as a vector equation (via :mod:`math_layout`) instead of a bitmap, and
because it is *technically* an image the structure round-trips through
``toHtml`` / ``setHtml`` for free as ``<img src="eqn:id">``. The actual model is
held in a per-text-box registry and serialised separately.

Text boxes don't use real inline images (media are separate scene items), so
taking over the image handler is safe.
"""

from __future__ import annotations

from typing import Protocol

from PyQt6.QtCore import QObject, QSizeF
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QFontMetricsF,
    QPainter,
    QTextDocument,
    QTextFormat,
    QTextObjectInterface,
)

from .math_layout import LBox, layout_formula, paint_box
from .math_model import Row

EQN_SCHEME = "eqn:"
# Horizontal breathing room so a formula never touches the text beside it.
PAD = 1.0


def _middle_offset(font: QFont) -> float:
    """How far above the baseline Qt centres an ``AlignMiddle`` inline object.

    ``resizeInlineObject`` gives the object ``ascent = (h + xHeight/2) / 2`` and
    ``descent = (h - xHeight/2) / 2``, off *integer* font metrics — so the offset
    is a quarter of the rounded x-height, and the object's own metrics are what
    grow the line box around it.
    """
    return QFontMetrics(font).xHeight() / 4.0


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


def _text_baseline(
    doc: QTextDocument | None, pos_in_document: int, rect, font: QFont
) -> float:
    """The surrounding text's baseline, in the same coordinates as *rect*.

    Read off the laid-out line rather than reconstructed from the object's own
    padding. Qt centres the object in the *line* box, whose height depends on
    everything else sharing the line — other equations, taller runs of text — so
    any offset the formula works out on its own is a guess that a neighbour can
    invalidate. The line knows, so ask it.
    """
    if doc is not None:
        block = doc.findBlock(pos_in_document)
        if block.isValid():
            layout = block.layout()
            if layout is not None:
                line = layout.lineForTextPosition(pos_in_document - block.position())
                if line.isValid():
                    return layout.position().y() + line.y() + line.ascent()
    # No line to read (an unlaid-out document): fall back to where Qt puts the
    # centre of an object that doesn't grow the line.
    metrics = QFontMetricsF(font)
    return (
        rect.top()
        + rect.height() / 2.0
        + (metrics.ascent() - metrics.descent()) / 2.0
    )


def equation_name(eqid: str) -> str:
    return EQN_SCHEME + eqid


def equation_id_of(fmt: QTextFormat) -> str | None:
    """Extract the equation id from an image format, if it is one of ours."""
    name = fmt.toImageFormat().name()
    if name.startswith(EQN_SCHEME):
        return name[len(EQN_SCHEME) :]
    return None


class MathHost(Protocol):
    """What the object interface needs from the hosting text box."""

    def resolve_equation(self, eqid: str) -> Row | None: ...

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


def equation_font(fmt: QTextFormat) -> QFont:
    return fmt.toCharFormat().font()


class MathObjectInterface(QObject, QTextObjectInterface):
    def __init__(self, host: MathHost) -> None:
        super().__init__()
        self._host = host

    # -- QTextObjectInterface ------------------------------------------- #
    def intrinsicSize(  # noqa: N802 (Qt override)
        self, doc, pos_in_document, fmt: QTextFormat
    ) -> QSizeF:
        box = self._box(fmt)
        if box is None:
            return QSizeF(0.0, 0.0)
        height = _reserved_height(box, equation_font(fmt))
        return QSizeF(box.width + 2 * PAD, height)

    def drawObject(  # noqa: N802 (Qt override)
        self, painter: QPainter | None, rect, doc, pos_in_document, fmt: QTextFormat
    ) -> None:
        if painter is None:
            return
        eqid = equation_id_of(fmt)
        if eqid is None:
            return
        model = self._host.resolve_equation(eqid)
        if model is None:
            return
        font = equation_font(fmt)
        box = layout_formula(model, font)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        pen = painter.pen()
        pen.setColor(self._host.math_ink_color())
        painter.setPen(pen)

        ox = rect.left() + PAD
        baseline_y = _text_baseline(doc, pos_in_document, rect, font)

        # Remember where this equation drew (item coords) so a double-click can
        # be mapped onto the slot under the pointer.
        self._host.record_equation_geometry(eqid, box, ox, baseline_y)

        editor = self._host.active_math_editor()
        if editor is not None and editor.equation_id == eqid:
            editor.draw_decorations(painter, ox, baseline_y, box)

        paint_box(box, painter, ox, baseline_y)
        painter.restore()

    # -- helpers --------------------------------------------------------- #
    def _box(self, fmt: QTextFormat) -> LBox | None:
        eqid = equation_id_of(fmt)
        if eqid is None:
            return None
        model = self._host.resolve_equation(eqid)
        if model is None:
            return None
        return layout_formula(model, equation_font(fmt))
