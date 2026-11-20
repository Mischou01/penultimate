"""The graph plotter's maths: an equation tree in, numpy callables out.

Expressions are typed in the same equation editor the text boxes use, so what
arrives is a :mod:`core.math_model` tree rather than a string. It is walked
into sympy source token by token, and only names from the tables below can
reach ``parse_expr`` — anything else is refused with a message — so nothing a
user types is ever evaluated as Python.

Free letters other than the plot's own variable become parameters, which the
plotter turns into sliders. The curve analysis (roots, turning points,
intersections) works on sampled arrays and is shared by the live view and the
key-points list.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from .math_model import (
    FUNCTIONS,
    GREEK,
    Atom,
    Fraction,
    MathNode,
    Root,
    Row,
    Script,
    Wrap,
)

try:
    import sympy
    from sympy.parsing.sympy_parser import parse_expr, standard_transformations

    HAS_SYMPY = True
except ImportError:  # pragma: no cover - sympy ships with the app
    HAS_SYMPY = False

# The plot's own variables, per mode. θ is spelt ``theta`` in sympy source.
MODE_VARS = {"fn": ("x",), "polar": ("theta",), "param": ("t",), "surf": ("x", "y")}

# latex name (no backslash) → sympy function. ``log`` is base ten and ``ln``
# natural, as on a calculator.
_FUNCS = {
    "sin": "sin", "cos": "cos", "tan": "tan", "cot": "cot", "sec": "sec", "csc": "csc",
    "arcsin": "asin", "arccos": "acos", "arctan": "atan",
    "sinh": "sinh", "cosh": "cosh", "tanh": "tanh", "coth": "coth",
    "exp": "exp", "ln": "log", "log": "log10", "lg": "log10",
    "sgn": "sign", "sign": "sign", "abs": "Abs", "floor": "floor", "ceil": "ceiling",
    "sqrt": "sqrt",
}
_INVERSE = {"sin": "asin", "cos": "acos", "tan": "atan"}
# Words a run of typed letters is read as, longest first so "sinh" beats "sin".
WORDS = sorted({*_FUNCS, "pi", "theta"}, key=len, reverse=True)
_GLYPH_NAME = {glyph: cmd[1:] for cmd, glyph in GREEK.items()}
_GLYPH_NAME.update({"π": "pi", "∞": "oo"})
_OPS = {"+": "+", "-": "-", "−": "-", "·": "*", "×": "*", "*": "*", "÷": "/", "/": "/"}
_OPEN, _CLOSE = "([{", ")]}"
_SUBSCRIPT = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")


class PlotSyntaxError(ValueError):
    """Something in the expression that can't be plotted, said plainly."""


@dataclass
class Compiled:
    """A compiled plot expression. ``funcs`` take ``(*variables, *params)``."""

    funcs: tuple[Callable, ...] = ()
    deriv: Callable | None = None
    params: tuple[str, ...] = ()
    error: str | None = None
    empty: bool = False

    @property
    def ok(self) -> bool:
        return bool(self.funcs) and self.error is None


@dataclass
class _Tok:
    kind: str  # num | name | func | op | open | close | comma | bar | group | pow
    text: str
    extra: list = field(default_factory=list)


def param_label(name: str) -> str:
    """How a parameter is shown on its slider: ``alpha`` → α, ``a_1`` → a₁."""
    base, _, sub = name.partition("_")
    base = GREEK.get("\\" + ("lambda" if base == "lamda" else base), base)
    return base + sub.translate(_SUBSCRIPT)


# ── Tree → tokens ─────────────────────────────────────────────────────────────


def _ident(name: str) -> str:
    # ``lambda`` is a Python keyword; sympy spells the symbol ``lamda``.
    return "lamda" if name == "lambda" else name


def _letters_to_tokens(run: str) -> list[_Tok]:
    out: list[_Tok] = []
    i = 0
    while i < len(run):
        word = next((w for w in WORDS if run.startswith(w, i)), None)
        if word is None:
            ch = run[i]
            out.append(_Tok("name", "E" if ch == "e" else ch))
            i += 1
        elif word in _FUNCS:
            out.append(_Tok("func", word))
            i += len(word)
        else:
            out.append(_Tok("name", word))
            i += len(word)
    return out


