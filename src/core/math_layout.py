"""Vector layout + painting for the structured math model.

Turns a :class:`~src.core.math_model.MathNode` tree into a tree of laid-out
boxes (:class:`LBox`) carrying TeX-style metrics -- ``width`` / ``ascent`` /
``descent`` around a shared baseline. Each box knows how to draw its *own* marks
(glyphs, fraction bars, radicals) and holds the relative placement of its
children, so a single generic walker can both paint the formula and collect the
geometry of every editable *slot* (a :class:`~src.core.math_model.Row`). That
slot geometry is what the interactive editor uses for the caret, the active-slot
highlight and click hit-testing.

Everything is stroked with the painter's current pen, so it inherits the text
box's theme-adaptive ink, and it is drawn as vectors so it stays crisp at any
canvas zoom and rotates with the host text item for free. Sizing is relative to
one ``em`` from the base font; scripts and fraction parts shrink through TeX-like
style levels, so an equation scales with the surrounding font.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Iterable, Iterator

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
)

from . import text_dpi
from .math_model import (
    ARROWS,
    FUNCTIONS,
    RELATIONS,
    Accent,
    Atom,
    BigOp,
    Brace,
    ExtArrow,
    Fraction,
    LETTER_STYLES,
    Limit,
    MATRIX_DELIMS,
    MathNode,
    Matrix,
    Root,
    Row,
    Script,
    Stack,
    Wrap,
    WRAP_KINDS,
    mark_of,
)


# Tints for the literal run of a `\command` being typed (set on Atom.pending).
PENDING_OK = "#4f9d69"   # recognised, or still a viable prefix
PENDING_BAD = "#cf5a4e"  # cannot resolve to any command/symbol

# Style levels: index into a shrink factor, TeX-style.
DISPLAY, TEXT, SCRIPT, SCRIPTSCRIPT = 0, 1, 2, 3
_SHRINK = {DISPLAY: 1.0, TEXT: 1.0, SCRIPT: 0.72, SCRIPTSCRIPT: 0.55}

# Atom glyphs that get a little air around them.
BINARY = (
    set("+-−=<>×÷±∓·∗⋆≈≠≤≥≡∼∝∪∩⊕⊗⊙")
    | {glyph for glyph in RELATIONS.values() if glyph not in "∣∥⊥"}
    | set(ARROWS.values())
)

# TeX's spacing classes, for the glyphs that are not ordinary.
_CLASS_OF = (
    dict.fromkeys(RELATIONS.values(), "rel")
    | dict.fromkeys(ARROWS.values(), "rel")
    | dict.fromkeys("=<>:∴∵", "rel")
    | dict.fromkeys("+-−×÷±∓·∗⋆∘∙∖∧∨†∪∩⊕⊗⊙", "bin")
    | dict.fromkeys("([{⟨⌊⌈", "open")
    | dict.fromkeys(")]}⟩⌋⌉", "close")
    | dict.fromkeys(",;", "punct")
    | dict.fromkeys("…⋯⋱", "inner")
    | {"∣": "bin"}  # a relation, but its glyph brings most of the space along
)
_BARS = "|‖∥"

# The space between two neighbours, in em: TeX's thin, medium and thick.
_THIN, _MED, _THICK = 0.167, 0.2, 0.26
_GAPS = {
    ("ord", "op"): _THIN, ("ord", "bin"): _MED, ("ord", "rel"): _THICK, ("ord", "inner"): _THIN,
    ("op", "ord"): _THIN, ("op", "op"): _THIN, ("op", "rel"): _THICK, ("op", "inner"): _THIN,
    ("bin", "ord"): _MED, ("bin", "op"): _MED, ("bin", "open"): _MED, ("bin", "inner"): _MED,
    ("rel", "ord"): _THICK, ("rel", "op"): _THICK, ("rel", "open"): _THICK,
    ("rel", "inner"): _THICK,
    ("close", "op"): _THIN, ("close", "bin"): _MED, ("close", "rel"): _THICK,
    ("close", "inner"): _THIN,
    ("punct", "ord"): _THIN, ("punct", "op"): _THIN, ("punct", "rel"): _THIN,
    ("punct", "open"): _THIN, ("punct", "inner"): _THIN,
    ("inner", "ord"): _THIN, ("inner", "op"): _THIN, ("inner", "bin"): _MED,
    ("inner", "rel"): _THICK, ("inner", "open"): _THIN, ("inner", "inner"): _THIN,
}
# Scripts are set tight; only operator names keep their distance there.
_SCRIPT_TIGHT = 0.2

# A typed hyphen is a minus sign in maths, and set as one: the hyphen is half
# as wide and sits too low for ``a - b``.
_SHOWN_AS = {"-": "\u2212"}

# How tall a big operator's ink stands, in em: TeX's inline sizes, with the
# integrals, which lean and reach further, taller than the rest.
_OP_INK = 1.2
_INTEGRAL_INK = 1.5
_INTEGRALS = frozenset("∫∬∭∮∯")
_INK_PROBE_PX = 100

# Brackets that pair up within a row and grow to fit, and nest, around what
# they hold. Bars are left out: ``|a|b|`` cannot say which bar opens.
_FENCES = {"(": ")", "[": "]", "{": "}", "⟨": "⟩", "⌊": "⌋", "⌈": "⌉"}
OPENER_OF = {close: open_ for open_, close in _FENCES.items()}
# How much further a pair reaches than the tallest pair inside it, as a share
# of the font's own bracket: about TeX's step from one \big size to the next,
# so ((a+b)c) reads outer from inner.
_FENCE_STEP = 0.3
# Past this stretch a glyph's strokes and hooks distort, so it is drawn instead.
_FENCE_STRETCH = 1.65
# The room a drawn bracket takes, in em, and the air between it and its contents.
_DELIM_WIDTH = {"(": 0.43, ")": 0.43, "{": 0.47, "}": 0.47, "|": 0.3, "‖": 0.4, "∥": 0.4}
_DELIM_AIR = 0.08

# The slim + bars of a table or matrix, and the gap before them.
GRID_BAR = 9.0
GRID_BAR_GAP = 3.0
_BRACKET_REACH = 3.0  # how far outside its bracket a press still counts

# Characters that form a single number (so "12" / "2.5" stay tight, not "1 2").
_NUMERIC = set("0123456789.")


def _is_numeric_atom(node: MathNode | None) -> bool:
    return (
        isinstance(node, Atom)
        and node.text != ""
        and all(c in _NUMERIC for c in node.text)
    )


_ink_cache: dict[tuple[str, str], QRectF] = {}


def _ink(base: QFont, glyph: str) -> QRectF:
    """*glyph*'s ink in *base*'s face, set at ``_INK_PROBE_PX``."""
    probe = QFont(base)
    probe.setPixelSize(_INK_PROBE_PX)
    key = (probe.key(), glyph)
    ink = _ink_cache.get(key)
    if ink is None:
        ink = _ink_cache[key] = QFontMetricsF(probe).tightBoundingRect(glyph)
    return ink


def _smaller(style: int) -> int:
    return min(style + 1, SCRIPTSCRIPT)


def _em(font: QFont) -> float:
    px = font.pixelSize()
    if px > 0:
        return float(px)
    pt = font.pointSizeF()
    if pt > 0:
        return pt * text_dpi.DPI / 72.0
    return float(QFontMetricsF(font).height())


@dataclass
class _Metrics:
    font: QFont
    fm: QFontMetricsF
    em: float

    @property
    def axis(self) -> float:
        return self.fm.xHeight() * 0.5 or self.em * 0.25

    @property
    def rule(self) -> float:
        return max(1.0, self.em / 18.0)


def _styled(base: QFont, base_em: float, style: int) -> _Metrics:
    font = QFont(base)
    size = max(6.0, base_em * _SHRINK[style])
    font.setPixelSize(round(size))
    return _Metrics(font, QFontMetricsF(font), size)


@dataclass
class LBox:
    """A laid-out box: metrics around the baseline + own marks + children.

    ``draw_self`` paints only this node's own ink (a glyph, a fraction bar, a
    radical). ``placements`` are ``(child, dx, dy)`` where ``dy`` shifts the
    child baseline relative to this box's baseline. Containers (rows, fractions)
    leave ``draw_self`` ``None`` or use it only for connective marks.
    """

    width: float
    ascent: float
    descent: float
    draw_self: Callable[[QPainter, float, float], None] | None = None
    placements: list[tuple["LBox", float, float]] = field(default_factory=list)
    node: MathNode | None = None
    is_slot: bool = False
    cursor_xs: list[float] = field(default_factory=list)
    # The (font, text) an atom drew, so an accent over it can measure the ink.
    glyph: tuple[QFont, str] | None = None
    # (colour, highlight, band): the ink this box and its children draw in,
    # and — on the first box of a highlighted run — the band behind the run,
    # relative to this box's origin and baseline.
    mark: tuple[str | None, str | None, QRectF | None] | None = None
    # A matrix in the open formula: where its controls go, see grid_controls.
    controls: tuple[QRectF, ...] | None = None
    # Set where neither the metrics nor the children say how far the ink goes.
    own_ink: tuple[float, float] | None = None

    @property
    def ink(self) -> tuple[float, float]:
        """How far the ink reaches above and below the baseline.

        Font boxes carry the line's leading: spaced by those, a fraction's bar
        or an accent stands well clear of what it belongs to.
        """
        if self.own_ink is not None:
            return self.own_ink
        if self.draw_self is not None or not self.placements:
            return self.ascent, self.descent
        inks = [(child.ink, dy) for child, _dx, dy in self.placements]
        return max(up - dy for (up, _), dy in inks), max(down + dy for (_, down), dy in inks)

    @property
    def height(self) -> float:
        return self.ascent + self.descent


@dataclass
class SlotGeometry:
    """Absolute geometry of one editable slot, in equation-local coordinates."""

    row: Row
    left: float
    baseline_y: float
    ascent: float
    descent: float
    width: float
    cursor_xs: list[float]  # absolute x of each cursor index 0..len


# --------------------------------------------------------------------------- #
# Generic walkers
# --------------------------------------------------------------------------- #

# How a picked colour is shown on the paper the formula lies on: (ink, highlight)
# -> (pen colour, band colour). Set by whoever paints, like the pen itself.
ShowMark = Callable[[str | None, str | None], tuple[QColor | None, QColor | None]]


def _plain_mark(color: str | None, mark: str | None) -> tuple[QColor | None, QColor | None]:
    band = None
    if mark is not None:
        band = QColor(mark)
        band.setAlpha(HIGHLIGHT_ALPHA)
    return (QColor(color) if color else None), band


HIGHLIGHT_ALPHA = 90  # restyle.HIGHLIGHT_ALPHA: a marked formula matches marked words


def paint_box(
    box: LBox,
    painter: QPainter,
    x: float,
    baseline_y: float,
    show: ShowMark | None = None,
) -> None:
    mark = box.mark
    if mark is not None:
        pen_colour, band_colour = (show or _plain_mark)(mark[0], mark[1])
        painter.save()
        band = mark[2]
        if band is not None and band_colour is not None:
            r = min(band.height() * 0.18, 3.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(band_colour)
            painter.drawRoundedRect(band.translated(x, baseline_y), r, r)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.restore()
            painter.save()
        if pen_colour is not None:
            pen = painter.pen()
            pen.setColor(pen_colour)
            painter.setPen(pen)
    if box.draw_self is not None:
        box.draw_self(painter, x, baseline_y)
    for child, dx, dy in box.placements:
        paint_box(child, painter, x + dx, baseline_y + dy, show)
    if mark is not None:
        painter.restore()


def collect_slots(
    box: LBox, x: float, baseline_y: float, sink: dict[int, SlotGeometry]
) -> None:
    if box.is_slot and box.node is not None:
        sink[id(box.node)] = SlotGeometry(
            box.node,  # type: ignore[arg-type]
            x,
            baseline_y,
            box.ascent,
            box.descent,
            box.width,
            [x + cx for cx in box.cursor_xs],
        )
    for child, dx, dy in box.placements:
        collect_slots(child, x + dx, baseline_y + dy, sink)


# --------------------------------------------------------------------------- #
# Per-node layout
# --------------------------------------------------------------------------- #

def _layout_node(node: MathNode, base: QFont, base_em: float, style: int) -> LBox:
    if isinstance(node, Atom):
        return _layout_atom(node, base, base_em, style)
    if isinstance(node, Row):
        return _layout_row(node, base, base_em, style)
    if isinstance(node, Fraction):
        return _layout_fraction(node, base, base_em, style)
    if isinstance(node, Root):
        return _layout_root(node, base, base_em, style)
    if isinstance(node, Script):
        return _layout_script(node, base, base_em, style)
    if isinstance(node, BigOp):
        return _layout_bigop(node, base, base_em, style)
    if isinstance(node, Limit):
        return _layout_limit(node, base, base_em, style)
    if isinstance(node, Stack):
        return _layout_stack(node, base, base_em, style)
    if isinstance(node, Brace):
        return _layout_brace(node, base, base_em, style)
    if isinstance(node, ExtArrow):
        return _layout_xarrow(node, base, base_em, style)
    if isinstance(node, Wrap):
        return _layout_wrap(node, base, base_em, style)
    if isinstance(node, Accent):
        return _layout_accent(node, base, base_em, style)
    if isinstance(node, Matrix):
        return _layout_matrix(node, base, base_em, style)
    return LBox(0.0, 0.0, 0.0, node=node)


def _core(node: MathNode | None) -> MathNode | None:
    """What *node* is once its scripts are taken off: ``\\sin`` in ``\\sin^2``."""
    while isinstance(node, Script) and len(node.base.children) == 1:
        node = node.base.children[0]
    return node


def _spacing_class(node: MathNode) -> str:
    """Which of TeX's classes *node* is spaced as."""
    core = _core(node)
    if isinstance(core, Atom):
        if core.pending is not None:
            return "ord"
        return "op" if _is_function(core) else _CLASS_OF.get(core.text, "ord")
    if isinstance(core, ExtArrow):
        return "rel"
    if isinstance(core, Stack) and len(core.base.children) == 1:
        return _spacing_class(core.base.children[0])
    if isinstance(core, (BigOp, Limit)):
        return "op"
    return "inner" if isinstance(core, Matrix) else "ord"


