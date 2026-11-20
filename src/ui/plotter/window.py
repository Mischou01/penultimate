"""The graph plotter: expressions on the left, the plot on the right.

Every colour comes from the window's :class:`Theme`; the curve colours are the
accent turned round the colour wheel, so they follow the accent and the theme.
"""

from __future__ import annotations

import contextlib
import math
import os
import tempfile

from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
    QRect,
    QRectF,
    QSignalBlocker,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QButtonGroup,
    QFileDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ...core import motion
from ...core import plot_math as pm
from ...core.emoji_font import font_stack_css
from ...core.glass_dialog import glass_warn
from ...core.glass_menu import GlassMenu, popup_below
from ...core.glass_popup import css_radius
from ...core.glass_slider import GlassSlider
from ...core.island import paint_island
from ...core.math_layout import layout_formula, paint_box
from ...core.math_model import from_latex
from ...core.preferences import get_pref, set_pref
from ...core.sliding_pill import SlidingPill, spring_curve
from ...core.smooth_scroll import attach_smooth_scrolling
from ...core.spring import SpringTicker
from ...core.theme import SANS, Theme, build
from ..widgets import Switch
from .math_field import MathField
from ...core.table_series import TableData, best_fit
from .plot_view import Curve, DataSet, PlotView

_MAX_ROWS = 8
_KEY_POINT_CAP = 6
_PLAY_SPEED = 0.22  # of the slider's range per second; content, not motion
_HUE_TURNS = (0.0, 0.42, 0.085, 0.75, 0.24, 0.92)
_LHS = {"fn": "y=", "polar": "r=", "param": "", "surf": "z="}
_PLACEHOLDER = {
    "fn": "Type a function of x",
    "polar": "Type r in terms of θ",
    "param": "(x(t), y(t))",
    "surf": "Type z in terms of x and y",
}
_EXPORT_SIZES = {"wide": (960, 540), "half": (640, 480), "square": (600, 600)}


def curve_palette(theme: Theme) -> list[QColor]:
    """Six curve colours: the accent, then its hue turned round the wheel at
    the lightness each theme needs to read on the plot paper."""
    accent = QColor(theme.accent)
    hue = accent.hslHueF() if accent.hslHueF() >= 0 else 0.04
    sat = min(0.62, max(0.42, accent.hslSaturationF()))
    light = 0.62 if theme.dark else 0.42
    out = [accent]
    for turn in _HUE_TURNS[1:]:
        out.append(QColor.fromHslF((hue + turn) % 1.0, sat, light))
    return out


def _error_color(theme: Theme) -> QColor:
    c = QColor(theme.accent)
    return c.lighter(120) if theme.dark else c.darker(125)


def _cta_text(theme: Theme) -> str:
    """Light text on the accent, or the window colour on a pale accent."""
    return "#fdf6f2" if QColor(theme.accent).lightnessF() < 0.62 else theme.window


def _fade_in(widget: QWidget, delay_ms: int = 0, ms: int = 260) -> None:
    """Fade a freshly built widget in; the effect goes once it lands."""
    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(0.0)
    widget.setGraphicsEffect(effect)
    anim = QVariantAnimation(widget)
    motion.timed(anim, ms)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)
    anim.valueChanged.connect(lambda v: effect.setOpacity(float(v)))
    anim.finished.connect(lambda: widget.setGraphicsEffect(None))
    QTimer.singleShot(motion.ms(delay_ms), anim.start)


# ── Small painted pieces ──────────────────────────────────────────────────────


class MathLabel(QWidget):
    """A static formula, laid out by the equation engine."""

    def __init__(self, latex: str = "", size: float = 12.5, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._font = QFont(self.font())
        self._font.setPointSizeF(size)
        self._color = QColor("#3d3929")
        self._box = None
        self.set_latex(latex)

    def set_latex(self, latex: str) -> None:
        self._box = layout_formula(from_latex(latex), self._font) if latex else None
        self.updateGeometry()
        self.update()

    def set_color(self, color: QColor) -> None:
        self._color = QColor(color)
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt override)
        if self._box is None:
            return QSize(0, 0)
        return QSize(math.ceil(self._box.width) + 2, math.ceil(self._box.height) + 2)

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt override)
        if self._box is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(self._color)
        box = self._box
        paint_box(box, p, 1, (self.height() - box.height) / 2 + box.ascent)


def _icon_path(kind: str, r: QRectF) -> QPainterPath:  # noqa: C901
    path = QPainterPath()
    c = r.center()
    s = min(r.width(), r.height()) / 2
    if kind in ("plus", "minus"):
        path.moveTo(c.x() - s * 0.55, c.y())
        path.lineTo(c.x() + s * 0.55, c.y())
        if kind == "plus":
            path.moveTo(c.x(), c.y() - s * 0.55)
            path.lineTo(c.x(), c.y() + s * 0.55)
    elif kind == "close":
        d = s * 0.4
        path.moveTo(c.x() - d, c.y() - d)
        path.lineTo(c.x() + d, c.y() + d)
        path.moveTo(c.x() + d, c.y() - d)
        path.lineTo(c.x() - d, c.y() + d)
    elif kind == "fit":
        d, k = s * 0.6, s * 0.28
        for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            path.moveTo(c.x() + sx * d, c.y() + sy * (d - k))
            path.lineTo(c.x() + sx * d, c.y() + sy * d)
            path.lineTo(c.x() + sx * (d - k), c.y() + sy * d)
    elif kind == "home":
        d = s * 0.6
        path.moveTo(c.x() - d, c.y() - d * 0.05)
        path.lineTo(c.x(), c.y() - d * 0.8)
        path.lineTo(c.x() + d, c.y() - d * 0.05)
        path.moveTo(c.x() - d * 0.7, c.y() - d * 0.25)
        path.lineTo(c.x() - d * 0.7, c.y() + d * 0.75)
        path.lineTo(c.x() + d * 0.7, c.y() + d * 0.75)
        path.lineTo(c.x() + d * 0.7, c.y() - d * 0.25)
    elif kind == "square":
        d = s * 0.55
        path.addRoundedRect(QRectF(c.x() - d, c.y() - d, 2 * d, 2 * d), 2, 2)
        path.moveTo(c.x() - d, c.y())
        path.lineTo(c.x() + d, c.y())
        path.moveTo(c.x(), c.y() - d)
        path.lineTo(c.x(), c.y() + d)
    elif kind == "sliders":
        d = s * 0.65
        for y, knob in ((c.y() - d * 0.45, c.x() + d * 0.35), (c.y() + d * 0.45, c.x() - d * 0.35)):
            path.moveTo(c.x() - d, y)
            path.lineTo(c.x() + d, y)
            path.addEllipse(QPointF(knob, y), d * 0.26, d * 0.26)
    elif kind == "more":
        for dx in (-0.5, 0.0, 0.5):
            path.addEllipse(QPointF(c.x() + dx * s, c.y()), 1.3, 1.3)
    elif kind == "caret":
        d = s * 0.35
        path.moveTo(c.x() - d, c.y() - d * 0.5)
        path.lineTo(c.x(), c.y() + d * 0.5)
        path.lineTo(c.x() + d, c.y() - d * 0.5)
    elif kind == "play":
        d = s * 0.42
        path.moveTo(c.x() - d * 0.7, c.y() - d)
        path.lineTo(c.x() + d, c.y())
        path.lineTo(c.x() - d * 0.7, c.y() + d)
        path.closeSubpath()
    elif kind == "pause":
        d = s * 0.4
        path.addRoundedRect(QRectF(c.x() - d, c.y() - d, d * 0.7, 2 * d), 1, 1)
        path.addRoundedRect(QRectF(c.x() + d * 0.3, c.y() - d, d * 0.7, 2 * d), 1, 1)
    return path