def _atom_kind(node: MathNode) -> str | None:
    if isinstance(node, Atom) and node.latex is None and len(node.text) == 1:
        if node.text.isascii() and node.text.isalpha():
            return "letter"
        if node.text.isdigit() or node.text == ".":
            return "digit"
    return None


def _row_tokens(row: Row) -> list[_Tok]:
    out: list[_Tok] = []
    children = row.children
    i = 0
    while i < len(children):
        kind = _atom_kind(children[i])
        if kind is not None:
            j = i
            while j < len(children) and _atom_kind(children[j]) == kind:
                j += 1
            run = "".join(c.text for c in children[i:j])  # type: ignore[attr-defined]
            if kind == "letter":
                out += _letters_to_tokens(run)
            else:
                if run.count(".") > 1 or run == ".":
                    raise PlotSyntaxError(f"“{run}” isn’t a number")
                out.append(_Tok("num", run))
            i = j
            continue
        out += _node_tokens(children[i])
        i += 1
    return out


def _node_tokens(node: MathNode) -> list[_Tok]:  # noqa: C901
    if isinstance(node, Atom):
        text = node.text
        if node.latex in FUNCTIONS:
            name = node.latex[1:]
            if name not in _FUNCS:
                raise PlotSyntaxError(f"“{name}” can’t be plotted")
            return [_Tok("func", name)]
        if text.isspace() or text in "    ":
            return []
        if text in _OPS:
            return [_Tok("op", _OPS[text])]
        if text in _OPEN:
            return [_Tok("open", "(")]
        if text in _CLOSE:
            return [_Tok("close", ")")]
        if text == ",":
            return [_Tok("comma", ",")]
        if text in "|∣":
            return [_Tok("bar", "|")]
        if text == "=":
            return [_Tok("op", "=")]
        if text in _GLYPH_NAME:
            return [_Tok("name", _ident(_GLYPH_NAME[text]))]
        raise PlotSyntaxError(f"“{text}” can’t be plotted")
    if isinstance(node, Fraction):
        num, den = _emit(_row_tokens(node.num)), _emit(_row_tokens(node.den))
        if not num or not den:
            raise PlotSyntaxError("A fraction is missing a part")
        return [_Tok("group", f"(({num})/({den}))")]
    if isinstance(node, Root):
        body = _emit(_row_tokens(node.radicand))
        if not body:
            raise PlotSyntaxError("A root is empty")
        index = _emit(_row_tokens(node.index)) if node.index is not None else ""
        if not index or index == "2":
            return [_Tok("group", f"sqrt({body})")]
        if index.isdigit() and int(index) % 2:
            # An odd root of a negative number is real; x**(1/3) would be NaN.
            return [_Tok("group", f"(sign({body})*Abs({body})**(1/{index}))")]
        return [_Tok("group", f"(({body})**(1/({index})))")]
    if isinstance(node, Script):
        base = _row_tokens(node.base)
        if node.sub is not None and not node.sub.is_empty():
            sub = _emit(_row_tokens(node.sub))
            if len(base) != 1 or base[0].kind != "name" or not sub.isalnum():
                raise PlotSyntaxError("Subscripts only name a letter, like a₁")
            base = [_Tok("name", f"{base[0].text}_{sub}")]
        if node.sup is not None and not node.sup.is_empty():
            sup = _emit(_row_tokens(node.sup))
            if not sup:
                raise PlotSyntaxError("A power is empty")
            if len(base) != 1:
                base = [_Tok("group", f"({_emit(base)})")]
            return base + [_Tok("pow", f"({sup})")]
        return base
    if isinstance(node, Wrap):
        return [_Tok("group", f"({_emit(_row_tokens(node.body))})")]
    if isinstance(node, Row):
        return [_Tok("group", f"({_emit(_row_tokens(node))})")]
    raise PlotSyntaxError(_UNSUPPORTED.get(type(node).__name__, "This can’t be plotted yet"))


_UNSUPPORTED = {
    "BigOp": "Sums and integrals can’t be plotted yet",
    "Limit": "Limits can’t be plotted",
    "Matrix": "Matrices can’t be plotted",
    "Accent": "Accents can’t be plotted",
}


# ── Tokens → sympy source ─────────────────────────────────────────────────────


def _match(toks: list[_Tok], i: int) -> int:
    depth = 0
    for k in range(i, len(toks)):
        if toks[k].kind == "open":
            depth += 1
        elif toks[k].kind == "close":
            depth -= 1
            if depth == 0:
                return k
    raise PlotSyntaxError("A “)” is missing")