def _bar(node: MathNode) -> str | None:
    core = _core(node)
    if isinstance(core, Atom) and core.pending is None and core.text and core.text in _BARS:
        return core.text
    return None


def _is_blank(node: MathNode) -> bool:
    return isinstance(node, Atom) and node.text.isspace()


def _row_gaps(children: list[MathNode], style: int) -> list[float]:
    """The space before each child, in em."""
    classes = [_spacing_class(child) for child in children]
    for bar in _BARS:
        at = [i for i, child in enumerate(children) if _bar(child) == bar]
        # An odd one out is no pair: the bar of ``P(A|B)``.
        paired = len(at) % 2 == 0
        for n, i in enumerate(at):
            classes[i] = "ord" if not paired else "close" if n % 2 else "open"
        if bar == "∥" and len(at) == 1:
            classes[at[0]] = "rel"
    gaps = []
    before: int | None = None  # the last child that was not a typed space
    for i, child in enumerate(children):
        if _is_blank(child):
            gaps.append(0.0)
            continue
        left = classes[before] if before is not None else None
        if classes[i] == "bin" and left in (None, "op", "bin", "rel", "open", "punct"):
            # A sign with nothing to its left is unary, and hugs its operand:
            # ``-x``, ``x^{-1}``, ``(+3)``.
            classes[i] = "ord"
        gap = 0.0
        if before is not None and left is not None:
            gap = _GAPS.get((left, classes[i]), 0.0)
            after = _core(children[before])
            if style >= SCRIPT and "op" not in (left, classes[i]):
                gap *= _SCRIPT_TIGHT
            if left == "punct" and _is_numeric_atom(_core(child)) and (
                before > 0 and _is_numeric_atom(children[before - 1])
            ):
                gap = 0.0  # a decimal comma
            elif not gap and _is_numeric_atom(after) and classes[i] == "ord":
                core = _core(child)
                if not isinstance(core, Atom) or core.text.isalpha():
                    # Implicit multiplication: a hair of air after a coefficient
                    # (2x, 2π, 2·frac) without splitting multi-digit numbers.
                    gap = 0.06
        gaps.append(gap)
        before = i
    return gaps