class IconButton(QAbstractButton):
    _FILLED = {"play", "pause", "more"}

    def __init__(self, kind: str, tip: str = "", size: int = 30, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.kind = kind
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self._fg, self._hover, self._on = QColor("#83827d"), QColor(0, 0, 0, 20), QColor("#c96442")
        self._hovered = False

    def set_kind(self, kind: str) -> None:
        self.kind = kind
        self.update()

    def set_colors(self, fg: QColor, hover: QColor, on: QColor) -> None:
        self._fg, self._hover, self._on = QColor(fg), QColor(hover), QColor(on)
        self.update()

    def enterEvent(self, e) -> None:  # noqa: N802 (Qt override)
        self._hovered = True
        self.update()

    def leaveEvent(self, e) -> None:  # noqa: N802 (Qt override)
        self._hovered = False
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self._hovered or self.isDown() or (self.isCheckable() and self.isChecked() and self.kind in self._FILLED):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self._hover)
            p.drawRoundedRect(r, 8, 8)
        color = self._on if (self.isCheckable() and self.isChecked()) else self._fg
        if self._hovered and not (self.isCheckable() and self.isChecked()):
            color = color.darker(130) if color.lightnessF() < 0.5 else color.lighter(125)
        inner = r.adjusted(r.width() * 0.22, r.height() * 0.22, -r.width() * 0.22, -r.height() * 0.22)
        path = _icon_path(self.kind, inner)
        if self.kind in self._FILLED:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
        else:
            p.setPen(QPen(color, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)


class Island(QWidget):
    """A floating panel painted in the toolbar's island material."""

    def __init__(self, parent: QWidget | None = None, radius: float = 14.0, pad: int = 0) -> None:
        super().__init__(parent)
        self._tint = QColor("#f5f4ee")
        self._dark = False
        self._radius = radius
        self._pad = pad

    def set_tint(self, tint: QColor, dark: bool) -> None:
        self._tint, self._dark = QColor(tint), dark
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        rect = QRectF(self.rect()).adjusted(self._pad + 0.5, self._pad + 0.5, -self._pad - 0.5, -self._pad - 0.5)
        paint_island(p, rect, self._tint, self._dark, self._radius)


class Segmented(QWidget):
    picked = Signal(str)

    def __init__(self, items: list[tuple[str, str]], current: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)
        self._group = QButtonGroup(self)
        self.buttons: dict[str, QPushButton] = {}
        for key, label in items:
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setProperty("seg", True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setChecked(key == current)
            btn.clicked.connect(lambda _c=False, k=key: self.picked.emit(k))
            self._group.addButton(btn)
            lay.addWidget(btn)
            self.buttons[key] = btn
        self._pill = SlidingPill(self, self._checked_rect, radius=8.0)
        self._group.buttonToggled.connect(lambda *_: self._pill.sync())
        self._fill = QColor(0, 0, 0, 12)

    def _checked_rect(self) -> QRect | None:
        btn = self._group.checkedButton()
        return btn.geometry() if btn is not None and btn.isVisible() else None

    def current(self) -> str:
        return next((k for k, b in self.buttons.items() if b.isChecked()), "")

    def set_current(self, key: str) -> None:
        if key in self.buttons:
            self.buttons[key].setChecked(True)

    def set_theme(self, t: Theme) -> None:
        self._pill.set_colors(t.pill_fill, t.pill_edge)
        self._fill = QColor(t.chip)
        self._edge = QColor(t.border)
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(getattr(self, "_edge", QColor(0, 0, 0, 30)), 1.0))
        p.setBrush(self._fill)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 11, 11)