def _bar_end(toks: list[_Tok], i: int) -> int:
    depth = 0
    for k in range(i + 1, len(toks)):
        kind = toks[k].kind
        depth += kind == "open"
        depth -= kind == "close"
        if kind == "bar" and depth == 0:
            return k
    raise PlotSyntaxError("An absolute value is missing its closing |")


def _operand(toks: list[_Tok], i: int) -> tuple[str, int]:  # noqa: C901
    """One operand starting at *i*, with any powers after it: (source, next)."""
    tok = toks[i]
    if tok.kind == "func":
        j, power = i + 1, None
        if j < len(toks) and toks[j].kind == "pow":
            power, j = toks[j].text, j + 1
        if j < len(toks) and toks[j].kind == "open":
            end = _match(toks, j)
            arg, j = _emit(toks[j + 1 : end]), end + 1
        else:
            # \sin 2x reads as sin(2x), \sin x \cos x as sin(x)·cos(x):
            # the argument runs to the next + − ) or function.
            end = j
            while end < len(toks) and toks[end].kind not in ("op", "comma", "close"):
                if toks[end].kind == "func" and end > j:
                    break
                end += 1
            arg, j = _emit(toks[j:end]), end
        if not arg:
            raise PlotSyntaxError(f"{tok.text} needs something to act on")
        name = _FUNCS[tok.text]
        if power == "(-1)" and tok.text in _INVERSE:
            text = f"{_INVERSE[tok.text]}({arg})"
        elif power:
            text = f"({name}({arg}))**{power}"
        else:
            text = f"{name}({arg})"
    elif tok.kind == "open":
        end = _match(toks, i)
        inner = _emit(toks[i + 1 : end])
        if not inner:
            raise PlotSyntaxError("Empty brackets")
        text, j = f"({inner})", end + 1
    elif tok.kind == "bar":
        end = _bar_end(toks, i)
        text, j = f"Abs({_emit(toks[i + 1 : end])})", end + 1
    elif tok.kind in ("num", "name", "group"):
        text, j = tok.text, i + 1
    elif tok.kind == "close":
        raise PlotSyntaxError("There’s an extra “)”")
    elif tok.kind == "comma":
        raise PlotSyntaxError("Unexpected comma")
    else:
        raise PlotSyntaxError("Something is missing before this")
    while j < len(toks) and toks[j].kind == "pow":
        text, j = f"({text})**{toks[j].text}", j + 1
    return text, j


def _emit(toks: list[_Tok]) -> str:
    out: list[str] = []
    i, prev_operand = 0, False
    while i < len(toks):
        tok = toks[i]
        if tok.kind == "op":
            if tok.text == "=":
                raise PlotSyntaxError("Only one side of an equation can be plotted")
            if prev_operand is False and tok.text in "*/":
                raise PlotSyntaxError(f"Something is missing before “{tok.text}”")
            out.append(tok.text)
            prev_operand = False
            i += 1
            continue
        text, i = _operand(toks, i)
        if prev_operand:
            out.append("*")  # 2x, a sin x, (x+1)(x−1)
        out.append(text)
        prev_operand = True
    if out and out[-1] in "+-*/":
        raise PlotSyntaxError("The expression ends too early")
    return "".join(out)


def _strip_lhs(toks: list[_Tok]) -> list[_Tok]:
    """``y = x²`` plots ``x²``: drop a leading single-letter left-hand side."""
    eq = [k for k, t in enumerate(toks) if t.kind == "op" and t.text == "="]
    if len(eq) == 1 and eq[0] == 1 and toks[0].kind == "name":
        return toks[2:]
    return toks


def _split_pair(toks: list[_Tok]) -> tuple[list[_Tok], list[_Tok]]:
    """``(x(t), y(t))`` → its two halves, brackets optional."""
    if toks and toks[0].kind == "open" and _match(toks, 0) == len(toks) - 1:
        toks = toks[1:-1]
    depth = 0
    for k, tok in enumerate(toks):
        depth += tok.kind == "open"
        depth -= tok.kind == "close"
        if tok.kind == "comma" and depth == 0:
            return toks[:k], toks[k + 1 :]
    raise PlotSyntaxError("Write it as (x(t), y(t))")


