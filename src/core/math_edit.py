"""Interactive editing controller for an inline equation.

Owns a slot *cursor* over a live :class:`~src.core.math_model.Row` tree (the
same object held in the text box's registry, so mutating it re-renders for
free) and turns key/mouse input into structural edits: typing into the active
box, Tab/Shift-Tab between the empty boxes, arrow navigation, backspace/unwrap,
and the type-to-build operators ``/`` ``^`` ``_``. It also owns the *selection*
— a run of siblings within one row, which is what makes part of a formula
copyable — and paints the editing decorations (active-slot highlight, selection
band, blinking caret) on top of a laid-out box.

The structural logic is Qt-free and unit-tested; only the optional caret-blink
timer and :meth:`draw_decorations` touch Qt.
"""

from __future__ import annotations

import re
from typing import Callable, Iterable

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QPainter, QPen

from . import feature_use
from .accent import accent as accent_color
from .math_layout import (
    BINARY,
    OPENER_OF,
    LBox,
    SlotGeometry,
    closer,
    hit_test_slot,
    slot_map,
)
from .math_model import (
    Accent,
    Atom,
    BIG_OPS,
    BigOp,
    Brace,
    ExtArrow,
    Fraction,
    Limit,
    MATRIX_DELIMS,
    MathNode,
    Matrix,
    Root,
    Row,
    Script,
    Stack,
    SYMBOL_GLYPHS,
    WRAP_COMMANDS,
    Wrap,
    iter_atoms,
    new_accent,
    new_bigop,
    new_brace,
    new_fraction,
    new_limit,
    new_matrix,
    new_root,
    new_stack,
    new_wrap,
    symbol_atom,
)


# Word-trigger commands: type ``\`` + name + space/Tab/Enter to build these.
_COMMAND_BUILDERS: dict[str, Callable[[], MathNode]] = {
    "frac": new_fraction,
    "sqrt": new_root,
    "dfrac": new_fraction,
    **{cmd[1:]: (lambda c=cmd: new_bigop(c)) for cmd in BIG_OPS},
    "lim": new_limit,
    "liminf": lambda: new_limit(r"\liminf"),
    "limsup": lambda: new_limit(r"\limsup"),
    "hat": lambda: new_accent("hat"),
    "bar": lambda: new_accent("bar"),
    "vec": lambda: new_accent("vec"),
    "dot": lambda: new_accent("dot"),
    "ddot": lambda: new_accent("ddot"),
    "tilde": lambda: new_accent("tilde"),
    "overline": lambda: new_accent("overline"),
    # LaTeX's own names (\pmatrix, \cases …), then ours: one grid that grows as
    # it is typed and takes its brackets from the bar, a vector being one column.
    **{env: (lambda e=env: new_matrix(2, 2, e)) for env in MATRIX_DELIMS},
    "matrix": new_matrix,
    "vector": lambda: new_matrix(2, 1),
    "binom": lambda: new_matrix(2, 1),
    "overset": new_stack,
    "stackrel": new_stack,
    "underset": lambda: new_stack(over=False),
    "overbrace": new_brace,
    "underbrace": lambda: new_brace(over=False),
    "xrightarrow": ExtArrow,
    "xleftarrow": lambda: ExtArrow(left=True),
    **{name: (lambda n=name: new_wrap(n)) for name in WRAP_COMMANDS},
}

# Names that can still grow into a valid command (for green vs red feedback).
_COMMAND_NAMES = set(_COMMAND_BUILDERS) | {cmd[1:] for cmd in SYMBOL_GLYPHS}

# Understood when typed in full, but \matrix is the one to offer.
_UNLISTED = {"pmatrix", "bmatrix", "vmatrix", "Bmatrix"}

# Short glyph/label shown beside each completion. Inline symbols use their glyph
# (resolved from SYMBOL_GLYPHS); the structural builders have no single glyph so
# they get a tiny pictogram of what they insert.
_CONSTRUCT_PREVIEWS: dict[str, str] = {
    "frac": "▢⁄▢",
    "sqrt": "√▢",
    "dfrac": "▢⁄▢",
    **{cmd[1:]: glyph for cmd, glyph in BIG_OPS.items()},
    "hat": "x̂",
    "bar": "x̄",
    "vec": "x⃗",
    "dot": "ẋ",
    "ddot": "ẍ",
    "tilde": "x̃",
    "overline": "x̅",
    "matrix": "(▦)",
    "vector": "(⁝)",
    "binom": "(⁝)",
    "cases": "{▦",
    "overset": "▢̇",
    "stackrel": "▢̇",
    "underset": "▢̣",
    "overbrace": "⏞",
    "underbrace": "⏟",
    "xrightarrow": "⟶",
    "xleftarrow": "⟵",
    "boxed": "▭",
    "cancel": "x̸",
    "bcancel": "x⃥",
    "xcancel": "x⃒",
    "pmod": "(mod)",
    "mathcal": "𝒜",
    "mathscr": "𝒜",
    "mathfrak": "𝔄",
    "mathbb": "𝔸",
    "mathbf": "𝐀",
    "boldsymbol": "𝒙",
}


def _completion_preview(name: str) -> str:
    glyph = SYMBOL_GLYPHS.get("\\" + name)
    if glyph is not None:
        return glyph
    return _CONSTRUCT_PREVIEWS.get(name, "")


def command_suggestions(prefix: str, limit: int = 8) -> list[tuple[str, str]]:
    """``(name, preview)`` completions for a partial ``\\name`` (no backslash).

    Prefix matches rank above substring matches; within each group the shortest
    name wins (so ``\\pi`` beats ``\\varpi``), then alphabetical. Empty prefix
    yields nothing, so a bare ``\\`` never dumps the whole catalogue.
    """
    prefix = prefix.lower()
    if not prefix:
        return []
    names = _COMMAND_NAMES - _UNLISTED
    starts = sorted(
        (n for n in names if n.lower().startswith(prefix)),
        key=lambda n: (len(n), n),
    )
    rest = sorted(
        (
            n
            for n in names
            if prefix in n.lower() and not n.lower().startswith(prefix)
        ),
        key=lambda n: (len(n), n),
    )
    return [(n, _completion_preview(n)) for n in (starts + rest)[:limit]]


