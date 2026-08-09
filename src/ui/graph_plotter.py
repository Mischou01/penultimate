"""Math function graph plotter — a Desmos-style 2D grapher (+ experimental 3D).

The 2D grapher owns an explicit viewport ``(x0, x1, y0, y1)`` that pan/zoom
mutate directly, so navigation is unrestricted in both axes and matches the
note canvas' input vocabulary: drag or two-finger scroll to pan, pinch or
Ctrl+scroll to zoom. Hovering traces the curve under the cursor and reads out
its coordinates; turning points, roots and intersections are marked and snap
the tracer, so a maximum can be read straight off the graph.
"""

from __future__ import annotations

import io
import logging
import os
import re
import tempfile
import time
from typing import Callable, NamedTuple, Optional

import numpy as np
from PyQt6.QtCore import (
    QEvent,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSignalBlocker,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QCursor,
    QImage,
    QNativeGestureEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRegion,
    QTransform,
)
from PyQt6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QButtonGroup,
    QColorDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..core.accent import accent as accent_color
from ..core.emoji_font import font_stack_css
from ..core.glass_dialog import glass_warn
from ..core.glass_popup import css_radius
from ..core.glass_slider import GlassSlider
from ..core.island import paint_island
from ..core.preferences import get_pref, set_pref
from ..core.sliding_pill import SlidingPill, hover_colors, paint_pill
from ..core.smooth_scroll import attach_smooth_scrolling

try:
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
    from matplotlib.figure import Figure
    _HAS_MPL = True
except ImportError:
    _HAS_MPL = False

_HAS_MPL3D = False
if _HAS_MPL:
    try:
        from mpl_toolkits.mplot3d import Axes3D as _Axes3D  # noqa: F401
        _HAS_MPL3D = True
    except ImportError:
        pass

try:
    import sympy
    from sympy import Symbol, diff, lambdify
    from sympy.parsing.sympy_parser import (
        implicit_multiplication_application,
        parse_expr,
        standard_transformations,
    )
    _HAS_SYMPY = True
    _X = Symbol("x")
    _Y = Symbol("y")
    _T = Symbol("t")  # parameter for polar (θ) and parametric (t) plots
    _TRANSFORMS = standard_transformations + (implicit_multiplication_application,)
    _SYMPY_LOCALS: dict = {
        "x": _X, "y": _Y, "t": _T, "theta": _T, "θ": _T,
        "pi": sympy.pi, "e": sympy.E, "inf": sympy.oo,
        "sin": sympy.sin, "cos": sympy.cos, "tan": sympy.tan,
        "sec": sympy.sec, "csc": sympy.csc, "cot": sympy.cot,
        "asin": sympy.asin, "acos": sympy.acos, "atan": sympy.atan,
        "sinh": sympy.sinh, "cosh": sympy.cosh, "tanh": sympy.tanh,
        "exp": sympy.exp, "log": sympy.log, "ln": sympy.log,
        "log2": lambda x: sympy.log(x, 2),
        "log10": lambda x: sympy.log(x, 10),
        "sqrt": sympy.sqrt, "abs": sympy.Abs, "sign": sympy.sign,
        "floor": sympy.floor, "ceiling": sympy.ceiling, "ceil": sympy.ceiling,
    }
    _NP_EXTRAS: dict = {
        "Abs": np.abs, "sign": np.sign,
        "ceiling": np.ceil, "floor": np.floor,
        "log2": np.log2, "log10": np.log10,
    }
except ImportError:
    _HAS_SYMPY = False
    _NP_EXTRAS = {}


# Warm-leaning palette: a cohesive teal/amber/violet set first so a single
# function reads in-theme; blue is kept (needed for 8 distinct curves) but
# demoted out of the default slot.
_COLORS = [
    "#0D9488", "#E11D48", "#D97706", "#7C3AED",
    "#DB2777", "#059669", "#EA580C", "#2563EB",
]
_MAX_FUNCTIONS = 8

# Interaction tuning
_ZOOM_WHEEL = 1.12         # zoom multiplier per mouse-wheel notch
_ROT_SENSITIVITY = 0.35    # degrees of 3D rotation per pixel dragged
_EDIT_DEBOUNCE_MS = 260    # replot delay after typing / control changes
_INTERACT_DEBOUNCE_MS = 140  # resample delay after a pan/zoom settles
# How far a gesture may ride the frozen frame before it is redrawn for real.
# A blit cannot invent what was never rendered: panning trails bare paper
# behind it and zooming out bares a border, while zooming *in* only softens
# what is already there — hence the asymmetry. The clock bounds how long the
# tick labels may sit out of date while moving too slowly to trip the rest.
_PREVIEW_MAX_DRIFT = 0.12    # pan: bare band as a fraction of the plot box
_PREVIEW_MAX_SHRINK = 1.25   # zoom out: bares the same fraction as a border
_PREVIEW_MAX_BLUR = 1.6      # zoom in: scale past which the blit reads as mush
_PREVIEW_MAX_MS = 260
_BOX_FILL_ZOOM = 0.92      # 3D cube fill factor (leaves room for axis labels)
_DEFAULT_HALF = 10.0       # the reset viewport is x ∈ [-10, 10]
_MIN_SPAN = 1e-9           # refuse to zoom past float resolution
_MAX_SPAN = 1e9

# Curves are sampled over a window wider than the one on screen so a pan or a
# zoom-out shows real curve instead of a stump until the resample lands. The
# resolution *inside* the window is held constant, and the draw costs the same
# whether it is handed 600 points or 6000, so this is nearly free.
_SAMPLE_OVERSCAN = 1.25    # view-widths of extra data on each side

# Hover catch radii, as squared distances normalised by the view span.
_CATCH_CURVE = 0.0022   # how near a curve the cursor must be to trace it
_CATCH_POI = 0.0012     # how near a marked point the *traced point* must be to snap


class _AspectLogFilter(logging.Filter):
    """Drop matplotlib's expected 'Ignoring fixed limits' line — emitted on every
    repaint when equal-aspect (1:1) expands an axis to fill the canvas. This is
    intended behaviour, so the message is pure noise in our console."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not record.getMessage().startswith("Ignoring fixed")


# apply_aspect logs through this module-level logger; filter it once at import.
logging.getLogger("matplotlib.axes._base").addFilter(_AspectLogFilter())


# ── Parsing ───────────────────────────────────────────────────────────────────

def _preprocess(s: str) -> str:
    s = re.sub(r"\^", "**", s)
    s = re.sub(r"\|([^|]+)\|", r"abs(\1)", s)
    return s


def _tex(sym) -> str:
    """A matplotlib-mathtext label (``$…$``) for a sympy expression, or ``""``.

    Renders ``log(x)`` as a proper italic *log x*, ``x^2`` with a real
    superscript, ``sqrt``/fractions etc. — far nicer in the legend than the raw
    typed string. Falls back to empty (caller uses the raw text) on any failure.
    """
    if not _HAS_SYMPY:
        return ""
    try:
        s = sympy.latex(sym)
        # matplotlib's mathtext can't render LaTeX environments (cases/matrices);
        # fall back to the raw typed string for those rather than risk a draw error.
        if "\\begin" in s:
            return ""
        return f"${s}$"
    except Exception:
        return ""


def _vectorized(raw: Callable) -> Callable:
    """Wrap a lambdified callable so it always hands back a float array shaped
    like its input — constant expressions otherwise return a bare scalar."""

    def f(*args):
        r = raw(*args)
        if np.isscalar(r) or np.ndim(r) == 0:
            return np.full_like(np.asarray(args[0], dtype=float), float(r))
        return np.asarray(r, dtype=float)

    return f


class Parsed2D(NamedTuple):
    """A compiled ``y = f(x)`` expression and everything derived from it."""

    f: Optional[Callable]
    df: Optional[Callable]       # numeric derivative, for the hover read-out
    deriv_text: str              # symbolic derivative, for the info line
    tex: str
    error: Optional[str]


def _parse_2d(expr_str: str) -> Parsed2D:
    if not _HAS_SYMPY:
        return Parsed2D(None, None, "", "", "sympy not available")
    s = _preprocess(expr_str.strip())
    if not s:
        return Parsed2D(None, None, "", "", None)
    try:
        sym = parse_expr(s, local_dict=_SYMPY_LOCALS, transformations=_TRANSFORMS)
        f = _vectorized(lambdify(_X, sym, modules=["numpy", _NP_EXTRAS]))
        df: Optional[Callable] = None
        dstr = ""
        try:
            d = diff(sym, _X)
            dstr = str(d).replace("**", "^")
            df = _vectorized(lambdify(_X, d, modules=["numpy", _NP_EXTRAS]))
        except Exception:
            pass
        return Parsed2D(f, df, dstr, _tex(sym), None)
    except Exception as exc:
        return Parsed2D(None, None, "", "", str(exc))


def _parse_3d(expr_str: str) -> tuple[Optional[Callable], Optional[str]]:
    if not _HAS_SYMPY:
        return None, "sympy not available"
    s = _preprocess(expr_str.strip())
    if not s:
        return None, None
    try:
        sym = parse_expr(s, local_dict=_SYMPY_LOCALS, transformations=_TRANSFORMS)
        return _vectorized(lambdify((_X, _Y), sym, modules=["numpy", _NP_EXTRAS])), None
    except Exception as exc:
        return None, str(exc)


def _parse_param_expr(
    expr_str: str,
) -> tuple[Optional[Callable], Optional[str], Optional[str]]:
    """Parse a single expression in the parameter ``t`` -> (callable(t), tex, err)."""
    if not _HAS_SYMPY:
        return None, None, "sympy not available"
    s = _preprocess(expr_str.strip())
    if not s:
        return None, None, None
    try:
        sym = parse_expr(s, local_dict=_SYMPY_LOCALS, transformations=_TRANSFORMS)
        return _vectorized(lambdify(_T, sym, modules=["numpy", _NP_EXTRAS])), _tex(sym), None
    except Exception as exc:
        return None, None, str(exc)


def _split_top_comma(s: str) -> list[str]:
    """Split on top-level commas (not inside parentheses/brackets)."""
    parts: list[str] = []
    depth = 0
    last = 0
    for i, ch in enumerate(s):
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(s[last:i])
            last = i + 1
    parts.append(s[last:])
    return parts


def _parse_polar(expr_str: str):
    """Parse ``r(θ)`` -> (sampler ``θ -> (x, y)``, tex label, error)."""
    f, tex, err = _parse_param_expr(expr_str)
    if f is None:
        return None, None, err

    def sample(theta: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        r = f(theta)
        return r * np.cos(theta), r * np.sin(theta)

    label = f"$r = {tex[1:-1]}$" if tex else ""
    return sample, label, None


def _parse_parametric(expr_str: str):
    """Parse ``x(t), y(t)`` -> (sampler ``t -> (x, y)``, tex label, error)."""
    parts = _split_top_comma(expr_str)
    if len(parts) != 2:
        return None, None, "expected  x(t), y(t)"
    fx, texx, ex = _parse_param_expr(parts[0])
    fy, texy, ey = _parse_param_expr(parts[1])
    if fx is None or fy is None:
        return None, None, ex or ey or "invalid expression"

    def sample(t: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        return fx(t), fy(t)

    label = f"$({texx[1:-1]},\\ {texy[1:-1]})$" if texx and texy else ""
    return sample, label, None


# ── Curve analysis ────────────────────────────────────────────────────────────

def _break_discontinuities(ys: np.ndarray) -> np.ndarray:
    """Insert NaN where a sampled curve makes a huge vertical jump, so a pole /
    asymptote (``tan(x)``, ``1/x``) is drawn as separate branches instead of a
    spurious near-vertical line connecting +∞ to −∞.

    The threshold is keyed to a *robust* spread (central 2–98 percentile) of the
    finite samples, so genuinely steep-but-continuous curves are left intact.
    """
    ys = np.asarray(ys, dtype=float).copy()
    finite = ys[np.isfinite(ys)]
    if finite.size < 8:
        return ys
    p_lo, p_hi = np.percentile(finite, [2, 98])
    spread = p_hi - p_lo
    if spread <= 0:
        return ys
    jumps = np.abs(np.diff(ys)) > spread * 6.0
    ys[1:][jumps] = np.nan
    return ys


def _nearest_point(curves, px, py, xspan, yspan):
    """Nearest plotted sample to (px, py), distances normalised by view span.

    ``curves`` is a list of ``(label, xs, ys)``. Returns ``(d2, label, x, y)``
    where ``d2`` is the squared normalised distance, or ``None`` if no finite
    sample exists.
    """
    best = None
    for entry in curves:
        label, xs, ys = entry[0], entry[1], entry[2]
        dx = (np.asarray(xs, dtype=float) - px) / xspan
        dy = (np.asarray(ys, dtype=float) - py) / yspan
        d2 = dx * dx + dy * dy
        if not np.any(np.isfinite(d2)):
            continue
        i = int(np.nanargmin(d2))
        if best is None or d2[i] < best[0]:
            best = (float(d2[i]), label, float(xs[i]), float(ys[i]))
    return best


def _local_extrema(xs, ys, *, cap: int = 64):
    """Local maxima/minima of a sampled curve, ``(x, y, kind)`` each.

    ``xs`` is assumed evenly spaced and ascending. The turning point is refined
    by fitting a parabola through the sample and its two neighbours, so the
    reported vertex (e.g. of ``-x^2``) lands on the true extremum rather than the
    nearest grid point. Non-finite samples and flat plateaus are skipped; the
    list is capped to avoid clutter on high-frequency curves.
    """
    xs = np.asarray(xs, dtype=float)
    ys = np.asarray(ys, dtype=float)
    if ys.size < 3:
        return []
    # Vectorised over the whole sample: this runs on every resample, and a
    # Python loop over a few thousand points was the largest single cost of a
    # pan settling.
    y0, y1, y2 = ys[:-2], ys[1:-1], ys[2:]
    finite = np.isfinite(y0) & np.isfinite(y1) & np.isfinite(y2)
    peaks = finite & (y1 > y0) & (y1 >= y2)
    dips = finite & (y1 < y0) & (y1 <= y2)
    hits = np.flatnonzero(peaks | dips)[:cap]
    if hits.size == 0:
        return []

    i = hits + 1  # index of the turning sample in the untrimmed array
    a, b, c = ys[i - 1], ys[i], ys[i + 1]
    denom = a - 2.0 * b + c  # parabola curvature (index units)
    safe = denom != 0.0
    guard = np.where(safe, denom, 1.0)
    delta = np.where(safe, 0.5 * (a - c) / guard, 0.0)  # vertex, in index units
    refine = safe & (np.abs(delta) <= 1.0)
    xv = np.where(refine, xs[i] + delta * (xs[i + 1] - xs[i]), xs[i])
    yv = np.where(refine, b - (c - a) ** 2 / (8.0 * guard), b)
    kinds = np.where(peaks[hits], "max", "min")
    return [(float(x), float(y), str(k)) for x, y, k in zip(xv, yv, kinds)]


def _crossing_brackets(ys: np.ndarray) -> np.ndarray:
    """Indices ``i`` where the sampled values straddle zero between ``i``/``i+1``.

    A NaN on either side (the marker :func:`_break_discontinuities` leaves at a
    pole) disqualifies the bracket, so ``1/x`` reports no root at its asymptote.
    """
    a = np.asarray(ys, dtype=float)
    if a.size < 2:
        return np.empty(0, dtype=int)
    lo, hi = a[:-1], a[1:]
    ok = np.isfinite(lo) & np.isfinite(hi)
    straddles = ((lo <= 0) & (hi > 0)) | ((lo >= 0) & (hi < 0))
    return np.flatnonzero(ok & straddles)


def _refine_roots(f: Callable, lo: np.ndarray, hi: np.ndarray, iters: int = 30):
    """Bisect every bracket at once to sharpen linearly-interpolated roots.

    Vectorised deliberately: one array call per iteration costs the same as a
    single scalar evaluation, so precision here is essentially free.
    """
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


def _roots(xs, ys, f: Optional[Callable] = None, *, cap: int = 40) -> list[float]:
    """x-intercepts of a sampled curve, bisection-refined when ``f`` is given."""
    xs = np.asarray(xs, dtype=float)
    ys = np.asarray(ys, dtype=float)
    idx = _crossing_brackets(ys)[:cap]
    if idx.size == 0:
        return []
    x_lo, x_hi = xs[idx], xs[idx + 1]
    y_lo, y_hi = ys[idx], ys[idx + 1]
    denom = y_lo - y_hi
    frac = np.where(denom != 0, y_lo / np.where(denom != 0, denom, 1.0), 0.0)
    linear = x_lo + np.clip(frac, 0.0, 1.0) * (x_hi - x_lo)
    if f is not None:
        refined = _refine_roots(f, x_lo, x_hi)
        if refined is not None:
            return [float(v) for v in refined]
    return [float(v) for v in linear]


def _intersections(xs, ya, yb, *, cap: int = 40) -> list[tuple[float, float]]:
    """Points where two curves sampled on the same grid cross."""
    xs = np.asarray(xs, dtype=float)
    ya = np.asarray(ya, dtype=float)
    yb = np.asarray(yb, dtype=float)
    if ya.shape != yb.shape or ya.size < 2:
        return []
    d = ya - yb
    idx = _crossing_brackets(d)[:cap]
    out: list[tuple[float, float]] = []
    for i in idx:
        d0, d1 = d[i], d[i + 1]
        t = 0.0 if d0 == d1 else float(d0 / (d0 - d1))
        t = min(1.0, max(0.0, t))
        x = float(xs[i] + t * (xs[i + 1] - xs[i]))
        y = float(ya[i] + t * (ya[i + 1] - ya[i]))
        out.append((x, y))
    return out


def _fmt(value: float, span: float) -> str:
    """A compact coordinate string, with near-zero snapped to a clean 0."""
    if not np.isfinite(value):
        return "—"
    if abs(value) < span * 1e-6:
        value = 0.0
    text = f"{value:.4g}"
    return "0" if text in ("-0", "-0.0") else text


def _readable_on(fill: str) -> str:
    """Black or white, whichever stays legible on *fill* — the trace bubble
    wears the curve's own colour, and those run light to dark."""
    c = QColor(fill)
    luma = (0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()) / 255.0
    return "#1c1c1a" if luma > 0.6 else "#ffffff"


