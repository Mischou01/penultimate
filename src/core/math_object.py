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
    QFontMetricsF,
    QPainter,
    QTextFormat,
    QTextObjectInterface,
)

from .math_layout import LBox, layout_formula, paint_box
from .math_model import Row

EQN_SCHEME = "eqn:"
# Small breathing room so radicals/denominators are never clipped at the edges.
PAD = 1.0


def _axis(font: QFont) -> float:
    """The math axis height (fraction-bar line) above the baseline."""
    xh = QFontMetricsF(font).xHeight()
    return xh * 0.5 if xh > 0 else QFontMetricsF(font).ascent() * 0.25


def _axis_metrics(box: LBox, font: QFont) -> tuple[float, float]:
    """Return ``(half, pad_top)`` that centre the equation's axis in the image.

    Inline objects are placed with ``AlignMiddle`` (geometric centre on the
    text's centre), so we pad the box symmetrically about its math axis. A bare
    ``x`` then sits on the baseline while a fraction straddles it.
    """
    axis = _axis(font)
    top_to_axis = box.ascent - axis
    axis_to_bottom = box.descent + axis
    half = max(top_to_axis, axis_to_bottom)
    return half, half - top_to_axis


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
        half, _ = _axis_metrics(box, equation_font(fmt))
        return QSizeF(box.width + 2 * PAD, 2 * half + 2 * PAD)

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
        _, pad_top = _axis_metrics(box, font)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        pen = painter.pen()
        pen.setColor(self._host.math_ink_color())
        painter.setPen(pen)

        ox = rect.left() + PAD
        baseline_y = rect.top() + PAD + pad_top + box.ascent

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
