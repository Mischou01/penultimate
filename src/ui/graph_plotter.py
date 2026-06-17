"""Math function graph plotter — Desmos-inspired, 2D/3D, mouse pan/zoom."""

from __future__ import annotations

import io
import os
import re
import tempfile
from typing import Callable, Optional

import numpy as np
from PyQt6.QtCore import Qt, QSize, QTimer, pyqtSignal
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
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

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


_COLORS = [
    "#3B82F6", "#EF4444", "#10B981", "#F59E0B",
    "#8B5CF6", "#EC4899", "#14B8A6", "#F97316",
]
_MAX_FUNCTIONS = 8

# Interaction tuning
_ZOOM_BASE = 1.15          # zoom multiplier per scroll notch (gentle)
_ROT_SENSITIVITY = 0.35    # degrees of 3D rotation per pixel dragged
_EDIT_DEBOUNCE_MS = 280    # replot delay after typing / control changes
_INTERACT_DEBOUNCE_MS = 130  # replot delay after a pan/zoom settles


def _preprocess(s: str) -> str:
    s = re.sub(r"\^", "**", s)
    s = re.sub(r"\|([^|]+)\|", r"abs(\1)", s)
    return s


def _parse_2d(expr_str: str) -> tuple[Optional[Callable], Optional[str], Optional[str]]:
    if not _HAS_SYMPY:
        return None, None, "sympy not available"
    s = _preprocess(expr_str.strip())
    if not s:
        return None, None, None
    try:
        sym = parse_expr(s, local_dict=_SYMPY_LOCALS, transformations=_TRANSFORMS)
        raw = lambdify(_X, sym, modules=["numpy", _NP_EXTRAS])

        def f(x: np.ndarray) -> np.ndarray:
            r = raw(x)
            return np.full_like(x, float(r), dtype=float) if np.isscalar(r) else np.asarray(r, dtype=float)

        try:
            dstr = str(diff(sym, _X))
        except Exception:
            dstr = ""
        return f, dstr, None
    except Exception as exc:
        return None, None, str(exc)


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