def _robust_bounds(values: np.ndarray) -> Optional[tuple[float, float]]:
    """Bounds framing the bulk of ``values``, ignoring pole excursions."""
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


# ── Function rows ─────────────────────────────────────────────────────────────

class _ColorDot(QAbstractButton):
    """The curve's colour, shown as the colour itself — the same idiom the
    settings panel's accent swatches use."""

    SIZE = 20
    DOT = 13

    def __init__(self, colour: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._colour = colour
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Change colour")

    def set_colour(self, colour: str) -> None:
        self._colour = colour
        self.update()

    def enterEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self.update()
        super().leaveEvent(a0)

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        dot = QRectF(0.0, 0.0, float(self.DOT), float(self.DOT))
        dot.moveCenter(QRectF(self.rect()).center())
        colour = QColor(self._colour)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(colour)
        p.drawEllipse(dot)
        # A light curve colour on a light rail would otherwise float without an edge.
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(0, 0, 0, 45), 1.0))
        p.drawEllipse(dot.adjusted(0.5, 0.5, -0.5, -0.5))
        if self.underMouse():
            ring = QColor(colour)
            ring.setAlpha(120)
            p.setPen(QPen(ring, 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0))
        p.end()


class FunctionRow(QWidget):
    changed = pyqtSignal()
    remove_requested = pyqtSignal(object)

    def __init__(self, color: str, index: int, parent: QWidget | None = None):
        super().__init__(parent)
        self._color = color
        self._visible = True

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        self._dot = _ColorDot(color, self)
        self._dot.clicked.connect(self._pick_color)
        lay.addWidget(self._dot)

        self._edit = QLineEdit()
        self._edit.setPlaceholderText(f"f{index}(x)  e.g. x^2, sin(x)")
        self._edit.textChanged.connect(self.changed)
        lay.addWidget(self._edit, 1)

        self._del_btn = QPushButton("×")
        self._del_btn.setFixedSize(22, 22)
        self._del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._del_btn.setObjectName("funcRowDel")
        self._del_btn.setToolTip("Remove")
        self._del_btn.clicked.connect(lambda: self.remove_requested.emit(self))
        lay.addWidget(self._del_btn)

    def set_plot_type(self, ptype: str, idx: int) -> None:
        if ptype == "polar":
            ph = f"r{idx}(θ)  e.g. sin(3θ), 1+cos(θ)"
        elif ptype == "parametric":
            ph = f"x{idx}(t), y{idx}(t)  e.g. cos(t), sin(t)"
        elif ptype == "surface":
            ph = f"f{idx}(x,y)  e.g. sin(x)*cos(y)"
        else:
            ph = f"f{idx}(x)  e.g. x^2, sin(x)"
        self._edit.setPlaceholderText(ph)

    def focus_expression(self) -> None:
        self._edit.setFocus(Qt.FocusReason.OtherFocusReason)

    @property
    def expression(self) -> str:
        return self._edit.text().strip()

    @property
    def color(self) -> str:
        return self._color

    def clear_expression(self) -> None:
        self._edit.clear()

    def mark_error(self, has_error: bool, message: str = "") -> None:
        self._edit.setProperty("hasError", has_error)
        self._edit.style().unpolish(self._edit)
        self._edit.style().polish(self._edit)
        self._edit.setToolTip(message if has_error else "")

    def apply_palette(self, dark: bool, p: dict) -> None:
        text = p.get("text", "#e8e5dc" if dark else "#3d3929")
        ctrl = p.get("control", "#30302e" if dark else "#fdfcf8")
        bdr = p.get("control_border", "#52514a" if dark else "#cbc9bf")
        hov = p.get("hover", "#383836" if dark else "#f1ede2")
        r = css_radius
        self._edit.setStyleSheet(
            f"QLineEdit{{color:{text};background:{ctrl};border:1px solid {bdr};"
            f"border-radius:{r(8)}px;padding:5px 8px;selection-background-color:"
            f"{accent_color('border')};}}"
            f"QLineEdit:focus{{border-color:{accent_color('border')};}}"
            f"QLineEdit[hasError=true]{{border-color:#EF4444;}}"
        )
        self._del_btn.setStyleSheet(
            f"QPushButton#funcRowDel{{background:transparent;"
            f"color:{'#b7b5a9' if dark else '#83827d'};"
            f"border:none;border-radius:{r(11)}px;font-size:15px;font-weight:bold;}}"
            f"QPushButton#funcRowDel:hover{{background:{hov};color:#EF4444;}}"
        )

    def _pick_color(self) -> None:
        c = QColorDialog.getColor(QColor(self._color), self, "Function colour")
        if c.isValid():
            self._color = c.name()
            self._dot.set_colour(self._color)
            self.changed.emit()


# ── Collapsible section ───────────────────────────────────────────────────────

class _CollapsibleSection(QWidget):
    """A titled header that shows/hides its body — for secondary controls."""

    def __init__(self, title: str, parent: QWidget | None = None, *, expanded: bool = False):
        super().__init__(parent)
        self._title = title

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        self._header = QPushButton()
        self._header.setObjectName("plotterCollapseHeader")
        self._header.setCheckable(True)
        self._header.setChecked(expanded)
        self._header.setCursor(Qt.CursorShape.PointingHandCursor)
        self._header.toggled.connect(self._on_toggle)
        lay.addWidget(self._header)

        self._body = QWidget()
        self._body_lay = QVBoxLayout(self._body)
        self._body_lay.setContentsMargins(2, 0, 0, 4)
        self._body_lay.setSpacing(8)
        lay.addWidget(self._body)

        self._body.setVisible(expanded)
        self._refresh_header()

    def _refresh_header(self) -> None:
        arrow = "▾" if self._header.isChecked() else "▸"
        self._header.setText(f"{arrow}  {self._title}")

    def _on_toggle(self, checked: bool) -> None:
        self._body.setVisible(checked)
        self._refresh_header()

    def add_layout(self, layout) -> None:
        self._body_lay.addLayout(layout)

    def add_widget(self, widget: QWidget) -> None:
        self._body_lay.addWidget(widget)


# ── Canvas chrome ─────────────────────────────────────────────────────────────

class _OverlayButton(QAbstractButton):
    """A square glyph button for the canvas' floating control island.

    The glyphs are stroked rather than typed: a font would have to actually
    carry ``＋``/``⌂`` at this weight, and the app paints the rest of its chrome
    the same way.
    """

    SIZE = 30

    def __init__(self, kind: str, tooltip: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._kind = kind
        self._fg = QColor("#e8e5dc")
        self._dark = True
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tooltip)

    def set_theme(self, fg: QColor, dark: bool) -> None:
        self._fg = QColor(fg)
        self._dark = dark
        self.update()

    def enterEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self.update()
        super().leaveEvent(a0)

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self.underMouse() or self.isDown():
            fill, edge = hover_colors(self._dark)
            paint_pill(
                p, QRectF(self.rect()).adjusted(2.5, 2.5, -2.5, -2.5), 8.0, fill, edge
            )
        pen = QPen(self._fg, 1.7)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        c = QRectF(self.rect()).center()
        r = 5.5
        if self._kind in ("plus", "minus"):
            p.drawLine(QPointF(c.x() - r, c.y()), QPointF(c.x() + r, c.y()))
            if self._kind == "plus":
                p.drawLine(QPointF(c.x(), c.y() - r), QPointF(c.x(), c.y() + r))
        elif self._kind == "fit":
            # Four corner brackets — "frame the data".
            for sx in (-1, 1):
                for sy in (-1, 1):
                    x, y = c.x() + sx * r, c.y() + sy * r
                    path = QPainterPath(QPointF(x - sx * r * 0.55, y))
                    path.lineTo(QPointF(x, y))
                    path.lineTo(QPointF(x, y - sy * r * 0.55))
                    p.drawPath(path)
        else:  # "reset" — a pair of axes through the origin
            p.drawLine(QPointF(c.x() - r, c.y() + r * 0.55), QPointF(c.x() + r, c.y() + r * 0.55))
            p.drawLine(QPointF(c.x() - r * 0.55, c.y() - r), QPointF(c.x() - r * 0.55, c.y() + r))
            p.setBrush(self._fg)
            p.drawEllipse(QPointF(c.x() - r * 0.55, c.y() + r * 0.55), 1.5, 1.5)
        p.end()


class _CanvasCard(QWidget):
    """The rounded plot card; keeps the floating overlay pinned to its corner."""

    INSET_RIGHT = 22
    INSET_BOTTOM = 48  # clears the x tick labels, so the island floats on the plot

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.overlay: QWidget | None = None

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(event)
        if self.overlay is not None:
            size = self.overlay.size()
            # Bottom-right: matplotlib's "best" legend placement overwhelmingly
            # lands in an upper corner, so the island stays clear of it.
            self.overlay.move(
                QPoint(
                    self.width() - size.width() - self.INSET_RIGHT,
                    self.height() - size.height() - self.INSET_BOTTOM,
                )
            )
            self.overlay.raise_()


class _CanvasOverlay(QWidget):
    """The floating glass island of navigation buttons over the plot."""

    PAD = 5

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._dark = True
        self._tint = QColor(28, 28, 26, 170)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(self.PAD, self.PAD, self.PAD, self.PAD)
        lay.setSpacing(1)
        self.buttons: dict[str, _OverlayButton] = {}
        for kind, tip in (
            ("plus", "Zoom in"),
            ("minus", "Zoom out"),
            ("fit", "Fit the curves in view"),
            ("reset", "Reset to the default window"),
        ):
            btn = _OverlayButton(kind, tip, self)
            lay.addWidget(btn)
            self.buttons[kind] = btn
        self.setFixedSize(self.sizeHint())

    def set_theme(self, dark: bool, fg: QColor) -> None:
        self._dark = dark
        # A light island on a light plot has only its shadow to define it, which
        # isn't enough — it needs real contrast against the paper.
        self._tint = QColor(46, 46, 43, 190) if dark else QColor(238, 234, 224, 235)
        for btn in self.buttons.values():
            btn.set_theme(fg, dark)
        self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        paint_island(
            p,
            QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5),
            self._tint,
            self._dark,
            radius=13.0,
        )
        p.end()