def construct_slots(node: MathNode) -> list[Row]:
    """The editable slots a construct exposes, left-to-right / primary-first."""
    if isinstance(node, Fraction):
        return [node.num, node.den]
    if isinstance(node, Root):
        slots = [node.radicand]
        if node.index is not None:
            slots.append(node.index)
        return slots
    if isinstance(node, Script):
        slots = [node.base]
        if node.sup is not None:
            slots.append(node.sup)
        if node.sub is not None:
            slots.append(node.sub)
        return slots
    if isinstance(node, BigOp):
        slots = []
        if node.lower is not None:
            slots.append(node.lower)
        if node.upper is not None:
            slots.append(node.upper)
        return slots
    if isinstance(node, Limit):
        return [node.var] if node.to is None else [node.var, node.to]
    if isinstance(node, Brace):
        return [node.body] if node.label is None else [node.body, node.label]
    if isinstance(node, (Stack, ExtArrow)):
        return vertical_slots(node)
    if isinstance(node, Wrap):
        return [node.body]
    if isinstance(node, Accent):
        return [node.nucleus]
    if isinstance(node, Matrix):
        return [cell for row in node.rows for cell in row]
    return []


def horizontal_slots(node: MathNode) -> list[Row]:
    """The slots Left/Right walk through, in reading order.

    Stacked slots get one stop — a fraction's numerator, a sum's lower limit
    — and Up/Down reach the rest.
    """
    if isinstance(node, Script):
        return [node.base, node.sup if node.sup is not None else node.sub]  # type: ignore[list-item]
    if isinstance(node, Root):
        return [slot for slot in (node.index, node.radicand) if slot is not None]
    if isinstance(node, (Limit, Matrix, Wrap, Accent)):
        return construct_slots(node)
    if isinstance(node, Fraction):
        return [node.num]
    if isinstance(node, Stack):
        return [node.base]
    if isinstance(node, Brace):
        return [node.body]
    if isinstance(node, ExtArrow):
        return [node.above]
    if isinstance(node, BigOp):
        return [slot for slot in (node.lower if node.lower is not None else node.upper,) if slot is not None]
    return []


def vertical_slots(node: MathNode) -> list[Row]:
    """A construct's slots top to bottom, which is the order Up/Down walk."""
    if isinstance(node, Fraction):
        order = [node.num, node.den]
    elif isinstance(node, Script):
        order = [node.sup, node.base, node.sub]
    elif isinstance(node, Stack):
        order = [node.over, node.base, node.under]
    elif isinstance(node, Brace):
        order = [node.label, node.body] if node.over else [node.body, node.label]
    elif isinstance(node, ExtArrow):
        order = [node.above, node.below]
    elif isinstance(node, BigOp):
        order = [node.upper, node.lower]
    else:
        order = []
    return [slot for slot in order if slot is not None]


def _drop_slot(node: MathNode, slot: Row) -> tuple[list[MathNode], int] | None:
    """Take the empty *slot* out of *node*, if *node* can do without it.

    Returns what replaces *node* in its row and where the caret lands among
    it: ``G_`` with nothing in the subscript is ``G`` again, caret after it;
    ``a/`` with nothing under the bar is ``a``. ``None`` when the slot is one
    the construct is made of, such as a matrix cell.
    """
    if isinstance(node, Fraction):
        keep = node.num if slot is node.den else node.den
        return list(keep.children), len(keep.children) if slot is node.den else 0
    if isinstance(node, Script) and slot is not node.base:
        if slot is node.sup:
            node.sup = None
        else:
            node.sub = None
        if node.sup is None and node.sub is None:
            return list(node.base.children), len(node.base.children)
        return [node], 1
    if isinstance(node, Stack) and slot is not node.base:
        if slot is node.over:
            node.over = None
        else:
            node.under = None
        if node.over is None and node.under is None:
            return list(node.base.children), len(node.base.children)
        return [node], 1
    if isinstance(node, Root) and slot is node.index:
        node.index = None
        return [node], 0
    if isinstance(node, BigOp):
        if slot is node.lower:
            node.lower = None
        else:
            node.upper = None
        return [node], 1
    if isinstance(node, Brace) and slot is node.label:
        node.label = None
        return [node], 1
    if isinstance(node, ExtArrow) and slot is node.below:
        node.below = None
        return [node], 1
    return None


def first_slot(node: MathNode) -> Row | None:
    """Where the caret should land right after inserting ``node``."""
    if isinstance(node, Fraction):
        return node.num
    if isinstance(node, Root):
        return node.radicand
    if isinstance(node, Script):
        # Prefer an empty script slot (the new box) over the base.
        if node.sup is not None and node.sup.is_empty():
            return node.sup
        if node.sub is not None and node.sub.is_empty():
            return node.sub
        return node.base
    if isinstance(node, BigOp):
        slots = construct_slots(node)
        return slots[0] if slots else None
    if isinstance(node, Limit):
        return node.var
    if isinstance(node, (Stack, Brace, ExtArrow, Wrap)):
        return construct_slots(node)[0]
    if isinstance(node, Accent):
        return node.nucleus
    if isinstance(node, Matrix):
        for row in node.rows:
            if row:
                return row[0]
        return None
    return None


def iter_slots(root: Row) -> list[Row]:
    """All slots in document order (for Tab navigation)."""
    out: list[Row] = []

    def visit(row: Row) -> None:
        out.append(row)
        for child in row.children:
            for slot in construct_slots(child):
                visit(slot)

    visit(root)
    return out