class _Swatch(QAbstractButton):
    """The curve's colour; hollow while the curve is hidden."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(True)
        self.setFixedSize(22, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Show or hide this curve")
        self.color = QColor("#c96442")

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(self.color, 2.0))
        p.setBrush(self.color if self.isChecked() else Qt.BrushStyle.NoBrush)
        p.drawEllipse(QRectF(3, 3, 16, 16))


class _Dot(QAbstractButton):
    def __init__(self, index: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.index = index
        self.color = QColor()
        self.ring = QColor()
        self.setCheckable(True)
        self.setFixedSize(22, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.isChecked():
            p.setPen(QPen(self.color, 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(2, 2, 18, 18))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.color)
        p.drawEllipse(QRectF(5, 5, 12, 12))


# ── The rail ──────────────────────────────────────────────────────────────────


class ExpressionRow(QWidget):
    changed = Signal(object)
    focused = Signal(object)
    removed = Signal(object)
    submitted = Signal(object)
    leave = Signal(object, int)

    def __init__(self, uid: int, mode: str, spec: dict, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.uid = uid
        self.mode = mode
        self.ci = spec.get("ci", 0)
        self.style = spec.get("style", "solid")
        self.line_width = spec.get("width", 2.5)
        self.deriv = spec.get("deriv", False)
        self.compiled = pm.Compiled(empty=True)
        self.is_focused = False
        self._colors: list[QColor] = [QColor("#c96442")] * 6
        self._card, self._edge = QColor("#faf9f5"), QColor("#dad9d4")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 6, 6, 6)
        outer.setSpacing(2)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.swatch = _Swatch()
        self.swatch.setChecked(spec.get("visible", True))
        self.swatch.toggled.connect(lambda _v: (self.update(), self.changed.emit(self)))
        top.addWidget(self.swatch)
        self.lhs = MathLabel(_LHS[mode], 13.5)
        top.addWidget(self.lhs)
        self.field = MathField()
        self.field.set_placeholder(_PLACEHOLDER[mode])
        if spec.get("latex"):
            self.field.set_latex(spec["latex"])
        self.field.changed.connect(self._on_edit)
        self.field.focused.connect(lambda: self.focused.emit(self))
        self.field.submitted.connect(lambda: self.submitted.emit(self))
        self.field.leave_up.connect(lambda: self.leave.emit(self, -1))
        self.field.leave_down.connect(lambda: self.leave.emit(self, 1))
        top.addWidget(self.field, 1)
        self.more = IconButton("more", "Line options", 26)
        self.more.setCheckable(True)
        self.more.toggled.connect(self._toggle_options)
        top.addWidget(self.more)
        self.remove = IconButton("close", "Remove", 26)
        self.remove.clicked.connect(lambda: self.removed.emit(self))
        top.addWidget(self.remove)
        outer.addLayout(top)
        self.error = QLabel()
        self.error.setObjectName("plotterError")
        self.error.setWordWrap(True)
        self.error.hide()
        outer.addWidget(self.error)

        self.options = QWidget()
        opts = QVBoxLayout(self.options)
        opts.setContentsMargins(2, 8, 2, 4)
        opts.setSpacing(8)
        dots_row = QHBoxLayout()
        dots_row.addWidget(self._caption("Colour"))
        dots_row.addStretch()
        self._dots = QButtonGroup(self)
        for i in range(6):
            dot = _Dot(i)
            dot.setChecked(i == self.ci)
            dot.setToolTip(f"Colour {i + 1}")
            self._dots.addButton(dot, i)
            dots_row.addWidget(dot)
        self._dots.idClicked.connect(self._pick_color)
        opts.addLayout(dots_row)
        line_row = QHBoxLayout()
        line_row.addWidget(self._caption("Line"))
        line_row.addStretch()
        self.line = Segmented([("solid", "Solid"), ("dash", "Dashed"), ("dot", "Dotted")], self.style)
        self.line.picked.connect(self._pick_style)
        line_row.addWidget(self.line)
        opts.addLayout(line_row)
        width_row = QHBoxLayout()
        width_row.addWidget(self._caption("Width"))
        self.width_slider = GlassSlider(Qt.Orientation.Horizontal)
        self.width_slider.setRange(10, 60)
        self.width_slider.setValue(round(self.line_width * 10))
        self.width_slider.valueChanged.connect(self._pick_width)
        width_row.addWidget(self.width_slider, 1)
        opts.addLayout(width_row)
        self.deriv_switch = Switch()
        self.deriv_switch.setChecked(self.deriv)
        self.deriv_switch.toggled.connect(self._pick_deriv)
        if mode == "fn":
            deriv_row = QHBoxLayout()
            deriv_row.addWidget(self._caption("Show the derivative"))
            deriv_row.addStretch()
            deriv_row.addWidget(self.deriv_switch)
            opts.addLayout(deriv_row)
        self.options.setMaximumHeight(0)
        outer.addWidget(self.options)
        self._open_anim = QVariantAnimation(self)
        motion.timed(self._open_anim, 320)
        self._open_anim.setEasingCurve(spring_curve())
        self._open_anim.valueChanged.connect(lambda v: self.options.setMaximumHeight(int(v)))
        self.compile()

    def _caption(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("plotterCaption")
        return label

    def spec(self) -> dict:
        return dict(latex=self.field.row().to_latex(), ci=self.ci, visible=self.swatch.isChecked(),
                    style=self.style, width=self.line_width, deriv=self.deriv)

    def color(self) -> QColor:
        return self._colors[self.ci % len(self._colors)]

    def compile(self) -> None:
        self.compiled = pm.compile_row(self.field.row(), self.mode)
        err = self.compiled.error
        self.error.setVisible(bool(err))
        self.error.setText(err or "")

    def _on_edit(self) -> None:
        self.compile()
        self.changed.emit(self)

    def set_focused(self, on: bool) -> None:
        self.is_focused = on
        self.update()

    def set_theme(self, t: Theme, colors: list[QColor]) -> None:
        self._colors = colors
        self._card, self._edge = QColor(t.card), QColor(t.border)
        self.swatch.color = self.color()
        self.swatch.update()
        for button in self._dots.buttons():
            button.color = colors[button.index]  # type: ignore[attr-defined]
            button.update()
        self.lhs.set_color(QColor(t.muted))
        self.field.set_colors(QColor(t.text), QColor(t.faint))
        for b in (self.more, self.remove):
            b.set_colors(QColor(t.muted), t.hover_fill, QColor(t.text))
        self.line.set_theme(t)
        self.width_slider.set_theme(QColor(t.slider), QColor(t.accent), t.dark)
        self.deriv_switch.set_colors(QColor(t.control_border), QColor(t.accent), QColor("white"))
        self.update()

    def _toggle_options(self, open_: bool) -> None:
        self._open_anim.stop()
        self._open_anim.setStartValue(self.options.maximumHeight())
        self._open_anim.setEndValue(self.options.sizeHint().height() if open_ else 0)
        self._open_anim.start()

    def _pick_color(self, index: int) -> None:
        self.ci = index
        self.swatch.color = self.color()
        self.swatch.update()
        self.update()
        self.changed.emit(self)

    def _pick_style(self, style: str) -> None:
        self.style = style
        self.changed.emit(self)

    def _pick_width(self, value: int) -> None:
        self.line_width = value / 10
        self.changed.emit(self)

    def _pick_deriv(self, on: bool) -> None:
        self.deriv = on
        self.changed.emit(self)

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        edge = QColor(self.color()) if self.is_focused else self._edge
        if self.is_focused:
            edge.setAlphaF(0.75)
        p.setPen(QPen(edge, 1.5 if self.is_focused else 1.0))
        p.setBrush(self._card)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.75, 0.75, -0.75, -0.75), 11, 11)


def _num_latex(value: float) -> str:
    """Four significant figures, written the way the math field reads them."""
    text = f"{value:.4g}"
    if "e" in text:
        mantissa, exponent = text.split("e")
        return rf"{mantissa}\cdot10^{{{int(exponent)}}}"
    return text


def fit_latex(slope: float, intercept: float) -> str:
    # Least squares leaves 1e-16 where a term should vanish.
    tiny = 1e-9 * max(1.0, abs(slope), abs(intercept))
    if abs(slope) < tiny:
        return _num_latex(intercept)
    line = f"{_num_latex(slope)}x"
    if abs(intercept) < tiny:
        return line
    sign = "-" if intercept < 0 else "+"
    return f"{line}{sign}{_num_latex(abs(intercept))}"


class DataCard(QWidget):
    """One series read off a table: its colour, its name, and a way to lay a
    straight line through it."""

    changed = Signal(object)
    removed = Signal(object)
    fit_requested = Signal(object)

    def __init__(self, uid: int, name: str, x_name: str, xs, ys, ci: int) -> None:
        super().__init__()
        self.uid, self.name, self.x_name, self.ci = uid, name, x_name, ci
        self.xs, self.ys = xs, ys
        self._colors: list[QColor] = [QColor("#c96442")] * 6
        self._card, self._edge = QColor("#faf9f5"), QColor("#dad9d4")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 6, 8)
        outer.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.swatch = _Swatch()
        self.swatch.setToolTip("Show or hide these points")
        self.swatch.toggled.connect(lambda _v: self.changed.emit(self))
        top.addWidget(self.swatch)
        title = QLabel(f"<b>{_escape(name)}</b> against {_escape(x_name)}")
        top.addWidget(title, 1)
        self.remove = IconButton("close", "Remove", 26)
        self.remove.clicked.connect(lambda: self.removed.emit(self))
        top.addWidget(self.remove)
        outer.addLayout(top)
        bottom = QHBoxLayout()
        bottom.setContentsMargins(30, 0, 0, 0)
        self.note = QLabel(f"{len(xs)} points")
        self.note.setObjectName("plotterMuted")
        bottom.addWidget(self.note, 1)
        self.fit = QPushButton("Line of best fit")
        self.fit.setProperty("link", True)
        self.fit.clicked.connect(lambda: self.fit_requested.emit(self))
        bottom.addWidget(self.fit)
        outer.addLayout(bottom)

    def color(self) -> QColor:
        return self._colors[self.ci % len(self._colors)]

    def dataset(self) -> DataSet:
        import numpy as np

        return DataSet(self.uid, self.name, np.asarray(self.xs, float),
                       np.asarray(self.ys, float), self.color(), self.swatch.isChecked())

    def set_fitted(self, r2: float) -> None:
        self.note.setText(f"{len(self.xs)} points  ·  R² = {r2:.4f}")
        self.fit.hide()

    def set_theme(self, t: Theme, colors: list[QColor]) -> None:
        self._colors = colors
        self._card, self._edge = QColor(t.card), QColor(t.border)
        self.swatch.color = self.color()
        self.swatch.update()
        self.remove.set_colors(QColor(t.muted), t.hover_fill, QColor(t.text))
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(self._edge, 1.0))
        p.setBrush(self._card)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.75, 0.75, -0.75, -0.75), 11, 11)


def _escape(text: str) -> str:
    import html

    return html.escape(text)


class ParamRow(QWidget):
    value_changed = Signal(str, float)
    play_toggled = Signal(str, bool)

    _STEPS = 1000

    def __init__(self, name: str, state: dict, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.name = name
        self.state = state
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 4, 6, 4)
        lay.setSpacing(8)
        self.label = MathLabel(name if len(name) == 1 else pm.param_label(name), 13.5)
        lay.addWidget(self.label)
        self.slider = GlassSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, self._STEPS)
        self.slider.valueChanged.connect(self._on_slide)
        lay.addWidget(self.slider, 1)
        self.edit = QLineEdit()
        self.edit.setObjectName("plotterNum")
        self.edit.setFixedWidth(54)
        self.edit.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.edit.setToolTip("Type a value; one outside the range widens it")
        self.edit.editingFinished.connect(self._on_typed)
        lay.addWidget(self.edit)
        self.play = IconButton("play", f"Play {name}", 28)
        self.play.setCheckable(True)
        self.play.toggled.connect(self._on_play)
        lay.addWidget(self.play)
        self._card, self._edge = QColor("#faf9f5"), QColor("#dad9d4")
        self.sync()

    def sync(self) -> None:
        s = self.state
        with QSignalBlocker(self.slider):
            span = s["hi"] - s["lo"] or 1.0
            self.slider.setValue(round((s["v"] - s["lo"]) / span * self._STEPS))
        if not self.edit.hasFocus():
            self.edit.setText(f"{s['v']:.3g}".replace("-", "−"))
        with QSignalBlocker(self.play):
            self.play.setChecked(s.get("play", False))
        self.play.set_kind("pause" if s.get("play") else "play")

    def _on_slide(self, value: int) -> None:
        s = self.state
        s["v"] = round(s["lo"] + (s["hi"] - s["lo"]) * value / self._STEPS, 4)
        if s.get("play"):
            self._on_play(False)
        self.sync()
        self.value_changed.emit(self.name, s["v"])

    def _on_typed(self) -> None:
        try:
            v = float(self.edit.text().replace("−", "-"))
        except ValueError:
            self.sync()
            return
        s = self.state
        s["lo"], s["hi"] = min(s["lo"], v), max(s["hi"], v)
        s["v"] = v
        self.sync()
        self.value_changed.emit(self.name, v)

    def _on_play(self, on: bool) -> None:
        self.state["play"] = on
        self.play.set_kind("pause" if on else "play")
        with QSignalBlocker(self.play):
            self.play.setChecked(on)
        self.play_toggled.emit(self.name, on)

    def set_theme(self, t: Theme) -> None:
        self._card, self._edge = QColor(t.card), QColor(t.border)
        self.label.set_color(QColor(t.text))
        self.slider.set_theme(QColor(t.slider), QColor(t.accent), t.dark)
        self.play.set_colors(QColor(t.muted), t.hover_fill, QColor(t.accent))
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(self._edge, 1.0))
        p.setBrush(self._card)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 11, 11)


class _PointButton(QPushButton):
    def __init__(self, point: dict, kind: str, coords: str, color: QColor, pinned: bool, t: Theme) -> None:
        super().__init__()
        self.point = point
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty("keypoint", True)
        self.setToolTip("Go there and pin its label")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(8)
        chip = QLabel(kind)
        tint = QColor(color)
        tint.setAlphaF(0.16)
        chip.setStyleSheet(
            f"background: {tint.name(QColor.NameFormat.HexArgb)}; color: {color.name()}; border-radius: {css_radius(6)}px;"
            "padding: 1px 7px; font-size: 11px; font-weight: 600;"
        )
        lay.addWidget(chip)
        value = QLabel(coords)
        value.setObjectName("plotterValue")
        lay.addWidget(value, 1)
        tail = QLabel("Pinned" if pinned else "Go")
        tail.setObjectName("plotterAccent" if pinned else "plotterFaint")
        lay.addWidget(tail)
        for w in (chip, value, tail):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setMinimumHeight(30)


# ── Overlays on the plot ──────────────────────────────────────────────────────


class ReadOut(QWidget):
    """The traced point's coordinates, in a glass chip in the plot's corner.
    Shown only while something is traced."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._parts: list[tuple[str, str]] = []
        self._kind = ""
        self._color = QColor()
        self._tint, self._dark = QColor("#f5f4ee"), False
        self._text, self._muted = QColor("#3d3929"), QColor("#83827d")
        self._opacity = 0.0
        self._anim = QVariantAnimation(self)
        motion.timed(self._anim, 160)
        self._anim.valueChanged.connect(self._on_fade)
        self._anim.finished.connect(lambda: self.setVisible(self._opacity > 0.01))
        self.hide()

    def set_theme(self, t: Theme) -> None:
        self._tint, self._dark = t.card_tint(), t.dark
        self._text, self._muted = QColor(t.text), QColor(t.muted)
        self.update()

    def show_values(self, color: QColor, kind: str, parts: list[tuple[str, str]]) -> None:
        self._color, self._kind, self._parts = QColor(color), kind, parts
        self._resize()
        self._fade(1.0)
        self.update()

    def clear(self) -> None:
        self._fade(0.0)

    def _fade(self, to: float) -> None:
        if to > 0:
            self.show()
            self.raise_()
        self._anim.stop()
        self._anim.setStartValue(self._opacity)
        self._anim.setEndValue(to)
        self._anim.start()

    def _on_fade(self, v) -> None:
        self._opacity = float(v)
        self.update()

    def _fonts(self) -> tuple[QFont, QFont, QFont]:
        base = QFont(self.font())
        base.setPointSizeF(9.6)
        italic = QFont(base)
        italic.setItalic(True)
        italic.setPointSizeF(10.5)
        bold = QFont(base)
        bold.setWeight(QFont.Weight.DemiBold)
        return base, italic, bold

    def _resize(self) -> None:
        from PySide6.QtGui import QFontMetricsF

        base, italic, bold = self._fonts()
        w = 36.0
        if self._kind:
            w += QFontMetricsF(bold).horizontalAdvance(self._kind) + 14
        for k, v in self._parts:
            w += QFontMetricsF(italic).horizontalAdvance(k) + 5 + QFontMetricsF(base).horizontalAdvance(v) + 14
        self.resize(int(w) + 8, 46)
        if self.parent() is not None:
            self.move(10, self.parentWidget().height() - self.height() - 10)

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt override)
        from PySide6.QtGui import QFontMetricsF

        p = QPainter(self)
        p.setOpacity(self._opacity)
        rect = QRectF(4, 4, self.width() - 8, self.height() - 8)
        paint_island(p, rect, self._tint, self._dark, 12)
        base, italic, bold = self._fonts()
        x, mid = rect.left() + 14, rect.center().y()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._color)
        p.drawEllipse(QPointF(x + 4, mid), 4.5, 4.5)
        x += 18
        if self._kind:
            p.setFont(bold)
            p.setPen(self._text)
            p.drawText(QRectF(x, rect.top(), 200, rect.height()), Qt.AlignmentFlag.AlignVCenter, self._kind)
            x += QFontMetricsF(bold).horizontalAdvance(self._kind) + 14
        for k, v in self._parts:
            p.setFont(italic)
            p.setPen(self._muted)
            p.drawText(QRectF(x, rect.top(), 100, rect.height()), Qt.AlignmentFlag.AlignVCenter, k)
            x += QFontMetricsF(italic).horizontalAdvance(k) + 5
            p.setFont(base)
            p.setPen(self._text)
            p.drawText(QRectF(x, rect.top(), 200, rect.height()), Qt.AlignmentFlag.AlignVCenter, v)
            x += QFontMetricsF(base).horizontalAdvance(v) + 14