def _is_variable(node: MathNode | None) -> bool:
    """A lone Latin letter, set in italic as TeX sets a variable — which is
    what tells ``f(x)`` apart from the words around it."""
    return (
        isinstance(node, Atom)
        and node.latex is None
        and node.pending is None
        and len(node.text) == 1
        and node.text.isascii()
        and node.text.isalpha()
    )


def _is_function(node: MathNode | None) -> bool:
    """``\\sin``, ``\\log``, ``\\lim``…: set upright, apart from what follows."""
    return isinstance(node, Limit) or (isinstance(node, Atom) and node.latex in FUNCTIONS)


def _layout_atom(node: Atom, base: QFont, base_em: float, style: int) -> LBox:
    m = _styled(base, base_em, style)
    text = _SHOWN_AS.get(node.text, node.text)
    font = m.font
    fm = m.fm
    width = fm.horizontalAdvance(text)
    pending = node.pending
    letters = _letter_style if pending is None else None
    table = LETTER_STYLES.get(letters or "")
    if table is not None:
        text = "".join(table.get(ch, ch) for ch in text)
    italic = _is_variable(node) and letters in (None, "boldsymbol")
    bold = letters in ("mathbf", "boldsymbol")
    if italic or bold or table is not None:
        font = QFont(font)
        font.setItalic(italic)
        font.setBold(bold)
        fm = QFontMetricsF(font)
        width = fm.horizontalAdvance(text)

    def draw(painter: QPainter, x: float, y: float) -> None:
        painter.setFont(font)
        if pending is not None:
            painter.save()
            pen = painter.pen()
            pen.setColor(QColor(PENDING_OK if pending == "ok" else PENDING_BAD))
            painter.setPen(pen)
            painter.drawText(QPointF(x, y), text)
            painter.restore()
            return
        painter.drawText(QPointF(x, y), text)

    ink = _ink(font, text)
    scale = m.em / _INK_PROBE_PX
    return LBox(
        width, fm.ascent(), fm.descent(), draw, node=node, glyph=(font, text),
        own_ink=(max(0.0, -ink.top() * scale), max(0.0, ink.bottom() * scale)),
    )


def _layout_row(node: Row, base: QFont, base_em: float, style: int) -> LBox:
    m = _styled(base, base_em, style)
    if not node.children:
        # Empty slot: a small dotted box so it is visible and clickable.
        w = m.em * 0.55
        asc = m.fm.ascent() * 0.7
        desc = m.fm.descent() * 0.7

        def draw_empty(painter: QPainter, x: float, y: float) -> None:
            painter.save()
            pen = painter.pen()
            color = QColor(pen.color())
            color.setAlphaF(0.35)
            pen.setColor(color)
            pen.setWidthF(max(1.0, m.rule * 0.8))
            pen.setStyle(Qt.PenStyle.DotLine)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(QRectF(x + 1, y - asc, w - 2, asc + desc))
            painter.restore()

        return LBox(
            w, asc, desc, draw_empty, node=node, is_slot=True, cursor_xs=[w * 0.5]
        )

    global _mark_context
    outer = _mark_context
    keys = []
    boxes = []
    for child in node.children:
        own = mark_of(child)
        key = (
            None if own[0] == outer[0] else own[0],
            None if own[1] == outer[1] else own[1],
        )
        keys.append(key)
        _mark_context = (key[0] or outer[0], key[1] or outer[1])
        try:
            boxes.append(_layout_node(child, base, base_em, style))
        finally:
            _mark_context = outer
    _size_fences(node.children, boxes, m, base, base_em, style)
    placements: list[tuple[LBox, float, float]] = []
    cursor_x = 0.0
    ascent = 0.0
    descent = 0.0
    cursor_xs = [0.0]
    for box, gap in zip(boxes, _row_gaps(node.children, style)):
        cursor_x += gap * m.em
        placements.append((box, cursor_x, 0.0))
        cursor_x += box.width
        cursor_xs.append(cursor_x)
        ascent = max(ascent, box.ascent)
        descent = max(descent, box.descent)
    _mark_runs(keys, placements, m)

    return LBox(
        cursor_x,
        ascent,
        descent,
        None,
        placements,
        node=node,
        is_slot=True,
        cursor_xs=cursor_xs,
    )


# The colours the row being laid out already sits in (see ``mark_of``).
_mark_context: tuple[str | None, str | None] = (None, None)


def _mark_runs(
    keys: list[tuple[str | None, str | None]],
    placements: list[tuple[LBox, float, float]],
    m: _Metrics,
) -> None:
    """Hand each coloured child its colour, and the first of each highlighted
    run the band behind the whole run — one band, not a stripe per glyph."""
    index = 0
    while index < len(keys):
        key = keys[index]
        end = index + 1
        while end < len(keys) and keys[end] == key:
            end += 1
        if key != (None, None):
            first_box, x0, _ = placements[index]
            last_box, x1, _ = placements[end - 1]
            run = placements[index:end]
            band = None
            if key[1] is not None:
                pad = m.em * 0.08
                ascent = max(b.ascent for b, _, _ in run) + pad
                descent = max(b.descent for b, _, _ in run) + pad
                band = QRectF(-pad, -ascent, x1 + last_box.width - x0 + 2 * pad, ascent + descent)
            for offset, (box, _, _) in enumerate(run):
                box.mark = (key[0], key[1], band if offset == 0 else None)
        index = end


def closer(node: MathNode) -> str | None:
    """The closing bracket *node* is: an atom, or one carrying scripts —
    ``(x+1)^2`` parses with the exponent on the bracket."""
    if isinstance(node, Script) and len(node.base.children) == 1:
        node = node.base.children[0]
    if isinstance(node, Atom) and node.pending is None and node.text in OPENER_OF:
        return node.text
    return None


