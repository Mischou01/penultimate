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
from typing import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
)

from .math_model import (
    FUNCTIONS,
    Accent,
    Atom,
    BigOp,
    Fraction,
    MATRIX_DELIMS,
    MathNode,
    Matrix,
    Root,
    Row,
    Script,
)


# Tints for the literal run of a `\command` being typed (set on Atom.pending).
PENDING_OK = "#4f9d69"   # recognised, or still a viable prefix
PENDING_BAD = "#cf5a4e"  # cannot resolve to any command/symbol

# Style levels: index into a shrink factor, TeX-style.
DISPLAY, TEXT, SCRIPT, SCRIPTSCRIPT = 0, 1, 2, 3
_SHRINK = {DISPLAY: 1.0, TEXT: 1.0, SCRIPT: 0.72, SCRIPTSCRIPT: 0.55}

# Atom glyphs that get a little air around them.
_BINARY = set("+-−=<>×÷±∓·∗⋆≈≠≤≥≡∼∝→←↔⇒⇐⇔↦∪∩⊕⊗")

# A typed hyphen is a minus sign in maths, and set as one: the hyphen is half
# as wide and sits too low for ``a - b``.
_SHOWN_AS = {"-": "\u2212"}

# How tall a big operator's ink stands, in em: TeX's inline sizes, with the
# integrals, which lean and reach further, taller than the rest.
_OP_INK = 1.2
_INTEGRAL_INK = 1.5
_INTEGRALS = frozenset("∫∬∭∮")
_INK_PROBE_PX = 100

# Brackets that pair up within a row and grow to fit, and nest, around what
# they hold. Bars are left out: ``|a|b|`` cannot say which bar opens.
_FENCES = {"(": ")", "[": "]", "{": "}", "⟨": "⟩", "⌊": "⌋", "⌈": "⌉"}
_OPENER_OF = {close: open_ for open_, close in _FENCES.items()}
# How much taller a pair stands than the tallest pair inside it: about TeX's
# step from one \big size to the next, so ((a+b)c) reads outer from inner.
_FENCE_STEP = 1.3
# A tall bracket widens by only this share of how much it grew, or a bracket
# around a fraction turns into a thick crescent.
_FENCE_WIDEN = 0.4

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
        return pt * 96.0 / 72.0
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

def paint_box(box: LBox, painter: QPainter, x: float, baseline_y: float) -> None:
    if box.draw_self is not None:
        box.draw_self(painter, x, baseline_y)
    for child, dx, dy in box.placements:
        paint_box(child, painter, x + dx, baseline_y + dy)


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
    if isinstance(node, Accent):
        return _layout_accent(node, base, base_em, style)
    if isinstance(node, Matrix):
        return _layout_matrix(node, base, base_em, style)
    return LBox(0.0, 0.0, 0.0, node=node)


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
    return isinstance(node, Atom) and node.latex in FUNCTIONS


def _layout_atom(node: Atom, base: QFont, base_em: float, style: int) -> LBox:
    m = _styled(base, base_em, style)
    text = _SHOWN_AS.get(node.text, node.text)
    font = m.font
    fm = m.fm
    width = fm.horizontalAdvance(text)
    if _is_variable(node):
        font = QFont(font)
        font.setItalic(True)
        fm = QFontMetricsF(font)
        width = fm.horizontalAdvance(text)
    pending = node.pending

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

    return LBox(width, fm.ascent(), fm.descent(), draw, node=node)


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

    boxes = [_layout_node(child, base, base_em, style) for child in node.children]
    _size_fences(node.children, boxes, m, base, base_em, style)
    placements: list[tuple[LBox, float, float]] = []
    cursor_x = 0.0
    ascent = 0.0
    descent = 0.0
    cursor_xs = [0.0]
    prev_binary = False
    prev_child: MathNode | None = None
    for index, child in enumerate(node.children):
        box = boxes[index]
        gap = 0.0
        if index > 0:
            is_binary = isinstance(child, Atom) and child.text in _BINARY
            if is_binary or prev_binary:
                gap = m.em * 0.16
            elif _is_function(child) or (
                _is_function(prev_child)
                and not (isinstance(child, Atom) and child.text in "([")
            ):
                # TeX's thin space around an operator name: ``2\\sin x``,
                # but ``\\sin(x)`` keeps its bracket close.
                gap = m.em * 0.17
            elif _is_numeric_atom(prev_child) and not _is_numeric_atom(child):
                # Implicit multiplication: a hair of air after a coefficient
                # (2x, 2π, 2·frac) without splitting multi-digit numbers.
                gap = m.em * 0.06
        cursor_x += gap
        placements.append((box, cursor_x, 0.0))
        cursor_x += box.width
        cursor_xs.append(cursor_x)
        ascent = max(ascent, box.ascent)
        descent = max(descent, box.descent)
        prev_binary = isinstance(child, Atom) and child.text in _BINARY
        prev_child = child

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


