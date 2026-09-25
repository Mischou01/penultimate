"""Structured math expression model for the interactive equation editor.

Qt-free on purpose: this is the pure data layer that the layout/render
(`math_layout.py`) and the inline editor (`math_object.py`) build on, and it is
the on-disk representation persisted with a text box.

A formula is a tree of :class:`MathNode`. The two cross-cutting types are:

* :class:`Row` -- an ordered run of nodes. The whole formula is a ``Row`` and
  every editable *slot* (a fraction numerator, a radicand, a script, ...) is a
  ``Row``. An empty ``Row`` is exactly the "empty box" the user tabs into.
* :class:`Atom` -- one indivisible glyph: a letter, digit, operator or a named
  symbol (Greek, ``\\cdot`` ...). ``text`` is what gets drawn; ``latex`` is the
  source token when it differs from the glyph.

Everything round-trips three ways: ``to_latex`` / ``from_latex`` for interop and
type-to-build, and ``to_dict`` / ``from_dict`` for the save file.

Scope: Fraction, Root (incl. nth-root), Script (sup/sub), BigOp
(sum/int/prod with limits), Accent (hat/bar/vec/dot/tilde/overline), Matrix
(p/b/v-matrix and the cases/piecewise environment), plus the Greek + symbol
palette.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable


# --------------------------------------------------------------------------- #
# Symbol palette
# --------------------------------------------------------------------------- #
# Single source of truth for named glyphs. ``canvas_scene`` should eventually
# import these instead of carrying its own copies. Each entry is latex -> glyph.

GREEK: dict[str, str] = {
    r"\alpha": "α",
    r"\beta": "β",
    r"\gamma": "γ",
    r"\delta": "δ",
    r"\epsilon": "ε",
    r"\zeta": "ζ",
    r"\eta": "η",
    r"\theta": "θ",
    r"\iota": "ι",
    r"\kappa": "κ",
    r"\lambda": "λ",
    r"\mu": "μ",
    r"\nu": "ν",
    r"\xi": "ξ",
    r"\pi": "π",
    r"\rho": "ρ",
    r"\sigma": "σ",
    r"\tau": "τ",
    r"\upsilon": "υ",
    r"\phi": "φ",
    r"\chi": "χ",
    r"\psi": "ψ",
    r"\omega": "ω",
    # Variant lowercase letterforms.
    r"\varepsilon": "ε",
    r"\vartheta": "ϑ",
    r"\varkappa": "ϰ",
    r"\varphi": "ϕ",
    r"\varrho": "ϱ",
    r"\varpi": "ϖ",
    r"\varsigma": "ς",
    r"\Gamma": "Γ",
    r"\Delta": "Δ",
    r"\Theta": "Θ",
    r"\Lambda": "Λ",
    r"\Xi": "Ξ",
    r"\Pi": "Π",
    r"\Sigma": "Σ",
    r"\Upsilon": "Υ",
    r"\Phi": "Φ",
    r"\Psi": "Ψ",
    r"\Omega": "Ω",
}

OPERATORS: dict[str, str] = {
    r"\cdot": "·",
    r"\times": "×",
    r"\div": "÷",
    r"\pm": "±",
    r"\mp": "∓",
    r"\ast": "∗",
    r"\star": "⋆",
    r"\circ": "∘",
    r"\bullet": "∙",
    r"\oplus": "⊕",
    r"\otimes": "⊗",
    r"\setminus": "∖",
    r"\wedge": "∧",
    r"\vee": "∨",
    r"\neg": "¬",
    r"\dagger": "†",
}

RELATIONS: dict[str, str] = {
    r"\neq": "≠",
    r"\leq": "≤",
    r"\geq": "≥",
    r"\approx": "≈",
    r"\equiv": "≡",
    r"\sim": "∼",
    r"\propto": "∝",
    r"\in": "∈",
    r"\notin": "∉",
    r"\subset": "⊂",
    r"\subseteq": "⊆",
    r"\cup": "∪",
    r"\cap": "∩",
    r"\supset": "⊃",
    r"\supseteq": "⊇",
    r"\ni": "∋",
    r"\ll": "≪",
    r"\gg": "≫",
    r"\cong": "≅",
    r"\simeq": "≃",
    r"\perp": "⊥",
    r"\parallel": "∥",
    r"\mid": "∣",
}

ARROWS: dict[str, str] = {
    r"\rightarrow": "→",
    r"\leftarrow": "←",
    r"\leftrightarrow": "↔",
    r"\Rightarrow": "⇒",
    r"\Leftarrow": "⇐",
    r"\Leftrightarrow": "⇔",
    r"\to": "→",
    r"\mapsto": "↦",
    r"\longrightarrow": "⟶",
    r"\implies": "⟹",
    r"\iff": "⟺",
    r"\uparrow": "↑",
    r"\downarrow": "↓",
}

MISC: dict[str, str] = {
    r"\infty": "∞",
    r"\partial": "∂",
    r"\nabla": "∇",
    r"\forall": "∀",
    r"\exists": "∃",
    r"\emptyset": "∅",
    r"\angle": "∠",
    r"\degree": "°",
    r"\hbar": "ℏ",
    r"\ell": "ℓ",
    r"\Re": "ℜ",
    r"\Im": "ℑ",
    r"\aleph": "ℵ",
    r"\cdots": "⋯",
    r"\ldots": "…",
    r"\vdots": "⋮",
    r"\ddots": "⋱",
    r"\prime": "′",
    r"\langle": "⟨",
    r"\rangle": "⟩",
    r"\lfloor": "⌊",
    r"\rfloor": "⌋",
    r"\lceil": "⌈",
    r"\rceil": "⌉",
    r"\therefore": "∴",
    r"\because": "∵",
}

# Operator names, drawn upright as words with a thin space after them.
FUNCTIONS: dict[str, str] = {
    "\\" + name: name
    for name in (
        "sin cos tan cot sec csc arcsin arccos arctan sinh cosh tanh coth "
        "log ln exp lim max min sup inf det gcd arg deg dim ker Pr"
    ).split()
}

# Shorter spellings LaTeX accepts for symbols above. They type and parse, but
# a formula written back out uses the full name.
ALIASES: dict[str, str] = {
    r"\le": "≤",
    r"\ge": "≥",
    r"\ne": "≠",
    r"\gets": "←",
    r"\land": "∧",
    r"\lor": "∨",
    r"\lnot": "¬",
    r"\dots": "…",
    r"\bot": "⊥",
    r"\varnothing": "∅",
}

# Blackboard-bold number sets. Typed with the short \R-style command, rendered
# as the unicode double-struck glyph, but serialised as honest \mathbb{X} latex
# (see SET_LATEX + symbol_atom). \mathbb{X} also parses back to these.
SETS: dict[str, str] = {
    r"\R": "ℝ",
    r"\C": "ℂ",
    r"\N": "ℕ",
    r"\Z": "ℤ",
    r"\Q": "ℚ",
}
SET_LATEX: dict[str, str] = {cmd: r"\mathbb{" + cmd[1:] + "}" for cmd in SETS}

# Large operators rendered as BigOp (own node) rather than inline atoms.
BIG_OPS: dict[str, str] = {
    r"\sum": "∑",
    r"\prod": "∏",
    r"\int": "∫",
    r"\iint": "∬",
    r"\iiint": "∭",
    r"\oint": "∮",
    r"\bigcup": "⋃",
    r"\bigcap": "⋂",
}

# Flat latex -> glyph map for inline (atom) symbols, used by the parser.
SYMBOL_GLYPHS: dict[str, str] = {
    **GREEK,
    **OPERATORS,
    **RELATIONS,
    **ARROWS,
    **MISC,
    **SETS,
}
# Reverse map glyph -> latex, for serialising atoms back to latex.
GLYPH_TO_LATEX: dict[str, str] = {glyph: cmd for cmd, glyph in SYMBOL_GLYPHS.items()}
SYMBOL_GLYPHS.update(FUNCTIONS)
SYMBOL_GLYPHS.update(ALIASES)

# Categorised data the insertion dropdown builds itself from. Each item is the
# latex command; the UI resolves the glyph for the button face.
PALETTE: dict[str, list[str]] = {
    "Greek": list(GREEK),
    "Operators": list(OPERATORS),
    "Relations": list(RELATIONS),
    "Arrows": list(ARROWS),
    "Misc": list(MISC),
    "Sets": list(SETS),
    "Functions": list(FUNCTIONS),
}


# --------------------------------------------------------------------------- #
# Nodes
# --------------------------------------------------------------------------- #

_FROM_DICT: dict[str, Callable[[dict], "MathNode"]] = {}


def _register(type_name: str) -> Callable[[type], type]:
    def deco(cls: type) -> type:
        cls.TYPE = type_name  # type: ignore[attr-defined]
        _FROM_DICT[type_name] = cls.from_dict  # type: ignore[attr-defined]
        return cls

    return deco


class MathNode:
    """Base class for every node in a formula tree."""

    TYPE: str = "node"

    def to_latex(self) -> str:  # pragma: no cover - abstract
        raise NotImplementedError

    def to_dict(self) -> dict:  # pragma: no cover - abstract
        raise NotImplementedError

    @staticmethod
    def from_dict(data: dict) -> "MathNode":
        ctor = _FROM_DICT.get(data.get("type", ""))
        if ctor is None:
            raise ValueError(f"unknown math node type: {data.get('type')!r}")
        return ctor(data)


@_register("atom")
@dataclass
class Atom(MathNode):
    """A single drawn glyph. ``latex`` overrides ``text`` when serialising."""

    text: str
    latex: str | None = None
    # Transient editor flag while a `\command` is being typed: "ok" (recognised
    # or still a viable prefix → green) or "bad" (cannot resolve → red), so the
    # layout can tint the literal run. Never serialised; excluded from equality.
    pending: str | None = field(default=None, compare=False)

    def to_latex(self) -> str:
        if self.latex is not None:
            return self.latex
        text = self.text
        return GLYPH_TO_LATEX.get(text, _ESCAPED.get(text, text))

    def to_dict(self) -> dict:
        out: dict = {"type": "atom", "text": self.text}
        if self.latex is not None:
            out["latex"] = self.latex
        return out

    @staticmethod
    def from_dict(data: dict) -> "Atom":
        return Atom(text=data["text"], latex=data.get("latex"))


@_register("row")
@dataclass
class Row(MathNode):
    """An ordered run of nodes. Also serves as an editable slot."""

    children: list[MathNode] = field(default_factory=list)

    def is_empty(self) -> bool:
        return len(self.children) == 0

    def to_latex(self) -> str:
        out = ""
        previous = ""
        for child in self.children:
            piece = child.to_latex()
            # ``\\sin`` then ``x`` must not fuse into the command ``\\sinx``.
            if piece[:1].isalpha() and _ENDS_IN_COMMAND.search(previous):
                out += " "
            out += piece
            previous = piece
        return out

    def to_dict(self) -> dict:
        return {
            "type": "row",
            "children": [child.to_dict() for child in self.children],
        }

    @staticmethod
    def from_dict(data: dict) -> "Row":
        return Row([MathNode.from_dict(c) for c in data.get("children", [])])


_ENDS_IN_COMMAND = re.compile(r"\\[A-Za-z]+$")

# Characters that mean something to LaTeX, typed as themselves.
_ESCAPED = {c: "\\" + c for c in "{}&%#$"}
_ESCAPED["‖"] = r"\|"


def _grouped_latex(row: Row) -> str:
    """Latex for a row used as a script base, wrapped in braces if ambiguous."""
    if len(row.children) == 1:
        return row.children[0].to_latex()
    return "{" + row.to_latex() + "}"


@_register("frac")
@dataclass
class Fraction(MathNode):
    num: Row = field(default_factory=Row)
    den: Row = field(default_factory=Row)

    def to_latex(self) -> str:
        return r"\frac{" + self.num.to_latex() + "}{" + self.den.to_latex() + "}"

    def to_dict(self) -> dict:
        return {"type": "frac", "num": self.num.to_dict(), "den": self.den.to_dict()}

    @staticmethod
    def from_dict(data: dict) -> "Fraction":
        return Fraction(Row.from_dict(data["num"]), Row.from_dict(data["den"]))


@_register("root")
@dataclass
class Root(MathNode):
    radicand: Row = field(default_factory=Row)
    index: Row | None = None  # None => square root

    def to_latex(self) -> str:
        if self.index is not None and not self.index.is_empty():
            return r"\sqrt[" + self.index.to_latex() + "]{" + self.radicand.to_latex() + "}"
        return r"\sqrt{" + self.radicand.to_latex() + "}"

    def to_dict(self) -> dict:
        out: dict = {"type": "root", "radicand": self.radicand.to_dict()}
        if self.index is not None:
            out["index"] = self.index.to_dict()
        return out

    @staticmethod
    def from_dict(data: dict) -> "Root":
        index = data.get("index")
        return Root(
            Row.from_dict(data["radicand"]),
            Row.from_dict(index) if index is not None else None,
        )


@_register("script")
@dataclass
class Script(MathNode):
    """A nucleus with an optional superscript and/or subscript."""

    base: Row = field(default_factory=Row)
    sup: Row | None = None
    sub: Row | None = None

    def to_latex(self) -> str:
        out = _grouped_latex(self.base)
        if self.sub is not None and not self.sub.is_empty():
            out += "_{" + self.sub.to_latex() + "}"
        if self.sup is not None and not self.sup.is_empty():
            out += "^{" + self.sup.to_latex() + "}"
        return out

    def to_dict(self) -> dict:
        out: dict = {"type": "script", "base": self.base.to_dict()}
        if self.sup is not None:
            out["sup"] = self.sup.to_dict()
        if self.sub is not None:
            out["sub"] = self.sub.to_dict()
        return out

    @staticmethod
    def from_dict(data: dict) -> "Script":
        sup = data.get("sup")
        sub = data.get("sub")
        return Script(
            Row.from_dict(data["base"]),
            Row.from_dict(sup) if sup is not None else None,
            Row.from_dict(sub) if sub is not None else None,
        )


@_register("bigop")
@dataclass
class BigOp(MathNode):
    """A large operator (sum/prod/int/...) with optional stacked limits."""

    op: str = r"\sum"  # latex command; glyph resolved via BIG_OPS
    lower: Row | None = None
    upper: Row | None = None

    def glyph(self) -> str:
        return BIG_OPS.get(self.op, self.op)

    def to_latex(self) -> str:
        out = self.op
        if self.lower is not None and not self.lower.is_empty():
            out += "_{" + self.lower.to_latex() + "}"
        if self.upper is not None and not self.upper.is_empty():
            out += "^{" + self.upper.to_latex() + "}"
        return out

    def to_dict(self) -> dict:
        out: dict = {"type": "bigop", "op": self.op}
        if self.lower is not None:
            out["lower"] = self.lower.to_dict()
        if self.upper is not None:
            out["upper"] = self.upper.to_dict()
        return out

    @staticmethod
    def from_dict(data: dict) -> "BigOp":
        lower = data.get("lower")
        upper = data.get("upper")
        return BigOp(
            data.get("op", r"\sum"),
            Row.from_dict(lower) if lower is not None else None,
            Row.from_dict(upper) if upper is not None else None,
        )


# latex command per accent kind; the glyph/mark itself is drawn by the layout.
ACCENT_LATEX: dict[str, str] = {
    "hat": r"\hat",
    "bar": r"\bar",
    "vec": r"\vec",
    "dot": r"\dot",
    "tilde": r"\tilde",
    "overline": r"\overline",
}


@_register("accent")
@dataclass
class Accent(MathNode):
    """A nucleus decorated with a mark above it (hat/bar/vec/dot/tilde)."""

    nucleus: Row = field(default_factory=Row)
    kind: str = "hat"

    def to_latex(self) -> str:
        cmd = ACCENT_LATEX.get(self.kind, r"\hat")
        return cmd + "{" + self.nucleus.to_latex() + "}"

    def to_dict(self) -> dict:
        return {"type": "accent", "kind": self.kind, "nucleus": self.nucleus.to_dict()}

    @staticmethod
    def from_dict(data: dict) -> "Accent":
        return Accent(Row.from_dict(data["nucleus"]), data.get("kind", "hat"))


# matrix environment name -> (open delimiter, close delimiter).
# "cases" is the piecewise environment: a lone left brace, left-aligned cells.
MATRIX_DELIMS: dict[str, tuple[str, str]] = {
    "matrix": ("", ""),
    "pmatrix": ("(", ")"),
    "bmatrix": ("[", "]"),
    "vmatrix": ("|", "|"),
    "Bmatrix": ("{", "}"),
    "cases": ("{", ""),
}


@_register("matrix")
@dataclass
class Matrix(MathNode):
    """A grid of cells (each an editable Row) with optional bracket delimiters."""

    rows: list[list[Row]] = field(default_factory=list)
    delim: str = "pmatrix"

    @property
    def n_rows(self) -> int:
        return len(self.rows)

    @property
    def n_cols(self) -> int:
        return max((len(r) for r in self.rows), default=0)

    def to_latex(self) -> str:
        body = r" \\ ".join(
            " & ".join(cell.to_latex() for cell in row) for row in self.rows
        )
        env = self.delim if self.delim in MATRIX_DELIMS else "matrix"
        return r"\begin{" + env + "}" + body + r"\end{" + env + "}"

    def to_dict(self) -> dict:
        return {
            "type": "matrix",
            "delim": self.delim,
            "rows": [[cell.to_dict() for cell in row] for row in self.rows],
        }

    @staticmethod
    def from_dict(data: dict) -> "Matrix":
        return Matrix(
            [[Row.from_dict(c) for c in row] for row in data.get("rows", [])],
            data.get("delim", "pmatrix"),
        )


# --------------------------------------------------------------------------- #
# Construction helpers (used by the palette and type-to-build)
# --------------------------------------------------------------------------- #

def new_fraction() -> Fraction:
    return Fraction(Row(), Row())


def new_root(nth: bool = False) -> Root:
    return Root(Row(), Row() if nth else None)


def new_script(sup: bool = True) -> Script:
    return Script(Row(), sup=Row() if sup else None, sub=None if sup else Row())


def new_bigop(op: str, limits: bool = True) -> BigOp:
    return BigOp(op, lower=Row() if limits else None, upper=Row() if limits else None)


def new_accent(kind: str = "hat") -> Accent:
    return Accent(Row(), kind)


def new_matrix(rows: int = 2, cols: int = 2, delim: str = "pmatrix") -> Matrix:
    return Matrix([[Row() for _ in range(cols)] for _ in range(rows)], delim)


def symbol_atom(latex_cmd: str) -> Atom:
    """Build an atom for a named symbol, e.g. ``symbol_atom(r"\\alpha")``."""
    glyph = SYMBOL_GLYPHS.get(latex_cmd, latex_cmd)
    if latex_cmd not in SYMBOL_GLYPHS:
        return Atom(text=glyph, latex=None)
    if latex_cmd in ALIASES:
        return Atom(text=glyph, latex=GLYPH_TO_LATEX[glyph])
    # Number sets render from the short \R-style key but serialise as \mathbb{R}.
    return Atom(text=glyph, latex=SET_LATEX.get(latex_cmd, latex_cmd))


# --------------------------------------------------------------------------- #
# LaTeX parser  (latex string -> Row)
# --------------------------------------------------------------------------- #

# Multi-letter operators we expose as BigOp nodes; everything else maps to atoms.
_BIG_OP_NAMES = set(BIG_OPS)

# latex command -> accent kind, e.g. ``\hat`` -> ``hat``.
_ACCENT_BY_CMD = {cmd: kind for kind, cmd in ACCENT_LATEX.items()}
_ACCENT_BY_CMD.update(
    {r"\widehat": "hat", r"\widetilde": "tilde", r"\overrightarrow": "vec"}
)

# Commands that only size or style what follows. The layout decides both.
_IGNORED = {
    "\\" + name
    for name in (
        "left right middle displaystyle textstyle limits nolimits ! "
        "big Big bigg Bigg bigl bigr Bigl Bigr biggl biggr Biggl Biggr"
    ).split()
}

# Spacing commands, kept as a space of about the width LaTeX gives them.
_SPACES = {
    r"\,": "\u2009",
    r"\:": "\u205f",
    r"\;": "\u2004",
    "\\ ": " ",
    r"\quad": "\u2003",
    r"\qquad": "\u2003\u2003",
}

# Commands whose argument is shown as it is written, upright.
_TEXT_COMMANDS = {
    "\\" + name
    for name in (
        "text textrm textbf textit mathrm mathbf mathit mathsf mathcal "
        "boldsymbol operatorname"
    ).split()
}

# Other spellings of a delimiter glyph.
_DELIMITERS = {
    r"\vert": "|",
    r"\lvert": "|",
    r"\rvert": "|",
    r"\Vert": "‖",
    r"\|": "‖",
    r"\lVert": "‖",
    r"\rVert": "‖",
    r"\lbrace": "{",
    r"\rbrace": "}",
}


def _split_matrix_rows(body: str) -> list[str]:
    """Split a matrix body on top-level ``\\\\`` row separators."""
    rows: list[str] = []
    depth = 0
    last = 0
    i = 0
    n = len(body)
    while i < n:
        ch = body[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif ch == "\\" and depth == 0 and i + 1 < n and body[i + 1] == "\\":
            rows.append(body[last:i])
            i += 2
            last = i
            continue
        elif ch == "\\":
            i += 1  # an escaped brace or & is not structure
        i += 1
    rows.append(body[last:])
    return rows


def _split_matrix_cells(row: str) -> list[str]:
    """Split a matrix row on top-level ``&`` column separators."""
    cells: list[str] = []
    depth = 0
    last = 0
    i = 0
    while i < len(row):
        ch = row[i]
        if ch == "\\":
            i += 1
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif ch == "&" and depth == 0:
            cells.append(row[last:i])
            last = i + 1
        i += 1
    cells.append(row[last:])
    return cells


def from_latex(source: str) -> Row:
    """Parse a latex string into a :class:`Row`.

    Best-effort and tolerant: anything it does not understand is dropped or kept
    as literal atoms rather than raising, so partial/typed input never crashes
    the editor. Recognises ``\\frac``, ``\\sqrt`` (incl. ``[index]``), ``^``/``_``
    scripts, the big operators, ``\\text`` and every palette symbol.
    """

    source = source.strip()
    # Pasted maths usually still wears the delimiters that put it in maths mode.
    for opener, closer in (("$$", "$$"), ("$", "$"), (r"\(", r"\)"), (r"\[", r"\]")):
        inner = source[len(opener) : len(source) - len(closer)]
        if source.startswith(opener) and source.endswith(closer) and inner.strip():
            source = inner
            break
    parser = _Parser(source)
    row = parser.parse_row()
    return row


class _Parser:
    def __init__(self, source: str) -> None:
        self.s = source
        self.i = 0
        self.n = len(source)

    # -- low level ------------------------------------------------------- #
    def _skip_ws(self) -> None:
        while self.i < self.n and self.s[self.i].isspace():
            self.i += 1

    def _read_braced(self) -> str | None:
        """Consume a ``{...}`` group, return inner text (cursor past ``}``)."""
        if self.i >= self.n or self.s[self.i] != "{":
            return None
        depth = 0
        start = self.i + 1
        j = self.i
        while j < self.n:
            ch = self.s[j]
            if ch == "\\":
                j += 1
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    self.i = j + 1
                    return self.s[start:j]
            j += 1
        # Unbalanced: consume the rest.
        self.i = self.n
        return self.s[start:]

    def _read_command_name(self) -> str:
        # self.s[self.i] == '\\'
        j = self.i + 1
        if j < self.n and not self.s[j].isalpha():
            # control symbol like \{ or \, -- return the single char command
            self.i = j + 1
            return self.s[self.i - 2 : self.i]
        while j < self.n and self.s[j].isalpha():
            j += 1
        name = self.s[self.i : j]
        self.i = j
        return name

    # -- argument as a single nucleus (for scripts / sqrt no-brace) ------- #
    def _read_arg_row(self) -> Row:
        self._skip_ws()
        if self.i >= self.n:
            return Row()
        ch = self.s[self.i]
        if ch == "{":
            inner = self._read_braced() or ""
            return _Parser(inner).parse_row()
        if ch == "\\":
            node = self._parse_command()
            return Row([node] if node is not None else [])
        self.i += 1
        return Row([Atom(ch)])

    # -- commands -------------------------------------------------------- #
    def _parse_command(self) -> MathNode | None:
        cmd = self._read_command_name()

        if cmd in _IGNORED:
            # A following delimiter stays as an atom; the layout sizes it.
            return None

        if cmd in _SPACES:
            return Atom(_SPACES[cmd], latex=cmd)

        if cmd in _DELIMITERS:
            return Atom(_DELIMITERS[cmd])

        if cmd in (r"\frac", r"\dfrac", r"\tfrac"):
            num_raw = self._read_braced_arg()
            den_raw = self._read_braced_arg()
            return Fraction(
                _Parser(num_raw).parse_row(),
                _Parser(den_raw).parse_row(),
            )

        if cmd == r"\sqrt":
            index: Row | None = None
            self._skip_ws()
            if self.i < self.n and self.s[self.i] == "[":
                index = _Parser(self._read_bracketed()).parse_row()
            radicand = self._read_arg_row()
            return Root(radicand, index)

        if cmd == r"\binom":
            top = _Parser(self._read_braced_arg()).parse_row()
            bottom = _Parser(self._read_braced_arg()).parse_row()
            return Matrix([[top], [bottom]], "pmatrix")

        if cmd in _TEXT_COMMANDS:
            content = self._read_braced_arg()
            return Atom(content, latex=cmd + "{" + content + "}") if content else None

        if cmd == r"\mathbb":
            self._skip_ws()
            arg = (self._read_braced() or "").strip()
            set_cmd = "\\" + arg
            if set_cmd in SETS:
                return symbol_atom(set_cmd)
            return Atom(arg) if arg else None

        if cmd == r"\begin":
            env = self._read_braced() or ""
            return self._parse_matrix(env)

        if cmd in _BIG_OP_NAMES:
            return BigOp(cmd)

        if cmd in _ACCENT_BY_CMD:
            return Accent(self._read_arg_row(), _ACCENT_BY_CMD[cmd])

        if cmd in SYMBOL_GLYPHS:
            # Route through symbol_atom so number sets keep their \mathbb latex.
            return symbol_atom(cmd)

        # Unknown command: surface it literally without the backslash noise.
        name = cmd[1:] if cmd.startswith("\\") else cmd
        return Atom(name) if name else None

    def _parse_matrix(self, env: str) -> MathNode:
        # Capture the raw body up to the matching ``\end{...}`` (honouring nesting).
        start = self.i
        depth = 1
        body_end = self.n
        while self.i < self.n:
            if self.s.startswith(r"\begin", self.i):
                depth += 1
                self.i += len(r"\begin")
            elif self.s.startswith(r"\end", self.i):
                depth -= 1
                if depth == 0:
                    body_end = self.i
                    self.i += len(r"\end")
                    self._read_braced()  # consume the {env} after \end
                    break
                self.i += len(r"\end")
            else:
                self.i += 1
        body = self.s[start:body_end]
        delim = env if env in MATRIX_DELIMS else "matrix"
        raw_rows = _split_matrix_rows(body)
        rows = [
            [_Parser(cell).parse_row() for cell in _split_matrix_cells(raw)]
            for raw in raw_rows
        ]
        # Drop the empty row a final ``\\`` leaves; ``a & \\ & `` is a real row.
        if len(rows) > 1 and not raw_rows[-1].strip():
            rows.pop()
        return Matrix(rows, delim)

    def _read_braced_arg(self) -> str:
        self._skip_ws()
        return self._read_braced() or ""

    def _read_bracketed(self) -> str:
        # self.s[self.i] == '['
        depth = 0
        start = self.i + 1
        j = self.i
        while j < self.n:
            ch = self.s[j]
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    self.i = j + 1
                    return self.s[start:j]
            j += 1
        self.i = self.n
        return self.s[start:]

    # -- scripts --------------------------------------------------------- #
    def _attach_script(self, children: list[MathNode], is_sup: bool) -> None:
        arg = self._read_arg_row()
        nucleus = children.pop() if children else None

        # Hang limits off a big operator directly.
        if isinstance(nucleus, BigOp):
            if is_sup:
                nucleus.upper = arg
            else:
                nucleus.lower = arg
            children.append(nucleus)
            return

        if isinstance(nucleus, Script):
            if is_sup and nucleus.sup is None:
                nucleus.sup = arg
                children.append(nucleus)
                return
            if not is_sup and nucleus.sub is None:
                nucleus.sub = arg
                children.append(nucleus)
                return

        base = Row([nucleus] if nucleus is not None else [])
        script = Script(base, sup=arg if is_sup else None, sub=None if is_sup else arg)
        children.append(script)

    # -- top level ------------------------------------------------------- #
    def parse_row(self) -> Row:
        children: list[MathNode] = []
        while self.i < self.n:
            ch = self.s[self.i]
            if ch == "}":
                # Stray close brace; stop.
                self.i += 1
                break
            if ch == "{":
                inner = self._read_braced() or ""
                children.extend(_Parser(inner).parse_row().children)
                continue
            if ch == "\\":
                node = self._parse_command()
                if node is not None:
                    children.append(node)
                continue
            if ch in ("^", "_"):
                self.i += 1
                self._attach_script(children, is_sup=(ch == "^"))
                continue
            if ch.isspace():
                self.i += 1
                continue
            children.append(Atom(ch))
            self.i += 1
        return Row(children)