class Drawer(Island):
    """Graph settings, sliding in over the plot's right edge."""

    WIDTH = 276

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent, radius=14, pad=6)
        self._shown = 0.0
        self._anim = QVariantAnimation(self)
        motion.timed(self._anim, 420)
        self._anim.setEasingCurve(spring_curve())
        self._anim.valueChanged.connect(self._on_frame)
        self._anim.finished.connect(lambda: self.setVisible(self._shown > 0.01))
        self.hide()

    def is_open(self) -> bool:
        return self._anim.endValue() == 1.0 if self._anim.state() == QVariantAnimation.State.Running else self._shown > 0.5

    def set_open(self, open_: bool) -> None:
        target = 1.0 if open_ else 0.0
        if open_:
            self.show()
            self.raise_()
        self._anim.stop()
        self._anim.setStartValue(self._shown)
        self._anim.setEndValue(target)
        self._anim.start()

    def _on_frame(self, v) -> None:
        self._shown = float(v)
        self.place()

    def place(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        h = parent.height() - 12
        x_open = parent.width() - self.WIDTH - 6
        x = round(x_open + (1.0 - self._shown) * (self.WIDTH + 24))
        self.setGeometry(x, 6, self.WIDTH, h)


class InsertSheet(QWidget):
    """The in-window sheet that previews and inserts the plot."""

    insert = Signal(dict)

    def __init__(self, parent: QWidget, render) -> None:
        super().__init__(parent)
        self._render = render
        self._scrim = QColor(0, 0, 0, 60)
        self.opts = dict(size="wide", range="view", legend=True, pins=True, grid=True, transparent=False)
        self.card = Island(self, radius=18, pad=8)
        grid = QHBoxLayout(self.card)
        grid.setContentsMargins(26, 26, 26, 26)
        grid.setSpacing(20)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(360, 260)
        self.preview.setObjectName("plotterPreview")
        grid.addWidget(self.preview, 1)
        side = QVBoxLayout()
        side.setSpacing(12)
        title = QLabel("Insert into page")
        title.setObjectName("plotterSheetTitle")
        side.addWidget(title)
        note = QLabel("Lands on the page you pick next, as an image.")
        note.setObjectName("plotterMuted")
        note.setWordWrap(True)
        side.addWidget(note)
        self.size = Segmented([("wide", "Page width"), ("half", "Half"), ("square", "Square")], "wide")
        self.size.picked.connect(lambda v: self._set("size", v))
        side.addWidget(self._label("Size"))
        side.addWidget(self.size)
        self.range = Segmented([("view", "Current view"), ("custom", "Custom")], "view")
        self.range.picked.connect(lambda v: self._set("range", v))
        side.addWidget(self._label("Range"))
        side.addWidget(self.range)
        custom = QHBoxLayout()
        self.lo, self.hi = QLineEdit("-6.28"), QLineEdit("6.28")
        for e in (self.lo, self.hi):
            e.setObjectName("plotterNum")
            e.editingFinished.connect(self.refresh)
        self.custom_row = QWidget()
        custom = QHBoxLayout(self.custom_row)
        custom.setContentsMargins(0, 0, 0, 0)
        self.x_label = MathLabel("x", 12)
        custom.addWidget(self.x_label)
        custom.addWidget(self.lo, 1)
        custom.addWidget(QLabel("to"))
        custom.addWidget(self.hi, 1)
        self.custom_row.hide()
        side.addWidget(self.custom_row)
        side.addWidget(self._label("Include"))
        self.switches: dict[str, Switch] = {}
        for key, text in (("legend", "Legend"), ("pins", "Pinned labels"), ("grid", "Grid"), ("transparent", "Transparent background")):
            row = QHBoxLayout()
            label = QLabel(text)
            row.addWidget(label)
            row.addStretch()
            sw = Switch()
            sw.setChecked(self.opts[key])
            sw.toggled.connect(lambda on, k=key: self._set(k, on))
            row.addWidget(sw)
            self.switches[key] = sw
            side.addLayout(row)
        side.addStretch()
        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Cancel")
        cancel.setProperty("ghost", True)
        cancel.clicked.connect(lambda: self.set_open(False))
        go = QPushButton("Insert")
        go.setProperty("cta", True)
        go.clicked.connect(lambda: (self.insert.emit(dict(self.opts, x_range=self.x_range())), self.set_open(False)))
        buttons.addWidget(cancel)
        buttons.addWidget(go)
        side.addLayout(buttons)
        holder = QWidget()
        holder.setLayout(side)
        holder.setFixedWidth(270)
        grid.addWidget(holder)
        self._shown = 0.0
        self._anim = QVariantAnimation(self)
        motion.timed(self._anim, 440)
        self._anim.setEasingCurve(spring_curve())
        self._anim.valueChanged.connect(self._on_frame)
        self._anim.finished.connect(self._landed)
        self.hide()

    def _label(self, text: str) -> QLabel:
        label = QLabel(text.upper())
        label.setObjectName("plotterSection")
        return label

    def _set(self, key: str, value) -> None:
        self.opts[key] = value
        self.custom_row.setVisible(self.opts["range"] == "custom")
        self.refresh()

    def x_range(self) -> tuple[float, float] | None:
        if self.opts["range"] != "custom":
            return None
        try:
            lo, hi = (float(e.text().replace("−", "-")) for e in (self.lo, self.hi))
        except ValueError:
            return None
        return (lo, hi) if hi > lo else None

    def refresh(self) -> None:
        if not self.isVisible():
            return
        w, h = _EXPORT_SIZES[self.opts["size"]]
        image = self._render(dict(self.opts, x_range=self.x_range()), w, h, scale=1.0)
        room = self.preview.size()
        from PySide6.QtGui import QPixmap

        pix = QPixmap.fromImage(image).scaled(room * self.devicePixelRatioF(), Qt.AspectRatioMode.KeepAspectRatio,
                                              Qt.TransformationMode.SmoothTransformation)
        pix.setDevicePixelRatio(self.devicePixelRatioF())
        self.preview.setPixmap(pix)

    def set_theme(self, t: Theme) -> None:
        self.card.set_tint(t.card_tint(240, 245), t.dark)
        self._scrim = QColor(0, 0, 0, 110 if t.dark else 55)
        self.size.set_theme(t)
        self.range.set_theme(t)
        for sw in self.switches.values():
            sw.set_colors(QColor(t.control_border), QColor(t.accent), QColor("white"))
        self.x_label.set_color(QColor(t.text))

    def set_open(self, open_: bool) -> None:
        if open_:
            self.setGeometry(self.parentWidget().rect())
            self.show()
            self.raise_()
            self._place_card()
            self.refresh()
            effect = QGraphicsOpacityEffect(self)
            effect.setOpacity(self._shown)
            self.setGraphicsEffect(effect)
        self._anim.stop()
        self._anim.setStartValue(self._shown)
        self._anim.setEndValue(1.0 if open_ else 0.0)
        self._anim.start()

    def _on_frame(self, v) -> None:
        self._shown = float(v)
        effect = self.graphicsEffect()
        if isinstance(effect, QGraphicsOpacityEffect):
            effect.setOpacity(min(1.0, max(0.0, self._shown)))
        self._place_card()

    def _landed(self) -> None:
        self.setGraphicsEffect(None)
        if self._shown < 0.01:
            self.hide()

    def _place_card(self) -> None:
        w = min(860, self.width() - 32)
        h = min(500, self.height() - 32)
        rise = (1.0 - self._shown) * 18
        self.card.setGeometry((self.width() - w) // 2, round((self.height() - h) / 2 + rise), w, h)

    def resizeEvent(self, e) -> None:  # noqa: N802 (Qt override)
        self._place_card()

    def mousePressEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if not self.card.geometry().contains(e.position().toPoint()):
            self.set_open(False)

    def keyPressEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if e.key() == Qt.Key.Key_Escape:
            self.set_open(False)
        else:
            super().keyPressEvent(e)

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt override)
        QPainter(self).fillRect(self.rect(), self._scrim)


# ── The window ────────────────────────────────────────────────────────────────


class GraphPlotterWindow(QWidget):
    insert_image_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("plotterRoot")
        self._theme = build(False)
        self._colors = curve_palette(self._theme)
        self._mode = "fn"
        self._specs: dict[str, list[dict]] = {
            "fn": [dict(latex="", ci=0)],
            "polar": [dict(latex=r"1+\cos\theta", ci=0)],
            "param": [dict(latex=r"(\cos(3t),\sin(2t))", ci=0)],
            "surf": [dict(latex=r"\sin x\cos y", ci=0)],
        }
        self._rows: list[ExpressionRow] = []
        self._data_cards: list[DataCard] = []
        self._params: dict[str, dict] = {}
        self._param_rows: dict[str, ParamRow] = {}
        self._uid = 0
        self._focus: int | None = None
        self._exp_3d = bool(get_pref("experimental_3d_plots"))
        self._player = SpringTicker(self._play_frame, self)
        self._kp_timer = QTimer(self)
        self._kp_timer.setSingleShot(True)
        self._kp_timer.setInterval(120)
        self._kp_timer.timeout.connect(self._refresh_key_points)
        self._build()
        # Built still: the page opens under a grow-in transition that pictures it first.
        self._load_rows(animate=False)
        self.set_theme(self._theme)

    # ── building ─────────────────────────────────────────────────────
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 4, 12, 12)
        root.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(8)
        self._modes = Segmented([("fn", ""), ("polar", ""), ("param", "Parametric"), ("surf", "3D")], "fn")
        for key, latex in (("fn", "y=f(x)"), ("polar", r"r(\theta)")):
            btn = self._modes.buttons[key]
            lay = QHBoxLayout(btn)
            lay.setContentsMargins(12, 0, 12, 0)
            label = MathLabel(latex, 12)
            lay.addWidget(label)
            btn.setMinimumWidth(label.sizeHint().width() + 24)
            btn.math_label = label  # type: ignore[attr-defined]
        surf = self._modes.buttons["surf"]
        surf.setText("3D")
        self._beta = QLabel("BETA", surf)
        self._beta.setObjectName("plotterBeta")
        self._beta.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        surf.setStyleSheet("padding-right: 44px;")
        self._beta.adjustSize()
        self._modes.picked.connect(self._set_mode)
        top.addWidget(self._modes)
        top.addStretch()
        self._settings_btn = IconButton("sliders", "Graph settings", 38)
        self._settings_btn.setCheckable(True)
        self._settings_btn.toggled.connect(self._toggle_drawer)
        top.addWidget(self._settings_btn)
        split = QHBoxLayout()
        split.setSpacing(1)
        self._insert_btn = QPushButton("Insert into page")
        self._insert_btn.setProperty("cta", True)
        self._insert_btn.setProperty("split", "left")
        self._insert_btn.clicked.connect(lambda: self._sheet.set_open(True))
        self._caret_btn = QPushButton()
        self._caret_btn.setProperty("cta", True)
        self._caret_btn.setProperty("split", "right")
        self._caret_btn.setToolTip("More ways to export")
        self._caret_btn.setFixedWidth(34)
        self._caret_btn.clicked.connect(self._open_export_menu)
        caret = IconButton("caret", "", 30, self._caret_btn)
        caret.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        caret.move(2, 2)
        self._caret_icon = caret
        split.addWidget(self._insert_btn)
        split.addWidget(self._caret_btn)
        top.addLayout(split)
        root.addLayout(top)

        body = QHBoxLayout()
        body.setSpacing(12)
        body.addWidget(self._build_rail())
        self._card = QWidget()
        self._card.setObjectName("plotterCard")
        card_lay = QVBoxLayout(self._card)
        card_lay.setContentsMargins(8, 8, 8, 8)
        self._view = PlotView()
        self._view.hover_changed.connect(self._on_hover)
        self._view.points_changed.connect(lambda: self._kp_timer.start())
        self._view.view_changed.connect(self._on_view_changed)
        self._view.curve_clicked.connect(self._focus_uid)
        card_lay.addWidget(self._view)
        body.addWidget(self._card, 1)
        root.addLayout(body, 1)

        self._readout = ReadOut(self._card)
        self._nav = Island(self._card, radius=13, pad=4)
        nav = QVBoxLayout(self._nav)
        nav.setContentsMargins(8, 8, 8, 8)
        nav.setSpacing(2)
        self._nav_buttons = []
        for kind, tip, act in (
            ("plus", "Zoom in", lambda: self._view.zoom_by(1 / 1.45)),
            ("minus", "Zoom out", lambda: self._view.zoom_by(1.45)),
            ("fit", "Fit the curves (F)", self._view.fit),
            ("home", "Home view (0)", self._view.go_home),
        ):
            b = IconButton(kind, tip, 34)
            b.clicked.connect(act)
            nav.addWidget(b)
            self._nav_buttons.append(b)
        self._square_btn = IconButton("square", "Same scale on both axes", 34)
        self._square_btn.setCheckable(True)
        self._square_btn.setChecked(True)
        self._square_btn.toggled.connect(self._view.set_square)
        nav.addWidget(self._square_btn)
        self._nav_buttons.append(self._square_btn)
        self._nav.adjustSize()
        self._drawer = Drawer(self._card)
        self._build_drawer()
        self._card.installEventFilter(self)
        self._sheet = InsertSheet(self, self._render_for)
        self._sheet.insert.connect(self._insert)

    def _build_rail(self) -> QWidget:
        self._rail = Island(radius=14)
        self._rail.setFixedWidth(330)
        outer = QVBoxLayout(self._rail)
        outer.setContentsMargins(4, 6, 4, 6)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setObjectName("plotterScroll")
        scroll.viewport().setAutoFillBackground(False)
        attach_smooth_scrolling(scroll)
        content = QWidget()
        content.setObjectName("plotterRailContent")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(16)

        self._data_holder = QWidget()
        data = QVBoxLayout(self._data_holder)
        data.setContentsMargins(0, 0, 0, 0)
        data.setSpacing(6)
        data.addWidget(self._section("From the table"))
        self._data_box = QVBoxLayout()
        self._data_box.setSpacing(6)
        data.addLayout(self._data_box)
        self._data_holder.hide()
        lay.addWidget(self._data_holder)

        head = QHBoxLayout()
        head.addWidget(self._section("Expressions"))
        head.addStretch()
        clear = QPushButton("Clear")
        clear.setProperty("link", True)
        clear.clicked.connect(self._clear_rows)
        head.addWidget(clear)
        exprs = QVBoxLayout()
        exprs.setSpacing(6)
        exprs.addLayout(head)
        self._rows_box = QVBoxLayout()
        self._rows_box.setSpacing(6)
        exprs.addLayout(self._rows_box)
        self._add_btn = QPushButton("+  Add expression")
        self._add_btn.setProperty("add", True)
        self._add_btn.clicked.connect(lambda: self._add_row(focus=True))
        exprs.addWidget(self._add_btn)
        lay.addLayout(exprs)

        self._params_box_holder = QWidget()
        params = QVBoxLayout(self._params_box_holder)
        params.setContentsMargins(0, 0, 0, 0)
        params.setSpacing(6)
        params.addWidget(self._section("Sliders"))
        self._params_box = QVBoxLayout()
        self._params_box.setSpacing(6)
        params.addLayout(self._params_box)
        lay.addWidget(self._params_box_holder)

        self._kp_holder = QWidget()
        kp = QVBoxLayout(self._kp_holder)
        kp.setContentsMargins(0, 0, 0, 0)
        kp.setSpacing(4)
        kp.addWidget(self._section("Key points"))
        self._kp_box = QVBoxLayout()
        self._kp_box.setSpacing(2)
        kp.addLayout(self._kp_box)
        lay.addWidget(self._kp_holder)
        lay.addStretch()
        scroll.setWidget(content)
        outer.addWidget(scroll)
        return self._rail

    def _section(self, text: str) -> QLabel:
        label = QLabel(text.upper())
        label.setObjectName("plotterSection")
        return label

    def _build_drawer(self) -> None:
        lay = QVBoxLayout(self._drawer)
        lay.setContentsMargins(22, 20, 22, 20)
        lay.setSpacing(10)
        head = QHBoxLayout()
        title = QLabel("Graph settings")
        title.setObjectName("plotterSheetTitle")
        head.addWidget(title)
        head.addStretch()
        close = IconButton("close", "Close", 28)
        close.clicked.connect(lambda: self._settings_btn.setChecked(False))
        head.addWidget(close)
        self._drawer_icons = [close]
        lay.addLayout(head)

        lay.addWidget(self._section("Window"))
        self._win_edits = []
        self._drawer_labels: list[MathLabel] = []
        for axis in ("x", "y"):
            row = QHBoxLayout()
            label = MathLabel(axis, 12)
            self._drawer_labels.append(label)
            row.addWidget(label)
            for _ in range(2):
                e = QLineEdit()
                e.setObjectName("plotterNum")
                e.editingFinished.connect(self._window_typed)
                self._win_edits.append(e)
            row.addWidget(self._win_edits[-2], 1)
            row.addWidget(QLabel("to"))
            row.addWidget(self._win_edits[-1], 1)
            lay.addLayout(row)
        self._trange_row = QWidget()
        trow = QHBoxLayout(self._trange_row)
        trow.setContentsMargins(0, 0, 0, 0)
        self._t_label = MathLabel("t", 12)
        self._drawer_labels.append(self._t_label)
        trow.addWidget(self._t_label)
        self._t_edits = [QLineEdit("0"), QLineEdit("6.2832")]
        for e in self._t_edits:
            e.setObjectName("plotterNum")
            e.editingFinished.connect(self._t_typed)
        trow.addWidget(self._t_edits[0], 1)
        trow.addWidget(QLabel("to"))
        trow.addWidget(self._t_edits[1], 1)
        lay.addWidget(self._trange_row)

        lay.addWidget(self._section("Grid"))
        self._grid_seg = Segmented([("fine", "Fine"), ("major", "Major"), ("off", "Off")], "fine")
        self._grid_seg.picked.connect(lambda v: self._set_setting("grid", v))
        lay.addWidget(self._grid_seg)
        lay.addWidget(self._section("x-axis labels"))
        self._ticks_seg = Segmented([("dec", "Decimal"), ("pi", "Multiples of π")], "dec")
        self._ticks_seg.picked.connect(lambda v: self._set_setting("pi_ticks", v == "pi"))
        lay.addWidget(self._ticks_seg)
        lay.addWidget(self._section("Mark on the curves"))
        self._switches: list[Switch] = []
        for key, text in (("roots", "Roots"), ("extrema", "Maxima and minima"), ("intersections", "Intersections")):
            lay.addLayout(self._switch_row(text, getattr(self._view.settings, key), lambda on, k=key: self._set_setting(k, on)))
        lay.addWidget(self._section("Plot"))
        lay.addLayout(self._switch_row("Axis names", True, lambda on: self._set_setting("axis_names", on)))
        lay.addLayout(self._switch_row("Trace the pointer", True, lambda on: self._set_setting("trace", on)))
        lay.addLayout(self._switch_row("3D surfaces (beta)", self._exp_3d, self._set_experimental_3d, keep="exp3d"))
        lay.addStretch()
        self._segs = [self._modes, self._grid_seg, self._ticks_seg]

    def _switch_row(self, text: str, on: bool, slot, keep: str = "") -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(QLabel(text))
        row.addStretch()
        sw = Switch()
        sw.setChecked(on)
        sw.toggled.connect(slot)
        row.addWidget(sw)
        self._switches.append(sw)
        if keep:
            setattr(self, f"_sw_{keep}", sw)
        return row

    # ── rows ─────────────────────────────────────────────────────────
    def _load_rows(self, animate: bool = True) -> None:
        for row in self._rows:
            row.setParent(None)
            row.deleteLater()
        self._rows.clear()
        for i, spec in enumerate(self._specs[self._mode]):
            self._add_row(spec, delay=i * 45, animate=animate)
        self._focus = self._rows[0].uid if self._rows else None
        for row in self._rows:
            row.set_focused(row.uid == self._focus)
        lhs_rows = self._mode != "param"
        for row in self._rows:
            row.lhs.setVisible(lhs_rows)
        self._trange_row.setVisible(self._mode in ("polar", "param"))
        self._t_label.set_latex(r"\theta" if self._mode == "polar" else "t")
        self._push_curves()

    def _add_row(
        self, spec: dict | None = None, *, focus: bool = False, delay: int = 0, animate: bool = True
    ) -> ExpressionRow | None:
        if len(self._rows) >= _MAX_ROWS:
            return None
        if spec is None:
            used = {r.ci for r in self._rows}
            spec = dict(latex="", ci=next((i for i in range(6) if i not in used), len(self._rows) % 6))
        self._uid += 1
        row = ExpressionRow(self._uid, self._mode, spec)
        row.lhs.setVisible(self._mode != "param")
        row.changed.connect(self._on_row_changed)
        row.focused.connect(lambda r: self._focus_uid(r.uid))
        row.removed.connect(self._remove_row)
        row.submitted.connect(self._next_row)
        row.leave.connect(self._leave_row)
        row.set_theme(self._theme, self._colors)
        self._rows.append(row)
        self._rows_box.addWidget(row)
        if animate:
            _fade_in(row, delay)
        self._add_btn.setVisible(len(self._rows) < _MAX_ROWS)
        if focus:
            row.field.setFocus()
        self._push_curves()
        return row

    def _remove_row(self, row: ExpressionRow) -> None:
        self._rows.remove(row)
        row.setParent(None)
        row.deleteLater()
        if not self._rows:
            self._add_row(focus=True)
        if self._focus == row.uid:
            self._focus_uid(self._rows[0].uid)
        self._add_btn.setVisible(len(self._rows) < _MAX_ROWS)
        self._push_curves()

    def _clear_rows(self) -> None:
        self._specs[self._mode] = [dict(latex="", ci=0)]
        self._load_rows()
        self._rows[0].field.setFocus()

    def _next_row(self, row: ExpressionRow) -> None:
        i = self._rows.index(row)
        if i + 1 < len(self._rows):
            self._rows[i + 1].field.setFocus()
        else:
            self._add_row(focus=True)

    def _leave_row(self, row: ExpressionRow, step: int) -> None:
        i = self._rows.index(row) + step
        if 0 <= i < len(self._rows):
            self._rows[i].field.setFocus()

    def _focus_uid(self, uid: int) -> None:
        self._focus = uid
        for row in self._rows:
            row.set_focused(row.uid == uid)
        self._view.set_focus_curve(uid)
        self._refresh_key_points()

    def _on_row_changed(self, _row: ExpressionRow) -> None:
        self._push_curves()

    def _push_curves(self) -> None:
        self._specs[self._mode] = [r.spec() for r in self._rows]
        curves = [
            Curve(r.uid, r.compiled, r.color(), r.field.row(), r.line_width, r.style, r.swatch.isChecked(), r.deriv)
            for r in self._rows
        ]
        self._sync_params()
        self._view.set_focus_curve(self._focus)
        self._view.set_curves(curves)

    # ── table data ───────────────────────────────────────────────────
    def show_table_data(self, data: TableData) -> None:
        """Plot a table's columns as points, in place of any table before."""
        if self._mode != "fn":
            self._set_mode("fn")
        for card in self._data_cards:
            card.setParent(None)
            card.deleteLater()
        self._data_cards.clear()
        used = {r.ci for r in self._rows if not r.field.row().is_empty()}
        free = [i for i in range(6) if i not in used] or list(range(6))
        for i, series in enumerate(data.series):
            card = DataCard(-(i + 1), series.name, data.x_name, series.xs, series.ys,
                            free[i % len(free)])
            card.changed.connect(lambda _c: self._push_data())
            card.removed.connect(self._remove_data)
            card.fit_requested.connect(self._fit_line)
            card.set_theme(self._theme, self._colors)
            self._data_box.addWidget(card)
            self._data_cards.append(card)
            _fade_in(card, i * 45)
        self._data_holder.setVisible(bool(self._data_cards))
        self._square_btn.setChecked(False)
        self._push_data()
        self._view.fit()

    def _push_data(self) -> None:
        self._view.set_datasets([card.dataset() for card in self._data_cards])

    def _remove_data(self, card: DataCard) -> None:
        self._data_cards.remove(card)
        card.setParent(None)
        card.deleteLater()
        self._data_holder.setVisible(bool(self._data_cards))
        self._push_data()

    def _fit_line(self, card: DataCard) -> None:
        found = best_fit(card.xs, card.ys)
        if found is None:
            return
        slope, intercept, r2 = found
        blank = [r for r in self._rows if r.field.row().is_empty()]
        row = self._add_row(dict(latex=fit_latex(slope, intercept), ci=card.ci, style="dash"))
        if row is None:
            return
        for old in blank:
            self._remove_row(old)
        card.set_fitted(r2)
        self._focus_uid(row.uid)

    # ── sliders ──────────────────────────────────────────────────────
    def _sync_params(self) -> None:
        wanted: list[str] = []
        for r in self._rows:
            if r.swatch.isChecked() and r.compiled.ok:
                wanted += [p for p in r.compiled.params if p not in wanted]
        wanted.sort()
        for name in wanted:
            self._params.setdefault(name, dict(v=1.0, lo=-5.0, hi=5.0, play=False))
        for name in list(self._param_rows):
            if name not in wanted:
                row = self._param_rows.pop(name)
                self._params[name]["play"] = False
                row.setParent(None)
                row.deleteLater()
        for i, name in enumerate(wanted):
            if name not in self._param_rows:
                row = ParamRow(name, self._params[name])
                row.value_changed.connect(lambda *_: self._view.set_params(self._values()))
                row.play_toggled.connect(lambda *_: self._player.kick())
                row.set_theme(self._theme)
                self._param_rows[name] = row
                _fade_in(row, 0)
            self._params_box.insertWidget(i, self._param_rows[name])
        self._params_box_holder.setVisible(bool(wanted))
        self._view.set_params(self._values())

    def _values(self) -> dict[str, float]:
        return {k: s["v"] for k, s in self._params.items()}

    def _play_frame(self, dt: float) -> bool:
        playing = [n for n in self._param_rows if self._params[n].get("play")]
        for name in playing:
            s = self._params[name]
            direction = s.setdefault("dir", 1)
            s["v"] += direction * (s["hi"] - s["lo"]) * _PLAY_SPEED * dt
            if s["v"] >= s["hi"]:
                s["v"], s["dir"] = s["hi"], -1
            elif s["v"] <= s["lo"]:
                s["v"], s["dir"] = s["lo"], 1
            self._param_rows[name].sync()
        if playing:
            self._view.set_params(self._values())
        return bool(playing)

    # ── key points ───────────────────────────────────────────────────
    def _refresh_key_points(self) -> None:
        while self._kp_box.count():
            old = self._kp_box.takeAt(0).widget()
            if old is not None:
                old.hide()
                old.deleteLater()
        row = next((r for r in self._rows if r.uid == self._focus), None)
        self._kp_holder.setVisible(self._mode == "fn" and row is not None and row.compiled.ok)
        if not self._kp_holder.isVisibleTo(self) or row is None:
            return
        x0, x1, y0, y1 = self._view.view()
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        pts = [p for p in self._view.points() if row.uid in (p["uid"], p["uid2"])]
        # Nearest the middle of the view first: what you are looking at.
        pts.sort(key=lambda p: ((p["x"] - cx) / (x1 - x0)) ** 2 + ((p["y"] - cy) / (y1 - y0)) ** 2)
        if not pts:
            self._kp_box.addWidget(self._muted("None in view. Zoom out or pan to find some."))
            return
        for p in pts[:_KEY_POINT_CAP]:
            coords = f"({pm.fmt_value(p['x'], x1 - x0)}, {pm.fmt_value(p['y'], y1 - y0)})"
            btn = _PointButton(p, p["kind"], coords, row.color(), self._view.pinned(p), self._theme)
            btn.clicked.connect(lambda _c=False, pt=p: (self._view.fly_to(pt["x"], pt["y"]), self._view.toggle_pin(pt, force_on=True)))
            self._kp_box.addWidget(btn)
        if len(pts) > _KEY_POINT_CAP:
            self._kp_box.addWidget(self._muted(f"{len(pts) - _KEY_POINT_CAP} more in view"))

    def _muted(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("plotterMuted")
        label.setWordWrap(True)
        return label

    # ── modes ────────────────────────────────────────────────────────
    def _set_mode(self, mode: str) -> None:
        if mode == self._mode:
            return
        self._specs[self._mode] = [r.spec() for r in self._rows]
        for s in self._params.values():
            s["play"] = False
        self._mode = mode
        self._modes.set_current(mode)
        self._view.mode = mode
        self._load_rows()
        self._view.set_mode(mode)
        self._readout.clear()
        for b in self._nav_buttons:
            b.setVisible(mode != "surf" or b.kind in ("plus", "minus", "home"))
        self._nav.adjustSize()
        self._place_overlays()

    def _set_experimental_3d(self, enabled: bool) -> None:
        self._exp_3d = enabled
        set_pref("experimental_3d_plots", enabled)
        self._apply_experimental_3d()

    def set_experimental_3d(self, enabled: bool) -> None:
        """Follow the switch in the settings popup, without writing it back."""
        if enabled == self._exp_3d:
            return
        self._exp_3d = enabled
        with QSignalBlocker(self._sw_exp3d):
            self._sw_exp3d.setChecked(enabled)
        self._apply_experimental_3d()

    def _apply_experimental_3d(self) -> None:
        if not self._exp_3d and self._mode == "surf":
            self._set_mode("fn")
        self._modes.buttons["surf"].setVisible(self._exp_3d)
        QTimer.singleShot(0, self._modes._pill.sync)
        QTimer.singleShot(0, self._place_beta)

    # ── plot overlays ────────────────────────────────────────────────
    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt override)
        if obj is self._card and event.type() == event.Type.Resize:
            self._place_overlays()
        return super().eventFilter(obj, event)

    def _place_beta(self) -> None:
        surf = self._modes.buttons["surf"]
        self._beta.adjustSize()
        self._beta.move(surf.width() - self._beta.width() - 11, (surf.height() - self._beta.height()) // 2)

    def _place_overlays(self) -> None:
        card = self._card
        self._nav.adjustSize()
        self._nav.move(card.width() - self._nav.width() - 14, card.height() - self._nav.height() - 14)
        self._nav.raise_()
        self._readout.move(14, card.height() - self._readout.height() - 14)
        self._drawer.place()
        self._drawer.raise_()

    def resizeEvent(self, e) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(e)
        if self._sheet.isVisible():
            self._sheet.setGeometry(self.rect())

    def _on_hover(self, hov: dict | None) -> None:
        if hov is None:
            self._readout.clear()
            return
        x0, x1, y0, y1 = self._view.view()
        xs, ys = x1 - x0, y1 - y0
        f = pm.fmt_value
        card = next((c for c in self._data_cards if c.uid == hov["uid"]), None)
        if card is not None:
            parts = [(card.x_name, f(hov["x"], xs)), (card.name, f(hov["y"], ys))]
            self._readout.show_values(card.color(), "", parts)
            self._place_overlays()
            return
        row = next((r for r in self._rows if r.uid == hov["uid"]), None)
        if row is None:
            return
        if self._mode == "fn":
            parts = [("x", f(hov["x"], xs)), ("y", f(hov["y"], ys))]
            if row.compiled.deriv is not None:
                import numpy as np

                d = float(row.compiled.deriv(np.array([hov["x"]]), *self._view._args(self._view_curve(row.uid)))[0])
                parts.append(("f′", f(d, ys / xs)))
        elif self._mode == "polar":
            parts = [("θ", f(hov["t"], 1)), ("r", f(math.hypot(hov["x"], hov["y"]), ys)), ("x", f(hov["x"], xs)), ("y", f(hov["y"], ys))]
        else:
            parts = [("t", f(hov["t"], 1)), ("x", f(hov["x"], xs)), ("y", f(hov["y"], ys))]
        self._readout.show_values(row.color(), hov.get("kind", ""), parts)
        self._place_overlays()

    def _view_curve(self, uid: int) -> Curve:
        return next(c for c in self._view.curves if c.uid == uid)

    def _toggle_drawer(self, on: bool) -> None:
        self._drawer.set_open(on)
        self._on_view_changed()

    def _on_view_changed(self) -> None:
        if self._drawer.isVisible():
            for e, v in zip(self._win_edits, self._view.target_view()):
                if not e.hasFocus():
                    e.setText(f"{v:.4g}".replace("-", "−"))

    def _window_typed(self) -> None:
        try:
            v = [float(e.text().replace("−", "-")) for e in self._win_edits]
        except ValueError:
            self._on_view_changed()
            return
        if v[1] > v[0] and v[3] > v[2]:
            self._square_btn.setChecked(False)
            self._view.set_view(v, animate=True)

    def _t_typed(self) -> None:
        try:
            lo, hi = (float(e.text().replace("−", "-").replace("π", "*3.141592653589793")) for e in self._t_edits)
        except ValueError:
            return
        if hi > lo:
            self._view.settings.t_range = (lo, hi)
            self._view.invalidate()

    def _set_setting(self, key: str, value) -> None:
        setattr(self._view.settings, key, value)
        if key == "trace" and not value:
            self._readout.clear()
        self._view.invalidate()

    # ── export ───────────────────────────────────────────────────────
    def _render_for(self, opts: dict, w: int, h: int, scale: float = 1.5):
        view = self._view.export_view(w / h, opts.get("x_range"))
        return self._view.render_image(
            w, h, view, scale=scale, transparent=opts.get("transparent", False),
            grid=self._view.settings.grid if opts.get("grid", True) else "off",
            pins=opts.get("pins", True), legend=opts.get("legend", True),
        )

    def _insert(self, opts: dict) -> None:
        w, h = _EXPORT_SIZES[opts["size"]]
        try:
            image = self._render_for(opts, w, h)
            fd, path = tempfile.mkstemp(suffix=".png", prefix="penultimate_plot_")
            os.close(fd)
            if not image.save(path, "PNG"):
                raise OSError("could not write the image")
            self.insert_image_requested.emit(path)
        except Exception as exc:
            glass_warn(self, "Insert Plot", f"The plot couldn’t be exported:\n{exc}")

    def _open_export_menu(self) -> None:
        menu = GlassMenu(self)
        menu.addAction("Copy image", self._copy_image)
        menu.addAction("Save as PNG…", lambda: self._save("png"))
        menu.addAction("Save as SVG…", lambda: self._save("svg"))
        popup_below(menu, self._insert_btn)

    def _copy_image(self) -> None:
        image = self._render_for(dict(self._sheet.opts, x_range=None), *_EXPORT_SIZES["wide"])
        QApplication.clipboard().setImage(image)

    def _save(self, kind: str) -> None:
        filters = {"png": "PNG image (*.png)", "svg": "SVG image (*.svg)"}
        path, _ = QFileDialog.getSaveFileName(self, "Save plot", f"plot.{kind}", filters[kind])
        if not path:
            return
        if not path.lower().endswith("." + kind):
            path += "." + kind
        w, h = _EXPORT_SIZES["wide"]
        opts = dict(self._sheet.opts, x_range=None)
        try:
            if kind == "png":
                if not self._render_for(opts, w, h, scale=2.0).save(path, "PNG"):
                    raise OSError("could not write the file")
                return
            from PySide6.QtSvg import QSvgGenerator

            gen = QSvgGenerator()
            gen.setFileName(path)
            gen.setSize(QSize(w, h))
            gen.setViewBox(QRect(0, 0, w, h))
            gen.setTitle("Plot")
            self._view.paint_into(
                QPainter(gen), w, h, self._view.export_view(w / h), transparent=opts["transparent"],
                grid=self._view.settings.grid if opts["grid"] else "off", pins=opts["pins"], legend=opts["legend"],
            )
        except Exception as exc:
            glass_warn(self, "Save Plot", f"The plot couldn’t be saved:\n{exc}")
            with contextlib.suppress(OSError):
                os.unlink(path)

    # ── theme ────────────────────────────────────────────────────────
    def set_theme(self, theme: Theme) -> None:
        self._theme = t = theme
        self._colors = curve_palette(t)
        self._apply_stylesheet()
        self._rail.set_tint(QColor(t.toolbar), t.dark)
        self._nav.set_tint(t.card_tint(), t.dark)
        self._drawer.set_tint(t.card_tint(235, 240), t.dark)
        self._readout.set_theme(t)
        self._sheet.set_theme(t)
        self._view.set_palette(t.card, t.text, t.muted, t.border, t.dark)
        for seg in self._segs:
            seg.set_theme(t)
        for key in ("fn", "polar"):
            self._modes.buttons[key].math_label.set_color(QColor(t.text))  # type: ignore[attr-defined]
        for label in self._drawer_labels:
            label.set_color(QColor(t.text))
        for b in [*self._nav_buttons, self._settings_btn, *self._drawer_icons]:
            b.set_colors(QColor(t.muted), t.hover_fill, QColor(t.accent))
        ink = QColor(_cta_text(t))
        self._caret_icon.set_colors(ink, QColor(0, 0, 0, 0), ink)
        for sw in self._switches:
            sw.set_colors(QColor(t.control_border), QColor(t.accent), QColor("white"))
        for row in self._rows:
            row.set_theme(t, self._colors)
        for card in self._data_cards:
            card.set_theme(t, self._colors)
        self._push_data()
        for prow in self._param_rows.values():
            prow.set_theme(t)
        self._push_curves()
        self._apply_experimental_3d()
        self._refresh_key_points()

    def _apply_stylesheet(self) -> None:
        t = self._theme
        r = css_radius
        cta_text = _cta_text(t)
        accent_hover = QColor(t.accent).darker(112).name()
        self.setStyleSheet(f"""
            QWidget {{ color: {t.text}; font-family: {font_stack_css(SANS)}; font-size: 13px; }}
            #plotterRoot {{ background: {t.window}; }}
            #plotterCard {{ background: {t.card}; border: 1px solid {t.border}; border-radius: {r(16)}px; }}
            #plotterScroll, #plotterRailContent {{ background: transparent; }}
            QScrollBar:vertical {{ background: transparent; width: 8px; margin: 3px 2px; }}
            QScrollBar::handle:vertical {{ background: {t.control_border}; border-radius: {r(4)}px; min-height: 20px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; border: none; }}
            QLabel {{ background: transparent; }}
            #plotterSection {{ color: {t.muted}; font-size: 11px; font-weight: 600; letter-spacing: 1px; }}
            #plotterCaption, #plotterMuted {{ color: {t.muted}; font-size: 12px; }}
            #plotterFaint {{ color: {t.faint}; font-size: 12px; }}
            #plotterAccent {{ color: {t.accent}; font-size: 12px; }}
            #plotterValue {{ font-size: 12.5px; }}
            #plotterError {{ color: {_error_color(t).name()}; font-size: 12px; padding-left: 28px; }}
            #plotterSheetTitle {{ font-size: 16px; font-weight: 600; }}
            #plotterBeta {{ color: {t.accent}; font-size: 9px; font-weight: 700; letter-spacing: 1px; }}
            #plotterPreview {{ background: {t.chip}; border: 1px solid {t.border}; border-radius: {r(12)}px; }}
            QPushButton[seg="true"] {{
                background: transparent; border: none; color: {t.muted};
                padding: 5px 12px; border-radius: {r(8)}px; font-size: 12.5px;
            }}
            QPushButton[seg="true"]:hover {{ color: {t.text}; }}
            QPushButton[seg="true"]:checked {{ color: {t.text}; font-weight: 600; }}
            QPushButton[cta="true"] {{
                background: {t.accent}; border: none; color: {cta_text};
                padding: 0 16px; min-height: 36px; border-radius: {r(11)}px; font-weight: 600;
            }}
            QPushButton[cta="true"]:hover {{ background: {accent_hover}; }}
            QPushButton[split="left"] {{ border-top-right-radius: 0; border-bottom-right-radius: 0; }}
            QPushButton[split="right"] {{ border-top-left-radius: 0; border-bottom-left-radius: 0; padding: 0; }}
            QPushButton[ghost="true"] {{
                background: {t.chip}; border: 1px solid {t.border}; color: {t.text};
                padding: 0 14px; min-height: 34px; border-radius: {r(10)}px;
            }}
            QPushButton[ghost="true"]:hover {{ background: {t.hover}; }}
            QPushButton[link="true"] {{
                background: transparent; border: none; color: {t.muted}; padding: 2px 6px; border-radius: {r(6)}px;
            }}
            QPushButton[link="true"]:hover {{ background: {t.hover}; color: {t.text}; }}
            QPushButton[add="true"] {{
                background: transparent; border: 1px dashed {t.control_border}; color: {t.muted};
                padding: 8px; border-radius: {r(11)}px;
            }}
            QPushButton[add="true"]:hover {{ background: {t.hover}; color: {t.text}; border-style: solid; }}
            QPushButton[keypoint="true"] {{ background: transparent; border: none; border-radius: {r(9)}px; text-align: left; }}
            QPushButton[keypoint="true"]:hover {{ background: {t.hover}; }}
            QLineEdit#plotterNum {{
                background: {t.field}; border: 1px solid {t.border}; border-radius: {r(7)}px;
                padding: 3px 6px; font-size: 12.5px; color: {t.text};
            }}
            QLineEdit#plotterNum:focus {{ border-color: {t.accent}; }}
        """)

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self._player.stop()
        super().closeEvent(event)