def _size_fences(
    children: list[MathNode],
    boxes: list[LBox],
    m: _Metrics,
    base: QFont,
    base_em: float,
    style: int,
) -> None:
    """Grow each matched pair of brackets in a row around what it holds.

    A pair taller than a line of text grows with it — TeX's
    ``\\left( … \\right)`` — and a pair stands a step taller than any pair
    or matrix it encloses, so nested brackets read from the outside in. A pair
    that needs neither keeps the font's own glyph. Bars pair up when a row has
    just the two.

    Pairs close innermost first, so each one's contents are already final.
    """
    # What a bracket around plain text reaches past the axis: its own size.
    plain = max(m.fm.ascent() - m.axis, m.fm.descent() + m.axis)
    bars = [i for i, child in enumerate(children) if _bar(child) is not None]
    if len(bars) != 2 or _bar(children[bars[0]]) != _bar(children[bars[1]]):
        bars = []
    stack: list[list] = []  # [index, tallest half-height inside]
    for index, child in enumerate(children):
        if isinstance(child, Atom) and child.pending is None and (
            child.text in _FENCES or index in bars[:1]
        ):
            stack.append([index, 0.0])
            continue
        shut = _bar(child) if index in bars[1:] else closer(child)
        if shut is None:
            core = _core(child)
            if stack and isinstance(core, Matrix) and any(MATRIX_DELIMS.get(core.delim, ())):
                stack[-1][1] = max(stack[-1][1], _reach(boxes[index], m))
            continue
        opener = OPENER_OF.get(shut, shut)
        depth = next(
            (d for d in range(len(stack) - 1, -1, -1)
             if children[stack[d][0]].text == opener),  # type: ignore[attr-defined]
            None,
        )
        if depth is None:
            continue  # a closer with no opener in this row stays as typed
        start, inner = stack[depth]
        del stack[depth:]
        glyph_half = _ink(m.font, opener).height() * m.em / _INK_PROBE_PX / 2.0
        reach = 0.0
        for i in range(start + 1, index):
            if isinstance(children[i], Atom):
                continue  # a line of text, even a bar that outreaches a bracket
            # A fraction is covered to its ends; a square may stand over a bracket.
            spare = glyph_half if isinstance(_core(children[i]), Fraction) else plain
            if (tall := _reach(boxes[i], m)) > spare:
                reach = max(reach, tall)
        half = max(
            glyph_half,
            reach + m.em * 0.06 if reach else 0.0,
            inner + glyph_half * _FENCE_STEP if inner else 0.0,
        )
        if stack:
            stack[-1][1] = max(stack[-1][1], half)
        if half <= glyph_half * 1.01:
            continue
        boxes[start] = _fence_box(opener, half, m, children[start])
        if isinstance(child, Script):
            glyph = child.base.children[0]
            fence = _fence_box(shut, half, m, glyph)
            # Still the editable base slot it was, only taller.
            slot = LBox(fence.width, fence.ascent, fence.descent, None,
                        [(fence, 0.0, 0.0)], node=child.base, is_slot=True,
                        cursor_xs=[0.0, fence.width])
            script_style = _smaller(style)
            sup = _layout_node(child.sup, base, base_em, script_style) if child.sup is not None else None
            sub = _layout_node(child.sub, base, base_em, script_style) if child.sub is not None else None
            boxes[index] = _attach_scripts(slot, sup, sub, m, node=child)
        else:
            boxes[index] = _fence_box(shut, half, m, child)


def _reach(box: LBox, m: _Metrics) -> float:
    """How far *box*'s ink goes from the maths axis, either way."""
    up, down = box.ink
    if box.controls is not None and _room_below:
        down -= GRID_BAR_GAP + GRID_BAR  # the bar under a matrix is not its ink
    return max(up - m.axis, down + m.axis)


def _fence_box(ch: str, half: float, m: _Metrics, node: MathNode) -> LBox:
    """*ch* reaching *half* above and below the maths axis."""
    ink = QFontMetricsF(m.font).tightBoundingRect(ch)
    stretch = 2.0 * half / max(ink.height(), 1e-6)
    # Never shorter than the plain glyph's box, or a line would lose height.
    ascent = max(m.axis + half, m.fm.ascent())
    descent = max(half - m.axis, m.fm.descent())
    extent = (m.axis + half, half - m.axis)
    if stretch <= _FENCE_STRETCH or ch in "⟨⟩":
        font = m.font
        centre = ink.center().y()

        def draw(painter: QPainter, x: float, y: float) -> None:
            painter.save()
            painter.setFont(font)
            # Upwards only: widened too, a bracket thickens into a crescent.
            painter.translate(x, y - m.axis)
            painter.scale(1.0, stretch)
            painter.drawText(QPointF(0.0, -centre), ch)
            painter.restore()

        return LBox(m.fm.horizontalAdvance(ch), ascent, descent, draw, node=node, own_ink=extent)

    def draw_tall(painter: QPainter, x: float, y: float) -> None:
        _draw_delim(painter, ch, x, y - m.axis - half, y - m.axis + half, m)

    return LBox(_delim_width(ch, m), ascent, descent, draw_tall, node=node, own_ink=extent)


def _layout_fraction(node: Fraction, base: QFont, base_em: float, style: int) -> LBox:
    child_style = _smaller(style) if style >= TEXT else style
    m = _styled(base, base_em, style)
    num = _layout_node(node.num, base, base_em, child_style)
    den = _layout_node(node.den, base, base_em, child_style)

    pad = m.em * 0.2
    width = max(num.width, den.width) + 2 * pad
    rule = m.rule
    axis = m.axis
    gap = m.em * 0.1 + rule / 2.0

    # Set by the ink, against a line's worth of it, so that fractions side by
    # side share their baselines whatever letters they hold.
    bar_y = -axis
    cap = _styled(base, base_em, child_style).fm.capHeight()
    num_baseline = bar_y - max(m.em * 0.2, gap + num.ink[1])
    den_baseline = bar_y + max(m.em * 0.17 + cap, gap + den.ink[0])
    ascent = -(num_baseline - num.ascent)
    descent = den_baseline + den.descent

    num_dx = (width - num.width) / 2.0
    den_dx = (width - den.width) / 2.0

    def draw_bar(painter: QPainter, x: float, y: float) -> None:
        painter.save()
        pen = painter.pen()
        pen.setWidthF(rule)
        pen.setStyle(Qt.PenStyle.SolidLine)
        painter.setPen(pen)
        painter.drawLine(
            QPointF(x + pad * 0.5, y + bar_y),
            QPointF(x + width - pad * 0.5, y + bar_y),
        )
        painter.restore()

    return LBox(
        width,
        ascent,
        descent,
        draw_bar,
        [(num, num_dx, num_baseline), (den, den_dx, den_baseline)],
        node=node,
        own_ink=(num.ink[0] - num_baseline, den.ink[1] + den_baseline),
    )