def owner_of_slot(root: Row, slot: Row) -> tuple[Row, int, MathNode] | None:
    """Return ``(container_row, index, construct)`` owning ``slot``.

    ``container_row[index]`` is the construct whose slot is ``slot``. Returns
    ``None`` when ``slot`` is the root. Uses identity, not value equality (two
    empty rows are equal but distinct).
    """
    result: tuple[Row, int, MathNode] | None = None

    def visit(row: Row) -> None:
        nonlocal result
        for index, child in enumerate(row.children):
            slots = construct_slots(child)
            if any(s is slot for s in slots):
                result = (row, index, child)
                return
            for s in slots:
                visit(s)
                if result is not None:
                    return

    visit(root)
    return result


# Stand-ins for the caret while the formula is written out as latex.
_CARET_A, _CARET_B = "\ue000", "\ue001"
# Where the caret goes, in LaTeX typed into the strip (see take_source).
CARET_MARK = _CARET_A


class MathEditController:
    def __init__(
        self, equation_id: str, root: Row, on_change: Callable[[], None] | None = None
    ) -> None:
        self.equation_id = equation_id
        self.root = root
        self.cursor_row: Row = root
        self.cursor_index: int = len(root.children)
        self.caret_visible = True
        # Typing has moved into the LaTeX strip: the formula shows no caret
        # or slot, so only one place looks like the place you type.
        self.passive = False
        # Selection: a run of siblings in `_sel_row`, from `_sel_anchor` to the
        # cursor. Holding the row (not just the index) means any move to another
        # slot drops the selection on its own, however the caret got there.
        self._sel_row: Row | None = None
        self._sel_anchor = 0
        self._on_change = on_change
        self._kept_grids: list[Matrix] = []
        self._timer = None
        # `\command` autocomplete capture state.
        self._cmd_active = False
        self._cmd_buffer = ""
        self._cmd_anchor_row: Row | None = None
        self._cmd_anchor_index = 0
        # True when the leading `\\` only opened this equation (typed in the
        # document, not inside one) — a trigger, not content.
        self._cmd_trigger = False

    @property
    def command_active(self) -> bool:
        return self._cmd_active

    @property
    def command_buffer(self) -> str:
        """The partial ``\\name`` captured so far (letters only, no backslash)."""
        return self._cmd_buffer if self._cmd_active else ""

    @property
    def command_is_trigger(self) -> bool:
        """True while capturing a ``\\`` that was typed in the document — i.e.
        one that opened this equation rather than being content of it."""
        return self._cmd_active and self._cmd_trigger

    def suggestions(self, limit: int = 8) -> list[tuple[str, str]]:
        """``(name, preview)`` completions for the in-progress ``\\command``."""
        if not self._cmd_active:
            return []
        return command_suggestions(self._cmd_buffer, limit)

    # -- lifecycle ------------------------------------------------------- #
    def attach_blink(self, on_blink: Callable[[], None]) -> None:
        from PySide6.QtCore import QTimer

        self._timer = QTimer()
        self._timer.setInterval(530)
        self._timer.timeout.connect(lambda: self._blink(on_blink))
        self._timer.start()

    def _blink(self, on_blink: Callable[[], None]) -> None:
        self._toggle_caret()
        try:
            on_blink()
        except RuntimeError:
            # What we repaint is a QGraphicsItem, and it can be deleted with an
            # equation still open (page switch, undo, quit) without anything
            # getting the chance to detach us. A dead wrapper raises once a
            # tick, forever, for as long as the timer runs — so it has to end
            # the blink rather than propagate.
            self.detach()

    def detach(self) -> None:
        if self._timer is not None:
            self._timer.stop()
            self._timer = None

    def _toggle_caret(self) -> None:
        self.caret_visible = not self.caret_visible

    def _changed(self) -> None:
        self.caret_visible = True
        self._kept_grids = []
        if self._on_change is not None:
            self._on_change()

    @property
    def grids(self) -> list[Matrix]:
        """The matrices laid out with room for their + bars: the caret's, and
        those a press has just left. Closing up at the press would move the
        formula under the pointer, mid-drag or between two clicks."""
        ctx = self.matrix_context()
        kept = [m for m in self._kept_grids if ctx is None or m is not ctx[0]]
        return kept if ctx is None else [*kept, ctx[0]]

    def _move_caret(self, keep: Iterable[Matrix] = ()) -> None:
        # Cursor moved but tree unchanged: keep caret solid, still repaint.
        self.caret_visible = True
        self._kept_grids = list(keep)
        if self._on_change is not None:
            self._on_change()

    # -- selection ------------------------------------------------------- #
    def selection_range(self) -> tuple[int, int] | None:
        """``(start, end)`` into ``cursor_row.children``, or None if nothing is
        selected.

        A selection is always a contiguous run of siblings in one row. The tree
        has no meaning for "half a numerator and half a denominator", so an
        extension that would cross into a construct takes the construct whole
        instead — the same rule MathQuill and Word's equation editor use.
        """
        row = self._sel_row
        if row is None or row is not self.cursor_row:
            return None
        limit = len(row.children)
        lo, hi = sorted((self._sel_anchor, self.cursor_index))
        lo = max(0, min(lo, limit))
        hi = max(0, min(hi, limit))
        return (lo, hi) if hi > lo else None

    @property
    def has_selection(self) -> bool:
        return self.selection_range() is not None

    def clear_selection(self) -> None:
        self._sel_row = None

    def _begin_selection(self) -> None:
        if self._sel_row is not self.cursor_row:
            self._sel_row = self.cursor_row
            self._sel_anchor = self.cursor_index

    def select_all(self) -> None:
        """Select the caret's row; repeat to climb to the enclosing construct.

        Ctrl+A inside a fraction's numerator means "this box" the first time and
        "the fraction" the next, so a subexpression can be reached without
        having to drag exactly across it.
        """
        row = self.cursor_row
        filled = bool(row.children)
        if filled and self.selection_range() == (0, len(row.children)):
            loc = owner_of_slot(self.root, row)
            if loc is not None:
                container, index, _ = loc
                self.cursor_row = container
                self._sel_row = container
                self._sel_anchor = index
                self.cursor_index = index + 1
                self._move_caret()
                return
        self._sel_row = row
        self._sel_anchor = 0
        self.cursor_index = len(row.children)
        self._move_caret()

    def extend_horizontal(self, right: bool) -> bool:
        """Shift+arrow: grow or shrink the selection inside the current row."""
        self._begin_selection()
        target = self.cursor_index + (1 if right else -1)
        if not 0 <= target <= len(self.cursor_row.children):
            return False
        self.cursor_index = target
        self._move_caret()
        return True

    def _word_edge(self, right: bool) -> int:
        """Where Ctrl+arrow lands in the caret's row: past a run of letters
        and digits, a run of other symbols, or one whole construct."""
        kids = self.cursor_row.children
        i = self.cursor_index

        def kind(j: int) -> str | None:
            node = kids[j] if right else kids[j - 1]
            if not isinstance(node, Atom):
                return None
            return "word" if node.text.lstrip("\\").isalnum() else "symbol"

        def inside(j: int) -> bool:
            return j < len(kids) if right else j > 0

        if not inside(i):
            return i
        step = 1 if right else -1
        first = kind(i)
        i += step
        while first is not None and inside(i) and kind(i) == first:
            i += step
        return i

    def move_word(self, right: bool) -> bool:
        """Ctrl+arrow. At a row's end it moves on as a plain arrow does;
        False at the end of the whole formula."""
        self.clear_selection()
        target = self._word_edge(right)
        if target == self.cursor_index:
            return self.move_horizontal(right)
        self.cursor_index = target
        self._move_caret()
        return True

    def extend_word(self, right: bool) -> bool:
        """Ctrl+Shift+arrow: grow or shrink the selection a word at a time."""
        self._begin_selection()
        target = self._word_edge(right)
        if target == self.cursor_index:
            return False
        self.cursor_index = target
        self._move_caret()
        return True

    def extend_to_point(self, box: LBox, px: float, py: float) -> bool:
        """Drag-select: the moving end follows the pointer.

        Confined to the row the drag started in — the nearest cursor slot by x —
        so dragging down out of a numerator clamps to that row's end rather than
        starting an unrepresentable cross-construct selection.
        """
        self._begin_selection()
        row = self._sel_row
        if row is None:
            return False
        geo: SlotGeometry | None = slot_map(box).get(id(row))
        if geo is None or not geo.cursor_xs:
            return False
        index = min(
            range(len(geo.cursor_xs)), key=lambda i: abs(geo.cursor_xs[i] - px)
        )
        if index == self.cursor_index:
            return True
        keep = self.grids
        self.cursor_row = row
        self.cursor_index = index
        self._move_caret(keep)
        return True

    def selected_nodes(self) -> list[MathNode]:
        """The selected run, as live nodes: serialise them, never re-insert."""
        sel = self.selection_range()
        if sel is None:
            return []
        lo, hi = sel
        return self.cursor_row.children[lo:hi]

    def _take_selection(self) -> list[MathNode] | None:
        """Lift the selected run out of the tree; None when nothing was
        selected. Silent — the caller reports the change."""
        sel = self.selection_range()
        if sel is None:
            return None
        lo, hi = sel
        taken = self.cursor_row.children[lo:hi]
        del self.cursor_row.children[lo:hi]
        self.cursor_index = lo
        self.clear_selection()
        return taken

    def delete_selection(self) -> bool:
        if self._take_selection() is None:
            return False
        self._changed()
        return True

    def insert_nodes(self, nodes: list[MathNode]) -> None:
        """Splice a run in at the caret, replacing any selection.

        Unlike :meth:`insert_node` the caret lands *after* the run rather than
        inside it — pasting a fraction leaves you past it, not in its numerator.
        """
        if not nodes:
            return
        self._take_selection()
        row = self.cursor_row
        row.children[self.cursor_index : self.cursor_index] = list(nodes)
        self.cursor_index += len(nodes)
        self._changed()

    # -- source ---------------------------------------------------------- #
    def take_source(self, row: Row) -> None:
        """Become *row*, parsed from LaTeX typed in the strip. A
        glyph (CARET_MARK) in it marks where the caret goes; without one, the end."""
        self.root.children[:] = row.children
        self.clear_selection()
        self.cursor_row, self.cursor_index = self.root, len(self.root.children)
        for slot in iter_slots(self.root):
            for i, child in enumerate(slot.children):
                if isinstance(child, Atom) and child.text == CARET_MARK:
                    del slot.children[i]
                    self.cursor_row, self.cursor_index = slot, i
                    self._changed()
                    return
        self._changed()

    def source_parts(self) -> tuple[str, str, str]:
        """The formula's latex split at the caret: (before, selected, after).

        Found by writing the formula with stand-in glyphs at the caret (or
        either end of the selection), so the split lands where the caret is
        in the latex too, braces and all.
        """
        row = self.cursor_row
        sel = self.selection_range()
        lo, hi = sel if sel is not None else (self.cursor_index, self.cursor_index)
        lo = min(lo, len(row.children))
        hi = min(hi, len(row.children))
        start, end = Atom(_CARET_A, latex=_CARET_A, pending="caret"), Atom(
            _CARET_B, latex=_CARET_B, pending="caret"
        )
        row.children.insert(hi, end)
        row.children.insert(lo, start)
        try:
            latex = self.root.to_latex()
        finally:
            row.children.remove(start)
            row.children.remove(end)
        before, rest = latex.split(_CARET_A, 1) if _CARET_A in latex else (latex, "")
        selected, after = rest.split(_CARET_B, 1) if _CARET_B in rest else ("", rest)
        # ``\\sin`` then ``x``: the stand-in took the space that keeps them apart.
        if not selected and after[:1].isalpha() and re.search(r"\\[A-Za-z]+$", before):
            before += " "
        return before, selected, after

    # -- colour ---------------------------------------------------------- #
    def marked_atoms(self) -> list[Atom]:
        """The glyphs a colour picked now applies to: the selection, else the
        whole formula."""
        nodes = self.selected_nodes() or [self.root]
        return [a for node in nodes for a in iter_atoms(node) if a.pending is None]

    def is_marked(self, mark: str) -> bool:
        atoms = self.marked_atoms()
        return bool(atoms) and all(a.mark == mark for a in atoms)

    def set_marks(self, *, color: str | None = None, mark: str | None = None,
                  clear_color: bool = False, clear_mark: bool = False) -> bool:
        """Colour or highlight the selection (or, with none, the formula)."""
        atoms = self.marked_atoms()
        if not atoms:
            return False
        feature_use.mark("equation_colour")
        for atom in atoms:
            if color is not None or clear_color:
                atom.color = color
            if mark is not None or clear_mark:
                atom.mark = mark
        self._changed()
        return True

    # -- insertion ------------------------------------------------------- #
    def insert_node(self, node: MathNode) -> None:
        self._take_selection()
        self.cursor_row.children.insert(self.cursor_index, node)
        self.cursor_index += 1
        target = first_slot(node)
        if target is not None:
            self.cursor_row = target
            self.cursor_index = len(target.children)
        self._changed()

    def insert_atom(self, text: str, latex: str | None = None) -> None:
        atom = Atom(text, latex)
        # Typed on from a coloured glyph, it wears the same colour — as words do.
        if self.selection_range() is None and self.cursor_index > 0:
            before = self.cursor_row.children[self.cursor_index - 1]
            if isinstance(before, Atom) and before.pending is None:
                atom.color, atom.mark = before.color, before.mark
        self.insert_node(atom)

    def type_char(self, ch: str) -> None:
        if self._cmd_active:
            self._type_in_command(ch)
            return
        if ch == "\\":
            self.begin_command()
        elif ch == "/":
            self._build_fraction()
        elif ch == "^":
            self._build_script(sup=True)
        elif ch == "_":
            self._build_script(sup=False)
        elif ch == "&" and self.next_matrix_cell():
            return
        elif ch:
            self.insert_atom(ch)

    # -- \command autocomplete ------------------------------------------- #
    def begin_command(self, *, trigger: bool = False) -> None:
        """Start capturing a ``\\name`` command; literal chars stay visible.

        *trigger* marks a backslash that was typed in the document and only
        opened this equation. It still shows while capturing — that is the
        only cue you are in command mode — but it is dropped rather than left
        behind once the run turns out not to be a command.
        """
        self._cmd_active = True
        self._cmd_buffer = ""
        self._cmd_trigger = trigger
        self._cmd_anchor_row = self.cursor_row
        self._cmd_anchor_index = self.cursor_index
        self.insert_atom("\\")
        self._refresh_command_highlight()

    def _type_in_command(self, ch: str) -> None:
        if ch.isalpha():
            self._cmd_buffer += ch
            self.insert_atom(ch)
            self._refresh_command_highlight()
            return
        if ch in (" ", "\t"):
            self.commit_command()
            return
        # A non-letter ends the command, then is processed on its own.
        self.commit_command()
        if ch:
            self.type_char(ch)

    # -- command feedback (green = resolves/viable, red = dead) ----------- #
    def _pending_atoms(self) -> list[Atom]:
        """The literal ``\\name`` atoms shown while capturing a command."""
        if not self._cmd_active or self._cmd_anchor_row is None:
            return []
        start = self._cmd_anchor_index
        end = start + 1 + len(self._cmd_buffer)
        return [
            a
            for a in self._cmd_anchor_row.children[start:end]
            if isinstance(a, Atom)
        ]

    def _command_recognizable(self, buffer: str) -> bool:
        """True while ``buffer`` is still a prefix of (or an exact) command."""
        if buffer == "":
            return True
        if buffer in _COMMAND_BUILDERS or ("\\" + buffer) in SYMBOL_GLYPHS:
            return True
        return any(name.startswith(buffer) for name in _COMMAND_NAMES)

    def _refresh_command_highlight(self) -> None:
        status = "ok" if self._command_recognizable(self._cmd_buffer) else "bad"
        for atom in self._pending_atoms():
            atom.pending = status

    def _clear_pending(self) -> None:
        for atom in self._pending_atoms():
            atom.pending = None

    def command_is_whole_equation(self) -> bool:
        """True when the pending ``\\name`` run is the entire equation.

        Lets the host discard an equation that was auto-started by typing
        ``\\`` if the user immediately abandons the command (Escape), so no
        stray backslash is left behind in the text.
        """
        if not self._cmd_active or self._cmd_anchor_row is not self.root:
            return False
        return len(self._pending_atoms()) == len(self.root.children)

    def _command_node(self, buffer: str) -> MathNode | None:
        builder = _COMMAND_BUILDERS.get(buffer)
        if builder is not None:
            return builder()
        token = "\\" + buffer
        if token in SYMBOL_GLYPHS:
            return symbol_atom(token)
        return None

    def commit_command(self, name: str | None = None) -> bool:
        """Resolve the pending ``\\name`` into a node; unknown names stay literal.

        ``name`` overrides what was typed — used when accepting a suggestion
        (e.g. typed ``\\inf`` but picked ``\\infty``). The literal run removed
        from the document is always what was actually typed, not ``name``.
        """
        if not self._cmd_active:
            return False
        typed = self._cmd_buffer
        target = name if name is not None else typed
        anchor_row = self._cmd_anchor_row
        anchor_index = self._cmd_anchor_index
        node = self._command_node(target)
        if node is None or anchor_row is None:
            # Unknown name: keep it literal, but drop the pending tint.
            self._clear_pending()
            self._end_capture()
            self._drop_trigger_backslash(anchor_row, anchor_index)
            return False
        self._end_capture()
        self._cmd_trigger = False
        # Drop the literal run we showed while typing (backslash + letters).
        del anchor_row.children[anchor_index : anchor_index + 1 + len(typed)]
        self.cursor_row = anchor_row
        self.cursor_index = anchor_index
        self.insert_node(node)
        return True

    def cancel_command(self) -> None:
        """Abandon command capture, leaving the literal text as typed."""
        anchor_row = self._cmd_anchor_row
        anchor_index = self._cmd_anchor_index
        self._clear_pending()
        self._end_capture()
        self._drop_trigger_backslash(anchor_row, anchor_index)
        self._move_caret()

    def _end_capture(self) -> None:
        self._cmd_active = False
        self._cmd_buffer = ""
        self._cmd_anchor_row = None

    def _drop_trigger_backslash(self, row: Row | None, index: int) -> None:
        """Remove a trigger ``\\`` that never became a command.

        Typing ``\\`` in the document means "start an equation here"; only
        inside one does it mean "a command follows". So when the run fizzles —
        ``\\x^2``, ``\\hello``, a bare ``\\`` — the letters stay and the
        backslash goes, instead of lingering as text nobody typed on purpose.
        """
        if not self._cmd_trigger:
            return
        self._cmd_trigger = False
        if row is None or index >= len(row.children):
            return
        atom = row.children[index]
        if not isinstance(atom, Atom) or atom.text != "\\":
            return
        del row.children[index]
        if self.cursor_row is row and self.cursor_index > index:
            self.cursor_index -= 1
        self._changed()

    def _pop_preceding(self) -> MathNode | None:
        if self.cursor_index > 0:
            self.cursor_index -= 1
            return self.cursor_row.children.pop(self.cursor_index)
        return None

    def _pop_term(self) -> list[MathNode]:
        """Take the term before the caret, for ``/`` to put over the bar.

        A term runs back to the last operator, comma or opening bracket —
        ``12``, ``2x``, ``\\sin x`` — and a closing bracket takes its whole
        group, ``(a+b)``. Right after an operator there is no term at all.
        """
        row = self.cursor_row.children
        start = self.cursor_index
        depth: list[str] = []
        while start > 0:
            node = row[start - 1]
            glyph = node.text if isinstance(node, Atom) else None
            shut = closer(node)
            if shut is not None and not (shut == "|" and depth and depth[-1] == "|"):
                depth.append(shut)
            elif glyph is not None and depth and glyph == OPENER_OF[depth[-1]]:
                depth.pop()
            elif not depth and glyph is not None and (
                glyph in BINARY or glyph in ",;" or glyph in OPENER_OF.values()
            ):
                break
            start -= 1
        if depth:
            # An unmatched bracket: take just what precedes the caret.
            start = self.cursor_index - 1 if self.cursor_index else 0
        term = row[start : self.cursor_index]
        del row[start : self.cursor_index]
        self.cursor_index = start
        return term

    def _build_fraction(self) -> None:
        # A selection is what the operator applies to: select `x+1`, press `/`,
        # and the run you highlighted becomes the numerator.
        numerator = self._take_selection()
        if numerator is None:
            numerator = self._pop_term()
        frac = Fraction(Row(numerator), Row())
        self.cursor_row.children.insert(self.cursor_index, frac)
        self.cursor_index += 1
        # Land in the numerator if it is empty, else the denominator.
        target = frac.num if not numerator else frac.den
        self.cursor_row = target
        self.cursor_index = len(target.children)
        self._changed()

    def _build_script(self, sup: bool) -> None:
        taken = self._take_selection()
        if taken is not None:
            # The highlighted run is the base being raised or lowered.
            script = Script(
                Row(taken), sup=Row() if sup else None, sub=None if sup else Row()
            )
            self.cursor_row.children.insert(self.cursor_index, script)
            self.cursor_index += 1
            target = script.sup if sup else script.sub
            self.cursor_row = target if target is not None else script.base
            self.cursor_index = len(self.cursor_row.children)
            self._changed()
            return
        if self._stack_script(sup):
            return
        prev = self._pop_preceding()
        if isinstance(prev, Script):
            script = prev
            if sup and script.sup is None:
                script.sup = Row()
            elif not sup and script.sub is None:
                script.sub = Row()
        else:
            base = Row([prev] if prev is not None else [])
            script = Script(base, sup=Row() if sup else None, sub=None if sup else Row())
        self.cursor_row.children.insert(self.cursor_index, script)
        self.cursor_index += 1
        target = script.sup if sup else script.sub
        if target is None:
            target = script.base
        self.cursor_row = target
        self.cursor_index = len(target.children)
        self._changed()

    def _stack_script(self, sup: bool) -> bool:
        """``^`` at the end of a subscript (or ``_`` at the end of a
        superscript) lands on the same base, stacked: ``O_2^+`` reads as LaTeX
        reads it, a charge over the 2 of O₂, rather than a + raised off the 2.

        Only while that base has no such script yet; once it has, the key
        scripts what the caret follows, as anywhere else.
        """
        row = self.cursor_row
        if not row.children or self.cursor_index != len(row.children):
            return False
        loc = owner_of_slot(self.root, row)
        if loc is None or not isinstance(loc[2], Script):
            return False
        script = loc[2]
        if row is not (script.sub if sup else script.sup):
            return False
        target = script.sup if sup else script.sub
        if target is not None and not target.is_empty():
            return False
        if target is None:
            target = Row()
            if sup:
                script.sup = target
            else:
                script.sub = target
        self.cursor_row = target
        self.cursor_index = len(target.children)
        self._changed()
        return True

    # -- deletion -------------------------------------------------------- #
    def backspace(self) -> None:
        if self.delete_selection():
            return
        if self._cmd_active:
            if self._cmd_buffer:
                self._cmd_buffer = self._cmd_buffer[:-1]
            else:
                # Deleting the leading backslash ends command capture.
                self._cmd_active = False
                self._cmd_anchor_row = None
                self._cmd_trigger = False
        if self.cursor_index > 0:
            prev = self.cursor_row.children[self.cursor_index - 1]
            if not self._cmd_active and self._enter(prev, at_end=True):
                return
            del self.cursor_row.children[self.cursor_index - 1]
            self.cursor_index -= 1
            if self._cmd_active:
                self._refresh_command_highlight()
            self._changed()
            return
        self._delete_at_slot_edge(forward=False)

    def delete(self) -> None:
        """Forward delete: the mirror of :meth:`backspace`."""
        if self.delete_selection():
            return
        row = self.cursor_row
        if self.cursor_index < len(row.children):
            if self._enter(row.children[self.cursor_index], at_end=False):
                return
            del row.children[self.cursor_index]
            self._changed()
            return
        self._delete_at_slot_edge(forward=True)

    def _enter(self, node: MathNode, at_end: bool) -> bool:
        """Step into a construct the caret is deleting towards.

        Deleting goes a character at a time, so ``x²`` loses its 2 before its
        exponent box, rather than vanishing whole with its base. A construct
        with nothing in it is not entered: it goes in one keystroke.
        """
        slots = construct_slots(node)
        if not slots or all(slot.is_empty() for slot in slots):
            return False
        if isinstance(node, Stack):
            slot = node.base
        elif at_end and isinstance(node, Root):
            slot = node.radicand
        else:
            slot = slots[-1] if at_end else slots[0]
        self.cursor_row = slot
        self.cursor_index = len(slot.children) if at_end else 0
        self._move_caret()
        return True

    def _delete_at_slot_edge(self, forward: bool) -> None:
        loc = owner_of_slot(self.root, self.cursor_row)
        if loc is None:
            return
        container, index, construct = loc
        slot = self.cursor_row
        slots = construct_slots(construct)
        if all(s.is_empty() for s in slots):
            del container.children[index]
            self._land(container, index)
            return
        if slot.is_empty():
            dropped = _drop_slot(construct, slot)
            if dropped is not None:
                nodes, offset = dropped
                container.children[index : index + 1] = nodes
                self._land(container, index + offset)
                return
            if isinstance(construct, Matrix) and self._drop_empty_line(forward):
                return
            # A box the construct can't do without: move on to its neighbour.
            at = next(i for i, s in enumerate(slots) if s is slot)
            step = at + (1 if forward else -1)
            if 0 <= step < len(slots):
                self.cursor_row = slots[step]
                self.cursor_index = 0 if forward else len(slots[step].children)
                self._move_caret()
                return
        self.cursor_row = container
        self.cursor_index = index + (1 if forward else 0)
        self._move_caret()

    def _land(self, row: Row, index: int) -> None:
        self.cursor_row = row
        self.cursor_index = index
        self._changed()

    # -- navigation ------------------------------------------------------ #
    def tab(self, forward: bool = True) -> None:
        self.clear_selection()
        slots = iter_slots(self.root)
        ids = [id(s) for s in slots]
        try:
            cur = ids.index(id(self.cursor_row))
        except ValueError:
            cur = 0
        nxt = (cur + (1 if forward else -1)) % len(slots)
        self.cursor_row = slots[nxt]
        self.cursor_index = len(self.cursor_row.children)
        self._move_caret()

    def move_horizontal(self, right: bool) -> bool:
        sel = self.selection_range()
        if sel is not None:
            # An arrow out of a selection collapses to the end it points at.
            self.cursor_index = sel[1] if right else sel[0]
            self.clear_selection()
            self._move_caret()
            return True
        row = self.cursor_row
        # Step into a construct rather than over it, so the keyboard reaches
        # an exponent or a numerator as well as a click does.
        if right and self.cursor_index < len(row.children):
            slots = horizontal_slots(row.children[self.cursor_index])
            if slots:
                self.cursor_row, self.cursor_index = slots[0], 0
            else:
                self.cursor_index += 1
            self._move_caret()
            return True
        if not right and self.cursor_index > 0:
            slots = horizontal_slots(row.children[self.cursor_index - 1])
            if slots:
                self.cursor_row = slots[-1]
                self.cursor_index = len(slots[-1].children)
            else:
                self.cursor_index -= 1
            self._move_caret()
            return True
        loc = owner_of_slot(self.root, row)
        if loc is None:
            return False
        container, index, construct = loc
        # On to the slot beside this one, or out of the construct.
        order = [id(slot) for slot in horizontal_slots(construct)]
        at = order.index(id(row)) if id(row) in order else -1
        step = at + (1 if right else -1)
        if at >= 0 and 0 <= step < len(order):
            target = horizontal_slots(construct)[step]
            self.cursor_row = target
            self.cursor_index = 0 if right else len(target.children)
            self._move_caret()
            return True
        self.cursor_row = container
        self.cursor_index = index + (1 if right else 0)
        self._move_caret()
        return True

    def move_vertical(self, down: bool) -> bool:
        self.clear_selection()
        loc = owner_of_slot(self.root, self.cursor_row)
        if loc is None:
            return False
        _, _, construct = loc
        slots = vertical_slots(construct)
        if isinstance(construct, Matrix):
            column = next(
                c for row in construct.rows for c, cell in enumerate(row)
                if cell is self.cursor_row
            )
            slots = [row[column] for row in construct.rows if column < len(row)]
        order = [id(slot) for slot in slots]
        if id(self.cursor_row) not in order:
            return False
        j = order.index(id(self.cursor_row)) + (1 if down else -1)
        if not 0 <= j < len(order):
            return False
        target = slots[j]
        self.cursor_row = target
        self.cursor_index = min(self.cursor_index, len(target.children))
        self._move_caret()
        return True

    # -- matrix structure ------------------------------------------------ #
    def matrix_context(self) -> tuple[Matrix, int, int] | None:
        """``(matrix, row, col)`` of the innermost cell around the caret, which
        may be deeper in it: under a fraction bar, in an exponent."""
        slot = self.cursor_row
        while (loc := owner_of_slot(self.root, slot)) is not None:
            container, _, construct = loc
            if isinstance(construct, Matrix):
                for r, row in enumerate(construct.rows):
                    for c, cell in enumerate(row):
                        if cell is slot:
                            return construct, r, c
            slot = container
        return None

    @property
    def in_matrix(self) -> bool:
        return self.matrix_context() is not None

    def _normalize_matrix(self, matrix: Matrix) -> None:
        """Pad ragged rows so every row has ``n_cols`` cells."""
        cols = matrix.n_cols
        for row in matrix.rows:
            while len(row) < cols:
                row.append(Row())

    def next_matrix_row(self) -> bool:
        """Enter: to the start of the row below, a new one unless it is empty."""
        ctx = self.matrix_context()
        if ctx is None:
            return False
        matrix, r, _ = ctx
        self.clear_selection()
        below = matrix.rows[r + 1] if r + 1 < matrix.n_rows else None
        if not below or not all(cell.is_empty() for cell in below):
            self.add_matrix_row(below=True)
        self._land(matrix.rows[r + 1][0], 0)
        return True

    def next_matrix_cell(self) -> bool:
        """``&``: to the cell on the right, in a new column after the last."""
        ctx = self.matrix_context()
        if ctx is None:
            return False
        matrix, r, c = ctx
        self.clear_selection()
        if c + 1 >= matrix.n_cols:
            return self.add_matrix_column(after=True)
        self._normalize_matrix(matrix)
        cell = matrix.rows[r][c + 1]
        self._land(cell, len(cell.children))
        return True

    def _drop_empty_line(self, forward: bool) -> bool:
        """Take out the caret's row from its first cell, or else its column, if
        nothing is in it. Not a second column: a new matrix has one, and
        Backspace there is someone going back to fix the first."""
        ctx = self.matrix_context()
        if ctx is None:
            return False
        matrix, r, c = ctx
        self._normalize_matrix(matrix)
        rows = matrix.rows
        if c == 0 and len(rows) > 1 and all(cell.is_empty() for cell in rows[r]):
            del rows[r]
            back = r > 0 and not forward
            cell = rows[r - 1][-1] if back else rows[min(r, len(rows) - 1)][0]
        elif matrix.n_cols > 2 and all(row[c].is_empty() for row in rows):
            for row in rows:
                del row[c]
            back = c > 0 and not forward
            cell = rows[r][c - 1] if back else rows[r][min(c, matrix.n_cols - 1)]
        else:
            return False
        self._land(cell, len(cell.children) if back else 0)
        return True

    def set_matrix_brackets(self, delim: str) -> bool:
        ctx = self.matrix_context()
        if ctx is None or delim not in MATRIX_DELIMS:
            return False
        ctx[0].delim = delim
        self._changed()
        return True

    def add_matrix_row(self, below: bool = True) -> bool:
        ctx = self.matrix_context()
        if ctx is None:
            return False
        matrix, r, c = ctx
        self._normalize_matrix(matrix)
        new_row = [Row() for _ in range(matrix.n_cols)]
        at = r + 1 if below else r
        matrix.rows.insert(at, new_row)
        self.cursor_row = new_row[min(c, len(new_row) - 1)]
        self.cursor_index = 0
        self._changed()
        return True

    def add_matrix_column(self, after: bool = True) -> bool:
        ctx = self.matrix_context()
        if ctx is None:
            return False
        matrix, r, c = ctx
        self._normalize_matrix(matrix)
        at = c + 1 if after else c
        for row in matrix.rows:
            row.insert(min(at, len(row)), Row())
        self.cursor_row = matrix.rows[r][min(at, len(matrix.rows[r]) - 1)]
        self.cursor_index = 0
        self._changed()
        return True

    def remove_matrix_row(self) -> bool:
        ctx = self.matrix_context()
        if ctx is None or len(ctx[0].rows) <= 1:
            return False
        matrix, r, c = ctx
        del matrix.rows[r]
        nr = min(r, len(matrix.rows) - 1)
        self.cursor_row = matrix.rows[nr][min(c, len(matrix.rows[nr]) - 1)]
        self.cursor_index = len(self.cursor_row.children)
        self._changed()
        return True

    def remove_matrix_column(self) -> bool:
        ctx = self.matrix_context()
        if ctx is None or ctx[0].n_cols <= 1:
            return False
        matrix, r, c = ctx
        self._normalize_matrix(matrix)
        for row in matrix.rows:
            del row[c]
        nc = min(c, matrix.n_cols - 1)
        self.cursor_row = matrix.rows[r][nc]
        self.cursor_index = len(self.cursor_row.children)
        self._changed()
        return True

    def move_to_point(self, box: LBox, px: float, py: float) -> bool:
        hit = hit_test_slot(slot_map(box), px, py)
        if hit is None:
            return False
        self.clear_selection()
        geo, index = hit
        keep = self.grids
        self.cursor_row = geo.row
        self.cursor_index = index
        self._move_caret(keep)
        return True

    # -- decorations ----------------------------------------------------- #
    def draw_decorations(
        self, painter: QPainter, ox: float, baseline_y: float, box: LBox
    ) -> None:
        geo: SlotGeometry | None = slot_map(box).get(id(self.cursor_row))
        if geo is None or self.passive:
            return
        top = baseline_y + geo.baseline_y - geo.ascent
        height = geo.ascent + geo.descent
        painter.save()
        highlight = QColor(accent_color("border"))
        highlight.setAlphaF(0.10)
        painter.fillRect(
            QRectF(ox + geo.left - 1, top, geo.width + 2, height), highlight
        )
        sel = self.selection_range()
        if sel is not None:
            # The band replaces the caret rather than joining it: a blink under
            # a highlight reads as a second, competing cursor.
            if len(geo.cursor_xs) > sel[1]:
                band = QColor(accent_color("border"))
                band.setAlphaF(0.30)
                x0 = ox + geo.cursor_xs[sel[0]]
                x1 = ox + geo.cursor_xs[sel[1]]
                painter.fillRect(QRectF(x0, top, x1 - x0, height), band)
        elif self.caret_visible:
            i = min(self.cursor_index, len(geo.cursor_xs) - 1)
            cx = ox + geo.cursor_xs[i]
            pen = QPen(QColor(accent_color("border")))
            pen.setWidthF(1.4)
            painter.setPen(pen)
            painter.drawLine(QPointF(cx, top), QPointF(cx, top + height))
        painter.restore()