def to_sources(row: Row, mode: str) -> list[str]:
    """Sympy source for *row*: two parts for a parametric pair, else one."""
    toks = _strip_lhs(_row_tokens(row))
    if mode == "param":
        a, b = _split_pair(toks)
        parts = [_emit(a), _emit(b)]
        if not all(parts):
            raise PlotSyntaxError("Write it as (x(t), y(t))")
        return parts
    if any(t.kind == "comma" for t in toks):
        raise PlotSyntaxError("Unexpected comma")
    return [_emit(toks)]


# ── Compilation ───────────────────────────────────────────────────────────────


def _vectorized(raw: Callable) -> Callable:
    """Always hand back a float array shaped like the first argument."""

    def f(*args):
        with np.errstate(all="ignore"):
            r = raw(*args)
            if np.iscomplexobj(r):
                r = np.where(np.abs(np.imag(r)) < 1e-12, np.real(r), np.nan)
        if np.ndim(r) == 0:
            return np.full(np.shape(args[0]), float(r))
        return np.asarray(r, dtype=float)

    return f


_NP_EXTRAS = {"log10": np.log10, "Abs": np.abs, "sign": np.sign, "ceiling": np.ceil, "floor": np.floor}
_cache: dict[tuple[str, str], Compiled] = {}


def compile_row(row: Row, mode: str) -> Compiled:
    """Compile an editor tree for *mode*; errors come back in ``.error``."""
    if not row.children:
        return Compiled(empty=True)
    key = (mode, repr(row.to_dict()))
    hit = _cache.get(key)
    if hit is not None:
        return hit
    result = _compile(row, mode)
    if len(_cache) > 256:
        _cache.clear()
    _cache[key] = result
    return result


def _compile(row: Row, mode: str) -> Compiled:
    if not HAS_SYMPY:
        return Compiled(error="sympy isn’t installed")
    try:
        sources = to_sources(row, mode)
    except PlotSyntaxError as exc:
        return Compiled(error=str(exc))
    variables = [sympy.Symbol(v) for v in MODE_VARS[mode]]
    local = {v.name: v for v in variables}
    local.update(pi=sympy.pi, E=sympy.E, oo=sympy.oo, log10=lambda a: sympy.log(a, 10))
    try:
        exprs = []
        for src in sources:
            # Any name we emitted that isn't a function or constant is a
            # symbol, even where sympy has a function by that name (gamma).
            for word in _names_in(src):
                local.setdefault(word, sympy.Symbol(word))
            exprs.append(parse_expr(src, local_dict=local, transformations=standard_transformations))
    except Exception:
        return Compiled(error="This expression can’t be read")
    free = set().union(*(e.free_symbols for e in exprs)) - set(variables)
    params = tuple(sorted(s.name for s in free))
    args = (*variables, *(sympy.Symbol(p) for p in params))
    try:
        funcs = tuple(_vectorized(sympy.lambdify(args, e, modules=[_NP_EXTRAS, "numpy"])) for e in exprs)
    except Exception:
        return Compiled(error="This expression can’t be plotted")
    deriv = None
    if mode == "fn":
        try:
            deriv = _vectorized(sympy.lambdify(args, sympy.diff(exprs[0], variables[0]), modules=[_NP_EXTRAS, "numpy"]))
        except Exception:
            deriv = None
    return Compiled(funcs=funcs, deriv=deriv, params=params)


_KNOWN = {*set(_FUNCS.values()), "Abs", "sign", "pi", "E", "oo", "log10"}


def _names_in(src: str) -> list[str]:
    out, word = [], ""
    for ch in src + " ":
        if ch.isalnum() or ch == "_":
            word += ch
        else:
            if word and not word[0].isdigit() and word not in _KNOWN:
                out.append(word)
            word = ""
    return out


# ── Curve analysis ────────────────────────────────────────────────────────────


def break_discontinuities(ys: np.ndarray, height: float) -> np.ndarray:
    """NaN where a sampled curve leaps more than *height* between samples whose
    neighbours disagree in direction — a pole, not a steep slope — so ``tan``
    draws as separate branches."""
    ys = np.asarray(ys, dtype=float).copy()
    if ys.size < 3:
        return ys
    d = np.diff(ys)
    big = np.abs(d) > height
    if not big.any():
        return ys
    prev = np.concatenate(([0.0], d[:-1]))
    nxt = np.concatenate((d[1:], [0.0]))
    pole = big & ((np.sign(prev) != np.sign(d)) | (np.sign(nxt) != np.sign(d)) | (np.abs(d) > 20 * height))
    ys[1:][pole] = np.nan
    return ys