def _layout_root(node: Root, base: QFont, base_em: float, style: int) -> LBox:
    m = _styled(base, base_em, style)
    rad = _layout_node(node.radicand, base, base_em, style)

    rule = m.rule
    gap = m.em * 0.12
    kick = m.em * 0.5
    overhang = m.em * 0.08
    top = -(max(rad.ink[0], m.fm.capHeight()) + gap + rule)
    foot = max(rad.ink[1], m.em * 0.04)
    # Where the tick starts, and the nth-root's index sits.
    tick = top * 0.45

    index_box: LBox | None = None
    index_dx = 0.0
    index_dy = 0.0
    left_pad = 0.0
    # Render the index slot whenever the root *has* one (an nth-root), even when
    # empty, so its box stays visible and tab/click-able. A plain sqrt has
    # ``index is None`` and shows no box.
    if node.index is not None:
        index_box = _layout_node(node.index, base, base_em, SCRIPTSCRIPT)
        left_pad = max(0.0, index_box.width - kick * 0.4)

    body_x = left_pad
    right = body_x + kick + rad.width + overhang
    width = right + m.em * 0.06
    ascent = max(-top, rad.ascent)
    ink_top = -top
    if index_box is not None:
        index_dy = tick - m.em * 0.13 - index_box.ink[1]
        ascent = max(ascent, -(index_dy - index_box.ascent))
        ink_top = max(ink_top, index_box.ink[0] - index_dy)
        index_dx = left_pad + kick * 0.4 - index_box.width
    descent = max(rad.descent, foot)

    def draw_surd(painter: QPainter, x: float, y: float) -> None:
        painter.save()
        pen = painter.pen()
        pen.setWidthF(rule)
        pen.setStyle(Qt.PenStyle.SolidLine)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        painter.setPen(pen)
        bx = x + body_x
        bottom = y + foot
        midy = y + tick
        topy = y + top
        path = QPainterPath()
        path.moveTo(bx, midy)
        path.lineTo(bx + kick * 0.35, bottom)
        path.lineTo(bx + kick * 0.7, topy)
        path.lineTo(x + right, topy)
        painter.drawPath(path)
        painter.restore()

    placements = [(rad, body_x + kick, 0.0)]
    if index_box is not None:
        placements.append((index_box, index_dx, index_dy))

    return LBox(
        width, ascent, descent, draw_surd, placements, node=node, own_ink=(ink_top, foot)
    )


def _layout_script(node: Script, base: QFont, base_em: float, style: int) -> LBox:
    base_box = _layout_node(node.base, base, base_em, style)
    script_style = _smaller(style)
    sup = _layout_node(node.sup, base, base_em, script_style) if node.sup is not None else None
    sub = _layout_node(node.sub, base, base_em, script_style) if node.sub is not None else None
    return _attach_scripts(
        base_box, sup, sub, _styled(base, base_em, style), node=node
    )


def _attach_scripts(
    base_box: LBox,
    sup: LBox | None,
    sub: LBox | None,
    m: _Metrics,
    *,
    node: MathNode,
) -> LBox:
    """*base_box* with *sup* and *sub* set to its right, TeX-style."""
    kern = m.em * 0.05
    script_x = base_box.width + kern
    sup_x = script_x
    sup_shift = m.em * 0.42
    sub_shift = m.em * 0.18
    lone = _lone_glyph(base_box)
    if lone is None:
        # Off something tall, the scripts hang from its corners.
        sup_shift = max(sup_shift, base_box.ink[0] - m.em * 0.28)
        sub_shift = max(sub_shift, base_box.ink[1] + m.em * 0.05)
    else:
        # Clear of a letter that leans out over its own advance: ``f^2``.
        (font, text), dx = lone[0].glyph, lone[1]  # type: ignore[misc]
        lean = dx + _ink(font, text).right() * m.em / _INK_PROBE_PX - base_box.width
        sup_x += max(0.0, lean)
    if sup is not None:
        sup_shift = max(sup_shift, sup.ink[1] + m.fm.xHeight() / 4.0)
    if sub is not None:
        sub_shift = max(sub_shift, sub.ink[0] - m.fm.xHeight() * 0.8)
        if sup is not None:
            sub_shift = max(sub_shift, sub.ink[0] + sup.ink[1] - sup_shift + m.em * 0.08)

    width = script_x
    ascent = base_box.ascent
    descent = base_box.descent
    if sup is not None:
        width = max(width, sup_x + sup.width)
        ascent = max(ascent, sup_shift + sup.ascent)
    if sub is not None:
        width = max(width, script_x + sub.width)
        descent = max(descent, sub_shift + sub.descent)

    placements: list[tuple[LBox, float, float]] = [(base_box, 0.0, 0.0)]
    if sup is not None:
        placements.append((sup, sup_x, -sup_shift))
    if sub is not None:
        placements.append((sub, script_x, sub_shift))

    return LBox(width, ascent, descent, None, placements, node=node)


def _layout_bigop(node: BigOp, base: QFont, base_em: float, style: int) -> LBox:
    """A big operator centred on the maths axis, limits tucked into its
    corners — TeX's inline ``\\sum_a^b``.

    Sized and placed by its *ink*, not its font box: fonts pad a glyph's box
    unevenly (more above than below), so centring the box left the operator
    sitting high on the baseline like a capital letter, its lower limit
    hanging well under the text.
    """
    m = _styled(base, base_em, style)
    glyph = node.glyph()
    ink_height = m.em * (_INTEGRAL_INK if glyph in _INTEGRALS else _OP_INK)
    big = QFont(base)
    big.setPixelSize(max(8, round(_INK_PROBE_PX * ink_height / _ink(base, glyph).height())))
    ink = QFontMetricsF(big).tightBoundingRect(glyph)

    ascent = m.axis + ink.height() / 2.0
    descent = ink.height() / 2.0 - m.axis
    drop = -ascent - ink.top()

    def draw_op(painter: QPainter, x: float, y: float) -> None:
        painter.setFont(big)
        painter.drawText(QPointF(x - ink.left(), y + drop), glyph)

    op = LBox(ink.width(), ascent, descent, draw_op)
    limit_style = _smaller(style)
    upper = _layout_limit_slot(node.upper, base, base_em, limit_style)
    lower = _layout_limit_slot(node.lower, base, base_em, limit_style)
    # Each limit's middle on the operator's corner.
    half_cap = _styled(base, base_em, limit_style).fm.capHeight() / 2.0
    kern = m.em * 0.06
    width = op.width
    placements: list[tuple[LBox, float, float]] = [(op, 0.0, 0.0)]
    if upper is not None:
        shift = ascent - half_cap
        placements.append((upper, op.width + kern, -shift))
        ascent = max(ascent, shift + upper.ascent)
        width = max(width, op.width + kern + upper.width)
    if lower is not None:
        shift = descent + half_cap
        # An integral leans right, so its lower limit tucks in under the lean.
        dx = op.width + (-m.em * 0.12 if glyph in _INTEGRALS else kern)
        placements.append((lower, dx, shift))
        descent = max(descent, shift + lower.descent)
        width = max(width, dx + lower.width)
    return LBox(width, ascent, descent, None, placements, node=node)


def _layout_limit_slot(slot: Row | None, base: QFont, base_em: float, style: int) -> LBox | None:
    # Limits are optional, so an empty one is only a box to type into while
    # the formula is open; anywhere else it would print as a stray square.
    if slot is None or (slot.is_empty() and not _editing):
        return None
    return _layout_node(slot, base, base_em, style)