def _parse_param_expr(expr_str: str) -> tuple[Optional[Callable], Optional[str]]:
    """Parse a single expression in the parameter ``t`` -> callable(t)."""
    if not _HAS_SYMPY:
        return None, "sympy not available"
    s = _preprocess(expr_str.strip())
    if not s:
        return None, None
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

        return f, None
    except Exception as exc:
        return None, str(exc)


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
    """Parse ``r(θ)`` and return a sampler ``θ -> (x, y)`` plus an error string."""
    f, err = _parse_param_expr(expr_str)
    if f is None:
        return None, err

    def sample(theta: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        r = f(theta)
        return r * np.cos(theta), r * np.sin(theta)

    return sample, None


def _parse_parametric(expr_str: str):
    """Parse ``x(t), y(t)`` and return a sampler ``t -> (x, y)`` plus an error."""
    parts = _split_top_comma(expr_str)
    if len(parts) != 2:
        return None, "expected  x(t), y(t)"
    fx, ex = _parse_param_expr(parts[0])
    fy, ey = _parse_param_expr(parts[1])
    if fx is None or fy is None:
        return None, ex or ey or "invalid expression"

    def sample(t: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        return fx(t), fy(t)

    return sample, None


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
            f"QPushButton:hover{{border-color:#c96442;}}"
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


# ── GraphPlotterWindow ────────────────────────────────────────────────────────

class GraphPlotterWindow(QWidget):
    insert_image_requested = pyqtSignal(str)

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
        self._hover_curves: list[tuple] = []  # (label, xdata, ydata) for hover readout

        self._pan_start_px: Optional[tuple[float, float]] = None
        self._pan_xlim: Optional[tuple[float, float]] = None
        self._pan_ylim: Optional[tuple[float, float]] = None

        # 3D rotation drag state
        self._rot_start: Optional[tuple[float, float]] = None
        self._rot_view: Optional[tuple[float, float]] = None
        self._pan3d_active = False

        # Compiled-expression caches (avoid re-parsing on view/style changes)
        self._cache_2d: dict[str, tuple] = {}
        self._cache_3d: dict[str, tuple] = {}
        self._cache_polar: dict[str, tuple] = {}
        self._cache_param: dict[str, tuple] = {}

        # Foreground colour of the active plot theme (set in _apply_plot_style)
        self._axis_fg = "#e8e5dc"

        self._replot_timer = QTimer(self)
        self._replot_timer.setSingleShot(True)
        self._replot_timer.timeout.connect(self._replot)

        if _HAS_MPL:
            self._fig = Figure(dpi=100)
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
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setFixedWidth(290)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left_scroll.setFrameShape(QFrame.Shape.NoFrame)
        left_scroll.setObjectName("plotterLeftScroll")

        left_content = QWidget()
        left_content.setObjectName("plotterLeftContent")
        self._left = QVBoxLayout(left_content)
        self._left.setContentsMargins(16, 16, 16, 16)
        self._left.setSpacing(8)
        left_scroll.setWidget(left_content)

        # 2D / 3D mode toggle
        mode_row = QHBoxLayout()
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
        mode_row.addWidget(self._btn_2d)
        mode_row.addWidget(self._btn_3d)
        mode_row.addStretch()
        self._left.addLayout(mode_row)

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
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)

        if _HAS_MPL:
            rl.addWidget(self._canvas, 1)
            self._info_bar = QLabel("")
            self._info_bar.setObjectName("plotterInfoBar")
            self._info_bar.setWordWrap(True)
            self._info_bar.setContentsMargins(10, 3, 10, 3)
            rl.addWidget(self._info_bar)
            self._hint_label = QLabel(
                "Scroll: zoom  •  Drag: pan  •  Right-click: reset view"
                "  •  3D: drag to rotate, middle-drag to pan, scroll to zoom"
            )
            self._hint_label.setObjectName("plotterHint")
            self._hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._hint_label.setContentsMargins(4, 2, 4, 4)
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
        self._left.addWidget(self._section_title("Domain"))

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
            pt_lay.addWidget(btn)
            self._pt_btns[ptype] = btn
        self._pt_btns["cartesian"].setChecked(True)
        pt_lay.addStretch()
        self._left.addWidget(self._plot_type_row)

        def spin(val: float) -> QDoubleSpinBox:
            s = QDoubleSpinBox()
            s.setRange(-1_000_000, 1_000_000)
            s.setValue(val)
            s.setDecimals(2)
            s.setSingleStep(1.0)
            s.setFixedWidth(80)
            s.valueChanged.connect(self._schedule_replot)
            return s

        x_row = QHBoxLayout()
        x_row.setSpacing(4)
        x_row.addWidget(QLabel("x"))
        self._x_min = spin(-10.0)
        x_row.addWidget(self._x_min)
        x_row.addWidget(QLabel("to"))
        self._x_max = spin(10.0)
        x_row.addWidget(self._x_max)
        x_row.addStretch()
        self._left.addLayout(x_row)

        # Parameter range for polar (θ) / parametric (t); hidden for cartesian.
        self._param_row = QWidget()
        pr_lay = QHBoxLayout(self._param_row)
        pr_lay.setContentsMargins(0, 0, 0, 0)
        pr_lay.setSpacing(4)
        self._param_label = QLabel("t")
        pr_lay.addWidget(self._param_label)
        self._t_min = spin(0.0)
        pr_lay.addWidget(self._t_min)
        pr_lay.addWidget(QLabel("to"))
        self._t_max = spin(6.28)
        pr_lay.addWidget(self._t_max)
        pr_lay.addStretch()
        self._param_row.setVisible(False)
        self._left.addWidget(self._param_row)

        # 3D: y input range
        self._y_input_row = QWidget()
        yi_lay = QHBoxLayout(self._y_input_row)
        yi_lay.setContentsMargins(0, 0, 0, 0)
        yi_lay.setSpacing(4)
        yi_lay.addWidget(QLabel("y"))
        self._y_in_min = spin(-10.0)
        yi_lay.addWidget(self._y_in_min)
        yi_lay.addWidget(QLabel("to"))
        self._y_in_max = spin(10.0)
        yi_lay.addWidget(self._y_in_max)
        yi_lay.addStretch()
        self._y_input_row.setVisible(False)
        self._left.addWidget(self._y_input_row)

        # 2D: y output range
        self._y_output_row = QWidget()
        yo_lay = QHBoxLayout(self._y_output_row)
        yo_lay.setContentsMargins(0, 0, 0, 0)
        yo_lay.setSpacing(4)
        yo_lay.addWidget(QLabel("y"))
        self._y_min = spin(-10.0)
        yo_lay.addWidget(self._y_min)
        yo_lay.addWidget(QLabel("to"))
        self._y_max = spin(10.0)
        yo_lay.addWidget(self._y_max)
        self._y_auto = self._chip("Auto", checkable=True)
        self._y_auto.setChecked(True)
        self._y_auto.toggled.connect(self._on_y_auto)
        yo_lay.addWidget(self._y_auto)
        self._left.addWidget(self._y_output_row)
        self._y_min.setEnabled(False)
        self._y_max.setEnabled(False)

        reset_row = QHBoxLayout()
        reset_btn = self._chip("Reset View")
        reset_btn.clicked.connect(self._reset_view)
        reset_row.addWidget(reset_btn)
        reset_row.addStretch()
        self._left.addLayout(reset_row)

    def _on_y_auto(self, checked: bool) -> None:
        self._y_min.setEnabled(not checked)
        self._y_max.setEnabled(not checked)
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
            theme_row.addWidget(btn)
            self._theme_btns[label] = btn
        self._theme_btns["Default"].setChecked(True)
        theme_row.addStretch()
        self._left.addLayout(theme_row)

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
        self._left.addLayout(res_row)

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
        self._grid_btn = self._chip("Grid", checkable=True)
        self._grid_btn.setChecked(True)
        self._grid_btn.toggled.connect(lambda _: self._schedule_replot())
        tog_row.addWidget(self._grid_btn)

        self._legend_btn = self._chip("Legend", checkable=True)
        self._legend_btn.setChecked(True)
        self._legend_btn.toggled.connect(lambda _: self._schedule_replot())
        tog_row.addWidget(self._legend_btn)

        self._deriv_btn = self._chip("f′(x)", checkable=True)
        self._deriv_btn.setChecked(True)
        self._deriv_btn.setToolTip("Show derivative in info bar (2D only)")
        self._deriv_btn.toggled.connect(lambda _: self._update_info_bar())
        tog_row.addWidget(self._deriv_btn)
        tog_row.addStretch()
        self._left.addLayout(tog_row)

    def _build_insert_section(self) -> None:
        self._left.addWidget(self._section_title("Export"))

        full_btn = self._chip("Insert into Notes")
        full_btn.clicked.connect(lambda: self._export_and_insert())
        self._left.addWidget(full_btn)

        itvl_row = QHBoxLayout()
        itvl_row.setSpacing(4)
        itvl_row.addWidget(QLabel("x:"))
        self._itvl_x1 = QDoubleSpinBox()
        self._itvl_x1.setRange(-1_000_000, 1_000_000)
        self._itvl_x1.setValue(-5.0)
        self._itvl_x1.setDecimals(1)
        self._itvl_x1.setFixedWidth(68)
        itvl_row.addWidget(self._itvl_x1)
        itvl_row.addWidget(QLabel("to"))
        self._itvl_x2 = QDoubleSpinBox()
        self._itvl_x2.setRange(-1_000_000, 1_000_000)
        self._itvl_x2.setValue(5.0)
        self._itvl_x2.setDecimals(1)
        self._itvl_x2.setFixedWidth(68)
        itvl_row.addWidget(self._itvl_x2)
        itvl_row.addStretch()
        self._left.addLayout(itvl_row)

        itvl_btn = self._chip("Insert Interval")
        itvl_btn.clicked.connect(
            lambda: self._export_and_insert(
                x_override=(self._itvl_x1.value(), self._itvl_x2.value())
            )
        )
        self._left.addWidget(itvl_btn)

        util_row = QHBoxLayout()
        util_row.setSpacing(6)
        copy_btn = self._chip("Copy")
        copy_btn.clicked.connect(self._copy_to_clipboard)
        util_row.addWidget(copy_btn)
        export_btn = self._chip("Save…")
        export_btn.clicked.connect(self._export_to_file)
        util_row.addWidget(export_btn)
        util_row.addStretch()
        self._left.addLayout(util_row)

    # ── Mode switching ─────────────────────────────────────────────────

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
                self._ax = self._fig.add_subplot(111, projection="3d")
                # Use our damped rotation handler instead of the built-in one.
                if hasattr(self._ax, "disable_mouse_rotation"):
                    self._ax.disable_mouse_rotation()
            else:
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
        # 2D pan — take manual control of y so the curve doesn't snap on release.
        self._lock_y_if_auto()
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
        dy = (self._pan_start_px[1] - event.y) * (yr - yl) / ax_h
        self._ax.set_xlim(xl + dx, xr + dx)
        self._ax.set_ylim(yl + dy, yr + dy)
        self._canvas.draw_idle()

    def _on_mpl_scroll(self, event) -> None:
        step = float(event.step) if getattr(event, "step", 0) else (1.0 if event.button == "up" else -1.0)
        factor = _ZOOM_BASE ** (-step)  # scroll up → zoom in → range shrinks
        if self._mode == "3d":
            if event.inaxes == self._ax:
                self._zoom_3d(factor)
            return
        if event.inaxes != self._ax:
            return
        # Lock y so vertical zoom is honoured and doesn't snap back via autoscale.
        self._lock_y_if_auto()
        xlim = self._ax.get_xlim()
        ylim = self._ax.get_ylim()
        cx = event.xdata if event.xdata is not None else (xlim[0] + xlim[1]) / 2
        cy = event.ydata if event.ydata is not None else (ylim[0] + ylim[1]) / 2
        new_xlim = (cx + (xlim[0] - cx) * factor, cx + (xlim[1] - cx) * factor)
        new_ylim = (cy + (ylim[0] - cy) * factor, cy + (ylim[1] - cy) * factor)
        self._ax.set_xlim(*new_xlim)
        self._ax.set_ylim(*new_ylim)
        self._write_view_to_spins(new_xlim, new_ylim)
        self._canvas.draw_idle()
        self._replot_timer.start(_INTERACT_DEBOUNCE_MS)

    def _zoom_3d(self, factor: float) -> None:
        for getlim, setlim in (
            (self._ax.get_xlim3d, self._ax.set_xlim3d),  # type: ignore[attr-defined]
            (self._ax.get_ylim3d, self._ax.set_ylim3d),  # type: ignore[attr-defined]
            (self._ax.get_zlim3d, self._ax.set_zlim3d),  # type: ignore[attr-defined]
        ):
            lo, hi = getlim()
            mid = (lo + hi) / 2.0
            half = (hi - lo) / 2.0 * factor
            setlim(mid - half, mid + half)
        self._canvas.draw_idle()

    def _lock_y_if_auto(self) -> None:
        """Capture the current y-range into the spinboxes and leave Auto mode,
        so pan/zoom in either axis persists instead of being re-autoscaled."""
        if not self._y_auto.isChecked():
            return
        y0, y1 = self._ax.get_ylim()
        for spin, val in ((self._y_min, y0), (self._y_max, y1)):
            spin.blockSignals(True)
            spin.setValue(val)
            spin.blockSignals(False)
        self._y_auto.blockSignals(True)
        self._y_auto.setChecked(False)
        self._y_auto.blockSignals(False)
        self._y_min.setEnabled(True)
        self._y_max.setEnabled(True)

    def _write_view_to_spins(self, xlim, ylim) -> None:
        for spin, val in ((self._x_min, xlim[0]), (self._x_max, xlim[1])):
            spin.blockSignals(True)
            spin.setValue(val)
            spin.blockSignals(False)
        if not self._y_auto.isChecked():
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
        else:
            self._y_auto.setChecked(True)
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
        # Derivative readout is cartesian-only.
        self._deriv_btn.setVisible(ptype == "cartesian")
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

        for row in self._func_rows:
            expr = row.expression
            if not expr:
                row.mark_error(False)
                continue
            try:
                if ptype == "polar":
                    sampler, err = self._compile_polar(expr)
                    if sampler is None:
                        row.mark_error(bool(err))
                        continue
                    xs, ys = sampler(param)
                elif ptype == "parametric":
                    sampler, err = self._compile_param(expr)
                    if sampler is None:
                        row.mark_error(bool(err))
                        continue
                    xs, ys = sampler(param)
                else:
                    f, dstr, err = self._compile_2d(expr)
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
                label = expr if self._legend_btn.isChecked() else None
                self._ax.plot(xs, ys, color=row.color, linewidth=lw, label=label)
                self._hover_curves.append((expr, xs, ys))
                has_data = True
            except Exception:
                row.mark_error(True)

        if self._grid_btn.isChecked():
            self._ax.grid(True, alpha=0.2, linestyle="--", linewidth=0.6)

        if self._legend_btn.isChecked() and has_data:
            legend = self._ax.legend(fontsize=8, loc="best")
            self._style_legend(legend)

        # Pin x range exactly (prevents matplotlib from adding auto-margins).
        self._ax.set_xlim(x_min, x_max)
        if not self._y_auto.isChecked():
            self._ax.set_ylim(self._y_min.value(), self._y_max.value())

        try:
            self._fig.tight_layout(pad=0.5)
        except Exception:
            pass

        self._canvas.draw_idle()
        self._deriv_info = derivs
        self._update_info_bar()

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
            except Exception:
                row.mark_error(True)

        if self._grid_btn.isChecked():
            try:
                self._ax.grid(True, alpha=0.15)
            except Exception:
                pass

        try:
            self._canvas.draw_idle()
        except Exception:
            pass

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
        self._fig.patch.set_facecolor(bg)
        self._ax.set_facecolor(bg)
        self._canvas.setStyleSheet(f"background: {bg};")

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

    def _style_legend(self, legend) -> None:
        use_dark = self._current_plot_theme == "Dark" or (
            self._current_plot_theme == "Default" and self._dark
        )
        frame = legend.get_frame()
        if use_dark:
            frame.set_facecolor("#30302e")
            frame.set_edgecolor("#3e3e38")
            for t in legend.get_texts():
                t.set_color("#e8e5dc")
        else:
            frame.set_facecolor("#fbfaf4")
            frame.set_edgecolor("#dad9d4")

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
        best = _nearest_point(self._hover_curves, event.xdata, event.ydata, xspan, yspan)
        # Only show when the cursor is within ~5% of the view diagonal of a curve.
        if best is None or best[0] > 0.0025:
            self._update_info_bar()
            return
        _, label, x, y = best
        self._info_bar.setText(f"{label}:   ({x:.4g}, {y:.4g})")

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
            QMessageBox.warning(self, "Insert Plot", f"Failed to export plot:\n{exc}")

    def _copy_to_clipboard(self) -> None:
        if not _HAS_MPL:
            return
        try:
            data = self._render_png()
            img = QImage.fromData(data)
            QApplication.clipboard().setImage(img)
        except Exception as exc:
            QMessageBox.warning(self, "Copy Plot", f"Failed to copy:\n{exc}")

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
            QMessageBox.warning(self, "Export Plot", f"Failed to export:\n{exc}")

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
        accent = "#d97757" if dark else "#c96442"

        self.setStyleSheet(f"""
            QWidget {{
                background-color: {win};
                color: {text};
                font-family: 'Segoe UI', 'Inter', sans-serif;
                font-size: 13px;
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
            #plotterRight {{ background-color: {win}; }}
            #plotterSectionTitle {{
                font-weight: 700; font-size: 11px;
                color: {accent};
                text-transform: uppercase; letter-spacing: 0.5px;
                padding-top: 6px;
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
            QDoubleSpinBox, QSpinBox {{
                background: {ctrl}; color: {text};
                border: 1px solid {cbdr}; border-radius: 6px; padding: 3px 5px;
            }}
            QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
                width: 16px; background: transparent;
            }}
            QLabel {{ color: {text}; }}
            QSlider::groove:horizontal {{
                height: 4px; background: {sl}; border-radius: 2px;
            }}
            QSlider::handle:horizontal {{
                background: {slh}; width: 14px;
                margin: -5px 0; border-radius: 7px;
            }}
            #plotterInfoBar {{
                background: {panel};
                border-top: 1px solid {bdr};
                color: {muted};
                font-size: 11px;
                font-family: 'Courier New', 'JetBrains Mono', monospace;
                min-height: 20px;
                padding: 2px 10px;
            }}
            #plotterHint {{
                background: {panel};
                color: {muted};
                font-size: 10px;
                padding-bottom: 4px;
            }}
        """)

    def closeEvent(self, event) -> None:
        self._replot_timer.stop()
        super().closeEvent(event)