if _HAS_MPL:

    class _PlotCanvas(FigureCanvas):
        """The matplotlib canvas, wired to the app's navigation vocabulary.

        matplotlib's own wheel handling only emits a coarse ``scroll_event``, so
        trackpad panning and pinch-zoom are taken over here and reported in
        widget pixels — the same gestures, and the same directions, the note
        canvas uses.
        """

        zoom_requested = pyqtSignal(float, float, float)  # factor, x_px, y_px
        pan_requested = pyqtSignal(float, float)          # dx_px, dy_px

        def __init__(self, figure):
            super().__init__(figure)
            self.grabGesture(Qt.GestureType.PinchGesture)
            self._pinch_last: float | None = None
            self._frozen: QPixmap | None = None
            self._frozen_plot = QRectF()
            self._frozen_bg = QColor(0, 0, 0)
            self._pinned: list[QRectF] = []
            self._xform = QTransform()

        # ── Frozen-frame preview ──────────────────────────────────────
        # A matplotlib render of this figure costs tens of milliseconds — the
        # grid, the ticks and the layout solver all redo themselves — so driving
        # one per input event is what made panning crawl. During a gesture the
        # last rendered frame is blitted back with the pan/zoom baked into a
        # QTransform instead, the same frozen-frame trick the note canvas uses.

        @property
        def frozen(self) -> bool:
            return self._frozen is not None

        def freeze(
            self,
            plot_rect: QRectF,
            background: QColor,
            pinned: list[QRectF] | None = None,
        ) -> bool:
            """Snapshot the rendered frame. ``plot_rect`` is the axes box in
            widget pixels — only what is inside it moves with the viewport, and
            ``pinned`` names the chrome inside it that must stay put anyway."""
            if self._frozen is not None:
                return True
            if self.width() <= 0 or self.height() <= 0:
                return False
            self._frozen = self.grab()
            self._frozen_plot = QRectF(plot_rect)
            self._frozen_bg = QColor(background)
            self._pinned = list(pinned or ())
            self._xform = QTransform()
            return True

        def preview(self, xform: QTransform) -> None:
            if self._frozen is None:
                return
            self._xform = xform
            self.update()

        def unfreeze(self) -> None:
            if self._frozen is None:
                return
            self._frozen = None
            self._xform = QTransform()
            self.update()

        def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
            if self._frozen is None:
                super().paintEvent(event)
                return
            painter = QPainter(self)
            # Outside the plot box — tick labels, the legend, margins — the
            # frame is left where it was; the redraw that ends the gesture
            # corrects it. The inset keeps the original spines, so the box
            # itself never flickers.
            painter.drawPixmap(0, 0, self._frozen)
            painter.setClipRect(self._frozen_plot.adjusted(1, 1, -1, -1))
            painter.fillRect(self._frozen_plot, self._frozen_bg)
            if self._xform.m11() != 1.0 or self._xform.m22() != 1.0:
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            painter.setTransform(self._xform)
            # Clipping again under the transform restricts the *source* to the
            # plot box too. Without it, panning would drag the tick-label strip
            # in from the margin instead of leaving bare paper behind.
            # The legend sits inside the plot box but is not part of the data.
            # Cutting it out of the *source* stops a second copy riding along
            # with the curves; it is stamped back at its own place below.
            source = QRegion(self._frozen_plot.toRect())
            for rect in self._pinned:
                source = source.subtracted(QRegion(rect.toRect()))
            painter.setClipRegion(source, Qt.ClipOperation.IntersectClip)
            painter.drawPixmap(0, 0, self._frozen)
            painter.resetTransform()
            for rect in self._pinned:
                painter.setClipRect(rect)
                painter.drawPixmap(0, 0, self._frozen)
            painter.end()

        def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
            # A snapshot of the old size would be stretched over the new one.
            self._frozen = None
            super().resizeEvent(event)

        def wheelEvent(self, event) -> None:  # noqa: N802 (Qt override)
            if event is None:
                return
            pixel = event.pixelDelta()
            angle = event.angleDelta()
            ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            pos = event.position()

            if ctrl or pixel.isNull():
                # A mouse wheel (coarse, no pixelDelta) zooms, matching every
                # other grapher; Ctrl+scroll zooms from a trackpad too.
                steps = (pixel.y() / 53.0) if (ctrl and not pixel.isNull()) else (
                    angle.y() / 120.0
                )
                if steps:
                    # Clamped so a flicked wheel or a fast trackpad swipe can't
                    # jump several octaves in one event.
                    factor = _ZOOM_WHEEL ** (-max(-2.0, min(2.0, steps)))
                    self.zoom_requested.emit(factor, pos.x(), pos.y())
                event.accept()
                return

            # High-resolution trackpad scroll: pan by the exact pixel delta.
            self.pan_requested.emit(float(pixel.x()), float(pixel.y()))
            event.accept()

        def _gesture_anchor(self, event, gesture=None) -> QPointF:
            getter = getattr(event, "position", None)
            if callable(getter):
                pos = getter()
                if isinstance(pos, QPointF):
                    return pos
            if gesture is not None:
                centre = getattr(gesture, "centerPoint", None)
                if callable(centre):
                    return QPointF(self.mapFromGlobal(centre().toPoint()))
            return QPointF(self.mapFromGlobal(QCursor.pos()))

        def event(self, event) -> bool:
            if isinstance(event, QNativeGestureEvent):
                if event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
                    anchor = self._gesture_anchor(event)
                    # value() is the incremental scale change for this event.
                    factor = 1.0 / max(0.2, 1.0 + float(event.value()))
                    self.zoom_requested.emit(factor, anchor.x(), anchor.y())
                # Two-finger panning also emits Pan/Rotate native gestures; the
                # wheel already handles that motion, so swallow them or the view
                # gets moved twice.
                event.accept()
                return True

            if event is not None and event.type() == QEvent.Type.Gesture:
                getter = getattr(event, "gesture", None)
                gesture = getter(Qt.GestureType.PinchGesture) if callable(getter) else None
                scale_getter = getattr(gesture, "scaleFactor", None) if gesture else None
                if callable(scale_getter):
                    scale = float(scale_getter())
                    state_getter = getattr(gesture, "state", None)
                    state = state_getter() if callable(state_getter) else None
                    previous = 1.0 if state == Qt.GestureState.GestureStarted else (
                        self._pinch_last if self._pinch_last else 1.0
                    )
                    step = scale / previous if abs(previous) > 1e-6 else 1.0
                    self._pinch_last = scale
                    if state in (
                        Qt.GestureState.GestureFinished,
                        Qt.GestureState.GestureCanceled,
                    ):
                        self._pinch_last = None
                    if step > 0:
                        anchor = self._gesture_anchor(event, gesture)
                        self.zoom_requested.emit(1.0 / step, anchor.x(), anchor.y())
                    event.accept()
                    return True

            return super().event(event)


# ── GraphPlotterWindow ────────────────────────────────────────────────────────