def _layout_limit(node: Limit, base: QFont, base_em: float, style: int) -> LBox:
    """``lim`` with *var* → *to* centred beneath it, as TeX sets display limits."""
    word = _layout_atom(Atom(node.name(), latex=node.op), base, base_em, style)
    under_style = _smaller(style)
    parts = [_layout_node(node.var, base, base_em, under_style)]
    if node.to is not None:
        parts.append(_layout_atom(Atom("→"), base, base_em, under_style))
        parts.append(_layout_node(node.to, base, base_em, under_style))
    gap = _styled(base, base_em, under_style).em * 0.12
    row: list[tuple[LBox, float, float]] = []
    x = 0.0
    for part in parts:
        row.append((part, x, 0.0))
        x += part.width + gap
    under = LBox(
        x - gap,
        max(p.ascent for p in parts),
        max(p.descent for p in parts),
        None,
        row,
    )
    width = max(word.width, under.width)
    # The word has no descender, so the limit can tuck up into its descent.
    drop = word.descent * 0.5 + under.ascent
    return LBox(
        width,
        word.ascent,
        drop + under.descent,
        None,
        [(word, (width - word.width) / 2.0, 0.0), (under, (width - under.width) / 2.0, drop)],
        node=node,
    )


def _pen(painter: QPainter, width: float) -> None:
    pen = painter.pen()
    pen.setWidthF(width)
    pen.setStyle(Qt.PenStyle.SolidLine)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)


def _layout_stack(node: Stack, base: QFont, base_em: float, style: int) -> LBox:
    """*base* with small rows set centred over and under it."""
    m = _styled(base, base_em, style)
    body = _layout_node(node.base, base, base_em, style)
    small = _smaller(style)
    over = _layout_node(node.over, base, base_em, small) if node.over is not None else None
    under = _layout_node(node.under, base, base_em, small) if node.under is not None else None
    width = max(b.width for b in (body, over, under) if b is not None)
    gap = m.em * 0.14
    top, bottom = body.ink
    placements: list[tuple[LBox, float, float]] = [(body, (width - body.width) / 2.0, 0.0)]
    ascent, descent = body.ascent, body.descent
    if over is not None:
        dy = -(top + gap + over.ink[1])
        placements.append((over, (width - over.width) / 2.0, dy))
        ascent = max(ascent, -dy + over.ascent)
    if under is not None:
        dy = bottom + gap + under.ink[0]
        placements.append((under, (width - under.width) / 2.0, dy))
        descent = max(descent, dy + under.descent)
    return LBox(width, ascent, descent, None, placements, node=node)


def _hbrace(x0: float, x1: float, near: float, far: float) -> QPainterPath:
    """A horizontal curly brace from *x0* to *x1*: ends at *near*, tip at *far*."""
    mid = (near + far) / 2.0
    cx = (x0 + x1) / 2.0
    q = min((x1 - x0) / 4.0, abs(far - near))
    path = QPainterPath()
    path.moveTo(x0, near)
    path.quadTo(x0, mid, x0 + q, mid)
    path.lineTo(cx - q, mid)
    path.quadTo(cx, mid, cx, far)
    path.quadTo(cx, mid, cx + q, mid)
    path.lineTo(x1 - q, mid)
    path.quadTo(x1, mid, x1, near)
    return path


def _layout_brace(node: Brace, base: QFont, base_em: float, style: int) -> LBox:
    m = _styled(base, base_em, style)
    body = _layout_node(node.body, base, base_em, style)
    label = (
        _layout_node(node.label, base, base_em, _smaller(style))
        if node.label is not None
        else None
    )
    width = max(body.width, label.width if label is not None else 0.0)
    body_dx = (width - body.width) / 2.0
    rise = m.em * 0.32
    gap = m.em * 0.08
    rule = m.rule
    if node.over:
        near = -(max(body.ink[0], m.fm.capHeight()) + 2 * gap)
        far = near - rise
    else:
        near = max(body.ink[1], m.fm.descent() * 0.6) + gap
        far = near + rise
    placements: list[tuple[LBox, float, float]] = [(body, body_dx, 0.0)]
    ascent = max(body.ascent, -far + rule)
    descent = max(body.descent, far + rule)
    if label is not None:
        if node.over:
            dy = far - 2 * gap - rule - label.ink[1]
            ascent = max(ascent, -dy + label.ascent)
        else:
            dy = far + 2 * gap + rule + label.ink[0]
            descent = max(descent, dy + label.descent)
        placements.append((label, (width - label.width) / 2.0, dy))
    span = body.width

    def draw(painter: QPainter, x: float, y: float) -> None:
        painter.save()
        _pen(painter, rule)
        left = x + body_dx + rule
        painter.drawPath(_hbrace(left, left + span - 2 * rule, y + near, y + far))
        painter.restore()

    up, down = body.ink
    if node.over:
        up = label.ink[0] - dy if label is not None else rule - far
    else:
        down = label.ink[1] + dy if label is not None else far + rule
    return LBox(width, ascent, descent, draw, placements, node=node, own_ink=(up, down))


def _layout_xarrow(node: ExtArrow, base: QFont, base_em: float, style: int) -> LBox:
    """An arrow on the maths axis, long enough for the labels over and under."""
    m = _styled(base, base_em, style)
    small = _smaller(style)
    above = _layout_node(node.above, base, base_em, small)
    below = _layout_node(node.below, base, base_em, small) if node.below is not None else None
    pad = m.em * 0.3
    width = max(above.width, below.width if below is not None else 0.0) + 2 * pad
    width = max(width, m.em * 1.2)
    rule = m.rule
    head = m.em * 0.2
    gap = m.em * 0.08
    axis = -m.axis
    above_y = axis - head * 0.55 - gap - above.ink[1]
    placements: list[tuple[LBox, float, float]] = [(above, (width - above.width) / 2.0, above_y)]
    ascent = max(m.axis + head, -above_y + above.ascent)
    descent = max(0.0, head * 0.55 - m.axis)
    if below is not None:
        below_y = axis + head * 0.55 + gap + below.ink[0]
        placements.append((below, (width - below.width) / 2.0, below_y))
        descent = max(descent, below_y + below.descent)
    left = node.left

    def draw(painter: QPainter, x: float, y: float) -> None:
        painter.save()
        _pen(painter, rule)
        x0, x1 = x + rule, x + width - rule
        ay = y + axis
        painter.drawLine(QPointF(x0, ay), QPointF(x1, ay))
        tip, back = (x0, x0 + head) if left else (x1, x1 - head)
        path = QPainterPath()
        path.moveTo(back, ay - head * 0.55)
        path.lineTo(tip, ay)
        path.lineTo(back, ay + head * 0.55)
        painter.drawPath(path)
        painter.restore()

    return LBox(width, ascent, descent, draw, placements, node=node)


# The alphabet atoms are set in while a ``\\mathcal``-style wrap lays its body out.
_letter_style: str | None = None