def _closer(node: MathNode) -> str | None:
    """The closing bracket *node* is: an atom, or one carrying scripts —
    ``(x+1)^2`` parses with the exponent on the bracket."""
    if isinstance(node, Script) and len(node.base.children) == 1:
        node = node.base.children[0]
    if isinstance(node, Atom) and node.pending is None and node.text in _OPENER_OF:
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
    it encloses, so nested brackets read from the outside in. A pair that
    needs neither keeps the font's own glyph.

    Pairs close innermost first, so each one's contents are already final.
    """
    # What a bracket around plain text reaches past the axis: its own size.
    plain = max(m.fm.ascent() - m.axis, m.fm.descent() + m.axis)
    stack: list[list] = []  # [index, tallest half-height inside]
    for index, child in enumerate(children):
        if isinstance(child, Atom) and child.pending is None and child.text in _FENCES:
            stack.append([index, 0.0])
            continue
        closer = _closer(child)
        if closer is None:
            continue
        opener = _OPENER_OF[closer]
        depth = next(
            (d for d in range(len(stack) - 1, -1, -1)
             if children[stack[d][0]].text == opener),  # type: ignore[attr-defined]
            None,
        )
        if depth is None:
            continue  # a closer with no opener in this row stays as typed
        start, inner = stack[depth]
        del stack[depth:]
        reach = max(
            [max(b.ascent - m.axis, b.descent + m.axis) for b in boxes[start + 1 : index]],
            default=0.0,
        )
        glyph_half = _ink(m.font, opener).height() * m.em / _INK_PROBE_PX / 2.0
        # Past a line of text, the bracket grows by as much as its contents do.
        half = max(glyph_half + reach - plain, inner * _FENCE_STEP, glyph_half)
        if stack:
            stack[-1][1] = max(stack[-1][1], half)
        if half <= glyph_half * 1.01:
            continue
        boxes[start] = _fence_box(opener, half, m, children[start])
        if isinstance(child, Script):
            glyph = child.base.children[0]
            fence = _fence_box(closer, half, m, glyph)
            # Still the editable base slot it was, only taller.
            slot = LBox(fence.width, fence.ascent, fence.descent, None,
                        [(fence, 0.0, 0.0)], node=child.base, is_slot=True,
                        cursor_xs=[0.0, fence.width])
            script_style = _smaller(style)
            sup = _layout_node(child.sup, base, base_em, script_style) if child.sup is not None else None
            sub = _layout_node(child.sub, base, base_em, script_style) if child.sub is not None else None
            boxes[index] = _attach_scripts(slot, sup, sub, m, node=child)
        else:
            boxes[index] = _fence_box(closer, half, m, child)


def _fence_box(ch: str, half: float, m: _Metrics, node: MathNode) -> LBox:
    """*ch* stretched to reach *half* above and below the maths axis."""
    ink = QFontMetricsF(m.font).tightBoundingRect(ch)
    sy = 2.0 * half / max(ink.height(), 1e-6)
    sx = 1.0 + (sy - 1.0) * _FENCE_WIDEN
    width = m.fm.horizontalAdvance(ch) * sx
    font = m.font
    centre = ink.center().y()

    def draw(painter: QPainter, x: float, y: float) -> None:
        painter.save()
        painter.setFont(font)
        painter.translate(x, y - m.axis)
        painter.scale(sx, sy)
        painter.drawText(QPointF(0.0, -centre), ch)
        painter.restore()

    # Never shorter than the plain glyph's box, or a line would lose height.
    ascent = max(m.axis + half, m.fm.ascent())
    descent = max(half - m.axis, m.fm.descent())
    return LBox(width, ascent, descent, draw, node=node)


def _layout_fraction(node: Fraction, base: QFont, base_em: float, style: int) -> LBox:
    child_style = _smaller(style) if style >= TEXT else style
    m = _styled(base, base_em, style)
    num = _layout_node(node.num, base, base_em, child_style)
    den = _layout_node(node.den, base, base_em, child_style)

    pad = m.em * 0.18
    width = max(num.width, den.width) + 2 * pad
    rule = m.rule
    axis = m.axis
    gap = m.em * 0.16

    bar_y = -axis
    num_baseline = bar_y - gap - num.descent
    den_baseline = bar_y + rule + gap + den.ascent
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
    )


def _layout_root(node: Root, base: QFont, base_em: float, style: int) -> LBox:
    m = _styled(base, base_em, style)
    rad = _layout_node(node.radicand, base, base_em, style)

    rule = m.rule
    gap = m.em * 0.12
    kick = m.em * 0.5
    overhang = m.em * 0.08
    top = -(rad.ascent + gap + rule)

    index_box: LBox | None = None
    index_dx = 0.0
    index_dy = 0.0
    left_pad = 0.0
    # Render the index slot whenever the root *has* one (an nth-root), even when
    # empty, so its box stays visible and tab/click-able. A plain sqrt has
    # ``index is None`` and shows no box.
    if node.index is not None:
        index_box = _layout_node(node.index, base, base_em, SCRIPTSCRIPT)
        left_pad = max(0.0, index_box.width - kick * 0.6)

    body_x = left_pad
    width = body_x + kick + rad.width + overhang
    ascent = -top
    if index_box is not None:
        index_dy = top - m.em * 0.05
        ascent = max(ascent, -(index_dy - index_box.ascent))
        index_dx = max(0.0, body_x - index_box.width * 0.5)
    descent = rad.descent

    def draw_surd(painter: QPainter, x: float, y: float) -> None:
        painter.save()
        pen = painter.pen()
        pen.setWidthF(rule)
        pen.setStyle(Qt.PenStyle.SolidLine)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        painter.setPen(pen)
        bx = x + body_x
        bottom = y + rad.descent * 0.6
        midy = y + (top * 0.45)
        topy = y + top
        path = QPainterPath()
        path.moveTo(bx, midy)
        path.lineTo(bx + kick * 0.35, bottom)
        path.lineTo(bx + kick * 0.7, topy)
        path.lineTo(x + width, topy)
        painter.drawPath(path)
        painter.restore()

    placements = [(rad, body_x + kick, 0.0)]
    if index_box is not None:
        placements.append((index_box, index_dx, index_dy))

    return LBox(width, ascent, descent, draw_surd, placements, node=node)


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
    sup_shift = base_box.ascent * 0.5 + m.em * 0.1
    sub_shift = base_box.descent * 0.3 + m.em * 0.15

    script_w = 0.0
    if sup is not None:
        script_w = max(script_w, sup.width)
    if sub is not None:
        script_w = max(script_w, sub.width)

    width = base_box.width + kern + script_w
    ascent = base_box.ascent
    descent = base_box.descent
    if sup is not None:
        ascent = max(ascent, sup_shift + sup.ascent)
    if sub is not None:
        descent = max(descent, sub_shift + sub.descent)

    script_x = base_box.width + kern
    placements: list[tuple[LBox, float, float]] = [(base_box, 0.0, 0.0)]
    if sup is not None:
        placements.append((sup, script_x, -sup_shift))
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
    upper = _layout_node(node.upper, base, base_em, limit_style) if node.upper is not None else None
    lower = _layout_node(node.lower, base, base_em, limit_style) if node.lower is not None else None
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
    return LBox(width + m.em * 0.08, ascent, descent, None, placements, node=node)


def _layout_accent(node: Accent, base: QFont, base_em: float, style: int) -> LBox:
    m = _styled(base, base_em, style)
    inner = _layout_node(node.nucleus, base, base_em, style)
    rule = m.rule
    gap = m.em * 0.06
    mark_h = m.em * 0.16
    kind = node.kind
    width = inner.width
    ascent = inner.ascent + gap + mark_h
    descent = inner.descent
    full = kind == "overline"

    def draw_mark(painter: QPainter, x: float, y: float) -> None:
        painter.save()
        pen = painter.pen()
        pen.setWidthF(rule)
        pen.setStyle(Qt.PenStyle.SolidLine)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        inset = 0.0 if full else min(m.em * 0.1, width * 0.2)
        left = x + inset
        right = x + width - inset
        cx = x + width / 2.0
        mark_bot = y - inner.ascent - gap
        mark_top = mark_bot - mark_h
        mid = (mark_top + mark_bot) / 2.0
        if kind in ("bar", "overline"):
            painter.drawLine(QPointF(left, mark_bot), QPointF(right, mark_bot))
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
        elif kind == "dot":
            r = max(rule, m.em * 0.045)
            painter.setBrush(pen.color())
            painter.drawEllipse(QPointF(cx, mid), r, r)
        elif kind == "tilde":
            w = right - left
            path = QPainterPath()
            path.moveTo(left, mid)
            path.cubicTo(left + w * 0.3, mark_top, left + w * 0.4, mid, cx, mid)
            path.cubicTo(left + w * 0.6, mark_bot, right - w * 0.1, mid, right, mid)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        painter.restore()

    return LBox(width, ascent, descent, draw_mark, [(inner, 0.0, 0.0)], node=node)


def _draw_delim(
    painter: QPainter, ch: str, x0: float, x1: float, top: float, bot: float, left: bool
) -> None:
    """Draw one matrix delimiter (paren/bracket/brace/bar) into the x/y band."""
    if not ch:  # "" would satisfy the `in` checks below (empty substring)
        return
    if ch == "|":
        midx = (x0 + x1) / 2.0
        painter.drawLine(QPointF(midx, top), QPointF(midx, bot))
        return
    if ch in "[]":
        path = QPainterPath()
        if left:
            path.moveTo(x1, top)
            path.lineTo(x0, top)
            path.lineTo(x0, bot)
            path.lineTo(x1, bot)
        else:
            path.moveTo(x0, top)
            path.lineTo(x1, top)
            path.lineTo(x1, bot)
            path.lineTo(x0, bot)
        painter.drawPath(path)
        return
    if ch in "()":
        h = bot - top
        path = QPainterPath()
        if left:
            path.moveTo(x1, top)
            path.cubicTo(x0, top + h * 0.18, x0, bot - h * 0.18, x1, bot)
        else:
            path.moveTo(x0, top)
            path.cubicTo(x1, top + h * 0.18, x1, bot - h * 0.18, x0, bot)
        painter.drawPath(path)
        return
    if ch in "{}":
        # Real curly brace: hooks at the ends, vertical spine, middle cusp.
        h = bot - top
        mid = (top + bot) / 2.0
        spine = (x0 + x1) / 2.0
        tip = x0 if left else x1
        ear = x1 if left else x0
        bend = h * 0.12
        path = QPainterPath()
        path.moveTo(ear, top)
        path.cubicTo(spine, top, spine, top + bend * 0.4, spine, top + bend)
        path.lineTo(spine, mid - bend)
        path.cubicTo(spine, mid - bend * 0.35, tip, mid - bend * 0.45, tip, mid)
        path.cubicTo(tip, mid + bend * 0.45, spine, mid + bend * 0.35, spine, mid + bend)
        path.lineTo(spine, bot - bend)
        path.cubicTo(spine, bot - bend * 0.4, spine, bot, ear, bot)
        painter.drawPath(path)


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
    col_gap = m.em * (1.1 if is_cases else 0.6)
    row_gap = m.em * 0.35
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
    delim_pad = m.em * 0.4
    bare_pad = m.em * 0.08
    left_pad = delim_pad if open_d else bare_pad
    right_pad = delim_pad if close_d else bare_pad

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
        if not (open_d or close_d):
            return
        painter.save()
        pen = painter.pen()
        pen.setWidthF(max(1.0, m.rule))
        pen.setStyle(Qt.PenStyle.SolidLine)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        top = yb - ascent
        bot = yb + descent
        _draw_delim(
            painter, open_d, x + left_pad * 0.25, x + left_pad * 0.85, top, bot, True
        )
        _draw_delim(
            painter,
            close_d,
            x + width - right_pad * 0.85,
            x + width - right_pad * 0.25,
            top,
            bot,
            False,
        )
        painter.restore()

    return LBox(width, ascent, descent, draw_delims, placements, node=node)


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #

def layout_formula(root: MathNode, base_font: QFont, style: int = TEXT) -> LBox:
    """Lay out a formula tree against ``base_font``; returns the root box."""
    return _layout_node(root, base_font, _em(base_font), style)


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
