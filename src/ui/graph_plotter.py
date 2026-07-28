"""Math function graph plotter — Desmos-inspired, 2D/3D, mouse pan/zoom."""

from __future__ import annotations

import io
import logging
import os
import re
import tempfile
from typing import Callable, Optional

import numpy as np
from PyQt6.QtCore import Qt, QSize, QSettings, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QImage, QPixmap
from PyQt6.QtWidgets import (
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
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ..core.accent import accent as accent_color
from ..core.emoji_font import font_stack_css
from ..core.glass_dialog import glass_warn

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
_ZOOM_BASE = 1.08          # zoom multiplier per scroll notch (gentle)
_ROT_SENSITIVITY = 0.35    # degrees of 3D rotation per pixel dragged
_EDIT_DEBOUNCE_MS = 280    # replot delay after typing / control changes
_INTERACT_DEBOUNCE_MS = 130  # replot delay after a pan/zoom settles
_BOX_FILL_ZOOM = 0.92      # 3D cube fill factor (leaves room for axis labels)


class _AspectLogFilter(logging.Filter):
    """Drop matplotlib's expected 'Ignoring fixed limits' line — emitted on every
    repaint when equal-aspect (1:1) expands an axis to fill the canvas. This is
    intended behaviour, so the message is pure noise in our console."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not record.getMessage().startswith("Ignoring fixed")


# apply_aspect logs through this module-level logger; filter it once at import.
logging.getLogger("matplotlib.axes._base").addFilter(_AspectLogFilter())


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


def _parse_2d(
    expr_str: str,
) -> tuple[Optional[Callable], Optional[str], Optional[str], Optional[str]]:
    if not _HAS_SYMPY:
        return None, None, None, "sympy not available"
    s = _preprocess(expr_str.strip())
    if not s:
        return None, None, None, None
    try:
        sym = parse_expr(s, local_dict=_SYMPY_LOCALS, transformations=_TRANSFORMS)
        raw = lambdify(_X, sym, modules=["numpy", _NP_EXTRAS])

        def f(x: np.ndarray) -> np.ndarray:
            r = raw(x)
            return np.full_like(x, float(r), dtype=float) if np.isscalar(r) else np.asarray(r, dtype=float)

        try:
            dstr = str(diff(sym, _X)).replace("**", "^")
        except Exception:
            dstr = ""
        return f, dstr, _tex(sym), None
    except Exception as exc:
        return None, None, None, str(exc)


def _parse_3d(expr_str: str) -> tuple[Optional[Callable], Optional[str]]:
    if not _HAS_SYMPY:
        return None, "sympy not available"
    s = _preprocess(expr_str.strip())
    if not s:
        return None, None
    try:
        sym = parse_expr(s, local_dict=_SYMPY_LOCALS, transformations=_TRANSFORMS)
        raw = lambdify((_X, _Y), sym, modules=["numpy", _NP_EXTRAS])

        def f(x: np.ndarray, y: np.ndarray) -> np.ndarray:
            r = raw(x, y)
            return np.full_like(x, float(r), dtype=float) if np.isscalar(r) else np.asarray(r, dtype=float)

        return f, None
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
        raw = lambdify(_T, sym, modules=["numpy", _NP_EXTRAS])

        def f(t: np.ndarray) -> np.ndarray:
            r = raw(t)
            return (
                np.full_like(t, float(r), dtype=float)
                if np.isscalar(r)
                else np.asarray(r, dtype=float)
            )

        return f, _tex(sym), None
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
    for label, xs, ys in curves:
        dx = (np.asarray(xs, dtype=float) - px) / xspan
        dy = (np.asarray(ys, dtype=float) - py) / yspan
        d2 = dx * dx + dy * dy
        if not np.any(np.isfinite(d2)):
            continue
        i = int(np.nanargmin(d2))
        if best is None or d2[i] < best[0]:
            best = (float(d2[i]), label, float(xs[i]), float(ys[i]))
    return best


def _local_extrema(xs, ys, *, cap: int = 48):
    """Local maxima/minima of a sampled curve, ``(x, y, kind)`` each.

    ``xs`` is assumed evenly spaced and ascending. The turning point is refined
    by fitting a parabola through the sample and its two neighbours, so the
    reported vertex (e.g. of ``-x^2``) lands on the true extremum rather than the
    nearest grid point. Non-finite samples and flat plateaus are skipped; the
    list is capped to avoid clutter on high-frequency curves.
    """
    xs = np.asarray(xs, dtype=float)
    ys = np.asarray(ys, dtype=float)
    n = ys.size
    if n < 3:
        return []
    out: list[tuple[float, float, str]] = []
    for i in range(1, n - 1):
        y0, y1, y2 = ys[i - 1], ys[i], ys[i + 1]
        if not (np.isfinite(y0) and np.isfinite(y1) and np.isfinite(y2)):
            continue
        is_max = y1 > y0 and y1 >= y2
        is_min = y1 < y0 and y1 <= y2
        if not (is_max or is_min):
            continue
        denom = y0 - 2.0 * y1 + y2  # parabola curvature (index units)
        if denom != 0.0:
            delta = 0.5 * (y0 - y2) / denom  # vertex offset in index units
            if abs(delta) <= 1.0:
                xv = float(xs[i] + delta * (xs[i + 1] - xs[i]))
                yv = float(y1 - (y2 - y0) ** 2 / (8.0 * denom))
            else:
                xv, yv = float(xs[i]), float(y1)
        else:
            xv, yv = float(xs[i]), float(y1)
        out.append((xv, yv, "max" if is_max else "min"))
        if len(out) >= cap:
            break
    return out


# ── FunctionRow ────────────────────────────────────────────────────────────────

class FunctionRow(QWidget):
    changed = pyqtSignal()
    remove_requested = pyqtSignal(object)

    def __init__(self, color: str, index: int, parent: QWidget | None = None):
        super().__init__(parent)
        self._color = color

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)

        self._edit = QLineEdit()
        self._edit.setPlaceholderText(f"f{index}(x)  e.g. x^2, sin(x)")
        self._edit.textChanged.connect(self.changed)
        lay.addWidget(self._edit, 1)

        self._clr_btn = QPushButton()
        self._clr_btn.setFixedSize(24, 24)
        self._clr_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._clr_btn.setToolTip("Change colour")
        self._clr_btn.clicked.connect(self._pick_color)
        self._refresh_clr()
        lay.addWidget(self._clr_btn)

        self._del_btn = QPushButton("×")
        self._del_btn.setFixedSize(24, 24)
        self._del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._del_btn.setObjectName("funcRowDel")
        self._del_btn.clicked.connect(lambda: self.remove_requested.emit(self))
        lay.addWidget(self._del_btn)

    def set_mode(self, mode: str, idx: int) -> None:
        ph = (
            f"f{idx}(x,y)  e.g. sin(x)*cos(y)"
            if mode == "3d"
            else f"f{idx}(x)  e.g. x^2, sin(x)"
        )
        self._edit.setPlaceholderText(ph)

    def set_plot_type(self, ptype: str, idx: int) -> None:
        if ptype == "polar":
            ph = f"r{idx}(θ)  e.g. sin(3θ), 1+cos(θ)"
        elif ptype == "parametric":
            ph = f"x{idx}(t), y{idx}(t)  e.g. cos(t), sin(t)"
        else:
            ph = f"f{idx}(x)  e.g. x^2, sin(x)"
        self._edit.setPlaceholderText(ph)

    @property
    def expression(self) -> str:
        return self._edit.text().strip()

    @property
    def color(self) -> str:
        return self._color

    def mark_error(self, has_error: bool) -> None:
        self._edit.setProperty("hasError", has_error)
        self._edit.style().unpolish(self._edit)
        self._edit.style().polish(self._edit)
        self._edit.setToolTip("Invalid expression" if has_error else "")

    def apply_palette(self, dark: bool, p: dict) -> None:
        text = p.get("text", "#e8e5dc" if dark else "#3d3929")
        ctrl = p.get("control", "#30302e" if dark else "#fdfcf8")
        bdr = p.get("control_border", "#52514a" if dark else "#cbc9bf")
        hov = p.get("hover", "#383836" if dark else "#f1ede2")
        self._edit.setStyleSheet(
            f"QLineEdit{{color:{text};background:{ctrl};border:1px solid {bdr};"
            f"border-radius:6px;padding:4px 8px;}}"
            f"QLineEdit[hasError=true]{{border-color:#EF4444;}}"
        )
        self._del_btn.setStyleSheet(
            f"QPushButton#funcRowDel{{background:transparent;"
            f"color:{'#b7b5a9' if dark else '#83827d'};"
            f"border:none;border-radius:4px;font-size:16px;font-weight:bold;}}"
            f"QPushButton#funcRowDel:hover{{background:{hov};color:#EF4444;}}"
        )
        self._clr_btn.setStyleSheet(
            f"QPushButton{{border:1px solid {bdr};border-radius:5px;padding:0;}}"
            f"QPushButton:hover{{border-color:{accent_color('border')};}}"
        )

    def _pick_color(self) -> None:
        c = QColorDialog.getColor(QColor(self._color), self, "Function colour")
        if c.isValid():
            self._color = c.name()
            self._refresh_clr()
            self.changed.emit()

    def _refresh_clr(self) -> None:
        pix = QPixmap(14, 14)
        pix.fill(QColor(self._color))
        self._clr_btn.setIcon(QIcon(pix))
        self._clr_btn.setIconSize(QSize(14, 14))


# ── CollapsibleSection ──────────────────────────────────────────────────────

class _CollapsibleSection(QWidget):
    """A titled header that shows/hides its body — for advanced controls."""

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
        self._body_lay.setContentsMargins(2, 0, 0, 2)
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


# ── GraphPlotterWindow ────────────────────────────────────────────────────────

class GraphPlotterWindow(QWidget):
    insert_image_requested = pyqtSignal(str)

    _HINT_2D = (
        "Scroll: zoom  •  Drag: pan  •  Right-click: reset"
        "  •  Hover near a peak for its coordinates"
    )
    _HINT_3D = (
        "Drag: rotate  •  Middle-drag: pan  •  Scroll: zoom  •  Right-click: reset"
    )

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
        self._func_rows: list[FunctionRow] = []
        self._deriv_info: list[str] = []
        self._current_plot_theme = "Default"
        self._mode = "2d"
        self._plot_type = "cartesian"  # 2D interpretation: cartesian/polar/parametric
        self._scale_mode = "auto"  # 2D y-scaling: equal (1:1) / auto / manual
        self._hover_curves: list[tuple] = []  # (label, xdata, ydata) for hover readout
        self._extrema: list[tuple] = []  # (label, x, y, kind, color) for hover/markers

        # 3D is gated behind an experimental opt-in (it's heavy for a notes app).
        self._exp_3d = QSettings("Penultimate", "NoteTaking").value(
            "plotter/experimental_3d", False, type=bool
        )

        self._pan_start_px: Optional[tuple[float, float]] = None
        self._pan_xlim: Optional[tuple[float, float]] = None
        self._pan_ylim: Optional[tuple[float, float]] = None
        self._pan_x_only = False  # Auto mode pans x only; y re-fits on release

        # 3D rotation drag state
        self._rot_start: Optional[tuple[float, float]] = None
        self._rot_view: Optional[tuple[float, float]] = None
        self._pan3d_active = False

        # Compiled-expression caches (avoid re-parsing on view/style changes)
        self._cache_2d: dict[str, tuple] = {}
        self._cache_3d: dict[str, tuple] = {}
        self._cache_polar: dict[str, tuple] = {}
        self._cache_param: dict[str, tuple] = {}

        # Fore/background colours of the active plot theme (set in _apply_plot_style)
        self._axis_fg = "#e8e5dc"
        self._axis_bg = "#262624"

        self._replot_timer = QTimer(self)
        self._replot_timer.setSingleShot(True)
        self._replot_timer.timeout.connect(self._replot)

        if _HAS_MPL:
            # constrained layout recomputes margins on every draw, so the plot
            # re-fits the canvas when the window/panel is resized (2D). 3D opts
            # out in _switch_mode (constrained_layout doesn't support 3D axes).
            self._fig = Figure(dpi=100, layout="constrained")
            self._ax = self._fig.add_subplot(111)
            self._canvas = FigureCanvas(self._fig)
            self._canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            self._canvas.mpl_connect("button_press_event", self._on_mpl_press)
            self._canvas.mpl_connect("button_release_event", self._on_mpl_release)
            self._canvas.mpl_connect("motion_notify_event", self._on_mpl_motion)
            self._canvas.mpl_connect("scroll_event", self._on_mpl_scroll)

        self._build_ui()
        self._add_function_row()
        self._schedule_replot()

    # ── UI construction ───────────────────────────────────────────────

    def _build_ui(self) -> None:
        self.setObjectName("plotterRoot")
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setFixedWidth(318)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left_scroll.setFrameShape(QFrame.Shape.NoFrame)
        left_scroll.setObjectName("plotterLeftScroll")

        left_content = QWidget()
        left_content.setObjectName("plotterLeftContent")
        self._left = QVBoxLayout(left_content)
        self._left.setContentsMargins(16, 16, 16, 16)
        self._left.setSpacing(8)
        left_scroll.setWidget(left_content)

        # 2D / 3D mode toggle — only shown once 3D is enabled in Experimental.
        self._mode_row = QWidget()
        mode_row = QHBoxLayout(self._mode_row)
        mode_row.setContentsMargins(0, 0, 0, 0)
        mode_row.setSpacing(4)
        mode_grp = QButtonGroup(self)
        mode_grp.setExclusive(True)
        self._btn_2d = self._chip("2D", checkable=True)
        self._btn_2d.setChecked(True)
        self._btn_2d.clicked.connect(lambda: self._switch_mode("2d"))
        self._btn_3d = self._chip("3D", checkable=True)
        self._btn_3d.clicked.connect(lambda: self._switch_mode("3d"))
        if not _HAS_MPL3D:
            self._btn_3d.setEnabled(False)
            self._btn_3d.setToolTip("mpl_toolkits.mplot3d not available")
        mode_grp.addButton(self._btn_2d)
        mode_grp.addButton(self._btn_3d)
        mode_row.addWidget(self._btn_2d, 1)
        mode_row.addWidget(self._btn_3d, 1)
        self._mode_row.setVisible(self._exp_3d)
        self._left.addWidget(self._mode_row)

        self._build_functions_section()
        self._build_domain_section()
        self._build_style_section()
        self._build_insert_section()
        self._left.addStretch()

        root.addWidget(left_scroll)

        divider = QFrame()
        divider.setFixedWidth(1)
        divider.setObjectName("plotterDivider")
        root.addWidget(divider)

        right = QWidget()
        right.setObjectName("plotterRight")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(12, 12, 12, 10)
        rl.setSpacing(8)

        if _HAS_MPL:
            # The raster canvas can't antialias its own rounded corners, so we
            # nest it (with a small inset) inside a rounded card painted in the
            # same colour as the figure: the card supplies the rounded outline,
            # the canvas' square corners sit inside it in a matching colour and
            # read as invisible. _apply_plot_style keeps the two colours in sync.
            self._canvas_card = QWidget()
            self._canvas_card.setObjectName("plotterCanvasCard")
            card_lay = QVBoxLayout(self._canvas_card)
            card_lay.setContentsMargins(10, 10, 10, 10)
            card_lay.setSpacing(0)
            card_lay.addWidget(self._canvas)
            rl.addWidget(self._canvas_card, 1)
            self._card_bg = ""  # last colour applied (avoids redundant restyle)

            self._info_bar = QLabel("")
            self._info_bar.setObjectName("plotterInfoBar")
            self._info_bar.setWordWrap(True)
            self._info_bar.setAlignment(Qt.AlignmentFlag.AlignCenter)
            rl.addWidget(self._info_bar)
            self._hint_label = QLabel(self._HINT_2D)
            self._hint_label.setObjectName("plotterHint")
            self._hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            rl.addWidget(self._hint_label)
        else:
            msg = QLabel(
                "matplotlib is not installed.\n\nInstall it with:  pip install matplotlib"
            )
            msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
            msg.setStyleSheet("color: #EF4444; font-size: 14px;")
            rl.addWidget(msg, 1)

        root.addWidget(right, 1)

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
        btn.setMinimumHeight(30)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        return btn

    def _build_functions_section(self) -> None:
        self._left.addWidget(self._section_title("Functions"))
        self._func_container = QWidget()
        self._func_layout = QVBoxLayout(self._func_container)
        self._func_layout.setContentsMargins(0, 0, 0, 0)
        self._func_layout.setSpacing(4)
        self._left.addWidget(self._func_container)

        add_btn = self._chip("+ Add Function")
        add_btn.clicked.connect(self._add_function_row)
        self._left.addWidget(add_btn)

    def _build_domain_section(self) -> None:
        self._left.addWidget(self._section_title("View"))

        # 2D plot-type selector (Cartesian / Polar / Parametric).
        self._plot_type_row = QWidget()
        pt_lay = QHBoxLayout(self._plot_type_row)
        pt_lay.setContentsMargins(0, 0, 0, 0)
        pt_lay.setSpacing(4)
        pt_grp = QButtonGroup(self)
        pt_grp.setExclusive(True)
        self._pt_btns: dict[str, QPushButton] = {}
        for label, ptype in (
            ("y=f(x)", "cartesian"),
            ("Polar", "polar"),
            ("Param", "parametric"),
        ):
            btn = self._chip(label, checkable=True)
            btn.clicked.connect(lambda _, p=ptype: self._set_plot_type(p))
            pt_grp.addButton(btn)
            pt_lay.addWidget(btn, 1)
            self._pt_btns[ptype] = btn
        self._pt_btns["cartesian"].setChecked(True)
        self._left.addWidget(self._plot_type_row)

        def spin(val: float) -> QDoubleSpinBox:
            s = QDoubleSpinBox()
            s.setRange(-1_000_000, 1_000_000)
            s.setValue(val)
            s.setDecimals(2)
            s.setSingleStep(1.0)
            # The wide range gives the spinbox a large natural minimum width;
            # cap it so two side-by-side boxes can shrink to fit the side panel
            # instead of forcing the content wider than the viewport (clipping).
            s.setMinimumWidth(50)
            s.valueChanged.connect(self._schedule_replot)
            return s

        def range_row(tag: QLabel, lo: QDoubleSpinBox, hi: QDoubleSpinBox) -> QWidget:
            tag.setFixedWidth(14)
            w = QWidget()
            lay = QHBoxLayout(w)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(4)
            lay.addWidget(tag)
            lay.addWidget(lo, 1)
            lay.addWidget(QLabel("to"))
            lay.addWidget(hi, 1)
            return w

        self._x_min = spin(-10.0)
        self._x_max = spin(10.0)
        self._left.addWidget(range_row(QLabel("x"), self._x_min, self._x_max))

        # Parameter range for polar (θ) / parametric (t); hidden for cartesian.
        self._t_min = spin(0.0)
        self._t_max = spin(6.28)
        self._param_label = QLabel("t")
        self._param_row = range_row(self._param_label, self._t_min, self._t_max)
        self._param_row.setVisible(False)
        self._left.addWidget(self._param_row)

        # 3D: y input range.
        self._y_in_min = spin(-10.0)
        self._y_in_max = spin(10.0)
        self._y_input_row = range_row(QLabel("y"), self._y_in_min, self._y_in_max)
        self._y_input_row.setVisible(False)
        self._left.addWidget(self._y_input_row)

        # 2D: y output range (editable only in Manual scale mode).
        self._y_min = spin(-10.0)
        self._y_max = spin(10.0)
        self._y_output_row = range_row(QLabel("y"), self._y_min, self._y_max)
        self._left.addWidget(self._y_output_row)
        self._y_min.setEnabled(False)
        self._y_max.setEnabled(False)

        # Scale mode (2D): 1:1 equal aspect / auto-fit y / manual y range.
        self._scale_row = QWidget()
        sc_lay = QHBoxLayout(self._scale_row)
        sc_lay.setContentsMargins(0, 0, 0, 0)
        sc_lay.setSpacing(4)
        sc_grp = QButtonGroup(self)
        sc_grp.setExclusive(True)
        self._scale_btns: dict[str, QPushButton] = {}
        for label, mode, tip in (
            ("1:1", "equal", "Equal x/y scale — square grid, undistorted shapes"),
            ("Auto", "auto", "y-range auto-fits the plotted data"),
            ("Manual", "manual", "y-range taken from the y boxes above"),
        ):
            b = self._chip(label, checkable=True)
            b.setToolTip(tip)
            b.clicked.connect(lambda _, m=mode: self._set_scale_mode(m))
            sc_grp.addButton(b)
            sc_lay.addWidget(b, 1)
            self._scale_btns[mode] = b
        self._scale_btns["auto"].setChecked(True)
        self._left.addWidget(self._scale_row)

        reset_btn = self._chip("Reset View")
        reset_btn.clicked.connect(self._reset_view)
        self._left.addWidget(reset_btn)

    def _set_scale_mode(self, mode: str, *, seed_from_view: bool = True) -> None:
        self._scale_mode = mode
        for m, btn in self._scale_btns.items():
            btn.blockSignals(True)
            btn.setChecked(m == mode)
            btn.blockSignals(False)
        manual = mode == "manual"
        self._y_min.setEnabled(manual)
        self._y_max.setEnabled(manual)
        # Entering Manual from a live view: seed the boxes from what's on screen
        # so the curve doesn't jump to stale defaults.
        if manual and seed_from_view and _HAS_MPL and self._mode == "2d":
            y0, y1 = self._ax.get_ylim()
            for s, val in ((self._y_min, y0), (self._y_max, y1)):
                s.blockSignals(True)
                s.setValue(val)
                s.blockSignals(False)
        self._schedule_replot()

    def _build_style_section(self) -> None:
        self._left.addWidget(self._section_title("Style"))

        theme_row = QHBoxLayout()
        theme_row.setSpacing(4)
        grp = QButtonGroup(self)
        grp.setExclusive(True)
        self._theme_btns: dict[str, QPushButton] = {}
        for label in ("Default", "Dark", "Minimal"):
            btn = self._chip(label, checkable=True)
            btn.clicked.connect(lambda _, lbl=label: self._set_plot_theme(lbl))
            grp.addButton(btn)
            theme_row.addWidget(btn, 1)
            self._theme_btns[label] = btn
        self._theme_btns["Default"].setChecked(True)
        self._left.addLayout(theme_row)

        lw_row = QHBoxLayout()
        lw_row.setSpacing(6)
        lw_row.addWidget(QLabel("Width"))
        self._lw_slider = QSlider(Qt.Orientation.Horizontal)
        self._lw_slider.setRange(5, 50)
        self._lw_slider.setValue(18)
        lw_row.addWidget(self._lw_slider, 1)
        self._lw_label = QLabel("1.8")
        self._lw_label.setFixedWidth(28)
        lw_row.addWidget(self._lw_label)
        self._lw_slider.valueChanged.connect(
            lambda v: (self._lw_label.setText(f"{v/10:.1f}"), self._schedule_replot())
        )
        self._left.addLayout(lw_row)

        # 3D surface opacity (hidden in 2D).
        self._opacity_row = QWidget()
        op_lay = QHBoxLayout(self._opacity_row)
        op_lay.setContentsMargins(0, 0, 0, 0)
        op_lay.setSpacing(6)
        op_lay.addWidget(QLabel("Opacity"))
        self._opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self._opacity_slider.setRange(10, 100)
        self._opacity_slider.setValue(80)
        op_lay.addWidget(self._opacity_slider, 1)
        self._opacity_label = QLabel("0.80")
        self._opacity_label.setFixedWidth(34)
        op_lay.addWidget(self._opacity_label)
        self._opacity_slider.valueChanged.connect(
            lambda v: (self._opacity_label.setText(f"{v/100:.2f}"), self._schedule_replot())
        )
        self._opacity_row.setVisible(False)
        self._left.addWidget(self._opacity_row)

        tog_row = QHBoxLayout()
        tog_row.setSpacing(6)
        self._grid_btn = self._toggle("Grid")
        self._grid_btn.setChecked(True)
        self._grid_btn.toggled.connect(lambda _: self._schedule_replot())
        tog_row.addWidget(self._grid_btn, 1)

        self._legend_btn = self._toggle("Legend")
        self._legend_btn.setChecked(True)
        self._legend_btn.toggled.connect(lambda _: self._schedule_replot())
        tog_row.addWidget(self._legend_btn, 1)

        self._extrema_btn = self._toggle("Extrema")
        self._extrema_btn.setChecked(True)
        self._extrema_btn.setToolTip(
            "Mark local maxima/minima; hover near one for its coordinates "
            "(2D y=f(x) only)"
        )
        self._extrema_btn.toggled.connect(lambda _: self._schedule_replot())
        tog_row.addWidget(self._extrema_btn, 1)
        self._left.addLayout(tog_row)

        # Advanced (collapsed): sampling resolution + derivative read-out.
        adv = _CollapsibleSection("Advanced", expanded=False)

        res_row = QHBoxLayout()
        res_row.setSpacing(6)
        res_row.addWidget(QLabel("Points"))
        self._res_slider = QSlider(Qt.Orientation.Horizontal)
        self._res_slider.setRange(100, 3000)
        self._res_slider.setValue(600)
        self._res_slider.setSingleStep(100)
        res_row.addWidget(self._res_slider, 1)
        self._res_label = QLabel("600")
        self._res_label.setFixedWidth(34)
        res_row.addWidget(self._res_label)
        self._res_slider.valueChanged.connect(
            lambda v: (self._res_label.setText(str(v)), self._schedule_replot())
        )
        adv.add_layout(res_row)

        deriv_row = QHBoxLayout()
        deriv_row.setSpacing(6)
        self._deriv_btn = self._toggle("f′(x)")
        self._deriv_btn.setChecked(True)
        self._deriv_btn.setToolTip("Show derivative in the info bar (2D Cartesian)")
        self._deriv_btn.toggled.connect(lambda _: self._update_info_bar())
        deriv_row.addWidget(self._deriv_btn)
        deriv_row.addStretch()
        adv.add_layout(deriv_row)

        # Experimental opt-ins (nested, collapsed): 3D surface plotting is heavy
        # for a note-taking app, so it's hidden behind this toggle by default.
        exp = _CollapsibleSection("Experimental", expanded=self._exp_3d)
        exp_row = QHBoxLayout()
        exp_row.setSpacing(6)
        self._exp3d_btn = self._toggle("3D surfaces")
        self._exp3d_btn.setChecked(self._exp_3d)
        self._exp3d_btn.setToolTip("Reveal the 3D mode toggle (surface plots)")
        if not _HAS_MPL3D:
            self._exp3d_btn.setEnabled(False)
            self._exp3d_btn.setToolTip("mpl_toolkits.mplot3d not available")
        self._exp3d_btn.toggled.connect(self._set_experimental_3d)
        exp_row.addWidget(self._exp3d_btn)
        exp_row.addStretch()
        exp.add_layout(exp_row)
        adv.add_widget(exp)

        self._left.addWidget(adv)

    def _build_insert_section(self) -> None:
        self._left.addWidget(self._section_title("Export"))

        full_btn = self._cta("Insert into Notes")
        full_btn.clicked.connect(lambda: self._export_and_insert())
        self._left.addWidget(full_btn)

        util_row = QHBoxLayout()
        util_row.setSpacing(6)
        copy_btn = self._chip("Copy")
        copy_btn.clicked.connect(self._copy_to_clipboard)
        util_row.addWidget(copy_btn, 1)
        export_btn = self._chip("Save…")
        export_btn.clicked.connect(self._export_to_file)
        util_row.addWidget(export_btn, 1)
        self._left.addLayout(util_row)

        # Insert only a sub-interval of x (collapsed by default).
        itvl = _CollapsibleSection("Insert a range", expanded=False)

        itvl_row = QHBoxLayout()
        itvl_row.setSpacing(4)
        tag = QLabel("x")
        tag.setFixedWidth(14)
        itvl_row.addWidget(tag)
        self._itvl_x1 = QDoubleSpinBox()
        self._itvl_x1.setRange(-1_000_000, 1_000_000)
        self._itvl_x1.setValue(-5.0)
        self._itvl_x1.setDecimals(1)
        self._itvl_x1.setMinimumWidth(50)
        itvl_row.addWidget(self._itvl_x1, 1)
        itvl_row.addWidget(QLabel("to"))
        self._itvl_x2 = QDoubleSpinBox()
        self._itvl_x2.setRange(-1_000_000, 1_000_000)
        self._itvl_x2.setValue(5.0)
        self._itvl_x2.setDecimals(1)
        self._itvl_x2.setMinimumWidth(50)
        itvl_row.addWidget(self._itvl_x2, 1)
        itvl.add_layout(itvl_row)

        itvl_btn = self._chip("Insert Interval")
        itvl_btn.clicked.connect(
            lambda: self._export_and_insert(
                x_override=(self._itvl_x1.value(), self._itvl_x2.value())
            )
        )
        itvl.add_widget(itvl_btn)

        self._left.addWidget(itvl)

    # ── Mode switching ─────────────────────────────────────────────────

    def _set_experimental_3d(self, enabled: bool) -> None:
        self._exp_3d = enabled
        QSettings("Penultimate", "NoteTaking").setValue(
            "plotter/experimental_3d", enabled
        )
        self._mode_row.setVisible(enabled)
        if not enabled and self._mode == "3d":
            # Disabling while in 3D: drop back to 2D so the view stays valid.
            self._btn_2d.setChecked(True)
            self._switch_mode("2d")

    def _switch_mode(self, mode: str) -> None:
        if mode == self._mode:
            return
        self._mode = mode
        is_3d = mode == "3d"

        self._y_input_row.setVisible(is_3d)
        self._y_output_row.setVisible(not is_3d)
        self._deriv_btn.setVisible(not is_3d and self._plot_type == "cartesian")
        self._opacity_row.setVisible(is_3d)
        self._plot_type_row.setVisible(not is_3d)
        self._scale_row.setVisible(not is_3d)  # 3D always uses a cube box
        self._extrema_btn.setEnabled(not is_3d and self._plot_type == "cartesian")
        if hasattr(self, "_hint_label"):
            self._hint_label.setText(self._HINT_3D if is_3d else self._HINT_2D)
        self._sync_param_row_visibility()
        self._refresh_row_placeholders()

        if _HAS_MPL:
            # Disconnect Axes3D mouse handlers before destroying the axes
            if hasattr(self._ax, "mouse_clear"):
                try:
                    self._ax.mouse_clear()
                except Exception:
                    pass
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

        self._schedule_replot()

    # ── Function rows ──────────────────────────────────────────────────

    def _add_function_row(self) -> None:
        if len(self._func_rows) >= _MAX_FUNCTIONS:
            return
        idx = len(self._func_rows)
        row = FunctionRow(_COLORS[idx % len(_COLORS)], idx + 1, self._func_container)
        if self._mode == "3d":
            row.set_mode("3d", idx + 1)
        else:
            row.set_plot_type(self._plot_type, idx + 1)
        row.changed.connect(self._schedule_replot)
        row.remove_requested.connect(self._remove_function_row)
        row.apply_palette(self._dark, self._palette)
        self._func_layout.addWidget(row)
        self._func_rows.append(row)

    def _remove_function_row(self, row: FunctionRow) -> None:
        if len(self._func_rows) <= 1:
            row._edit.clear()
            return
        self._func_rows.remove(row)
        self._func_layout.removeWidget(row)
        row.setParent(None)
        row.deleteLater()
        self._schedule_replot()

    # ── Mouse interaction ──────────────────────────────────────────────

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
                # Damped manual rotation (built-in handler is disabled in _switch_mode).
                self._rot_start = (float(event.x), float(event.y))
                self._rot_view = (float(self._ax.elev), float(self._ax.azim))  # type: ignore[attr-defined]
            return
        if event.button != 1:
            return
        # 2D pan. In Auto mode y re-fits the data, so we slide only x and let the
        # vertical range settle on release; Equal/Manual pan both axes.
        self._pan_x_only = self._scale_mode == "auto"
        self._pan_start_px = (float(event.x), float(event.y))
        self._pan_xlim = tuple(self._ax.get_xlim())  # type: ignore[assignment]
        self._pan_ylim = tuple(self._ax.get_ylim())  # type: ignore[assignment]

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
            self._write_view_to_spins(self._ax.get_xlim(), self._ax.get_ylim())
            self._replot_timer.start(_INTERACT_DEBOUNCE_MS)

    def _on_mpl_motion(self, event) -> None:
        if self._mode == "3d":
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
            return
        if self._pan_start_px is None:
            # Not dragging: show the nearest sample's coordinates.
            self._update_hover(event)
            return
        if self._pan_xlim is None or self._pan_ylim is None:
            return
        if event.x is None or event.y is None:
            return
        bbox = self._ax.get_position()
        fw = self._fig.get_figwidth() * self._fig.dpi
        fh = self._fig.get_figheight() * self._fig.dpi
        ax_w = bbox.width * fw
        ax_h = bbox.height * fh
        if ax_w <= 0 or ax_h <= 0:
            return
        xl, xr = self._pan_xlim
        yl, yr = self._pan_ylim
        dx = (self._pan_start_px[0] - event.x) * (xr - xl) / ax_w
        self._ax.set_xlim(xl + dx, xr + dx)
        if not getattr(self, "_pan_x_only", False):
            dy = (self._pan_start_px[1] - event.y) * (yr - yl) / ax_h
            self._ax.set_ylim(yl + dy, yr + dy)
        self._canvas.draw_idle()

    def _on_mpl_scroll(self, event) -> None:
        raw = float(event.step) if getattr(event, "step", 0) else (
            1.0 if event.button == "up" else -1.0
        )
        # Clamp the per-event step so a high-resolution trackpad can't zoom in big
        # leaps; combined with the gentle base this keeps zooming controllable.
        step = max(-1.0, min(1.0, raw))
        factor = _ZOOM_BASE ** (-step)  # scroll up → zoom in → range shrinks
        if self._mode == "3d":
            if event.inaxes == self._ax:
                self._zoom_3d(factor)
            return
        if event.inaxes != self._ax:
            return
        xlim = self._ax.get_xlim()
        cx = event.xdata if event.xdata is not None else (xlim[0] + xlim[1]) / 2
        new_xlim = (cx + (xlim[0] - cx) * factor, cx + (xlim[1] - cx) * factor)

        if self._scale_mode == "auto":
            # Auto means "y frames the data": zoom only the x-window and let the
            # vertical range re-fit on replot, so the curve never ends up a sliver
            # in an over-tall view.
            self._ax.set_xlim(*new_xlim)
            self._write_view_to_spins(new_xlim, None)
            self._canvas.draw_idle()
            self._replot_timer.start(_INTERACT_DEBOUNCE_MS)
            return

        # Equal / Manual: the user controls y, so zoom both axes about the cursor.
        ylim = self._ax.get_ylim()
        cy = event.ydata if event.ydata is not None else (ylim[0] + ylim[1]) / 2
        new_ylim = (cy + (ylim[0] - cy) * factor, cy + (ylim[1] - cy) * factor)
        self._ax.set_xlim(*new_xlim)
        self._ax.set_ylim(*new_ylim)
        self._write_view_to_spins(new_xlim, new_ylim)
        self._canvas.draw_idle()
        self._replot_timer.start(_INTERACT_DEBOUNCE_MS)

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
            new = ((lo_spin, c + (lo - c) * factor), (hi_spin, c + (hi - c) * factor))
            for spin, val in new:
                spin.blockSignals(True)
                spin.setValue(val)
                spin.blockSignals(False)
        self._replot_timer.start(_INTERACT_DEBOUNCE_MS)

    def _write_view_to_spins(self, xlim, ylim) -> None:
        for spin, val in ((self._x_min, xlim[0]), (self._x_max, xlim[1])):
            spin.blockSignals(True)
            spin.setValue(val)
            spin.blockSignals(False)
        if self._scale_mode != "auto":
            for spin, val in ((self._y_min, ylim[0]), (self._y_max, ylim[1])):
                spin.blockSignals(True)
                spin.setValue(val)
                spin.blockSignals(False)

    def _reset_view(self) -> None:
        self._x_min.setValue(-10.0)
        self._x_max.setValue(10.0)
        if self._mode == "3d":
            self._y_in_min.setValue(-10.0)
            self._y_in_max.setValue(10.0)
            if _HAS_MPL:
                self._ax.view_init(elev=30, azim=-60)  # type: ignore[attr-defined]
                self._canvas.draw_idle()  # reflect the angle reset instantly
        elif self._scale_mode != "auto":
            # Equal/Manual seed y from the boxes; reset them to a symmetric span.
            self._y_min.setValue(-10.0)
            self._y_max.setValue(10.0)
        self._schedule_replot()

    # ── Plotting ───────────────────────────────────────────────────────

    def _set_plot_theme(self, theme: str) -> None:
        self._current_plot_theme = theme
        self._schedule_replot()

    def _set_plot_type(self, ptype: str) -> None:
        if ptype == self._plot_type:
            return
        self._plot_type = ptype
        self._sync_param_row_visibility()
        if ptype in ("polar", "parametric"):
            self._param_label.setText("θ" if ptype == "polar" else "t")
            for spin, val in ((self._t_min, 0.0), (self._t_max, 6.28)):
                spin.blockSignals(True)
                spin.setValue(val)
                spin.blockSignals(False)
        # Derivative readout and extrema markers are cartesian-only.
        self._deriv_btn.setVisible(ptype == "cartesian")
        self._extrema_btn.setEnabled(ptype == "cartesian")
        self._refresh_row_placeholders()
        self._schedule_replot()

    def _sync_param_row_visibility(self) -> None:
        show = self._mode == "2d" and self._plot_type in ("polar", "parametric")
        self._param_row.setVisible(show)

    def _refresh_row_placeholders(self) -> None:
        for i, row in enumerate(self._func_rows):
            if self._mode == "3d":
                row.set_mode("3d", i + 1)
            else:
                row.set_plot_type(self._plot_type, i + 1)

    def _schedule_replot(self) -> None:
        if _HAS_MPL:
            self._replot_timer.start(_EDIT_DEBOUNCE_MS)

    def _compile_2d(self, expr: str) -> tuple:
        cached = self._cache_2d.get(expr)
        if cached is None:
            if len(self._cache_2d) > 64:
                self._cache_2d.clear()
            cached = _parse_2d(expr)
            self._cache_2d[expr] = cached
        return cached

    def _compile_3d(self, expr: str) -> tuple:
        cached = self._cache_3d.get(expr)
        if cached is None:
            if len(self._cache_3d) > 64:
                self._cache_3d.clear()
            cached = _parse_3d(expr)
            self._cache_3d[expr] = cached
        return cached

    def _compile_polar(self, expr: str) -> tuple:
        cached = self._cache_polar.get(expr)
        if cached is None:
            if len(self._cache_polar) > 64:
                self._cache_polar.clear()
            cached = _parse_polar(expr)
            self._cache_polar[expr] = cached
        return cached

    def _compile_param(self, expr: str) -> tuple:
        cached = self._cache_param.get(expr)
        if cached is None:
            if len(self._cache_param) > 64:
                self._cache_param.clear()
            cached = _parse_parametric(expr)
            self._cache_param[expr] = cached
        return cached

    def _replot(self) -> None:
        if self._mode == "3d":
            self._replot_3d()
        else:
            self._replot_2d()

    def _mark_extrema(self, xs, ys, label: str, color: str) -> None:
        """Draw hollow rings at a curve's local maxima/minima and record them so
        hovering near one can read out its coordinates."""
        pts = _local_extrema(xs, ys)
        if not pts:
            return
        self._ax.plot(
            [p[0] for p in pts], [p[1] for p in pts],
            linestyle="none", marker="o", markersize=5,
            markerfacecolor=self._axis_bg, markeredgecolor=color,
            markeredgewidth=1.4, zorder=6,
        )
        for x, y, kind in pts:
            self._extrema.append((label, x, y, kind, color))

    def _replot_2d(self) -> None:
        if not _HAS_MPL:
            return
        x_min = self._x_min.value()
        x_max = self._x_max.value()
        if x_min >= x_max:
            x_max = x_min + 1.0
        n = self._res_slider.value()
        lw = self._lw_slider.value() / 10.0
        x_vals = np.linspace(x_min, x_max, n)
        ptype = self._plot_type
        param = np.linspace(self._t_min.value(), self._t_max.value(), n)

        self._ax.cla()
        self._apply_plot_style()

        # Bold zero-axes so the origin stays visible when panned away from.
        self._ax.axhline(0, color=self._axis_fg, linewidth=1.1, alpha=0.5, zorder=0.5)
        self._ax.axvline(0, color=self._axis_fg, linewidth=1.1, alpha=0.5, zorder=0.5)

        has_data = False
        derivs: list[str] = []
        self._hover_curves = []
        self._extrema = []
        mark_ext = self._plot_type == "cartesian" and self._extrema_btn.isChecked()

        for row in self._func_rows:
            expr = row.expression
            if not expr:
                row.mark_error(False)
                continue
            try:
                if ptype == "polar":
                    sampler, tex, err = self._compile_polar(expr)
                    if sampler is None:
                        row.mark_error(bool(err))
                        continue
                    xs, ys = sampler(param)
                elif ptype == "parametric":
                    sampler, tex, err = self._compile_param(expr)
                    if sampler is None:
                        row.mark_error(bool(err))
                        continue
                    xs, ys = sampler(param)
                else:
                    f, dstr, tex, err = self._compile_2d(expr)
                    if f is None:
                        row.mark_error(bool(err))
                        continue
                    xs = x_vals
                    ys = f(x_vals)
                    if dstr:
                        derivs.append(f"f′ = {dstr}")
                row.mark_error(False)
                xs = np.asarray(xs, dtype=float)
                ys = np.where(np.isfinite(np.asarray(ys, dtype=float)), ys, np.nan)
                if ptype == "cartesian":
                    ys = _break_discontinuities(ys)  # split poles/asymptotes
                label = (tex or expr) if self._legend_btn.isChecked() else None
                self._ax.plot(xs, ys, color=row.color, linewidth=lw, label=label)
                self._hover_curves.append((expr, xs, ys))
                if mark_ext:
                    self._mark_extrema(xs, ys, expr, row.color)
                has_data = True
            except Exception:
                row.mark_error(True)

        if self._grid_btn.isChecked():
            self._ax.grid(True, alpha=0.2, linestyle="--", linewidth=0.6)

        if self._legend_btn.isChecked() and has_data:
            legend = self._ax.legend(
                fontsize=8, loc="best", fancybox=True, framealpha=0.9, borderpad=0.7
            )
            self._style_legend(legend)

        # Pin x range exactly (prevents matplotlib from adding auto-margins).
        self._ax.set_xlim(x_min, x_max)

        if self._scale_mode == "equal":
            # Equal data-unit scale: matplotlib grows whichever range is needed
            # to fill the box at 1:1, so circles look round and a bounded curve
            # isn't squashed flat. The y boxes seed the range; a synchronous
            # draw settles the aspect-adjusted limits, which we read back into
            # the spinboxes so pan/zoom stay consistent.
            self._ax.set_aspect("equal", adjustable="datalim")
            self._ax.set_ylim(self._y_min.value(), self._y_max.value())
            # Equal aspect can satisfy only one fixed axis; mpl expands the other
            # to fill the canvas (its log line is silenced by _AspectLogFilter).
            # A synchronous draw settles the limits so we can read them back.
            self._canvas.draw()
            self._write_view_to_spins(self._ax.get_xlim(), self._ax.get_ylim())
        else:
            self._ax.set_aspect("auto")
            if self._scale_mode == "manual":
                self._ax.set_ylim(self._y_min.value(), self._y_max.value())
            else:  # auto: y frames the data; clamp to it so poles don't blow it up
                self._ax.autoscale(enable=True, axis="y")
                yl = self._robust_ylim()
                if yl is not None:
                    self._ax.set_ylim(*yl)
            self._canvas.draw_idle()

        self._deriv_info = derivs
        self._update_info_bar()

    def _robust_ylim(self):
        """A y-range that frames the bulk of the plotted data, used only when a
        pole makes the raw min/max far larger than the data's central spread
        (otherwise ``None`` → matplotlib's normal autoscale). Keeps ``tan``/``1/x``
        readable instead of crushing the curve into a sliver."""
        vals = []
        for _, _, ys in self._hover_curves:
            a = np.asarray(ys, dtype=float)
            a = a[np.isfinite(a)]
            if a.size:
                vals.append(a)
        if not vals:
            return None
        y = np.concatenate(vals)
        ymin, ymax = float(y.min()), float(y.max())
        if ymax <= ymin:
            return None
        p_lo, p_hi = np.percentile(y, [2, 98])
        robust = float(p_hi - p_lo)
        if robust > 0 and (ymax - ymin) > robust * 8:
            pad = robust * 0.1
            return (float(p_lo) - pad, float(p_hi) + pad)
        return None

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
            f, err = self._compile_3d(expr)
            if f is None:
                row.mark_error(bool(err))
                continue
            row.mark_error(False)
            try:
                Z = f(X, Y)
                Z = np.where(np.isfinite(Z), Z, np.nan)
                self._ax.plot_surface(
                    X, Y, Z,
                    color=row.color,
                    alpha=alpha,
                    linewidth=0,
                    antialiased=True,
                )
                has_data = True
            except Exception:
                row.mark_error(True)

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
        # (True 1:1:1 *data* scaling — box sized to each data range — is what
        # flattened it before.) `zoom` trims matplotlib's 3D dead space.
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

    def _draw_3d_axes(self) -> None:
        """Draw coloured basis axes through the origin plus a 0,0,0 marker.

        Orientation is easy to lose in 3D as the view rotates; fixed red/green/
        blue x/y/z lines (Desmos-style) keep the frame and origin legible.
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
        plot reads as a single rounded surface (see _build_ui)."""
        card = getattr(self, "_canvas_card", None)
        if card is None or getattr(self, "_card_bg", None) == bg:
            return
        self._card_bg = bg
        card.setStyleSheet(
            f"#plotterCanvasCard{{background:{bg};border-radius:16px;"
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

    def _update_info_bar(self) -> None:
        if not hasattr(self, "_info_bar"):
            return
        if (
            self._mode == "2d"
            and self._plot_type == "cartesian"
            and self._deriv_btn.isChecked()
            and self._deriv_info
        ):
            self._info_bar.setText("   |   ".join(self._deriv_info[:4]))
        else:
            self._info_bar.setText("")

    def _update_hover(self, event) -> None:
        """Show the nearest plotted sample's coordinates in the info bar."""
        if not hasattr(self, "_info_bar"):
            return
        if (
            self._mode == "3d"
            or event.inaxes != self._ax
            or event.xdata is None
            or event.ydata is None
            or not self._hover_curves
        ):
            self._update_info_bar()
            return
        xl = self._ax.get_xlim()
        yl = self._ax.get_ylim()
        xspan = (xl[1] - xl[0]) or 1.0
        yspan = (yl[1] - yl[0]) or 1.0

        # Extrema take priority: snap to a nearby peak/trough (slightly larger
        # catch radius) and label it, so reading a maximum off the graph is easy.
        ext = self._nearest_extremum(event.xdata, event.ydata, xspan, yspan)
        if ext is not None:
            label, x, y, kind = ext
            # Snap refinement noise near the axes to a clean 0 (vertex at origin).
            xs = 0.0 if abs(x) < 1e-4 * xspan else x
            ys = 0.0 if abs(y) < 1e-4 * yspan else y
            self._info_bar.setText(f"{kind}  {label} = ({xs:.4g}, {ys:.4g})")
            return

        best = _nearest_point(self._hover_curves, event.xdata, event.ydata, xspan, yspan)
        # Only show when the cursor is within ~5% of the view diagonal of a curve.
        if best is None or best[0] > 0.0025:
            self._update_info_bar()
            return
        _, label, x, y = best
        self._info_bar.setText(f"{label}:   ({x:.4g}, {y:.4g})")

    def _nearest_extremum(self, px, py, xspan, yspan):
        """Closest recorded extremum to (px, py) within a small catch radius, or
        ``None``. Returns ``(label, x, y, kind)``."""
        best = None
        for label, x, y, kind, _color in self._extrema:
            dx = (x - px) / xspan
            dy = (y - py) / yspan
            d2 = dx * dx + dy * dy
            if best is None or d2 < best[0]:
                best = (d2, label, x, y, kind)
        # ~7% of the view diagonal — a touch larger than the curve catch radius
        # so peaks are easy to land on.
        if best is None or best[0] > 0.005:
            return None
        return best[1], best[2], best[3], best[4]

    # ── Export ────────────────────────────────────────────────────────

    def _render_png(self, x_override: tuple[float, float] | None = None) -> bytes:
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
            self._fig.savefig(path, dpi=150, bbox_inches="tight")
        except Exception as exc:
            glass_warn(self, "Export Plot", f"Failed to export:\n{exc}")

    # ── Theming ───────────────────────────────────────────────────────

    def set_theme(self, dark: bool, palette: dict) -> None:
        self._dark = dark
        self._palette = palette
        self._apply_stylesheet()
        for row in self._func_rows:
            row.apply_palette(dark, palette)
        # Paint canvas background immediately so there's no white flash before replot.
        if _HAS_MPL and hasattr(self, "_canvas"):
            use_dark = self._current_plot_theme == "Dark" or (
                self._current_plot_theme == "Default" and dark
            )
            bg = "#262624" if use_dark else "#fbfaf4"
            self._canvas.setStyleSheet(f"background: {bg};")
            self._fig.patch.set_facecolor(bg)
            if hasattr(self, "_ax"):
                self._ax.set_facecolor(bg)
            self._sync_card_bg(bg, "#3e3e38" if use_dark else "#dad9d4")
            self._canvas.draw_idle()
        self._schedule_replot()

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
        chk = p.get("checked", "#3a302b" if dark else "#f5ddd0")
        chk_bdr = p.get("checked_border", "#d97757" if dark else "#c96442")
        chk_txt = p.get("checked_text", "#f0b79c" if dark else "#9a4a2c")
        chip = p.get("chip", "#30302e" if dark else "#f1eee4")
        sl = p.get("slider", "#3e3e38" if dark else "#dad9d4")
        slh = p.get("slider_handle", "#d97757" if dark else "#c96442")
        accent = accent_color("border")
        accent_hov = QColor(accent).darker(115).name()
        cta_txt = "#fdf6f2"

        # NB: generic widgets are kept transparent (only the root, side panel and
        # right pane carry a colour). A blanket `QWidget{{background:win}}` used to
        # paint every label/row-container in the window colour — slightly darker
        # than the panel — which read as stray rectangular blocks behind the
        # section titles and button rows.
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
            #plotterLeftScroll, #plotterLeftContent {{
                background-color: {panel};
            }}
            QScrollBar:vertical {{
                background: transparent; width: 8px; margin: 3px 2px;
            }}
            QScrollBar::handle:vertical {{
                background: {cbdr}; border-radius: 4px; min-height: 20px;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0px; background: none; border: none;
            }}
            #plotterDivider {{ background-color: {bdr}; }}
            #plotterCanvasCard {{
                background-color: {ctrl};
                border: 1px solid {bdr};
                border-radius: 16px;
            }}
            #plotterSectionTitle {{
                font-weight: 700; font-size: 11px;
                color: {accent};
                text-transform: uppercase; letter-spacing: 0.5px;
                padding-top: 6px;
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
                border-radius: 8px;
                color: {text};
                padding: 5px 10px;
                font-size: 12px;
            }}
            QPushButton[chip="true"]:hover {{
                background-color: {hov}; border-color: {chk_bdr};
            }}
            QPushButton[chip="true"]:checked {{
                background-color: {chk}; border-color: {chk_bdr};
                color: {chk_txt}; font-weight: 600;
            }}
            QPushButton[chip="true"]:disabled {{
                color: {muted}; border-color: {bdr};
            }}
            /* Quiet on/off toggles: accent outline when active, no warm fill, so
               several can be enabled at once without the panel reading as loud. */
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
                border-radius: 8px; color: {cta_txt};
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
                border: 1px solid {cbdr}; border-radius: 6px; padding: 3px 5px;
            }}
            QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
                width: 16px; background: transparent;
            }}
            QLabel {{ color: {text}; background: transparent; }}
            QSlider::groove:horizontal {{
                height: 4px; background: {sl}; border-radius: 2px;
            }}
            QSlider::handle:horizontal {{
                background: {slh}; width: 14px;
                margin: -5px 0; border-radius: 7px;
            }}
            #plotterInfoBar {{
                background: transparent;
                color: {muted};
                font-size: 11px;
                font-family: 'Courier New', 'JetBrains Mono', monospace;
                min-height: 16px;
            }}
            #plotterHint {{
                background: transparent;
                color: {muted};
                font-size: 10px;
            }}
        """)

    def closeEvent(self, event) -> None:
        self._replot_timer.stop()
        super().closeEvent(event)