def _layout_wrap(node: Wrap, base: QFont, base_em: float, style: int) -> LBox:
    global _letter_style
    m = _styled(base, base_em, style)
    kind = node.kind
    if kind in WRAP_KINDS["letters"]:
        outer, _letter_style = _letter_style, kind
        try:
            body = _layout_node(node.body, base, base_em, style)
        finally:
            _letter_style = outer
        return LBox(body.width, body.ascent, body.descent, None, [(body, 0.0, 0.0)], node=node)

    body = _layout_node(node.body, base, base_em, style)
    rule = m.rule
    if kind in WRAP_KINDS["words"]:
        # ``\\pmod{n}``: (mod n), set a little apart from what it qualifies.
        parts = [
            (_layout_atom(Atom("("), base, base_em, style), m.em * 0.3),
            (_layout_atom(Atom("mod", latex=r"\bmod"), base, base_em, style), 0.0),
            (body, m.em * 0.25),
            (_layout_atom(Atom(")"), base, base_em, style), 0.0),
        ]
        placements: list[tuple[LBox, float, float]] = []
        x = 0.0
        for box, before in parts:
            x += before
            placements.append((box, x, 0.0))
            x += box.width
        return LBox(
            x,
            max(b.ascent for b, _ in parts),
            max(b.descent for b, _ in parts),
            None,
            placements,
            node=node,
        )

    if kind in WRAP_KINDS["frame"]:
        pad = m.em * 0.28
        width = body.width + 2 * pad
        ascent = body.ascent + pad * 0.5
        descent = body.descent + pad * 0.5

        def draw_frame(painter: QPainter, x: float, y: float) -> None:
            painter.save()
            _pen(painter, rule)
            painter.drawRect(
                QRectF(x + rule / 2, y - ascent + rule / 2, width - rule, ascent + descent - rule)
            )
            painter.restore()

        return LBox(width, ascent, descent, draw_frame, [(body, pad, 0.0)], node=node)

    # A strike through the body's ink, corner to corner.
    top = max(body.ink[0], m.fm.capHeight()) + m.em * 0.1
    bottom = max(body.ink[1], m.fm.descent() * 0.5)
    slashes = {"cancel": (1,), "bcancel": (-1,), "xcancel": (1, -1)}.get(kind, (1,))
    width = body.width

    def draw_strike(painter: QPainter, x: float, y: float) -> None:
        painter.save()
        _pen(painter, rule)
        for slope in slashes:
            low, high = (x, x + width) if slope > 0 else (x + width, x)
            painter.drawLine(QPointF(low, y + bottom), QPointF(high, y - top))
        painter.restore()

    return LBox(
        width, max(body.ascent, top), max(body.descent, bottom), draw_strike,
        [(body, 0.0, 0.0)], node=node, own_ink=(top, bottom),
    )


def _lone_glyph(box: LBox) -> tuple[LBox, float] | None:
    """The one atom *box* consists of, and its x offset, or None."""
    dx = 0.0
    while box.glyph is None:
        if box.draw_self is not None or len(box.placements) != 1:
            return None
        child, child_dx, child_dy = box.placements[0]
        if child_dy:
            return None
        box, dx = child, dx + child_dx
    return box, dx


def _slant(font: QFont) -> float:
    """How far *font* leans: horizontal run per unit of height."""
    if not font.italic():
        return 0.0
    upright = QFont(font)
    upright.setItalic(False)
    leaning, straight = _ink(font, "l"), _ink(upright, "l")
    if leaning.height() <= 0:
        return 0.0
    return max(0.0, (leaning.width() - straight.width()) / leaning.height())


def _layout_accent(node: Accent, base: QFont, base_em: float, style: int) -> LBox:
    m = _styled(base, base_em, style)
    inner = _layout_node(node.nucleus, base, base_em, style)
    rule = m.rule
    gap = m.em * 0.1
    mark_h = m.em * 0.16
    kind = node.kind
    width = inner.width
    full = kind == "overline"
    # The mark sits on the ink, not on the font's ascent, which is room for
    # capitals and accents; over a single letter it leans with an italic too.
    top, shift = inner.ink[0], 0.0
    lone = None if full else _lone_glyph(inner)
    if lone is not None:
        glyph_box, dx = lone
        font, text = glyph_box.glyph
        ink = _ink(font, text)
        scale = _em(font) / _INK_PROBE_PX
        if ink.height() > 0:
            centre = dx + (ink.center().x() + _slant(font) * ink.height() / 2.0) * scale
            shift = centre - width / 2.0
    ascent = max(inner.ascent, top + gap + mark_h)
    descent = inner.descent

    def draw_mark(painter: QPainter, x: float, y: float) -> None:
        painter.save()
        pen = painter.pen()
        pen.setWidthF(rule)
        pen.setStyle(Qt.PenStyle.SolidLine)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        inset = 0.0 if full else min(m.em * 0.1, width * 0.2)
        left = x + inset + shift
        right = x + width - inset + shift
        cx = x + width / 2.0 + shift
        mark_bot = y - top - gap
        mark_top = mark_bot - mark_h
        mid = (mark_top + mark_bot) / 2.0
        if kind in ("bar", "overline"):
            # Raised off a letter's flat top, or bar-over-z reads as =.
            level = mid if lone is not None else mark_bot
            painter.drawLine(QPointF(left, level), QPointF(right, level))
        elif kind == "hat":
            path = QPainterPath()
            path.moveTo(left, mark_bot)
            path.lineTo(cx, mark_top)
            path.lineTo(right, mark_bot)
            painter.drawPath(path)
        elif kind == "vec":
            painter.drawLine(QPointF(left, mid), QPointF(right, mid))
            head = mark_h * 0.7
            path = QPainterPath()
            path.moveTo(right - head, mid - head * 0.55)
            path.lineTo(right, mid)
            path.lineTo(right - head, mid + head * 0.55)
            painter.drawPath(path)
        elif kind in ("dot", "ddot"):
            r = max(rule, m.em * 0.045)
            painter.setBrush(pen.color())
            for dx in (0.0,) if kind == "dot" else (-r * 2.2, r * 2.2):
                painter.drawEllipse(QPointF(cx + dx, mid), r, r)
        elif kind == "tilde":
            w = right - left
            path = QPainterPath()
            path.moveTo(left, mid)
            path.cubicTo(left + w * 0.3, mark_top, left + w * 0.4, mid, cx, mid)
            path.cubicTo(left + w * 0.6, mark_bot, right - w * 0.1, mid, right, mid)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        painter.restore()

    return LBox(
        width, ascent, descent, draw_mark, [(inner, 0.0, 0.0)], node=node,
        own_ink=(top + gap + mark_h, inner.ink[1]),
    )


def _delim_width(ch: str, m: _Metrics) -> float:
    return m.em * _DELIM_WIDTH.get(ch, 0.39) if ch else 0.0


def _draw_delim(
    painter: QPainter, ch: str, x: float, top: float, bot: float, m: _Metrics
) -> None:
    """A tall bracket or bar between *top* and *bot*, in the :func:`_delim_width`
    from *x* — drawn, so its stroke is the same whatever its height."""
    width = _delim_width(ch, m)
    stroke = max(1.0, m.em * 0.065)
    top, bot = top + stroke / 2.0, bot - stroke / 2.0
    h = bot - top
    path = QPainterPath()
    if ch in _BARS:
        off = 0.0 if ch == "|" else m.em * 0.09
        for at in {-off, off}:
            path.moveTo(x + width / 2.0 + at, top)
            path.lineTo(x + width / 2.0 + at, bot)
    else:
        # The side away from the contents, and the side towards them.
        back, front = x + m.em * 0.14, x + width - m.em * 0.05
        if ch in OPENER_OF:
            back, front = x + width - m.em * 0.14, x + m.em * 0.05
        if ch in "()":
            # A cubic reaches three quarters of the way to its handles.
            handle = front + (back - front) / 0.75
            path.moveTo(front, top)
            path.cubicTo(handle, top + h * 0.25, handle, bot - h * 0.25, front, bot)
        elif ch in "{}":
            mid = (top + bot) / 2.0
            spine = (back + front) / 2.0
            bend = min(h * 0.12, m.em * 0.4)
            path.moveTo(front, top)
            path.cubicTo(spine, top, spine, top + bend * 0.4, spine, top + bend)
            path.lineTo(spine, mid - bend)
            path.cubicTo(spine, mid - bend * 0.35, back, mid - bend * 0.45, back, mid)
            path.cubicTo(back, mid + bend * 0.45, spine, mid + bend * 0.35, spine, mid + bend)
            path.lineTo(spine, bot - bend)
            path.cubicTo(spine, bot - bend * 0.4, spine, bot, front, bot)
        else:
            # [ and ], and the floors and ceilings that lack one of the serifs.
            path.moveTo(back if ch in "⌊⌋" else front, top)
            path.lineTo(back, top)
            path.lineTo(back, bot)
            if ch not in "⌈⌉":
                path.lineTo(front, bot)
    painter.save()
    _pen(painter, stroke)
    painter.drawPath(path)
    painter.restore()