class GraphPlotterWindow(QWidget):
    insert_image_requested = pyqtSignal(str)

    _HINT_2D = (
        "Drag or two-finger scroll to pan  ·  pinch or scroll-wheel to zoom  "
        "·  hover to trace  ·  right-click resets"
    )
    _HINT_3D = "Drag to rotate  ·  middle-drag to pan  ·  scroll to zoom  ·  right-click resets"

    _POI_NAMES = {
        "max": "maximum",
        "min": "minimum",
        "root": "root",
        "yint": "y-intercept",
        "cross": "intersection",
    }

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Graph Plotter")
        self.resize(1120, 720)
        self.setMinimumSize(700, 460)
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowCloseButtonHint
            | Qt.WindowType.WindowMinMaxButtonsHint
        )

        self._dark = True
        self._palette: dict = {}
        self._pills: list[SlidingPill] = []
        self._sliders: list[GlassSlider] = []
        self._func_rows: list[FunctionRow] = []
        self._current_plot_theme = "Default"
        self._plot_type = "cartesian"  # cartesian / polar / parametric / surface
        # Equal data units per pixel. Off for y = f(x) (the vertical window is
        # better spent framing the curve) and on for polar/parametric, where the
        # shape *is* the answer and an ellipse-shaped circle is simply wrong.
        self._square = False

        # The 2D viewport is the single source of truth for what's on screen;
        # the Window spin-boxes are a view of it, not the other way round.
        self._view: list[float] = [-_DEFAULT_HALF, _DEFAULT_HALF, -_DEFAULT_HALF, _DEFAULT_HALF]
        self._view_touched = False  # until navigated, y keeps auto-framing the data

        self._curves: list[dict] = []   # per plotted curve: label/xs/ys/color/df
        self._poi: list[dict] = []      # points of interest, for markers + hover
        self._deriv_info: list[str] = []
        self._hover_active = False

        # 3D is gated behind an experimental opt-in (it's heavy for a notes app).
        # The switch lives in the settings popup with the other opt-ins; this
        # window's own toggle writes the same preference, so the two agree.
        self._exp_3d = get_pref("experimental_3d_plots")

        self._pan_start_px: Optional[tuple[float, float]] = None
        self._pan_view: Optional[list[float]] = None

        # 3D rotation drag state
        self._rot_start: Optional[tuple[float, float]] = None
        self._rot_view: Optional[tuple[float, float]] = None
        self._pan3d_active = False

        # Compiled-expression caches (avoid re-parsing on view/style changes)
        self._cache_2d: dict[str, Parsed2D] = {}
        self._cache_3d: dict[str, tuple] = {}
        self._cache_polar: dict[str, tuple] = {}
        self._cache_param: dict[str, tuple] = {}

        # Fore/background colours of the active plot theme (set in _apply_plot_style)
        self._axis_fg = "#e8e5dc"
        self._axis_bg = "#262624"

        self._replot_timer = QTimer(self)
        self._replot_timer.setSingleShot(True)
        self._replot_timer.timeout.connect(self._replot)

        self._bg_cache = None      # blit background for the hover overlay
        self._hover_artists: list = []
        self._square_passes = 0    # corrective re-squarings since the last draw

        # Frozen-frame navigation: the viewport the last real render actually
        # drew, and the one/box/instant the current snapshot was taken with.
        self._drawn_view: list[float] = list(self._view)
        self._frozen_view: list[float] = list(self._view)
        self._frozen_plot = QRectF()
        self._frozen_at = 0.0
        self._layout_key: tuple | None = None  # tick widths the box was fitted to
        self._sampled_x = (float("-inf"), float("inf"))  # x range the curves cover

        if _HAS_MPL:
            # constrained layout recomputes margins on every draw, so the plot
            # re-fits the canvas when the window/panel is resized (2D). 3D opts
            # out in _switch_mode (constrained_layout doesn't support 3D axes).
            self._fig = Figure(dpi=100, layout="constrained")
            self._ax = self._fig.add_subplot(111)
            self._canvas = _PlotCanvas(self._fig)
            self._canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            self._canvas.setMouseTracking(True)
            self._canvas.mpl_connect("button_press_event", self._on_mpl_press)
            self._canvas.mpl_connect("button_release_event", self._on_mpl_release)
            self._canvas.mpl_connect("motion_notify_event", self._on_mpl_motion)
            self._canvas.mpl_connect("figure_leave_event", self._on_mpl_leave)
            self._canvas.mpl_connect("draw_event", self._on_mpl_draw)
            self._canvas.mpl_connect("resize_event", self._on_mpl_resize)
            self._canvas.mpl_connect("key_press_event", self._on_mpl_key)
            self._canvas.zoom_requested.connect(self._on_zoom_gesture)
            self._canvas.pan_requested.connect(self._on_pan_gesture)

        self._build_ui()
        self._add_function_row()
        self._schedule_replot()

    # ── UI construction ───────────────────────────────────────────────

    def _build_ui(self) -> None:
        self.setObjectName("plotterRoot")
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_left_rail())

        divider = QFrame()
        divider.setFixedWidth(1)
        divider.setObjectName("plotterDivider")
        root.addWidget(divider)

        root.addWidget(self._build_plot_pane(), 1)

    def _build_left_rail(self) -> QWidget:
        rail = QWidget()
        rail.setObjectName("plotterRail")
        rail.setFixedWidth(304)
        outer = QVBoxLayout(rail)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setObjectName("plotterLeftScroll")
        attach_smooth_scrolling(scroll)

        content = QWidget()
        content.setObjectName("plotterLeftContent")
        self._left_content = content
        self._left = QVBoxLayout(content)
        self._left.setContentsMargins(16, 14, 16, 14)
        self._left.setSpacing(10)
        scroll.setWidget(content)

        self._build_type_selector()
        self._build_functions_section()
        self._build_view_section()
        self._build_display_section()
        self._left.addStretch()

        outer.addWidget(scroll, 1)
        outer.addWidget(self._build_action_bar())
        return rail

    def _build_plot_pane(self) -> QWidget:
        right = QWidget()
        right.setObjectName("plotterRight")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(14, 14, 14, 10)
        rl.setSpacing(8)

        if not _HAS_MPL:
            msg = QLabel(
                "matplotlib is not installed.\n\nInstall it with:  pip install matplotlib"
            )
            msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
            msg.setStyleSheet("color: #EF4444; font-size: 14px;")
            rl.addWidget(msg, 1)
            return right

        # The raster canvas can't antialias its own rounded corners, so we nest
        # it (with a small inset) inside a rounded card painted in the same
        # colour as the figure: the card supplies the rounded outline, the
        # canvas' square corners sit inside it in a matching colour and read as
        # invisible. _apply_plot_style keeps the two colours in sync.
        self._canvas_card = _CanvasCard()
        self._canvas_card.setObjectName("plotterCanvasCard")
        card_lay = QVBoxLayout(self._canvas_card)
        card_lay.setContentsMargins(10, 10, 10, 10)
        card_lay.setSpacing(0)
        card_lay.addWidget(self._canvas)
        self._card_bg = ""  # last colour applied (avoids redundant restyle)

        self._overlay = _CanvasOverlay(self._canvas_card)
        self._overlay.buttons["plus"].clicked.connect(lambda: self._zoom_by(1 / 1.35))
        self._overlay.buttons["minus"].clicked.connect(lambda: self._zoom_by(1.35))
        self._overlay.buttons["fit"].clicked.connect(self._fit_to_data)
        self._overlay.buttons["reset"].clicked.connect(self._reset_view)
        self._canvas_card.overlay = self._overlay
        rl.addWidget(self._canvas_card, 1)

        # One status line, not two: it carries the trace read-out while the
        # cursor is over a curve and the navigation hint the rest of the time.
        self._status = QLabel(self._HINT_2D)
        self._status.setObjectName("plotterStatus")
        self._status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status.setMinimumHeight(20)
        self._status.setToolTip(
            "With the plot focused:\n"
            "  arrows — pan (hold Shift for a bigger step)\n"
            "  + / −  — zoom\n"
            "  F      — fit the curves in view\n"
            "  0      — reset the window"
        )
        rl.addWidget(self._status)
        return right

    def _build_action_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("plotterActionBar")
        lay = QVBoxLayout(bar)
        lay.setContentsMargins(16, 10, 16, 12)
        lay.setSpacing(6)

        insert = self._cta("Insert into Notes")
        insert.clicked.connect(lambda: self._export_and_insert())
        lay.addWidget(insert)

        row = QHBoxLayout()
        row.setSpacing(6)
        copy_btn = self._chip("Copy")
        copy_btn.clicked.connect(self._copy_to_clipboard)
        row.addWidget(copy_btn, 1)
        save_btn = self._chip("Save…")
        save_btn.clicked.connect(self._export_to_file)
        row.addWidget(save_btn, 1)
        lay.addLayout(row)
        return bar

    # ── small builders ────────────────────────────────────────────────

    def _section_title(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("plotterSectionTitle")
        return lbl

    def _chip(self, text: str, *, checkable: bool = False) -> QPushButton:
        btn = QPushButton(text)
        btn.setProperty("chip", True)
        btn.setMinimumHeight(28)
        btn.setCheckable(checkable)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        return btn

    def _toggle(self, text: str) -> QPushButton:
        """An on/off chip styled to stay quiet when active (accent outline, no
        fill) so several can be 'on' at once without the panel reading as loud."""
        btn = self._chip(text, checkable=True)
        btn.setProperty("toggle", True)
        return btn

    def _cta(self, text: str) -> QPushButton:
        """The one filled accent button — the panel's primary action."""
        btn = QPushButton(text)
        btn.setProperty("cta", True)
        btn.setMinimumHeight(32)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        return btn

    def _segmented(self, items, current: str, on_pick) -> tuple[QWidget, dict]:
        """An exclusive chip row wearing the app's sliding selection lozenge.

        QSS keeps the checked background transparent (see _apply_stylesheet) —
        the pill behind the row is what shows the selection, so it slides
        between segments instead of blinking on, like the toolbar's.
        """
        holder = QWidget()
        lay = QHBoxLayout(holder)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        group = QButtonGroup(holder)
        group.setExclusive(True)
        buttons: dict[str, QPushButton] = {}
        for label, key, tip in items:
            btn = self._chip(label, checkable=True)
            if tip:
                btn.setToolTip(tip)
            btn.setChecked(key == current)
            btn.clicked.connect(lambda _checked, k=key: on_pick(k))
            group.addButton(btn)
            lay.addWidget(btn, 1)
            buttons[key] = btn

        def checked_rect() -> QRect | None:
            btn = group.checkedButton()
            return btn.geometry() if btn is not None else None

        pill = SlidingPill(holder, checked_rect, radius=8.0)
        group.buttonToggled.connect(lambda _b, _c: pill.sync())
        self._pills.append(pill)
        return holder, buttons

    def _slider(self, lo: int, hi: int, value: int, fmt, on_change) -> tuple[QWidget, GlassSlider, QLabel]:
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        slider = GlassSlider(Qt.Orientation.Horizontal)
        slider.setRange(lo, hi)
        slider.setValue(value)
        readout = QLabel(fmt(value))
        readout.setObjectName("plotterSliderValue")
        readout.setFixedWidth(34)
        readout.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        slider.valueChanged.connect(lambda v: (readout.setText(fmt(v)), on_change(v)))
        lay.addWidget(slider, 1)
        lay.addWidget(readout)
        self._sliders.append(slider)
        return row, slider, readout

    def _labelled_pair(self, text: str, widget: QWidget) -> tuple[QWidget, QLabel]:
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lbl = QLabel(text)
        lbl.setObjectName("plotterFieldLabel")
        lbl.setFixedWidth(46)
        lay.addWidget(lbl)
        lay.addWidget(widget, 1)
        return row, lbl

    def _labelled(self, text: str, widget: QWidget) -> QWidget:
        return self._labelled_pair(text, widget)[0]

    # ── sections ──────────────────────────────────────────────────────

    def _build_type_selector(self) -> None:
        # The 3D segment is always built and merely hidden, so flipping the
        # experimental opt-in never has to rebuild the row (and strand the
        # sliding pill parented to it).
        self._type_row, self._type_btns = self._segmented(
            [
                ("y = f(x)", "cartesian", "Plot y as a function of x"),
                ("Polar", "polar", "Plot r as a function of θ"),
                ("Param", "parametric", "Plot x(t), y(t)"),
                ("3D", "surface", "Plot a surface z = f(x, y)"),
            ],
            self._plot_type,
            self._set_plot_type,
        )
        self._type_btns["surface"].setVisible(self._exp_3d and _HAS_MPL3D)
        self._left.addWidget(self._type_row)

    def _build_functions_section(self) -> None:
        self._left.addWidget(self._section_title("Functions"))
        self._func_container = QWidget()
        self._func_layout = QVBoxLayout(self._func_container)
        self._func_layout.setContentsMargins(0, 0, 0, 0)
        self._func_layout.setSpacing(5)
        self._left.addWidget(self._func_container)

        self._add_btn = self._chip("+  Add function")
        self._add_btn.clicked.connect(self._add_function_row)
        self._left.addWidget(self._add_btn)

    def _build_view_section(self) -> None:
        self._left.addWidget(self._section_title("View"))

        row = QHBoxLayout()
        row.setSpacing(5)
        fit = self._chip("Fit")
        fit.setToolTip("Frame every plotted curve")
        fit.clicked.connect(self._fit_to_data)
        row.addWidget(fit, 1)
        self._square_btn = self._toggle("Square")
        self._square_btn.setChecked(self._square)
        self._square_btn.setToolTip(
            "Equal units on both axes — circles stay round and slopes read true"
        )
        self._square_btn.toggled.connect(self._set_square)
        row.addWidget(self._square_btn, 1)
        reset = self._chip("Reset")
        reset.setToolTip("Back to x, y ∈ [−10, 10]")
        reset.clicked.connect(self._reset_view)
        row.addWidget(reset, 1)
        self._left.addLayout(row)

        window = _CollapsibleSection("Window", expanded=False)

        def spin(val: float, on_change) -> QDoubleSpinBox:
            s = QDoubleSpinBox()
            s.setRange(-1_000_000, 1_000_000)
            s.setValue(val)
            s.setDecimals(2)
            s.setSingleStep(1.0)
            # The wide range gives the spinbox a large natural minimum width;
            # cap it so two side-by-side boxes can shrink to fit the rail
            # instead of forcing the content wider than the viewport.
            s.setMinimumWidth(50)
            s.valueChanged.connect(on_change)
            return s

        def pair(lo: QDoubleSpinBox, hi: QDoubleSpinBox) -> QWidget:
            w = QWidget()
            lay = QHBoxLayout(w)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(5)
            lay.addWidget(lo, 1)
            dash = QLabel("to")
            dash.setObjectName("plotterFieldLabel")
            lay.addWidget(dash)
            lay.addWidget(hi, 1)
            return w

        self._x_min = spin(-_DEFAULT_HALF, self._on_x_spin_changed)
        self._x_max = spin(_DEFAULT_HALF, self._on_x_spin_changed)
        window.add_widget(self._labelled("x", pair(self._x_min, self._x_max)))

        self._y_min = spin(-_DEFAULT_HALF, self._on_y_spin_changed)
        self._y_max = spin(_DEFAULT_HALF, self._on_y_spin_changed)
        self._y_output_row = self._labelled("y", pair(self._y_min, self._y_max))
        window.add_widget(self._y_output_row)

        # Parameter range for polar (θ) / parametric (t); hidden for cartesian.
        self._t_min = spin(0.0, self._schedule_replot)
        self._t_max = spin(6.28, self._schedule_replot)
        self._param_row, self._param_label = self._labelled_pair(
            "t", pair(self._t_min, self._t_max)
        )
        self._param_row.setVisible(False)
        window.add_widget(self._param_row)

        # 3D: y input range (the surface's second domain axis).
        self._y_in_min = spin(-_DEFAULT_HALF, self._schedule_replot)
        self._y_in_max = spin(_DEFAULT_HALF, self._schedule_replot)
        self._y_input_row = self._labelled("y in", pair(self._y_in_min, self._y_in_max))
        self._y_input_row.setVisible(False)
        window.add_widget(self._y_input_row)

        self._window_section = window
        self._left.addWidget(window)

    def _build_display_section(self) -> None:
        self._left.addWidget(self._section_title("Display"))

        row = QHBoxLayout()
        row.setSpacing(5)
        self._grid_btn = self._toggle("Grid")
        self._grid_btn.setChecked(True)
        self._grid_btn.toggled.connect(lambda _: self._schedule_replot())
        row.addWidget(self._grid_btn, 1)

        self._legend_btn = self._toggle("Legend")
        self._legend_btn.setChecked(True)
        self._legend_btn.toggled.connect(lambda _: self._schedule_replot())
        row.addWidget(self._legend_btn, 1)

        self._poi_btn = self._toggle("Points")
        self._poi_btn.setChecked(True)
        self._poi_btn.setToolTip(
            "Mark turning points, roots and intersections — hover one to read "
            "off its coordinates (y = f(x) only)"
        )
        self._poi_btn.toggled.connect(lambda _: self._schedule_replot())
        row.addWidget(self._poi_btn, 1)
        self._left.addLayout(row)

        appearance = _CollapsibleSection("Appearance", expanded=False)

        holder, self._theme_btns = self._segmented(
            [(name, name, "") for name in ("Default", "Dark", "Minimal")],
            self._current_plot_theme,
            self._set_plot_theme,
        )
        appearance.add_widget(holder)

        lw_row, self._lw_slider, _ = self._slider(
            5, 50, 18, lambda v: f"{v / 10:.1f}", lambda _v: self._schedule_replot()
        )
        appearance.add_widget(self._labelled("Width", lw_row))

        res_row, self._res_slider, _ = self._slider(
            100, 3000, 600, str, lambda _v: self._schedule_replot()
        )
        self._res_slider.setSingleStep(100)
        appearance.add_widget(self._labelled("Points", res_row))

        op_row, self._opacity_slider, _ = self._slider(
            10, 100, 80, lambda v: f"{v / 100:.2f}", lambda _v: self._schedule_replot()
        )
        self._opacity_row = self._labelled("Opacity", op_row)
        self._opacity_row.setVisible(False)
        appearance.add_widget(self._opacity_row)

        deriv_row = QHBoxLayout()
        deriv_row.setSpacing(6)
        # Off by default: the status line's job when idle is to teach the
        # navigation, and the numeric slope at the traced point (always shown)
        # is the more useful half of this anyway.
        self._deriv_btn = self._toggle("Show f′(x)")
        self._deriv_btn.setToolTip(
            "Keep the symbolic derivative on the status line (y = f(x) only)"
        )
        self._deriv_btn.toggled.connect(lambda _: self._update_status())
        deriv_row.addWidget(self._deriv_btn)
        deriv_row.addStretch()
        appearance.add_layout(deriv_row)

        exp_row = QHBoxLayout()
        exp_row.setSpacing(6)
        self._exp3d_btn = self._toggle("3D surfaces")
        self._exp3d_btn.setChecked(self._exp_3d)
        self._exp3d_btn.setToolTip("Experimental — adds a 3D surface plot type")
        if not _HAS_MPL3D:
            self._exp3d_btn.setEnabled(False)
            self._exp3d_btn.setToolTip("mpl_toolkits.mplot3d not available")
        self._exp3d_btn.toggled.connect(self._set_experimental_3d)
        exp_row.addWidget(self._exp3d_btn)
        exp_row.addStretch()
        appearance.add_layout(exp_row)

        self._left.addWidget(appearance)

        # Insert only a sub-interval of x (collapsed by default).
        itvl = _CollapsibleSection("Insert a range", expanded=False)
        itvl_row = QWidget()
        il = QHBoxLayout(itvl_row)
        il.setContentsMargins(0, 0, 0, 0)
        il.setSpacing(5)
        self._itvl_x1 = QDoubleSpinBox()
        self._itvl_x2 = QDoubleSpinBox()
        for spin_box, val in ((self._itvl_x1, -5.0), (self._itvl_x2, 5.0)):
            spin_box.setRange(-1_000_000, 1_000_000)
            spin_box.setValue(val)
            spin_box.setDecimals(1)
            spin_box.setMinimumWidth(50)
        il.addWidget(self._itvl_x1, 1)
        dash = QLabel("to")
        dash.setObjectName("plotterFieldLabel")
        il.addWidget(dash)
        il.addWidget(self._itvl_x2, 1)
        itvl.add_widget(self._labelled("x", itvl_row))

        itvl_btn = self._chip("Insert this interval")
        itvl_btn.clicked.connect(
            lambda: self._export_and_insert(
                x_override=(self._itvl_x1.value(), self._itvl_x2.value())
            )
        )
        itvl.add_widget(itvl_btn)
        self._left.addWidget(itvl)

    # ── Mode / plot type ──────────────────────────────────────────────

    @property
    def _mode(self) -> str:
        return "3d" if self._plot_type == "surface" else "2d"

    def _set_experimental_3d(self, enabled: bool) -> None:
        self._exp_3d = enabled
        set_pref("experimental_3d_plots", enabled)
        self._apply_experimental_3d()

    def set_experimental_3d(self, enabled: bool) -> None:
        """Follow the switch in the settings popup, without writing it back.

        The plotter's own toggle is the same preference seen from the other
        side; this is the half that has to move when it is flipped elsewhere,
        and it must not re-emit or the two chase each other.
        """
        if enabled == self._exp_3d:
            return
        self._exp_3d = enabled
        blocker = QSignalBlocker(self._exp3d_btn)
        self._exp3d_btn.setChecked(enabled)
        del blocker
        self._apply_experimental_3d()

    def _apply_experimental_3d(self) -> None:
        if not self._exp_3d and self._plot_type == "surface":
            self._set_plot_type("cartesian")
        self._type_btns["surface"].setVisible(self._exp_3d and _HAS_MPL3D)

    def _set_plot_type(self, ptype: str) -> None:
        if ptype == self._plot_type:
            return
        was_3d = self._mode == "3d"
        self._plot_type = ptype
        is_3d = self._mode == "3d"

        btn = self._type_btns.get(ptype)
        if btn is not None and not btn.isChecked():
            btn.setChecked(True)

        parametric = ptype in ("polar", "parametric")
        self._param_row.setVisible(parametric)
        if parametric:
            self._param_label.setText("θ" if ptype == "polar" else "t")
            for spin_box, val in ((self._t_min, 0.0), (self._t_max, 6.28)):
                spin_box.blockSignals(True)
                spin_box.setValue(val)
                spin_box.blockSignals(False)
            # A rose or a circle drawn on unequal axes is just wrong, so these
            # types arrive square; the toggle flips visibly and stays overridable.
            if not self._square:
                self._square_btn.setChecked(True)
            self._view_touched = False  # let the new curve frame itself

        self._y_input_row.setVisible(is_3d)
        self._y_output_row.setVisible(not is_3d)
        self._opacity_row.setVisible(is_3d)
        self._square_btn.setEnabled(not is_3d)
        self._deriv_btn.setEnabled(ptype == "cartesian")
        self._poi_btn.setEnabled(ptype == "cartesian")
        if hasattr(self, "_status"):
            self._status.setText(self._HINT_3D if is_3d else self._HINT_2D)
        if hasattr(self, "_overlay"):
            self._overlay.setVisible(not is_3d)
        self._refresh_row_placeholders()

        if _HAS_MPL and was_3d != is_3d:
            self._swap_axes(is_3d)
        self._schedule_replot()

    def _swap_axes(self, is_3d: bool) -> None:
        # Disconnect Axes3D mouse handlers before destroying the axes.
        if hasattr(self._ax, "mouse_clear"):
            try:
                self._ax.mouse_clear()
            except Exception:
                pass
        # The old axes is about to be destroyed; anything hover still points at
        # belongs to it, and a motion event in the replot debounce would reach
        # for artists that are no longer in the figure.
        self._bg_cache = None
        self._hover_artists = []
        self._hover_active = False
        self._curves = []
        self._poi = []
        self._layout_key = None  # a fresh axes has to be laid out from scratch
        self._canvas.unfreeze()
        self._fig.clear()
        if is_3d and _HAS_MPL3D:
            self._fig.set_layout_engine("none")
            self._ax = self._fig.add_subplot(111, projection="3d")
            # Use our damped rotation handler instead of the built-in one.
            if hasattr(self._ax, "disable_mouse_rotation"):
                self._ax.disable_mouse_rotation()
        else:
            self._fig.set_layout_engine("constrained")
            self._ax = self._fig.add_subplot(111)
        self._canvas.draw_idle()

    # ── Function rows ──────────────────────────────────────────────────

    def _add_function_row(self) -> None:
        if len(self._func_rows) >= _MAX_FUNCTIONS:
            return
        idx = len(self._func_rows)
        row = FunctionRow(_COLORS[idx % len(_COLORS)], idx + 1, self._func_container)
        row.set_plot_type(self._plot_type, idx + 1)
        row.changed.connect(self._schedule_replot)
        row.remove_requested.connect(self._remove_function_row)
        row.apply_palette(self._dark, self._palette)
        self._func_layout.addWidget(row)
        self._func_rows.append(row)
        self._add_btn.setEnabled(len(self._func_rows) < _MAX_FUNCTIONS)
        if idx:
            row.focus_expression()

    def _remove_function_row(self, row: FunctionRow) -> None:
        if len(self._func_rows) <= 1:
            row.clear_expression()
            return
        self._func_rows.remove(row)
        self._func_layout.removeWidget(row)
        row.setParent(None)
        row.deleteLater()
        self._add_btn.setEnabled(True)
        self._schedule_replot()

    def _refresh_row_placeholders(self) -> None:
        for i, row in enumerate(self._func_rows):
            row.set_plot_type(self._plot_type, i + 1)

    # ── Viewport ───────────────────────────────────────────────────────

    def _axes_pixel_size(self) -> tuple[float, float]:
        if not _HAS_MPL:
            return 1.0, 1.0
        try:
            bbox = self._ax.get_window_extent()
            if bbox.width > 1 and bbox.height > 1:
                return float(bbox.width), float(bbox.height)
        except Exception:
            pass
        size = self._canvas.size()
        return max(1.0, float(size.width())), max(1.0, float(size.height()))

    def _plot_widget_rect(self) -> QRectF:
        """The axes box in widget pixels — matplotlib reports it in display
        pixels measured from the bottom left."""
        try:
            box = self._ax.get_window_extent()
            dpr = self._canvas.devicePixelRatioF() or 1.0
            return QRectF(
                box.x0 / dpr,
                (self._fig.bbox.height - box.y1) / dpr,
                box.width / dpr,
                box.height / dpr,
            )
        except Exception:
            return QRectF()

    def _pinned_rects(self) -> list[QRectF]:
        """Chrome drawn inside the plot box that is not part of the data."""
        legend = self._ax.get_legend()
        if legend is None:
            return []
        try:
            box = legend.get_window_extent()
            dpr = self._canvas.devicePixelRatioF() or 1.0
            return [
                QRectF(
                    box.x0 / dpr,
                    (self._fig.bbox.height - box.y1) / dpr,
                    box.width / dpr,
                    box.height / dpr,
                ).adjusted(-2, -2, 2, 2)  # room for the rounded frame
            ]
        except Exception:
            return []

    # ── Frozen-frame navigation ───────────────────────────────────────

    def _begin_preview(self) -> bool:
        """Freeze the rendered frame so this gesture can blit rather than draw."""
        if self._mode != "2d" or not _HAS_MPL:
            return False
        if self._canvas.frozen:
            return True
        rect = self._plot_widget_rect()
        if rect.width() < 8 or rect.height() < 8:
            return False
        # The tracer lives in the frame we are about to snapshot; leaving it in
        # would smear a stale read-out across the pan.
        self._clear_hover()
        if not self._canvas.freeze(rect, QColor(self._axis_bg), self._pinned_rects()):
            return False
        # _view has already moved to where the gesture wants it; the pixels just
        # captured are of wherever the last real render left off. Reading
        # _drawn_view *after* the grab is deliberate — grabbing flushes a
        # pending draw, and that draw would have caught the two up.
        self._frozen_view = list(self._drawn_view)
        self._frozen_plot = rect
        self._frozen_at = time.monotonic()
        return True

    def _preview_is_stale(self) -> bool:
        """Has the gesture carried the frozen frame past what it can honestly
        show — a bare edge, visible blur, or labels too long out of date?"""
        if time.monotonic() - self._frozen_at > _PREVIEW_MAX_MS / 1000.0:
            return True
        fx0, fx1, fy0, fy1 = self._frozen_view
        x0, x1, y0, y1 = self._view
        span_x, span_y = (x1 - x0) or 1.0, (y1 - y0) or 1.0
        zoom = (fx1 - fx0) / span_x  # > 1 magnifies the frame, < 1 shrinks it
        if not 1.0 / _PREVIEW_MAX_SHRINK < zoom < _PREVIEW_MAX_BLUR:
            return True
        drift = max(
            abs((x0 + x1) - (fx0 + fx1)) / (2.0 * span_x),
            abs((y0 + y1) - (fy0 + fy1)) / (2.0 * span_y),
        )
        return drift > _PREVIEW_MAX_DRIFT

    def _preview_transform(self) -> QTransform:
        """Map the frozen frame's plot box onto the current viewport."""
        fx0, fx1, fy0, fy1 = self._frozen_view
        x0, x1, y0, y1 = self._view
        rect = self._frozen_plot
        sx = (fx1 - fx0) / (x1 - x0)
        sy = (fy1 - fy0) / (y1 - y0)
        # Screen y runs downward, so the frozen top edge is what anchors it.
        dx = (fx0 - x0) / (x1 - x0) * rect.width()
        dy = (y1 - fy1) / (y1 - y0) * rect.height()
        xform = QTransform()
        xform.translate(rect.left() + dx, rect.top() + dy)
        xform.scale(sx, sy)
        xform.translate(-rect.left(), -rect.top())
        return xform

    def _flush_draw(self) -> None:
        """Render for real, releasing any frozen frame in the same repaint —
        unfreezing first would flash the pre-gesture frame in between."""
        if self._canvas.frozen:
            self._canvas.draw()
            self._canvas.unfreeze()
        else:
            self._canvas.draw_idle()

    def _tick_extent_key(self) -> tuple:
        """A cheap proxy for how much room the tick labels want.

        Constrained layout exists to re-fit the axes box when that changes, and
        every digit is one width in the default face, so the longest label on
        each axis is enough to know whether it can have.
        """
        key: list[int] = []
        for axis in (self._ax.xaxis, self._ax.yaxis):
            try:
                labels = axis.get_major_formatter().format_ticks(
                    list(axis.get_majorticklocs())
                )
            except Exception:
                return ()
            key.append(max((len(str(text)) for text in labels), default=0))
        return tuple(key)

    def _sync_layout_engine(self) -> None:
        """Run constrained layout only when the axes box could actually move.

        It re-solves on *every* draw otherwise, which was half the cost of a
        frame; panning almost never changes the margins it is solving for.
        """
        if not _HAS_MPL or self._mode == "3d":
            return
        key = self._tick_extent_key()
        active = (not key) or key != self._layout_key
        if active:
            self._layout_key = key
        self._fig.set_layout_engine("constrained" if active else "none")

    def _set_view(self, x0, x1, y0, y1, *, keep: str = "x", touched: bool = True) -> None:
        """Install a viewport, squaring it about the axis named by ``keep``."""
        if not all(np.isfinite(v) for v in (x0, x1, y0, y1)):
            return
        if x1 - x0 < _MIN_SPAN or y1 - y0 < _MIN_SPAN:
            return
        if x1 - x0 > _MAX_SPAN or y1 - y0 > _MAX_SPAN:
            return
        if self._square and self._mode == "2d":
            w, h = self._axes_pixel_size()
            if keep == "fit":
                # Grow whichever axis would otherwise clip: squaring from x
                # gives a y-span of xspan·h/w, which has to cover the requested
                # one, i.e. xspan/w ≥ yspan/h.
                keep = "x" if (x1 - x0) / w >= (y1 - y0) / h else "y"
            if keep == "y":
                cx = (x0 + x1) / 2.0
                half = (y1 - y0) * (w / h) / 2.0
                x0, x1 = cx - half, cx + half
            else:
                cy = (y0 + y1) / 2.0
                half = (x1 - x0) * (h / w) / 2.0
                y0, y1 = cy - half, cy + half
        self._view = [float(x0), float(x1), float(y0), float(y1)]
        if touched:
            self._view_touched = True
        self._write_view_to_spins()

    def _apply_view_to_axes(self) -> None:
        self._ax.set_xlim(self._view[0], self._view[1])
        self._ax.set_ylim(self._view[2], self._view[3])

    def _write_view_to_spins(self) -> None:
        for spin_box, val in (
            (self._x_min, self._view[0]),
            (self._x_max, self._view[1]),
            (self._y_min, self._view[2]),
            (self._y_max, self._view[3]),
        ):
            spin_box.blockSignals(True)
            spin_box.setValue(val)
            spin_box.blockSignals(False)

    def _on_x_spin_changed(self, _value: float = 0.0) -> None:
        if self._mode == "3d":
            self._schedule_replot()
            return
        x0, x1 = self._x_min.value(), self._x_max.value()
        if x1 <= x0:
            return
        self._set_view(x0, x1, self._view[2], self._view[3], keep="x")
        self._refresh_view()

    def _on_y_spin_changed(self, _value: float = 0.0) -> None:
        y0, y1 = self._y_min.value(), self._y_max.value()
        if y1 <= y0:
            return
        self._set_view(self._view[0], self._view[1], y0, y1, keep="y")
        self._refresh_view()

    def _refresh_view(self, *, resample: bool = True, live: bool = False) -> None:
        """Show the current viewport now; resample the curves once it settles.

        ``live`` marks a frame of an ongoing gesture, which is blitted off the
        frozen frame rather than rendered — until the frame has been carried far
        enough that the labels and the sampled overscan want catching up.
        """
        if not _HAS_MPL or self._mode == "3d":
            self._schedule_replot()
            return
        self._apply_view_to_axes()
        # Staleness is judged after freezing, not before: a single large step —
        # a coarse pinch, a keyboard zoom — can outrun the frame it is being
        # measured against on the very first frame of a gesture.
        if live and self._begin_preview() and not self._preview_is_stale():
            self._canvas.preview(self._preview_transform())
        elif live:
            # Re-anchor: render for real, and let the next frame freeze afresh.
            # The curves are only resampled if the view has left the window they
            # were sampled over — and the layout is held either way, since
            # re-solving the axes box is half the cost of a frame and a pan
            # does not move it.
            lo, hi = self._sampled_x
            if self._view[0] < lo or self._view[1] > hi:
                self._replot_timer.stop()
                self._replot()
                return
            self._fig.set_layout_engine("none")
            self._flush_draw()
        else:
            self._sync_layout_engine()
            self._flush_draw()
        if resample:
            self._replot_timer.start(_INTERACT_DEBOUNCE_MS)

    def _zoom_about(self, factor: float, cx: float, cy: float, *, live: bool = False) -> None:
        x0, x1, y0, y1 = self._view
        self._set_view(
            cx + (x0 - cx) * factor,
            cx + (x1 - cx) * factor,
            cy + (y0 - cy) * factor,
            cy + (y1 - cy) * factor,
        )
        self._refresh_view(live=live)

    def _zoom_by(self, factor: float, *, live: bool = False) -> None:
        """Zoom about the centre of the view (the overlay's ± buttons)."""
        if self._mode == "3d":
            self._zoom_3d(factor)
            return
        x0, x1, y0, y1 = self._view
        self._zoom_about(factor, (x0 + x1) / 2.0, (y0 + y1) / 2.0, live=live)

    def _set_square(self, enabled: bool) -> None:
        self._square = enabled
        if enabled:
            self._set_view(*self._view, keep="x", touched=False)
        self._refresh_view()

    def _reset_view(self) -> None:
        if self._mode == "3d":
            for spin_box, val in (
                (self._x_min, -_DEFAULT_HALF), (self._x_max, _DEFAULT_HALF),
                (self._y_in_min, -_DEFAULT_HALF), (self._y_in_max, _DEFAULT_HALF),
            ):
                spin_box.blockSignals(True)
                spin_box.setValue(val)
                spin_box.blockSignals(False)
            if _HAS_MPL:
                self._ax.view_init(elev=30, azim=-60)  # type: ignore[attr-defined]
                self._canvas.draw_idle()  # reflect the angle reset instantly
            self._schedule_replot()
            return
        self._set_view(
            -_DEFAULT_HALF, _DEFAULT_HALF, -_DEFAULT_HALF, _DEFAULT_HALF, touched=False
        )
        self._view_touched = False  # let y re-frame the data again
        self._refresh_view()

    def _data_bounds(self) -> Optional[tuple[float, float, float, float]]:
        xs_all, ys_all = [], []
        for curve in self._curves:
            xs = np.asarray(curve["xs"], dtype=float)
            ys = np.asarray(curve["ys"], dtype=float)
            ok = np.isfinite(xs) & np.isfinite(ys)
            if np.any(ok):
                xs_all.append(xs[ok])
                ys_all.append(ys[ok])
        if not xs_all:
            return None
        xb = _robust_bounds(np.concatenate(xs_all))
        yb = _robust_bounds(np.concatenate(ys_all))
        if xb is None or yb is None:
            return None
        return xb[0], xb[1], yb[0], yb[1]

    def _frame_bounds(self, *, touched: bool) -> bool:
        """Put every plotted curve inside the window. Returns whether it could."""
        bounds = self._data_bounds()
        if bounds is None:
            return False
        x0, x1, y0, y1 = bounds
        px = (x1 - x0) * 0.06 or 1.0
        py = (y1 - y0) * 0.10 or 1.0
        self._set_view(x0 - px, x1 + px, y0 - py, y1 + py, keep="fit", touched=touched)
        return True

    def _fit_to_data(self) -> None:
        """Frame every plotted curve — the grapher's 'zoom to fit'."""
        if self._mode == "3d":
            self._reset_view()
            return
        if self._plot_type == "cartesian":
            # A cartesian curve is sampled *from* the window, so fitting x would
            # be a no-op that only ever widens it: fit the vertical only.
            if not self._fit_y(touched=True):
                self._reset_view()
                return
        elif not self._frame_bounds(touched=True):
            self._reset_view()
            return
        self._refresh_view()

    def _fit_y(self, *, touched: bool) -> bool:
        """Frame the visible data vertically, leaving the x window alone."""
        ys_all = []
        for curve in self._curves:
            xs = np.asarray(curve["xs"], dtype=float)
            ys = np.asarray(curve["ys"], dtype=float)
            inside = (xs >= self._view[0]) & (xs <= self._view[1]) & np.isfinite(ys)
            if np.any(inside):
                ys_all.append(ys[inside])
        if not ys_all:
            return False
        bounds = _robust_bounds(np.concatenate(ys_all))
        if bounds is None:
            return False
        y0, y1 = bounds
        pad = (y1 - y0) * 0.10 or 1.0
        squared, self._square = self._square, False  # y only; x must not move
        try:
            self._set_view(
                self._view[0], self._view[1], y0 - pad, y1 + pad, keep="y",
                touched=touched,
            )
        finally:
            self._square = squared
        return True

    def _auto_frame(self) -> None:
        """Until the view is navigated, keep it framing whatever is plotted.

        Square mode is skipped for y = f(x): squaring derives one span from the
        other, so re-fitting y would drag x with it and the next resample would
        fit a wider y — a viewport that walks away on its own.
        """
        if self._plot_type == "cartesian":
            if not self._square:
                self._fit_y(touched=False)
                self._apply_view_to_axes()
        elif self._frame_bounds(touched=False):
            self._apply_view_to_axes()

    # ── Gestures / mouse ───────────────────────────────────────────────

    def _display_coords(self, x_px: float, y_px: float) -> tuple[float, float]:
        """Widget pixels -> matplotlib display coordinates (origin bottom-left)."""
        dpr = self._canvas.devicePixelRatioF() or 1.0
        return x_px * dpr, self._fig.bbox.height - y_px * dpr

    def _data_at_widget_pos(self, x_px: float, y_px: float) -> Optional[tuple[float, float]]:
        try:
            point = self._ax.transData.inverted().transform(
                self._display_coords(x_px, y_px)
            )
        except Exception:
            return None
        if not np.all(np.isfinite(point)):
            return None
        return float(point[0]), float(point[1])

    def _on_zoom_gesture(self, factor: float, x_px: float, y_px: float) -> None:
        if self._mode == "3d":
            self._zoom_3d(factor)
            return
        anchor = self._data_at_widget_pos(x_px, y_px)
        if anchor is None:
            self._zoom_by(factor, live=True)
            return
        self._zoom_about(factor, anchor[0], anchor[1], live=True)

    def _on_pan_gesture(self, dx_px: float, dy_px: float) -> None:
        if self._mode == "3d" or not _HAS_MPL:
            return
        w, h = self._axes_pixel_size()
        x0, x1, y0, y1 = self._view
        # The axes extent is in matplotlib display pixels (already scaled by the
        # device ratio); the wheel delta is in Qt logical pixels. Panning would
        # run at half speed on a HiDPI screen without this.
        dpr = self._canvas.devicePixelRatioF() or 1.0
        dx_px, dy_px = dx_px * dpr, dy_px * dpr
        # Same directions as the note canvas' trackpad pan: a positive delta
        # moves the viewport up / left.
        dx = -dx_px * (x1 - x0) / w
        dy = dy_px * (y1 - y0) / h
        self._set_view(x0 + dx, x1 + dx, y0 + dy, y1 + dy)
        self._refresh_view(live=True)

    def _on_mpl_press(self, event) -> None:
        if event.button == 3:
            self._reset_view()
            return
        if event.inaxes != self._ax or event.x is None:
            return
        if self._mode == "3d":
            if event.button == 2:
                # View-aware pan via matplotlib's own 3D handler (middle-drag).
                try:
                    self._ax.start_pan(event.x, event.y, 2)
                    self._pan3d_active = True
                except Exception:
                    self._pan3d_active = False
            elif event.button == 1:
                # Damped manual rotation (built-in handler is disabled in _swap_axes).
                self._rot_start = (float(event.x), float(event.y))
                self._rot_view = (float(self._ax.elev), float(self._ax.azim))  # type: ignore[attr-defined]
            return
        if event.button not in (1, 2):
            return
        self._clear_hover()
        self._pan_start_px = (float(event.x), float(event.y))
        self._pan_view = list(self._view)
        self._canvas.setCursor(Qt.CursorShape.ClosedHandCursor)

    def _on_mpl_release(self, event) -> None:
        if self._mode == "3d":
            if self._pan3d_active:
                try:
                    self._ax.end_pan()
                except Exception:
                    pass
                self._pan3d_active = False
            self._rot_start = None
            self._rot_view = None
            return
        if self._pan_start_px is not None:
            self._pan_start_px = None
            self._pan_view = None
            self._canvas.unsetCursor()
            self._replot_timer.start(_INTERACT_DEBOUNCE_MS)

    def _on_mpl_motion(self, event) -> None:
        if self._mode == "3d":
            self._motion_3d(event)
            return
        if self._pan_start_px is None:
            self._update_hover(event)
            return
        if self._pan_view is None or event.x is None or event.y is None:
            return
        w, h = self._axes_pixel_size()
        x0, x1, y0, y1 = self._pan_view
        dx = (self._pan_start_px[0] - event.x) * (x1 - x0) / w
        dy = (self._pan_start_px[1] - event.y) * (y1 - y0) / h
        self._set_view(x0 + dx, x1 + dx, y0 + dy, y1 + dy)
        # The release starts the resample; until then this rides the blit.
        self._refresh_view(resample=False, live=True)

    def _motion_3d(self, event) -> None:
        if self._pan3d_active:
            if event.x is None or event.y is None:
                return
            try:
                self._ax.drag_pan(2, getattr(event, "key", None), event.x, event.y)
                self._canvas.draw_idle()
            except Exception:
                pass
            return
        if self._rot_start is None or self._rot_view is None:
            return
        if event.x is None or event.y is None:
            return
        dx = float(event.x) - self._rot_start[0]
        dy = float(event.y) - self._rot_start[1]
        elev0, azim0 = self._rot_view
        self._ax.view_init(  # type: ignore[attr-defined]
            elev=elev0 + dy * _ROT_SENSITIVITY,
            azim=azim0 - dx * _ROT_SENSITIVITY,
        )
        self._canvas.draw_idle()

    def _on_mpl_leave(self, _event) -> None:
        self._clear_hover()

    # Arrow/zoom keys reach the plot only while it holds focus, so typing an
    # expression never moves the view out from under you.
    _PAN_KEYS = {"left": (-1, 0), "right": (1, 0), "up": (0, 1), "down": (0, -1)}

    def _on_mpl_key(self, event) -> None:
        key = (event.key or "").lower()
        if key in ("0", "escape"):
            self._reset_view()
            return
        if key == "f":
            self._fit_to_data()
            return
        if key in ("+", "="):
            self._zoom_by(1 / 1.35, live=True)
            return
        if key == "-":
            self._zoom_by(1.35, live=True)
            return
        step = self._PAN_KEYS.get(key) or self._PAN_KEYS.get(key.removeprefix("shift+"))
        if step is None or self._mode == "3d":
            return
        frac = 0.5 if key.startswith("shift+") else 0.12
        x0, x1, y0, y1 = self._view
        dx = step[0] * (x1 - x0) * frac
        dy = step[1] * (y1 - y0) * frac
        self._set_view(x0 + dx, x1 + dx, y0 + dy, y1 + dy)
        self._refresh_view(live=True)

    def _on_mpl_draw(self, _event) -> None:
        # What the pixels on screen now show — the anchor a frozen-frame preview
        # transforms away from.
        self._drawn_view = [*self._ax.get_xlim(), *self._ax.get_ylim()]
        if self._resquare_if_needed():
            return  # a corrected draw is on its way; cache the background then
        self._square_passes = 0
        # The hover artists are `animated`, so a full draw leaves them out —
        # which is exactly what makes this snapshot a clean background to blit
        # the tracer against.
        try:
            self._bg_cache = self._canvas.copy_from_bbox(self._fig.bbox)
        except Exception:
            self._bg_cache = None

    def _resquare_if_needed(self) -> bool:
        """Re-derive the y-span once the axes box has settled.

        Constrained layout only knows the real plot rectangle at draw time (tick
        labels change the margins), so the aspect squaring was done against was
        one layout out of date. Correcting from the draw converges in a pass or
        two; the budget makes a label-width feedback loop impossible.
        """
        if self._mode != "2d" or not self._square or self._square_passes >= 3:
            return False
        w, h = self._axes_pixel_size()
        x0, x1, y0, y1 = self._view
        per_px_x, per_px_y = (x1 - x0) / w, (y1 - y0) / h
        if abs(per_px_x - per_px_y) <= per_px_x * 1e-6:
            return False
        self._square_passes += 1
        self._set_view(x0, x1, y0, y1, keep="x", touched=False)
        self._apply_view_to_axes()
        self._canvas.draw_idle()
        return True

    def _on_mpl_resize(self, _event) -> None:
        self._bg_cache = None
        self._square_passes = 0
        self._layout_key = None  # the box has to be re-solved for the new size
        self._canvas.unfreeze()
        if self._mode == "2d" and self._square:
            # Squaring is a function of the axes' pixel aspect, so a resize
            # changes what "equal units" means.
            self._set_view(*self._view, keep="x", touched=False)
            self._apply_view_to_axes()

    def _zoom_3d(self, factor: float) -> None:
        # Zoom by widening/narrowing the actual input domain (like 2D) so the
        # tick values genuinely change (x: ±10 → ±50) instead of merely scaling
        # the rendered cube. Scroll-up gives factor < 1 → domain shrinks (in).
        for lo_spin, hi_spin in (
            (self._x_min, self._x_max),
            (self._y_in_min, self._y_in_max),
        ):
            lo, hi = lo_spin.value(), hi_spin.value()
            c = (lo + hi) / 2.0
            for spin_box, val in (
                (lo_spin, c + (lo - c) * factor),
                (hi_spin, c + (hi - c) * factor),
            ):
                spin_box.blockSignals(True)
                spin_box.setValue(val)
                spin_box.blockSignals(False)
        self._replot_timer.start(_INTERACT_DEBOUNCE_MS)

    # ── Plotting ───────────────────────────────────────────────────────

    def _set_plot_theme(self, theme: str) -> None:
        self._current_plot_theme = theme
        self._schedule_replot()

    def _schedule_replot(self, *_args) -> None:
        if _HAS_MPL:
            self._replot_timer.start(_EDIT_DEBOUNCE_MS)

    def _cached(self, cache: dict, expr: str, parse):
        entry = cache.get(expr)
        if entry is None:
            if len(cache) > 64:
                cache.clear()
            entry = parse(expr)
            cache[expr] = entry
        return entry

    def _replot(self) -> None:
        if self._mode == "3d":
            self._replot_3d()
        else:
            self._replot_2d()

    def _sample_grid(self) -> np.ndarray:
        """The x samples for a cartesian plot: the window plus an overscan on
        each side, so a pan or zoom-out shows real curve rather than a stump
        until the resample lands."""
        x0, x1 = self._view[0], self._view[1]
        span = max(x1 - x0, _MIN_SPAN)
        n = int(self._res_slider.value())
        total = int(n * (1 + 2 * _SAMPLE_OVERSCAN))
        return np.linspace(x0 - span * _SAMPLE_OVERSCAN, x1 + span * _SAMPLE_OVERSCAN, total)

    def _replot_2d(self) -> None:
        if not _HAS_MPL:
            return
        self._ax.cla()
        self._bg_cache = None
        self._hover_artists = []
        self._apply_plot_style()

        # Bold zero-axes so the origin stays visible when panned away from.
        self._ax.axhline(0, color=self._axis_fg, linewidth=1.1, alpha=0.55, zorder=0.5)
        self._ax.axvline(0, color=self._axis_fg, linewidth=1.1, alpha=0.55, zorder=0.5)

        self._curves = []
        derivs: list[str] = []

        # Poles and out-of-domain samples are normal here — 1/x at 0, log of a
        # negative — and are handled by the NaN masking below, so numpy's
        # per-sample warnings are pure console noise.
        with np.errstate(all="ignore"):
            self._sample_curves(derivs)

        self._draw_grid()
        if self._legend_btn.isChecked() and self._curves:
            legend = self._ax.legend(
                fontsize=8, loc="best", fancybox=True, framealpha=0.9, borderpad=0.7
            )
            self._style_legend(legend)

        # Until the user navigates, the window keeps framing the data — after
        # that the viewport is theirs and nothing moves it unasked.
        if not self._view_touched and self._curves:
            self._auto_frame()
        self._ax.set_aspect("auto")  # squaring is ours, not matplotlib's
        self._apply_view_to_axes()

        with np.errstate(all="ignore"):
            self._collect_poi()
        self._draw_poi()
        self._build_hover_artists()

        self._deriv_info = derivs
        self._sync_layout_engine()
        self._flush_draw()
        self._update_status()

    def _sample_curves(self, derivs: list[str]) -> None:
        lw = self._lw_slider.value() / 10.0
        x_vals = self._sample_grid()
        ptype = self._plot_type
        # How far a pan can travel before the curves need sampling again. Polar
        # and parametric curves are sampled over their parameter, not the
        # window, so moving the window never invalidates them.
        self._sampled_x = (
            (float(x_vals[0]), float(x_vals[-1])) if ptype == "cartesian"
            else (float("-inf"), float("inf"))
        )
        n = int(self._res_slider.value())
        param = np.linspace(self._t_min.value(), self._t_max.value(), n)

        for row in self._func_rows:
            expr = row.expression
            if not expr:
                row.mark_error(False)
                continue
            try:
                df = None
                if ptype == "polar":
                    sampler, tex, err = self._cached(self._cache_polar, expr, _parse_polar)
                    if sampler is None:
                        row.mark_error(bool(err), err or "")
                        continue
                    xs, ys = sampler(param)
                elif ptype == "parametric":
                    sampler, tex, err = self._cached(self._cache_param, expr, _parse_parametric)
                    if sampler is None:
                        row.mark_error(bool(err), err or "")
                        continue
                    xs, ys = sampler(param)
                else:
                    parsed = self._cached(self._cache_2d, expr, _parse_2d)
                    if parsed.f is None:
                        row.mark_error(bool(parsed.error), parsed.error or "")
                        continue
                    tex, df = parsed.tex, parsed.df
                    xs = x_vals
                    ys = parsed.f(x_vals)
                    if parsed.deriv_text:
                        derivs.append(parsed.deriv_text)
                row.mark_error(False)
                xs = np.asarray(xs, dtype=float)
                ys = np.asarray(ys, dtype=float)
                ys = np.where(np.isfinite(ys), ys, np.nan)
                if ptype == "cartesian":
                    ys = _break_discontinuities(ys)  # split poles/asymptotes
                label = (tex or expr) if self._legend_btn.isChecked() else None
                self._ax.plot(xs, ys, color=row.color, linewidth=lw, label=label,
                              solid_capstyle="round", zorder=3)
                self._curves.append(
                    {"label": expr, "xs": xs, "ys": ys, "color": row.color, "df": df}
                )
            except Exception as exc:
                row.mark_error(True, str(exc))

    def _draw_grid(self) -> None:
        if not self._grid_btn.isChecked():
            return
        # A minor grid under the major one is what makes a grapher read as
        # graph paper rather than as a chart.
        self._ax.minorticks_on()
        self._ax.grid(True, which="major", alpha=0.22, linestyle="-", linewidth=0.6)
        self._ax.grid(True, which="minor", alpha=0.08, linestyle="-", linewidth=0.5)
        self._ax.tick_params(which="minor", length=0)

    # ── Points of interest ────────────────────────────────────────────

    def _collect_poi(self) -> None:
        """Turning points, roots, y-intercepts and crossings of the plotted
        curves, restricted to what's actually on screen."""
        self._poi = []
        if self._plot_type != "cartesian" or not self._poi_btn.isChecked():
            return
        x0, x1, y0, y1 = self._view
        # A small margin keeps a marker from popping in and out right at the edge.
        mx, my = (x1 - x0) * 0.02, (y1 - y0) * 0.02

        def inside(x: float, y: float) -> bool:
            return x0 - mx <= x <= x1 + mx and y0 - my <= y <= y1 + my

        def add(kind, x, y, colour, label, owners):
            self._poi.append(
                {"kind": kind, "x": float(x), "y": float(y), "color": colour,
                 "label": label, "owners": owners}
            )

        for curve in self._curves:
            xs, ys, colour = curve["xs"], curve["ys"], curve["color"]
            label = curve["label"]
            owners = (label,)
            for x, y, kind in _local_extrema(xs, ys):
                if inside(x, y):
                    add(kind, x, y, colour, label, owners)
            parsed = self._cache_2d.get(label)
            f = parsed.f if parsed is not None else None
            for x in _roots(xs, ys, f):
                if inside(x, 0.0):
                    add("root", x, 0.0, colour, label, owners)
            if x0 <= 0.0 <= x1 and f is not None:
                try:
                    y_at_zero = float(np.asarray(f(np.array([0.0])))[0])
                except Exception:
                    y_at_zero = float("nan")
                if np.isfinite(y_at_zero) and inside(0.0, y_at_zero):
                    add("yint", 0.0, y_at_zero, colour, label, owners)

        for i in range(len(self._curves)):
            for j in range(i + 1, len(self._curves)):
                a, b = self._curves[i], self._curves[j]
                if a["xs"].shape != b["xs"].shape:
                    continue
                for x, y in _intersections(a["xs"], a["ys"], b["ys"]):
                    if inside(x, y):
                        add("cross", x, y, self._axis_fg,
                            f"{a['label']}  ∩  {b['label']}", (a["label"], b["label"]))

    def _draw_poi(self) -> None:
        if not self._poi:
            return
        by_colour: dict[str, list[tuple[float, float]]] = {}
        for poi in self._poi:
            by_colour.setdefault(poi["color"], []).append((poi["x"], poi["y"]))
        for colour, points in by_colour.items():
            self._ax.plot(
                [p[0] for p in points], [p[1] for p in points],
                linestyle="none", marker="o", markersize=5.5,
                markerfacecolor=self._axis_bg, markeredgecolor=colour,
                markeredgewidth=1.4, zorder=6,
            )

    # ── Hover / trace ─────────────────────────────────────────────────

    def _build_hover_artists(self) -> None:
        """Create the tracer's artists once per replot.

        They're `animated`, so ordinary draws skip them; the motion handler
        restores the cached background, draws just these, and blits — which is
        what keeps tracing smooth instead of re-rendering every curve per pixel
        of mouse movement.
        """
        guide_kw = dict(
            color=self._axis_fg, linewidth=0.8, linestyle=(0, (3, 3)),
            alpha=0.45, animated=True, visible=False, zorder=18,
        )
        self._h_vline = self._ax.axvline(0.0, **guide_kw)
        self._h_hline = self._ax.axhline(0.0, **guide_kw)
        (self._h_dot,) = self._ax.plot(
            [], [], marker="o", markersize=7.5, linestyle="none",
            markerfacecolor=self._axis_fg, markeredgecolor=self._axis_bg,
            markeredgewidth=1.6, animated=True, visible=False, zorder=20,
        )
        self._h_text = self._ax.annotate(
            "", xy=(0.0, 0.0), xytext=(10, 10), textcoords="offset points",
            fontsize=8.5, color=self._axis_bg, animated=True, visible=False,
            zorder=21, annotation_clip=False,
            bbox=dict(boxstyle="round,pad=0.35", facecolor=self._axis_fg,
                      edgecolor="none", alpha=0.95),
        )
        self._hover_artists = [self._h_vline, self._h_hline, self._h_dot, self._h_text]

    def _clear_hover(self) -> None:
        if not self._hover_active:
            return
        self._hover_active = False
        for artist in self._hover_artists:
            artist.set_visible(False)
        if self._bg_cache is not None:
            try:
                self._canvas.restore_region(self._bg_cache)
                self._canvas.blit(self._fig.bbox)
            except Exception:
                self._canvas.draw_idle()
        self._update_status()

    def _update_hover(self, event) -> None:
        # Mid-gesture the visible pixels are a transformed snapshot, so a tracer
        # blitted into the figure would neither show nor line up. The settle
        # redraw a moment later puts the plot back under the cursor.
        if self._canvas.frozen:
            return
        if (
            self._mode == "3d"
            or event.inaxes != self._ax
            or event.xdata is None
            or event.ydata is None
            or not self._curves
        ):
            self._clear_hover()
            return
        hit = self._pick_trace(float(event.xdata), float(event.ydata))
        if hit is None:
            self._clear_hover()
            return
        self._show_trace(hit)

    def _pick_trace(self, px: float, py: float) -> Optional[dict]:
        """What the cursor is pointing at.

        The tracer rides the curve under the cursor; a point of interest wins
        only when it is near the *traced point*, not merely near the cursor.
        Measuring from the cursor let a root two curves away outrank the curve
        the cursor was sitting on.
        """
        x0, x1, y0, y1 = self._view
        xspan = (x1 - x0) or 1.0
        yspan = (y1 - y0) or 1.0

        best = _nearest_point(
            [(c["label"], c["xs"], c["ys"]) for c in self._curves], px, py, xspan, yspan
        )
        if best is None or best[0] > _CATCH_CURVE:
            return None
        _, label, x, y = best
        curve = next((c for c in self._curves if c["label"] == label), None)
        if curve is None:
            return None
        # For y = f(x) the tracer slides *along* the curve under the cursor
        # rather than snapping between samples.
        if self._plot_type == "cartesian":
            parsed = self._cache_2d.get(label)
            if parsed is not None and parsed.f is not None:
                try:
                    y_exact = float(np.asarray(parsed.f(np.array([px])))[0])
                except Exception:
                    y_exact = float("nan")
                if np.isfinite(y_exact) and abs((y_exact - py) / yspan) < 0.06:
                    x, y = px, y_exact

        hit = {
            "x": x, "y": y, "color": curve["color"], "label": label,
            "kind": None, "df": curve.get("df"),
        }
        poi = self._poi_near(label, x, y, xspan, yspan)
        if poi is not None:
            hit.update(x=poi["x"], y=poi["y"], kind=poi["kind"], label=poi["label"])
            if poi["kind"] == "cross":
                hit["color"] = poi["color"]
        return hit

    # Which label wins when two points of interest sit on top of each other —
    # the vertex of x²−4 is also its y-intercept, and "minimum" says more.
    _POI_RANK = {"max": 0, "min": 0, "cross": 1, "root": 2, "yint": 3}

    def _poi_near(self, label: str, x: float, y: float, xspan: float, yspan: float):
        """The nearest point of interest *on this curve* to the traced point."""
        best = None
        for poi in self._poi:
            if label not in poi["owners"]:
                continue
            dx = (poi["x"] - x) / xspan
            dy = (poi["y"] - y) / yspan
            d2 = dx * dx + dy * dy
            # Rounding first means coincident points are separated by kind
            # rather than by whichever the sample grid happened to place a
            # last bit nearer.
            key = (round(d2, 12), self._POI_RANK.get(poi["kind"], 9))
            if best is None or key < best[0]:
                best = (key, d2, poi)
        return best[2] if best is not None and best[1] <= _CATCH_POI else None

    def _show_trace(self, hit: dict) -> None:
        x0, x1, y0, y1 = self._view
        xspan, yspan = (x1 - x0) or 1.0, (y1 - y0) or 1.0
        x, y = hit["x"], hit["y"]

        self._h_dot.set_data([x], [y])
        self._h_dot.set_markerfacecolor(hit["color"])
        self._h_vline.set_xdata([x, x])
        self._h_hline.set_ydata([y, y])

        text = f"({_fmt(x, xspan)}, {_fmt(y, yspan)})"
        kind = hit.get("kind")
        if kind:
            text = f"{self._POI_NAMES.get(kind, kind)}  {text}"
        self._h_text.set_text(text)
        self._h_text.xy = (x, y)
        # Flip the bubble toward the middle so it never hangs off an edge.
        right_half = (x - x0) / xspan > 0.62
        top_half = (y - y0) / yspan > 0.75
        self._h_text.set_position((-12 if right_half else 12, -18 if top_half else 12))
        self._h_text.set_ha("right" if right_half else "left")
        patch = self._h_text.get_bbox_patch()
        if patch is not None:
            patch.set_facecolor(hit["color"])
        self._h_text.set_color(_readable_on(hit["color"]))

        for artist in self._hover_artists:
            artist.set_visible(True)
        self._hover_active = True
        self._blit_hover()
        self._update_status(hit)

    def _blit_hover(self) -> None:
        if self._bg_cache is None:
            self._canvas.draw_idle()
            return
        try:
            self._canvas.restore_region(self._bg_cache)
            for artist in self._hover_artists:
                self._ax.draw_artist(artist)
            self._canvas.blit(self._fig.bbox)
        except Exception:
            self._canvas.draw_idle()

    def _update_status(self, hit: Optional[dict] = None) -> None:
        if not hasattr(self, "_status"):
            return
        if hit is None:
            if self._mode == "3d":
                self._status.setText(self._HINT_3D)
            elif self._deriv_btn.isChecked() and self._deriv_info and self._plot_type == "cartesian":
                self._status.setText(
                    "   ·   ".join(f"f′ = {d}" for d in self._deriv_info[:3])
                )
            else:
                self._status.setText(self._HINT_2D)
            return

        x0, x1, y0, y1 = self._view
        parts = [f"{hit['label']}"]
        kind = hit.get("kind")
        if kind:
            parts.append(self._POI_NAMES.get(kind, kind))
        parts.append(
            f"({_fmt(hit['x'], (x1 - x0) or 1.0)}, {_fmt(hit['y'], (y1 - y0) or 1.0)})"
        )
        df = hit.get("df")
        if df is not None:
            try:
                with np.errstate(all="ignore"):
                    slope = float(np.asarray(df(np.array([hit["x"]])))[0])
            except Exception:
                slope = float("nan")
            if np.isfinite(slope):
                # A turning point's slope comes back as 1e-6, not 0, because the
                # x is itself a numerical refinement — round it against the
                # slope's natural scale so a maximum reads f′ = 0.
                parts.append(f"f′ = {_fmt(slope, ((y1 - y0) or 1.0) / ((x1 - x0) or 1.0))}")
        self._status.setText("   ·   ".join(parts))

    # ── 3D ─────────────────────────────────────────────────────────────

    def _replot_3d(self) -> None:
        if not _HAS_MPL or not _HAS_MPL3D:
            return
        x_min, x_max = self._x_min.value(), self._x_max.value()
        y_min, y_max = self._y_in_min.value(), self._y_in_max.value()
        if x_min >= x_max:
            x_max = x_min + 1.0
        if y_min >= y_max:
            y_max = y_min + 1.0

        n = max(20, min(60, self._res_slider.value() // 18))
        X, Y = np.meshgrid(np.linspace(x_min, x_max, n), np.linspace(y_min, y_max, n))

        self._ax.cla()
        self._apply_plot_style()

        alpha = self._opacity_slider.value() / 100.0
        has_data = False

        for row in self._func_rows:
            expr = row.expression
            if not expr:
                row.mark_error(False)
                continue
            f, err = self._cached(self._cache_3d, expr, _parse_3d)
            if f is None:
                row.mark_error(bool(err), err or "")
                continue
            row.mark_error(False)
            try:
                Z = f(X, Y)
                Z = np.where(np.isfinite(Z), Z, np.nan)
                self._ax.plot_surface(
                    X, Y, Z, color=row.color, alpha=alpha, linewidth=0, antialiased=True
                )
                has_data = True
            except Exception as exc:
                row.mark_error(True, str(exc))

        # Pin the horizontal domain to the requested input range; leave z to
        # autoscale to the data (default it when there's nothing to plot).
        self._ax.set_xlim3d(x_min, x_max)  # type: ignore[attr-defined]
        self._ax.set_ylim3d(y_min, y_max)  # type: ignore[attr-defined]
        if not has_data:
            # No surface yet: give the empty frame a sensible symmetric z-range
            # (matching the x/y span) so its ticks read naturally rather than
            # matplotlib's default 0–1.
            span = max(x_max - x_min, y_max - y_min)
            self._ax.set_zlim3d(-span / 2.0, span / 2.0)  # type: ignore[attr-defined]

        # Render as a cube: every axis gets the same visual length regardless of
        # its data range, so a shallow surface (sin(x): z∈[-1,1]) fills the full
        # height instead of collapsing into a flat sheet with crammed z-ticks.
        try:
            self._ax.set_box_aspect((1, 1, 1), zoom=_BOX_FILL_ZOOM)  # type: ignore[attr-defined]
        except Exception:
            pass

        if self._grid_btn.isChecked():
            try:
                self._ax.grid(True, alpha=0.15)
            except Exception:
                pass

        self._draw_3d_axes()
        try:
            self._canvas.draw_idle()
        except Exception:
            pass
        self._update_status()

    def _draw_3d_axes(self) -> None:
        """Draw coloured basis axes through the origin plus a 0,0,0 marker.

        Orientation is easy to lose in 3D as the view rotates; fixed red/green/
        blue x/y/z lines keep the frame and origin legible.
        """
        ax = self._ax
        try:
            xl = ax.get_xlim3d()  # type: ignore[attr-defined]
            yl = ax.get_ylim3d()  # type: ignore[attr-defined]
            zl = ax.get_zlim3d()  # type: ignore[attr-defined]
        except Exception:
            return
        px = (xl[1] - xl[0]) * 0.05
        py = (yl[1] - yl[0]) * 0.05
        pz = (zl[1] - zl[0]) * 0.05
        specs = (
            ((xl[0], xl[1]), (0.0, 0.0), (0.0, 0.0), "#EF4444", "x", (xl[1] + px, 0, 0)),
            ((0.0, 0.0), (yl[0], yl[1]), (0.0, 0.0), "#22A06B", "y", (0, yl[1] + py, 0)),
            ((0.0, 0.0), (0.0, 0.0), (zl[0], zl[1]), "#3B82F6", "z", (0, 0, zl[1] + pz)),
        )
        for xs, ys, zs, col, name, lbl in specs:
            ax.plot(xs, ys, zs, color=col, linewidth=2.0, alpha=0.95, zorder=10)
            ax.text(lbl[0], lbl[1], lbl[2], name, color=col, fontsize=12,
                    fontweight="bold", ha="center", va="center")
        try:
            ax.scatter([0], [0], [0], color=self._axis_fg, s=22, depthshade=False, zorder=11)
        except Exception:
            pass
        # plot/scatter/text shouldn't move the limits, but pin them to be safe.
        ax.set_xlim3d(xl)  # type: ignore[attr-defined]
        ax.set_ylim3d(yl)  # type: ignore[attr-defined]
        ax.set_zlim3d(zl)  # type: ignore[attr-defined]

    # ── Plot styling ───────────────────────────────────────────────────

    def _apply_plot_style(self) -> None:
        theme = self._current_plot_theme
        use_dark = theme == "Dark" or (theme == "Default" and self._dark)

        if use_dark:
            bg, fg, spine = "#262624", "#e8e5dc", "#3e3e38"
        elif theme == "Minimal":
            bg, fg, spine = "#fbfaf4", "#3d3929", "#e1ded2"
        else:
            bg, fg, spine = "#fbfaf4", "#3d3929", "#dad9d4"

        self._axis_fg = fg
        self._axis_bg = bg
        self._fig.patch.set_facecolor(bg)
        self._ax.set_facecolor(bg)
        self._canvas.setStyleSheet(f"background: {bg};")
        self._sync_card_bg(bg, spine)
        if hasattr(self, "_overlay"):
            self._overlay.set_theme(use_dark, QColor(fg))

        if self._mode == "3d":
            try:
                grid_rgba = (1, 1, 1, 0.10) if use_dark else (0, 0, 0, 0.10)
                pane_color = (0.15, 0.145, 0.14, 0.0) if use_dark else (0.97, 0.965, 0.955, 0.0)
                for axis in (self._ax.xaxis, self._ax.yaxis, self._ax.zaxis):  # type: ignore[attr-defined]
                    axis.pane.fill = False
                    axis.pane.set_facecolor(pane_color)
                    axis.pane.set_edgecolor(spine)
                    axis.line.set_color(spine)
                    axis.label.set_color(fg)
                    axis._axinfo["grid"]["color"] = grid_rgba
                    axis._axinfo["grid"]["linewidth"] = 0.6
            except Exception:
                pass
        else:
            for sp in self._ax.spines.values():
                sp.set_edgecolor(spine)
            if theme == "Minimal":
                self._ax.spines["top"].set_visible(False)
                self._ax.spines["right"].set_visible(False)

        self._ax.tick_params(colors=fg, labelsize=8)
        try:
            self._ax.xaxis.label.set_color(fg)
            self._ax.yaxis.label.set_color(fg)
        except Exception:
            pass

    def _sync_card_bg(self, bg: str, border: str) -> None:
        """Paint the rounded canvas card the same colour as the figure so the
        plot reads as a single rounded surface (see _build_plot_pane)."""
        card = getattr(self, "_canvas_card", None)
        if card is None or getattr(self, "_card_bg", None) == bg:
            return
        self._card_bg = bg
        r = css_radius
        card.setStyleSheet(
            f"#plotterCanvasCard{{background:{bg};border-radius:{r(16)}px;"
            f"border:1px solid {border};}}"
        )

    def _style_legend(self, legend) -> None:
        use_dark = self._current_plot_theme == "Dark" or (
            self._current_plot_theme == "Default" and self._dark
        )
        frame = legend.get_frame()
        frame.set_linewidth(0.8)
        if use_dark:
            frame.set_facecolor("#30302e")
            frame.set_edgecolor("#4a4a44")
            for t in legend.get_texts():
                t.set_color("#e8e5dc")
        else:
            frame.set_facecolor("#ffffff")
            frame.set_edgecolor("#d6d3c8")
            for t in legend.get_texts():
                t.set_color("#3d3929")

    # ── Export ────────────────────────────────────────────────────────

    def _render_png(self, x_override: tuple[float, float] | None = None) -> bytes:
        self._prepare_for_export()
        orig_xlim = self._ax.get_xlim()
        if x_override is not None and self._mode == "2d":
            x1, x2 = x_override
            if x1 < x2:
                self._ax.set_xlim(x1, x2)
        buf = io.BytesIO()
        self._fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
        buf.seek(0)
        data = buf.read()
        if x_override is not None and self._mode == "2d":
            self._ax.set_xlim(*orig_xlim)
            self._canvas.draw_idle()
        return data

    def _prepare_for_export(self) -> None:
        """A saved figure is laid out at its own size, so the solver has to run
        for it even if the on-screen box is being held still."""
        self._canvas.unfreeze()
        if _HAS_MPL and self._mode == "2d":
            self._layout_key = None
            self._fig.set_layout_engine("constrained")

    def _export_and_insert(self, x_override: tuple[float, float] | None = None) -> None:
        if not _HAS_MPL:
            return
        try:
            data = self._render_png(x_override)
            fd, path = tempfile.mkstemp(suffix=".png", prefix="penultimate_plot_")
            os.close(fd)
            with open(path, "wb") as fh:
                fh.write(data)
            self.insert_image_requested.emit(path)
        except Exception as exc:
            glass_warn(self, "Insert Plot", f"Failed to export plot:\n{exc}")

    def _copy_to_clipboard(self) -> None:
        if not _HAS_MPL:
            return
        try:
            data = self._render_png()
            img = QImage.fromData(data)
            QApplication.clipboard().setImage(img)
        except Exception as exc:
            glass_warn(self, "Copy Plot", f"Failed to copy:\n{exc}")

    def _export_to_file(self) -> None:
        if not _HAS_MPL:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Plot", "plot",
            "PNG Image (*.png);;SVG Image (*.svg);;PDF (*.pdf)",
        )
        if not path:
            return
        try:
            self._prepare_for_export()
            self._fig.savefig(path, dpi=150, bbox_inches="tight")
        except Exception as exc:
            glass_warn(self, "Export Plot", f"Failed to export:\n{exc}")

    # ── Theming ───────────────────────────────────────────────────────

    def set_theme(self, dark: bool, palette: dict) -> None:
        self._dark = dark
        self._palette = palette
        self._apply_stylesheet()
        self._style_pills()
        for row in self._func_rows:
            row.apply_palette(dark, palette)
        # Paint canvas background immediately so there's no white flash before replot.
        if _HAS_MPL and hasattr(self, "_canvas"):
            use_dark = self._current_plot_theme == "Dark" or (
                self._current_plot_theme == "Default" and dark
            )
            bg = "#262624" if use_dark else "#fbfaf4"
            fg = "#e8e5dc" if use_dark else "#3d3929"
            self._canvas.setStyleSheet(f"background: {bg};")
            self._fig.patch.set_facecolor(bg)
            if hasattr(self, "_ax"):
                self._ax.set_facecolor(bg)
            self._sync_card_bg(bg, "#3e3e38" if use_dark else "#dad9d4")
            if hasattr(self, "_overlay"):
                self._overlay.set_theme(use_dark, QColor(fg))
            self._canvas.draw_idle()
        self._schedule_replot()

    def _style_pills(self) -> None:
        dark = self._dark
        p = self._palette
        fill = QColor(p.get("checked", "#3a302b" if dark else "#f5ddd0"))
        fill.setAlpha(165 if dark else 150)
        edge = QColor(255, 255, 255, 70 if dark else 130)
        for pill in self._pills:
            pill.set_colors(fill, edge)
        track = QColor(p.get("slider", "#3e3e38" if dark else "#dad9d4"))
        knob = QColor(accent_color("border"))
        for slider in getattr(self, "_sliders", []):
            slider.set_theme(track, knob, dark)

    def _apply_stylesheet(self) -> None:
        dark = self._dark
        p = self._palette
        win = p.get("window", "#1f1e1d" if dark else "#ece9df")
        panel = p.get("toolbar", "#262624" if dark else "#f5f4ee")
        text = p.get("text", "#e8e5dc" if dark else "#3d3929")
        muted = p.get("muted_text", "#b7b5a9" if dark else "#83827d")
        ctrl = p.get("control", "#30302e" if dark else "#fdfcf8")
        bdr = p.get("group_border", "#3e3e38" if dark else "#dad9d4")
        cbdr = p.get("control_border", "#52514a" if dark else "#cbc9bf")
        hov = p.get("hover", "#383836" if dark else "#eae6db")
        chip = p.get("chip", "#30302e" if dark else "#f1eee4")
        chk_txt = p.get("checked_text", "#f0b79c" if dark else "#9a4a2c")
        accent = accent_color("border")
        accent_hov = QColor(accent).darker(115).name()
        cta_txt = "#fdf6f2"

        # NB: generic widgets are kept transparent (only the root, side panel and
        # right pane carry a colour). A blanket `QWidget{{background:win}}` used to
        # paint every label/row-container in the window colour — slightly darker
        # than the panel — which read as stray rectangular blocks behind the
        # section titles and button rows.
        r = css_radius
        self.setStyleSheet(f"""
            QWidget {{
                background: transparent;
                color: {text};
                font-family: {font_stack_css("'Segoe UI', 'Inter', sans-serif")};
                font-size: 13px;
            }}
            #plotterRoot, #plotterRight {{
                background-color: {win};
            }}
            #plotterRail, #plotterLeftScroll, #plotterLeftContent,
            #plotterActionBar {{
                background-color: {panel};
            }}
            #plotterActionBar {{
                border-top: 1px solid {bdr};
            }}
            QScrollBar:vertical {{
                background: transparent; width: 8px; margin: 3px 2px;
            }}
            QScrollBar::handle:vertical {{
                background: {cbdr}; border-radius: {r(4)}px; min-height: 20px;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0px; background: none; border: none;
            }}
            #plotterDivider {{ background-color: {bdr}; }}
            #plotterCanvasCard {{
                background-color: {ctrl};
                border: 1px solid {bdr};
                border-radius: {r(16)}px;
            }}
            #plotterSectionTitle {{
                font-weight: 700; font-size: 11px;
                color: {accent};
                text-transform: uppercase; letter-spacing: 0.5px;
                padding-top: 4px;
            }}
            #plotterFieldLabel, #plotterSliderValue {{
                color: {muted}; font-size: 11px;
            }}
            #plotterCollapseHeader {{
                background: transparent; border: none;
                text-align: left;
                color: {muted};
                font-weight: 700; font-size: 11px;
                text-transform: uppercase; letter-spacing: 0.5px;
                padding: 4px 0;
            }}
            #plotterCollapseHeader:hover, #plotterCollapseHeader:checked {{
                color: {accent};
            }}
            QPushButton[chip="true"] {{
                background-color: {chip};
                border: 1px solid {cbdr};
                border-radius: {r(8)}px;
                color: {text};
                padding: 5px 10px;
                font-size: 12px;
            }}
            QPushButton[chip="true"]:hover {{
                background-color: {hov}; border-color: {accent};
            }}
            /* Exclusive groups wear the sliding pill, so the checked chip must
               stay transparent — a filled background would sit on top of it. */
            QPushButton[chip="true"]:checked {{
                background-color: transparent; border-color: transparent;
                color: {chk_txt}; font-weight: 600;
            }}
            QPushButton[chip="true"]:disabled {{
                color: {muted}; border-color: {bdr};
            }}
            /* Standalone on/off toggles have no pill to wear: accent outline
               when active, no warm fill, so several can be on at once without
               the panel reading as loud. */
            QPushButton[chip="true"][toggle="true"]:checked {{
                background-color: {chip}; border-color: {accent};
                color: {accent}; font-weight: 600;
            }}
            QPushButton[chip="true"][toggle="true"]:checked:disabled {{
                background-color: {chip}; border-color: {bdr}; color: {muted};
            }}
            /* The single filled primary action. */
            QPushButton[cta="true"] {{
                background-color: {accent}; border: 1px solid {accent};
                border-radius: {r(9)}px; color: {cta_txt};
                padding: 6px 12px; font-size: 12px; font-weight: 600;
            }}
            QPushButton[cta="true"]:hover {{
                background-color: {accent_hov}; border-color: {accent_hov};
            }}
            QPushButton[cta="true"]:pressed {{
                background-color: {accent_hov};
            }}
            QDoubleSpinBox, QSpinBox {{
                background: {ctrl}; color: {text};
                border: 1px solid {cbdr}; border-radius: {r(7)}px; padding: 3px 5px;
            }}
            QDoubleSpinBox:focus, QSpinBox:focus {{ border-color: {accent}; }}
            QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
                width: 14px; background: transparent;
            }}
            QLabel {{ color: {text}; background: transparent; }}
            #plotterStatus {{
                background: transparent;
                color: {muted};
                font-size: 11px;
                font-family: {font_stack_css("'JetBrains Mono', 'Courier New', monospace")};
            }}
        """)

    def closeEvent(self, event) -> None:
        self._replot_timer.stop()
        super().closeEvent(event)