_EDGE_FRACTIONS = np.logspace(-0.3, -15.0, 30)


def refine_edges(f: Callable, xs: np.ndarray, ys: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Add samples closing in on each spot where the curve stops being defined.

    One sample per pixel stops a curve like ``sin(x)^0.1`` short of where it
    lands at π: it falls almost vertically in the last pixel. The edge is found
    by bisection, then approached in shrinking steps from the last good sample.
    """
    ok = np.isfinite(ys)
    edges = np.flatnonzero(ok[:-1] != ok[1:])
    if edges.size == 0:
        return xs, ys
    start = np.where(ok[edges], xs[edges], xs[edges + 1])
    inside, outside = start.copy(), np.where(ok[edges], xs[edges + 1], xs[edges])
    for _ in range(52):
        mid = (inside + outside) / 2
        good = np.isfinite(f(mid))
        inside = np.where(good, mid, inside)
        outside = np.where(good, outside, mid)
    extra = np.concatenate([(inside[:, None] + (start - inside)[:, None] * _EDGE_FRACTIONS).ravel(), inside])
    extra_y = f(extra)
    keep = np.isfinite(extra_y)
    xs = np.concatenate([xs, extra[keep]])
    order = np.argsort(xs, kind="stable")
    return xs[order], np.concatenate([ys, extra_y[keep]])[order]


def local_extrema(xs, ys, *, cap: int = 64) -> list[tuple[float, float, str]]:
    """Turning points ``(x, y, "max"|"min")``, refined by a parabola fit."""
    xs = np.asarray(xs, dtype=float)
    ys = np.asarray(ys, dtype=float)
    if ys.size < 3:
        return []
    y0, y1, y2 = ys[:-2], ys[1:-1], ys[2:]
    finite = np.isfinite(y0) & np.isfinite(y1) & np.isfinite(y2)
    peaks = finite & (y1 > y0) & (y1 >= y2)
    dips = finite & (y1 < y0) & (y1 <= y2)
    hits = np.flatnonzero(peaks | dips)[:cap]
    if hits.size == 0:
        return []
    i = hits + 1
    a, b, c = ys[i - 1], ys[i], ys[i + 1]
    denom = a - 2.0 * b + c
    safe = denom != 0.0
    guard = np.where(safe, denom, 1.0)
    delta = np.where(safe, 0.5 * (a - c) / guard, 0.0)
    refine = safe & (np.abs(delta) <= 1.0)
    xv = np.where(refine, xs[i] + delta * (xs[i + 1] - xs[i]), xs[i])
    yv = np.where(refine, b - (c - a) ** 2 / (8.0 * guard), b)
    kinds = np.where(peaks[hits], "max", "min")
    return [(float(x), float(y), str(k)) for x, y, k in zip(xv, yv, kinds)]


def crossing_brackets(ys: np.ndarray) -> np.ndarray:
    """Indices where samples ``i``/``i+1`` straddle zero; a NaN disqualifies."""
    a = np.asarray(ys, dtype=float)
    if a.size < 2:
        return np.empty(0, dtype=int)
    lo, hi = a[:-1], a[1:]
    ok = np.isfinite(lo) & np.isfinite(hi)
    straddles = ((lo <= 0) & (hi > 0)) | ((lo >= 0) & (hi < 0))
    return np.flatnonzero(ok & straddles)


def refine_roots(f: Callable, lo: np.ndarray, hi: np.ndarray, iters: int = 30):
    """Bisect every bracket at once — one array call per iteration."""
    lo = np.asarray(lo, dtype=float).copy()
    hi = np.asarray(hi, dtype=float).copy()
    try:
        f_lo = np.asarray(f(lo), dtype=float)
        for _ in range(iters):
            mid = 0.5 * (lo + hi)
            f_mid = np.asarray(f(mid), dtype=float)
            same = np.sign(f_mid) == np.sign(f_lo)
            lo = np.where(same, mid, lo)
            f_lo = np.where(same, f_mid, f_lo)
            hi = np.where(same, hi, mid)
    except Exception:
        return None
    out = 0.5 * (lo + hi)
    return out if np.all(np.isfinite(out)) else None


def roots(xs, ys, f: Callable | None = None, *, cap: int = 40) -> list[float]:
    """x-intercepts of a sampled curve, bisection-sharp when *f* is given."""
    xs = np.asarray(xs, dtype=float)
    ys = np.asarray(ys, dtype=float)
    idx = crossing_brackets(ys)[:cap]
    if idx.size == 0:
        return []
    x_lo, x_hi = xs[idx], xs[idx + 1]
    y_lo, y_hi = ys[idx], ys[idx + 1]
    denom = y_lo - y_hi
    frac = np.where(denom != 0, y_lo / np.where(denom != 0, denom, 1.0), 0.0)
    linear = x_lo + np.clip(frac, 0.0, 1.0) * (x_hi - x_lo)
    if f is not None:
        refined = refine_roots(f, x_lo, x_hi)
        if refined is not None:
            return [float(v) for v in refined]
    return [float(v) for v in linear]


def intersections(xs, ya, yb, *, cap: int = 40) -> list[tuple[float, float]]:
    """Points where two curves sampled on the same grid cross."""
    xs = np.asarray(xs, dtype=float)
    ya = np.asarray(ya, dtype=float)
    yb = np.asarray(yb, dtype=float)
    if ya.shape != yb.shape or ya.size < 2:
        return []
    d = ya - yb
    out: list[tuple[float, float]] = []
    for i in crossing_brackets(d)[:cap]:
        d0, d1 = d[i], d[i + 1]
        t = 0.0 if d0 == d1 else min(1.0, max(0.0, float(d0 / (d0 - d1))))
        out.append((float(xs[i] + t * (xs[i + 1] - xs[i])), float(ya[i] + t * (ya[i + 1] - ya[i]))))
    return out


def robust_bounds(values: np.ndarray) -> tuple[float, float] | None:
    """Bounds framing the bulk of *values*, ignoring pole excursions."""
    a = np.asarray(values, dtype=float)
    a = a[np.isfinite(a)]
    if a.size == 0:
        return None
    lo, hi = float(a.min()), float(a.max())
    p_lo, p_hi = (float(v) for v in np.percentile(a, [2, 98]))
    spread = p_hi - p_lo
    if spread > 0 and (hi - lo) > spread * 8:
        lo, hi = p_lo, p_hi
    if hi <= lo:
        pad = max(abs(hi), 1.0) * 0.5
        return lo - pad, hi + pad
    return lo, hi


def fmt_value(value: float, span: float) -> str:
    """A compact coordinate, near-zero snapped to a clean 0, minus as −."""
    if not math.isfinite(value):
        return "undefined"
    if abs(value) < span * 1e-6:
        return "0"
    text = f"{value:.5g}"
    return "0" if text in ("-0", "-0.0") else text.replace("-", "−")


def nice_step(raw: float) -> tuple[float, int]:
    """A 1/2/5 × 10ⁿ tick step near *raw*, and how many minor steps it splits into."""
    p = 10.0 ** math.floor(math.log10(raw))
    m = raw / p
    n = 1 if m < 1.5 else 2 if m < 3.5 else 5 if m < 7.5 else 10
    return n * p, 4 if n == 2 else 5


def fmt_tick(value: float, step: float) -> str:
    if abs(value) < step * 1e-6:
        return "0"
    a = abs(value)
    if a >= 1e5 or a < 1e-4:
        mant, exp = f"{value:.1e}".split("e")
        return f"{mant}e{int(exp)}".replace("-", "−")
    decimals = max(0, min(6, -math.floor(math.log10(step) + 1e-9)))
    return f"{value:.{decimals}f}".replace("-", "−")


def fmt_pi(value: float) -> str:
    """``value`` as a multiple of π where it is one: π/2, −3π/4, 2π."""
    q = value / math.pi
    if abs(q) < 1e-9:
        return "0"
    for d in (1, 2, 3, 4, 6, 8, 12):
        n = round(q * d)
        if abs(q * d - n) < 1e-6:
            g = math.gcd(abs(n), d)
            n, d = n // g, d // g
            num = "π" if n == 1 else "−π" if n == -1 else f"{n}π".replace("-", "−")
            return num if d == 1 else f"{num}/{d}"
    return fmt_tick(value, 0.01)