def _layout_matrix(node: Matrix, base: QFont, base_em: float, style: int) -> LBox:
    m = _styled(base, base_em, style)
    n_rows = node.n_rows
    n_cols = node.n_cols

    # Lay out cells into a dense grid, padding ragged/short rows with empties.
    grid: list[list[LBox]] = []
    for row in node.rows:
        boxes = [_layout_node(cell, base, base_em, style) for cell in row]
        while len(boxes) < n_cols:
            boxes.append(_layout_node(Row(), base, base_em, style))
        grid.append(boxes)

    # cases: left-aligned cells and a wide value/condition gap (amsmath-like).
    is_cases = node.delim == "cases"
    col_gap = m.em * (1.1 if is_cases else 0.85)
    row_gap = m.em * 0.16
    col_w = [0.0] * n_cols
    row_asc = [0.0] * n_rows
    row_desc = [0.0] * n_rows
    for ri, boxes in enumerate(grid):
        for ci, box in enumerate(boxes):
            col_w[ci] = max(col_w[ci], box.width)
            row_asc[ri] = max(row_asc[ri], box.ascent)
            row_desc[ri] = max(row_desc[ri], box.descent)

    content_h = sum(row_asc[i] + row_desc[i] for i in range(n_rows)) + max(
        0, n_rows - 1
    ) * row_gap
    content_w = sum(col_w) + max(0, n_cols - 1) * col_gap
    axis = m.axis

    open_d, close_d = MATRIX_DELIMS.get(node.delim, ("", ""))
    air = m.em * _DELIM_AIR
    left_pad = _delim_width(open_d, m) + air
    right_pad = _delim_width(close_d, m) + air

    width = content_w + left_pad + right_pad
    ascent = axis + content_h / 2.0
    descent = content_h / 2.0 - axis

    placements: list[tuple[LBox, float, float]] = []
    y = -ascent
    for ri in range(n_rows):
        y += row_asc[ri]
        cx = left_pad
        for ci in range(n_cols):
            box = grid[ri][ci]
            dx = cx if is_cases else cx + (col_w[ci] - box.width) / 2.0
            placements.append((box, dx, y))
            cx += col_w[ci] + col_gap
        y += row_desc[ri] + row_gap

    def draw_delims(painter: QPainter, x: float, yb: float) -> None:
        for ch, at in ((open_d, x), (close_d, x + width - _delim_width(close_d, m))):
            if ch:
                _draw_delim(painter, ch, at, yb - ascent, yb + descent, m)

    if id(node) not in _grids:
        return LBox(width, ascent, descent, draw_delims, placements, node=node)
    height = ascent + descent
    controls = (
        QRectF(0.0, descent + GRID_BAR_GAP, width, GRID_BAR),
        QRectF(width + GRID_BAR_GAP, -ascent, GRID_BAR, height),
        QRectF(-_BRACKET_REACH, -ascent, left_pad + _BRACKET_REACH, height),
        QRectF(width - right_pad, -ascent, right_pad + GRID_BAR_GAP, height),
    )
    room = GRID_BAR_GAP + GRID_BAR
    return LBox(
        width + room,
        ascent,
        descent + (room if _room_below else 0.0),
        draw_delims,
        placements,
        node=node,
        controls=controls,
    )


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #

_editing = False
_grids: frozenset[int] = frozenset()  # ids of the matrices laid out with controls
_room_below = False


def layout_formula(
    root: MathNode,
    base_font: QFont,
    style: int = TEXT,
    *,
    editing: bool = False,
    grids: Iterable[Matrix] = (),
) -> LBox:
    """Lay out a formula tree against ``base_font``; returns the root box.

    ``editing`` is for the formula open in the editor, which shows the empty
    optional slots a finished one leaves out. ``grids`` are the matrices in it
    that get their + bars, and the room for them.
    """
    global _editing, _grids, _room_below
    _editing = editing
    _grids = frozenset(id(matrix) for matrix in grids)
    try:
        box = _layout_node(root, base_font, _em(base_font), style)
        if any(b.controls for b, _x, _y in _walk(box)):
            # Inside a fraction or another matrix the row bar needs room of its
            # own. Under the formula it hangs instead: a line can only be made
            # deeper by as much above, which would move the formula down.
            _room_below = True
            roomy = _layout_node(root, base_font, _em(base_font), style)
            roomy.descent = max(box.descent, roomy.descent - GRID_BAR_GAP - GRID_BAR)
            box = roomy
        return box
    finally:
        _editing = _room_below = False
        _grids = frozenset()


def _walk(box: LBox, x: float = 0.0, y: float = 0.0) -> Iterator[tuple[LBox, float, float]]:
    yield box, x, y
    for child, dx, dy in box.placements:
        yield from _walk(child, x + dx, y + dy)


def grid_controls(box: LBox, matrix: Matrix) -> tuple[QRectF, ...] | None:
    """*matrix*'s + bar below, + bar beside, left bracket and right bracket, in
    equation-local coordinates. Only for one of the ``grids`` of the layout."""
    for found, x, y in _walk(box):
        if found.node is matrix and found.controls is not None:
            return tuple(rect.translated(x, y) for rect in found.controls)
    return None


def slot_map(box: LBox) -> dict[int, SlotGeometry]:
    """Absolute geometry of every slot, keyed by ``id(row)``."""
    sink: dict[int, SlotGeometry] = {}
    collect_slots(box, 0.0, 0.0, sink)
    return sink


def hit_test_slot(
    slots: dict[int, SlotGeometry], px: float, py: float
) -> tuple[SlotGeometry, int] | None:
    """Return the (deepest) slot containing the point + nearest cursor index."""
    best: SlotGeometry | None = None
    for geo in slots.values():
        if geo.left <= px <= geo.left + geo.width and (
            geo.baseline_y - geo.ascent <= py <= geo.baseline_y + geo.descent
        ):
            if best is None or geo.width * (geo.ascent + geo.descent) < best.width * (
                best.ascent + best.descent
            ):
                best = geo
    if best is None:
        return None
    index = min(
        range(len(best.cursor_xs)), key=lambda i: abs(best.cursor_xs[i] - px)
    )
    return best, index


def render_to_image(
    root: MathNode,
    base_font: QFont,
    color: QColor | None = None,
    padding: float = 4.0,
    background: QColor | None = None,
) -> QImage:
    """Render a formula to a standalone image (used for previews/tests)."""
    box = layout_formula(root, base_font)
    w = max(1, int(box.width + 2 * padding))
    h = max(1, int(box.height + 2 * padding))
    image = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(background if background is not None else QColor(0, 0, 0, 0))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    pen = painter.pen()
    pen.setColor(color if color is not None else QColor("#1a1a1a"))
    painter.setPen(pen)
    paint_box(box, painter, padding, padding + box.ascent)
    painter.end()
    return image
