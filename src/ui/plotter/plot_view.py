"""The plot itself, painted with QPainter.

Matplotlib took 26 ms just to draw empty axes, so nothing on the plot could
move at frame rate; here a whole frame costs a few milliseconds, which is what
lets sliders play, the view glide (four springs, one per edge) and labels
follow the pointer. The same painting code renders the exported image, so an
inserted plot looks like the one on screen.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QWidget

from ...core import plot_math as pm
from ...core.math_layout import layout_formula, paint_box
from ...core.math_model import Row
from ...core.spring import Spring, SpringTicker

TAU = 2.0 * math.pi
_HOME_HALF = {"fn": 7.5, "polar": 3.6, "param": 3.6, "surf": 3.6}
_CATCH_CURVE_PX = 22.0
_HOLD_CURVE_PX = 56.0
_HOLD_BIAS_PX = 10.0
_CATCH_POINT_PX = 11.0
_POINT_CAP = 160  # dots on the plot; the rail lists far fewer
_PIN_POP_S = 0.45
_TICK_PX = 96.0  # roughly one labelled tick per this many pixels


@dataclass
class Curve:
    uid: int
    compiled: pm.Compiled
    color: QColor
    row: Row
    width: float = 2.5
    style: str = "solid"  # solid | dash | dot
    visible: bool = True
    deriv: bool = False


@dataclass
class DataSet:
    """Points read off a table: dots joined in the table's order."""

    uid: int  # negative, so it never meets a curve's
    name: str
    xs: np.ndarray
    ys: np.ndarray
    color: QColor
    visible: bool = True


@dataclass
class PlotSettings:
    grid: str = "fine"  # fine | major | off
    pi_ticks: bool = False
    roots: bool = True
    extrema: bool = True
    intersections: bool = True
    axis_names: bool = True
    trace: bool = True
    t_range: tuple[float, float] = (0.0, TAU)


@dataclass
class _Palette:
    paper: QColor
    text: QColor
    muted: QColor
    border: QColor
    minor: QColor
    major: QColor
    axis: QColor


def _alpha(c: str | QColor, a: float) -> QColor:
    q = QColor(c)
    q.setAlphaF(a)
    return q


def _pop(t: float) -> float:
    """Under-damped settle, for a label popping in."""
    return 1.0 if t >= 1.0 else 1.0 - math.exp(-7.0 * t) * math.cos(9.0 * t)


def _nearest_on(xs: np.ndarray, ys: np.ndarray, x: float, y: float) -> tuple[float, int, float] | None:
    """Distance from (x, y) to a screen polyline, the nearest segment, and how
    far along it (0–1). Measured square to the line, so a steep stretch is as
    easy to catch as a flat one."""
    if xs.size < 2:
        return None
    ax, ay = xs[:-1], ys[:-1]
    dx, dy = xs[1:] - ax, ys[1:] - ay
    length = dx * dx + dy * dy
    with np.errstate(invalid="ignore"):
        t = np.clip(((x - ax) * dx + (y - ay) * dy) / np.where(length > 0, length, 1.0), 0.0, 1.0)
        d = np.hypot(ax + t * dx - x, ay + t * dy - y)
    if not np.isfinite(d).any():
        return None
    i = int(np.nanargmin(d))
    return float(d[i]), i, float(t[i])


class PlotView(QWidget):
    hover_changed = Signal(object)  # dict | None
    points_changed = Signal()
    view_changed = Signal()
    curve_clicked = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.mode = "fn"
        self.curves: list[Curve] = []
        self.datasets: list[DataSet] = []
        self.params: dict[str, float] = {}
        self.settings = PlotSettings()
        self.focus_uid: int | None = None
        self.square = True
        self._pal = _Palette(*(QColor(c) for c in ("#faf9f5", "#3d3929", "#83827d", "#dad9d4")),
                             QColor(0, 0, 0, 14), QColor(0, 0, 0, 32), QColor(0, 0, 0, 140))
        self._edges = [Spring(v, 0.42, 1.0) for v in (-7.5, 7.5, -4.0, 4.0)]
        self._ticker = SpringTicker(self._frame, self)
        self._homed = False
        self._samples: dict[int, tuple] = {}
        self._points: list[dict] = []
        self._dirty = True
        self._hover: dict | None = None
        self._pins: list[dict] = []
        self._press: QPointF | None = None
        self._last: QPointF | None = None
        self._moved = 0.0
        self.yaw, self.pitch, self.zoom3 = -0.75, 0.5, 1.0
        self._label_font = QFont(self.font())
        self._label_font.setPointSizeF(8.6)
        self._name_font = QFont(self.font())
        self._name_font.setPointSizeF(11.5)
        self._name_font.setItalic(True)

    # ── state from the window ────────────────────────────────────────
    def set_palette(self, paper: str, text: str, muted: str, border: str, dark: bool) -> None:
        ink = QColor(text)
        self._pal = _Palette(
            QColor(paper), ink, QColor(muted), QColor(border),
            _alpha(ink, 0.05 if dark else 0.06), _alpha(ink, 0.11 if dark else 0.13), _alpha(ink, 0.5 if dark else 0.55),
        )
        self.update()

    def set_curves(self, curves: list[Curve]) -> None:
        self.curves = curves
        self._pins = [p for p in self._pins
                      if any(c.uid == p["uid"] and c.visible for c in [*curves, *self.datasets])]
        self.invalidate()

    def set_datasets(self, datasets: list[DataSet]) -> None:
        self.datasets = datasets
        self._set_hover(None)
        self.update()

    def _live_data(self) -> list[DataSet]:
        return [d for d in self.datasets if d.visible] if self.mode == "fn" else []

    def set_params(self, params: dict[str, float]) -> None:
        self.params = dict(params)
        self.invalidate()

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self._pins.clear()
        self._set_hover(None)
        self.go_home()

    def set_focus_curve(self, uid: int | None) -> None:
        self.focus_uid = uid
        self.update()

    def invalidate(self) -> None:
        self._dirty = True
        self.update()

    def points(self) -> list[dict]:
        self._ensure_samples()
        return self._points

    def pinned(self, point: dict) -> bool:
        return any(self._same(p, point) for p in self._pins)

    # ── the view ─────────────────────────────────────────────────────
    def view(self) -> tuple[float, float, float, float]:
        return tuple(s.value for s in self._edges)  # type: ignore[return-value]

    def target_view(self) -> tuple[float, float, float, float]:
        return tuple(s.target for s in self._edges)  # type: ignore[return-value]

    def set_view(self, v, *, animate: bool = False) -> None:
        x0, x1, y0, y1 = (float(a) for a in v)
        if not (x1 > x0 and y1 > y0) or not all(map(math.isfinite, (x0, x1, y0, y1))):
            return
        for spring, value in zip(self._edges, (x0, x1, y0, y1)):
            if animate:
                spring.target = value
            else:
                spring.snap(value)
        if animate:
            self._ticker.kick()
        self.invalidate()
        self.view_changed.emit()

    def _squared(self, v, keep: str = "x"):
        x0, x1, y0, y1 = v
        w, h = max(1, self.width()), max(1, self.height())
        if keep == "x":
            cy, half = (y0 + y1) / 2, (x1 - x0) / 2 * h / w
            return x0, x1, cy - half, cy + half
        cx, half = (x0 + x1) / 2, (y1 - y0) / 2 * w / h
        return cx - half, cx + half, y0, y1

    def home_view(self):
        half = _HOME_HALF[self.mode]
        lift = 0.5 if self.mode == "fn" else 0.0
        return self._squared((-half, half, lift - 1, lift + 1))

    def go_home(self) -> None:
        if self.mode == "surf":
            self.yaw, self.pitch, self.zoom3 = -0.75, 0.5, 1.0
            self.update()
            return
        self.set_view(self.home_view(), animate=self._homed)
        self._homed = True

    def zoom_by(self, factor: float, about: tuple[float, float] | None = None, *, animate: bool = True) -> None:
        if self.mode == "surf":
            self.zoom3 = min(4.0, max(0.3, self.zoom3 / factor))
            self.update()
            return
        x0, x1, y0, y1 = self.target_view() if animate else self.view()
        cx, cy = about if about is not None else ((x0 + x1) / 2, (y0 + y1) / 2)
        self.set_view((cx + (x0 - cx) * factor, cx + (x1 - cx) * factor,
                       cy + (y0 - cy) * factor, cy + (y1 - cy) * factor), animate=animate)

    def pan_px(self, dx: float, dy: float, *, animate: bool = False) -> None:
        x0, x1, y0, y1 = self.target_view() if animate else self.view()
        ux, uy = (x1 - x0) / max(1, self.width()), (y1 - y0) / max(1, self.height())
        self.set_view((x0 - dx * ux, x1 - dx * ux, y0 + dy * uy, y1 + dy * uy), animate=animate)

    def fly_to(self, x: float, y: float) -> None:
        x0, x1, y0, y1 = self.target_view()
        hx, hy = (x1 - x0) / 2, (y1 - y0) / 2
        self.set_view((x - hx, x + hx, y - hy, y + hy), animate=True)

    def set_square(self, on: bool) -> None:
        self.square = on
        if on and self.mode != "surf":
            self.set_view(self._squared(self.target_view()), animate=True)

    def fit(self) -> None:
        if self.mode == "surf":
            self.zoom3 = 1.0
            self.update()
            return
        data = self._live_data()
        if data:
            self._fit_data(data)
            return
        self._ensure_samples()
        ys, xs = [], []
        for s in self._samples.values():
            xs.append(s[0])
            ys.append(s[1])
        if not ys:
            return
        yb = pm.robust_bounds(np.concatenate(ys))
        if yb is None:
            return
        x0, x1, _, _ = self.target_view()
        pad = (yb[1] - yb[0]) * 0.14
        if self.mode == "fn":
            self.square = False
            self.set_view((x0, x1, yb[0] - pad, yb[1] + pad), animate=True)
            return
        xb = pm.robust_bounds(np.concatenate(xs))
        if xb is None:
            return
        padx = (xb[1] - xb[0]) * 0.14
        v = (xb[0] - padx, xb[1] + padx, yb[0] - pad, yb[1] + pad)
        w, h = max(1, self.width()), max(1, self.height())
        keep = "x" if (v[1] - v[0]) / w >= (v[3] - v[2]) / h else "y"
        self.set_view(self._squared(v, keep), animate=True)

    def _fit_data(self, data: list[DataSet]) -> None:
        """Frame the table's points: their spread sets both axes, whatever the
        curves are doing elsewhere."""
        xs = np.concatenate([d.xs for d in data])
        ys = np.concatenate([d.ys for d in data])
        bounds = []
        for values in (xs, ys):
            lo, hi = float(values.min()), float(values.max())
            span = hi - lo or max(1.0, abs(hi))
            bounds += [lo - span * 0.12, hi + span * 0.12]
        self.square = False
        self.set_view(tuple(bounds), animate=True)

    def _frame(self, dt: float) -> bool:
        busy = False
        for spring in self._edges:
            spring.step(dt)
            span = abs(spring.target) * 1e-6 + 1e-9 + (self._edges[1].target - self._edges[0].target) * 2e-4
            if spring.at_rest(span):
                spring.snap(spring.target)
            else:
                busy = True
        now = time.monotonic()
        if any(now - p["t0"] < _PIN_POP_S for p in self._pins):
            busy = True
        self.invalidate()
        if busy:
            self.view_changed.emit()
        return busy

    # ── sampling & key points ────────────────────────────────────────
    def _args(self, c: Curve) -> list[float]:
        return [self.params.get(p, 1.0) for p in c.compiled.params]

    def _ensure_samples(self) -> None:
        if not self._dirty:
            return
        self._dirty = False
        self._samples, self._points = self.sample(self.view(), max(self.width(), 200))
        self.points_changed.emit()

    def sample(self, v, width_px: int) -> tuple[dict[int, tuple], list[dict]]:
        x0, x1, y0, y1 = v
        out: dict[int, tuple] = {}
        live = [c for c in self.curves if c.visible and c.compiled.ok]
        if self.mode == "surf":
            return out, []
        if self.mode == "fn":
            xs = np.linspace(x0, x1, int(width_px) + 1)
            jump = (y1 - y0) * 1.5
            drawn: dict[int, tuple] = {}
            for c in live:
                args = self._args(c)
                f = lambda a, c=c, args=args: c.compiled.funcs[0](a, *args)  # noqa: E731
                raw = f(xs)
                out[c.uid] = (xs, pm.break_discontinuities(raw, jump), None)
                # Analysis keeps the shared grid (intersections pair samples by
                # index); only the drawn curve gets the extra samples.
                fine_x, fine_y = pm.refine_edges(f, xs, raw)
                dys = None
                if c.deriv and c.compiled.deriv is not None:
                    dys = pm.break_discontinuities(c.compiled.deriv(fine_x, *args), jump)
                drawn[c.uid] = (fine_x, pm.break_discontinuities(fine_y, jump), dys)
            return drawn, self._find_points(out, live, v)
        t0, t1 = self.settings.t_range
        ts = np.linspace(t0, t1, 1600)
        for c in live:
            if self.mode == "polar":
                r = c.compiled.funcs[0](ts, *self._args(c))
                px, py = r * np.cos(ts), r * np.sin(ts)
            else:
                px = c.compiled.funcs[0](ts, *self._args(c))
                py = c.compiled.funcs[1](ts, *self._args(c))
            out[c.uid] = (px, py, ts)
        return out, []

    def _find_points(self, samples, live: list[Curve], v) -> list[dict]:
        s = self.settings
        found: list[dict] = []
        x0, x1, y0, y1 = v
        for c in live:
            xs, ys, _ = samples[c.uid]
            args = self._args(c)
            f = lambda a, c=c, args=args: c.compiled.funcs[0](np.atleast_1d(a), *args)  # noqa: E731
            if s.roots:
                found += [dict(x=x, y=0.0, kind="Root", uid=c.uid, uid2=None) for x in pm.roots(xs, ys, f)]
            if s.extrema:
                for x, y, kind in pm.local_extrema(xs, ys):
                    exact = f(x)[0]
                    found.append(dict(x=x, y=float(exact) if math.isfinite(exact) else y,
                                      kind="Max" if kind == "max" else "Min", uid=c.uid, uid2=None))
        if s.intersections:
            for i, a in enumerate(live):
                for b in live[i + 1 :]:
                    xs, ya, _ = samples[a.uid]
                    found += [dict(x=x, y=y, kind="Intersection", uid=a.uid, uid2=b.uid)
                              for x, y in pm.intersections(xs, ya, samples[b.uid][1])]
        inside = [p for p in found if x0 <= p["x"] <= x1 and y0 <= p["y"] <= y1]
        return inside[:_POINT_CAP]

    # ── painting ─────────────────────────────────────────────────────
    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        self._ensure_samples()
        p = QPainter(self)
        self.paint_plot(p, self.width(), self.height(), self.view(), self._samples, self._points, live=True)

    def _color(self, uid: int) -> QColor:
        found = (c.color for c in [*self.curves, *self.datasets] if c.uid == uid)
        return next(found, self._pal.muted)

    def paint_plot(self, p: QPainter, w: float, h: float, v, samples, points, *, live: bool = False,  # noqa: C901
                   transparent: bool = False, grid: str | None = None, pins: bool = True,
                   legend: bool = False, dots: bool = True) -> None:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        if not transparent:
            p.fillRect(QRectF(0, 0, w, h), self._pal.paper)
        if self.mode == "surf":
            self._paint_surface(p, w, h)
            return
        x0, x1, y0, y1 = v
        sx = lambda x: (x - x0) / (x1 - x0) * w  # noqa: E731
        sy = lambda y: h - (y - y0) / (y1 - y0) * h  # noqa: E731
        self._paint_grid(p, w, h, v, grid or self.settings.grid, transparent)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for c in self.curves:
            s = samples.get(c.uid)
            if s is None:
                continue
            width = c.width + (0.5 if live and c.uid == self.focus_uid else 0.0)
            pen = QPen(c.color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            if c.style == "dash":
                pen.setDashPattern([3.2, 2.4])
            elif c.style == "dot":
                pen.setDashPattern([0.01, 2.2])
            p.setPen(pen)
            self._stroke(p, sx(s[0]), sy(s[1]), h)
            if self.mode == "fn" and s[2] is not None:
                ghost = QPen(_alpha(c.color, 0.6), max(1.2, width - 1.0), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                ghost.setDashPattern([2.0, 2.0])
                p.setPen(ghost)
                self._stroke(p, sx(s[0]), sy(s[2]), h)
        for d in self._live_data():
            px, py = sx(d.xs), sy(d.ys)
            p.setPen(QPen(_alpha(d.color, 0.55), 1.6, Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            self._stroke(p, px, py, h)
            for x, y in zip(px, py):
                if -10 < x < w + 10 and -10 < y < h + 10:
                    self._dot(p, float(x), float(y), d.color, 3.6)
        p.restore()
        if dots:
            for pt in points:
                on = live and self.focus_uid in (pt["uid"], pt["uid2"])
                p.setPen(QPen(self._color(pt["uid"]) if on else self._pal.muted, 2.0 if on else 1.5))
                p.setBrush(self._pal.paper)
                r = 4.0 if on else 3.2
                p.drawEllipse(QPointF(sx(pt["x"]), sy(pt["y"])), r, r)
        xspan, yspan = x1 - x0, y1 - y0
        if pins:
            now = time.monotonic()
            for pin in self._pins:
                scale = _pop((now - pin["t0"]) / _PIN_POP_S) if live else 1.0
                px, py = sx(pin["x"]), sy(pin["y"])
                if -40 < px < w + 40 and -40 < py < h + 40:
                    self._dot(p, px, py, self._color(pin["uid"]), 4.5)
                    self._label(p, px, py, self._point_text(pin, xspan, yspan), self._color(pin["uid"]), scale, w, h)
        hov = self._hover
        if live and hov is not None and self.settings.trace:
            px, py = sx(hov["x"]), sy(hov["y"])
            color = self._color(hov["uid"])
            guide = QPen(_alpha(color, 0.4), 1.0, Qt.PenStyle.DashLine)
            p.setPen(guide)
            ax, ay = sx(0.0), sy(0.0)
            if 0 <= ay <= h:
                p.drawLine(QPointF(px, py), QPointF(px, ay))
            if 0 <= ax <= w:
                p.drawLine(QPointF(px, py), QPointF(ax, py))
            self._dot(p, px, py, color, 6.0)
            if not any(self._same(pin, hov) for pin in self._pins):
                self._label(p, px, py, self._point_text(hov, xspan, yspan), color, 1.0, w, h)
        if legend:
            self._paint_legend(p)

    def _stroke(self, p: QPainter, px: np.ndarray, py: np.ndarray, h: float) -> None:
        ok = np.isfinite(px) & np.isfinite(py)
        if not ok.any():
            return
        py = np.clip(py, -4 * h, 5 * h)
        # Split at the NaNs a pole or an undefined stretch leaves behind.
        breaks = np.flatnonzero(np.diff(ok.astype(np.int8)) != 0) + 1
        start = 0
        for end in [*breaks.tolist(), len(ok)]:
            if ok[start]:
                if end - start == 1:
                    p.drawPoint(QPointF(px[start], py[start]))
                else:
                    p.drawPolyline(QPolygonF([QPointF(a, b) for a, b in zip(px[start:end], py[start:end])]))
            start = end

    def _dot(self, p: QPainter, x: float, y: float, color: QColor, r: float) -> None:
        p.setPen(QPen(self._pal.paper, 2.5))
        p.setBrush(color)
        p.drawEllipse(QPointF(x, y), r, r)

    def _point_text(self, pt: dict, xspan: float, yspan: float) -> str:
        kind = pt.get("kind") or ""
        coords = f"({pm.fmt_value(pt['x'], xspan)}, {pm.fmt_value(pt['y'], yspan)})"
        return f"{kind}  {coords}" if kind else coords

    def _label(self, p: QPainter, px: float, py: float, text: str, color: QColor, scale: float, w: float, h: float) -> None:
        p.save()
        font = QFont(self._label_font)
        font.setPointSizeF(9.2)
        p.setFont(font)
        fm = QFontMetricsF(font)
        bw, bh = fm.horizontalAdvance(text) + 27, 24.0
        x, y = px + 12, py - 12 - bh
        if x + bw > w - 6:
            x = px - 12 - bw
        if y < 6:
            y = py + 12
        ox, oy = (x + bw if x < px else x), (y + bh if y < py else y)
        p.translate(ox, oy)
        p.scale(scale, scale)
        p.translate(-ox, -oy)
        p.setOpacity(min(1.0, scale * 1.4))
        rect = QRectF(x, y, bw, bh)
        for i, a in enumerate((0.05, 0.035, 0.02)):  # soft shadow without a blur
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, round(255 * a)))
            p.drawRoundedRect(rect.adjusted(-i, 2 - i, i, 3 + i), 8 + i, 8 + i)
        p.setBrush(self._pal.paper)
        p.setPen(QPen(self._pal.border, 1.0))
        p.drawRoundedRect(rect, 8, 8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(QPointF(x + 11, y + bh / 2), 3.5, 3.5)
        p.setPen(self._pal.text)
        p.drawText(QRectF(x + 20, y, bw - 20, bh), Qt.AlignmentFlag.AlignVCenter, text)
        p.restore()

    def _paint_grid(self, p: QPainter, w: float, h: float, v, grid: str, transparent: bool) -> None:  # noqa: C901
        x0, x1, y0, y1 = v
        sx = lambda x: (x - x0) / (x1 - x0) * w  # noqa: E731
        sy = lambda y: h - (y - y0) / (y1 - y0) * h  # noqa: E731
        use_pi = self.settings.pi_ticks and self.mode == "fn"
        steps = []
        for span, px, pi in ((x1 - x0, w, use_pi), (y1 - y0, h, False)):
            raw = span / max(1.0, px / _TICK_PX)
            if pi:
                step, div = pm.nice_step(raw / math.pi)
                steps.append((step * math.pi, div, True))
            else:
                steps.append((*pm.nice_step(raw), False))
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        if grid != "off":
            for (step, div, _), lo, hi, horizontal in ((steps[0], x0, x1, False), (steps[1], y0, y1, True)):
                minor = step / div
                k0, k1 = math.ceil(lo / minor), math.floor(hi / minor)
                if k1 - k0 > 1200:
                    continue
                for k in range(k0, k1 + 1):
                    major = k % div == 0
                    if not major and grid == "major":
                        continue
                    p.setPen(QPen(self._pal.major if major else self._pal.minor, 1.0))
                    if horizontal:
                        y = round(sy(k * minor)) + 0.5
                        p.drawLine(QPointF(0, y), QPointF(w, y))
                    else:
                        x = round(sx(k * minor)) + 0.5
                        p.drawLine(QPointF(x, 0), QPointF(x, h))
        ax, ay = sx(0.0), sy(0.0)
        p.setPen(QPen(self._pal.axis, 1.25))
        if 0 <= ay <= h:
            p.drawLine(QPointF(0, round(ay) + 0.5), QPointF(w, round(ay) + 0.5))
        if 0 <= ax <= w:
            p.drawLine(QPointF(round(ax) + 0.5, 0), QPointF(round(ax) + 0.5, h))
        p.restore()

        # Labels ride the axes and cling to an edge once an axis leaves view.
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(self._label_font)
        fm = QFontMetricsF(self._label_font)
        halo = QPen(self._pal.paper, 3.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)

        def text_at(s: str, x: float, y: float) -> None:
            path = QPainterPath()
            path.addText(QPointF(x, y), self._label_font, s)
            if not transparent:
                p.strokePath(path, halo)
            p.fillPath(path, self._pal.muted)

        (xs, _, xpi), (ys, _, _) = steps
        base = min(max(ay + 6 + fm.ascent(), 6 + fm.ascent()), h - 6)
        for k in range(math.ceil(x0 / xs), math.floor(x1 / xs) + 1):
            if k == 0:
                continue
            value = k * xs
            label = pm.fmt_pi(value) if xpi else pm.fmt_tick(value, xs)
            tw = fm.horizontalAdvance(label)
            x = sx(value)
            if 14 < x < w - 14:
                text_at(label, x - tw / 2, base)
        left = ax > 40
        for k in range(math.ceil(y0 / ys), math.floor(y1 / ys) + 1):
            if k == 0:
                continue
            value = k * ys
            label = pm.fmt_tick(value, ys)
            tw = fm.horizontalAdvance(label)
            y = sy(value)
            if 12 < y < h - 12:
                x = min(ax - 7, w - 7) - tw if left else 7
                text_at(label, x, y + fm.ascent() / 2 - 1)
        if 0 < ax < w and 0 < ay < h:
            text_at("0", ax - 6 - fm.horizontalAdvance("0"), ay + 6 + fm.ascent())
        if self.settings.axis_names:
            p.setFont(self._name_font)
            nfm = QFontMetricsF(self._name_font)
            names = {"fn": ("x", "y"), "polar": ("x", "y"), "param": ("x", "y")}[self.mode]
            if 20 < ay < h - 4:
                path = QPainterPath()
                path.addText(QPointF(w - 8 - nfm.horizontalAdvance(names[0]), ay - 5), self._name_font, names[0])
                if not transparent:
                    p.strokePath(path, halo)
                p.fillPath(path, self._pal.text)
            if 4 < ax < w - 20:
                path = QPainterPath()
                path.addText(QPointF(ax + 7, 6 + nfm.ascent()), self._name_font, names[1])
                if not transparent:
                    p.strokePath(path, halo)
                p.fillPath(path, self._pal.text)
        p.restore()

    def _paint_legend(self, p: QPainter) -> None:
        rows = [c for c in self.curves if c.visible and c.compiled.ok]
        data = self._live_data()
        if not rows and not data:
            return
        font = QFont(self.font())
        font.setPointSizeF(11.0)
        lhs = {"fn": "y=", "polar": "r=", "param": "", "surf": "z="}[self.mode]
        from ...core.math_model import from_latex

        boxes = [layout_formula(Row(from_latex(lhs).children + list(c.row.children)), font) for c in rows]
        heights = [max(22.0, b.height + 6) for b in boxes]
        metrics = QFontMetricsF(font)
        width = max([b.width for b in boxes] + [metrics.horizontalAdvance(d.name) for d in data]) + 48
        rect = QRectF(12, 12, width, sum(heights) + 22.0 * len(data) + 10)
        p.save()
        p.setPen(QPen(self._pal.border, 1.0))
        p.setBrush(_alpha(self._pal.paper, 0.94))
        p.drawRoundedRect(rect, 9, 9)
        top = rect.top() + 5
        for c, box, line_h in zip(rows, boxes, heights):
            mid = top + line_h / 2
            top += line_h
            pen = QPen(c.color, 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            if c.style == "dash":
                pen.setDashPattern([2.4, 1.8])
            elif c.style == "dot":
                pen.setDashPattern([0.01, 2.0])
            p.setPen(pen)
            p.drawLine(QPointF(rect.left() + 10, mid), QPointF(rect.left() + 28, mid))
            p.setPen(self._pal.text)
            paint_box(box, p, rect.left() + 36, mid + (box.ascent - box.descent) / 2)
        p.setFont(font)
        for d in data:
            mid = top + 11.0
            top += 22.0
            self._dot(p, rect.left() + 19, mid, d.color, 3.6)
            p.setPen(self._pal.text)
            p.drawText(QPointF(rect.left() + 36, mid + (metrics.ascent() - metrics.descent()) / 2), d.name)
        p.restore()

    def _paint_surface(self, p: QPainter, w: float, h: float) -> None:
        c = next((c for c in self.curves if c.visible and c.compiled.ok), None)
        if c is None:
            return
        n, r = 36, 3.2
        grid = np.linspace(-r, r, n + 1)
        gx, gy = np.meshgrid(grid, grid, indexing="ij")
        z = c.compiled.funcs[0](gx, gy, *self._args(c))
        z = np.where(np.isfinite(z), np.clip(z, -3.0, 3.0), np.nan)
        zmax = float(np.nanmax(np.abs(z))) if np.isfinite(z).any() else 1.0
        zmax = zmax or 1.0
        scale = min(w, h) / 8.2 * self.zoom3
        cy, sy_, cp, sp = math.cos(self.yaw), math.sin(self.yaw), math.cos(self.pitch), math.sin(self.pitch)
        xr = gx * cy - gy * sy_
        yr = gx * sy_ + gy * cy
        zz = np.nan_to_num(z)
        u = w / 2 + xr * scale
        vv = h / 2 + 20 - (zz * cp + yr * sp) * scale
        depth = yr * cp - zz * sp
        high = QColor(c.color)
        # Valleys in the curve's colour turned round the wheel, peaks in its own.
        low = QColor.fromHslF((high.hslHueF() + 0.42) % 1.0, high.hslSaturationF(), high.lightnessF())
        quads = []
        for i in range(n):
            for j in range(n):
                cell = z[i : i + 2, j : j + 2]
                if not np.isfinite(cell).all():
                    continue
                d = depth[i : i + 2, j : j + 2].mean()
                quads.append((d, i, j, float(cell.mean())))
        quads.sort(key=lambda q: -q[0])
        floor = [(-r, -r), (r, -r), (r, r), (-r, r)]
        fz = -zmax - 0.4
        pts = [QPointF(w / 2 + (x * cy - y * sy_) * scale, h / 2 + 20 - (fz * cp + (x * sy_ + y * cy) * sp) * scale) for x, y in floor]
        p.setPen(QPen(self._pal.major, 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolygon(QPolygonF(pts))
        light = np.array([0.4, -0.5, 0.75])
        light /= np.linalg.norm(light)
        edge = QPen(_alpha(self._pal.paper, 0.35), 0.6)
        for _, i, j, zm in quads:
            t = (zm / zmax + 1) / 2
            col = QColor.fromRgbF(
                low.redF() + (high.redF() - low.redF()) * t,
                low.greenF() + (high.greenF() - low.greenF()) * t,
                low.blueF() + (high.blueF() - low.blueF()) * t,
            )
            # Lambert shading from the cell's normal, so the surface reads as one.
            dzdx = (z[i + 1, j] - z[i, j] + z[i + 1, j + 1] - z[i, j + 1]) / 2
            dzdy = (z[i, j + 1] - z[i, j] + z[i + 1, j + 1] - z[i + 1, j]) / 2
            step = grid[1] - grid[0]
            normal = np.array([-dzdx / step, -dzdy / step, 1.0])
            shade = 0.55 + 0.45 * max(0.0, float(normal @ light / np.linalg.norm(normal)))
            col = col.darker(int(100 / shade))
            p.setPen(edge)
            p.setBrush(col)
            p.drawPolygon(QPolygonF([QPointF(u[a, b], vv[a, b]) for a, b in ((i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1))]))

    # ── hover, pins, taps ────────────────────────────────────────────
    @staticmethod
    def _same(a: dict, b: dict) -> bool:
        return a.get("kind") == b.get("kind") and abs(a["x"] - b["x"]) < 1e-9 and abs(a["y"] - b["y"]) < 1e-9

    def _set_hover(self, hover: dict | None) -> None:
        same = (hover is None and self._hover is None) or (
            hover is not None and self._hover is not None and self._same(hover, self._hover) and hover["uid"] == self._hover["uid"]
        )
        self._hover = hover
        if not same:
            self.update()
            self.hover_changed.emit(hover)

    def hover(self) -> dict | None:
        return self._hover

    def _hover_at(self, pos: QPointF) -> None:
        if self.mode == "surf" or not self.settings.trace:
            self._set_hover(None)
            return
        self._ensure_samples()
        x0, x1, y0, y1 = self.view()
        w, h = max(1, self.width()), max(1, self.height())
        sx = lambda x: (x - x0) / (x1 - x0) * w  # noqa: E731
        sy = lambda y: h - (y - y0) / (y1 - y0) * h  # noqa: E731
        held = self._hover["uid"] if self._hover is not None else None
        best = None
        for c in self.curves:
            if not (c.visible and c.compiled.ok) or c.uid not in self._samples:
                continue
            px, py, extra = self._samples[c.uid]
            near = _nearest_on(sx(px), np.clip(sy(py), -4 * h, 5 * h), pos.x(), pos.y())
            if near is None:
                continue
            d, i, t = near
            # A curve already caught is held further out: it follows the hand
            # instead of dropping the moment the pointer drifts off the line.
            reach = _HOLD_CURVE_PX if c.uid == held else _CATCH_CURVE_PX
            score = d - (_HOLD_BIAS_PX if c.uid == held else 0.0)
            if d >= reach or (best is not None and score >= best[0]):
                continue
            x = float(px[i] + t * (px[i + 1] - px[i]))
            if self.mode == "fn":
                y = float(c.compiled.funcs[0](np.array([x]), *self._args(c))[0])
                if not math.isfinite(y):
                    y = float(py[i] + t * (py[i + 1] - py[i]))
                best = (score, dict(x=x, y=y, uid=c.uid, kind=""))
            else:
                y = float(py[i] + t * (py[i + 1] - py[i]))
                best = (score, dict(x=x, y=y, uid=c.uid, kind="", t=float(extra[i] + t * (extra[i + 1] - extra[i]))))
        for d in self._live_data():
            dist = np.hypot(sx(d.xs) - pos.x(), sy(d.ys) - pos.y())
            i = int(np.argmin(dist))
            score = float(dist[i]) - 4.0  # a point beats the line through it
            if dist[i] < _CATCH_CURVE_PX and (best is None or score < best[0]):
                best = (score, dict(x=float(d.xs[i]), y=float(d.ys[i]), uid=d.uid, kind=""))
        if best is None:
            self._set_hover(None)
            return
        hov = best[1]
        near = [pt for pt in self._points if hov["uid"] in (pt["uid"], pt["uid2"])]
        snap = min(near, key=lambda pt: math.hypot(sx(pt["x"]) - sx(hov["x"]), sy(pt["y"]) - sy(hov["y"])), default=None)
        if snap is not None and math.hypot(sx(snap["x"]) - sx(hov["x"]), sy(snap["y"]) - sy(hov["y"])) < _CATCH_POINT_PX:
            hov = dict(snap, uid=hov["uid"], point=snap)
        self._set_hover(hov)

    def toggle_pin(self, point: dict, *, force_on: bool = False) -> None:
        for i, pin in enumerate(self._pins):
            if self._same(pin, point):
                if not force_on:
                    del self._pins[i]
                    self.update()
                    self.points_changed.emit()
                return
        self._pins.append(dict(point, t0=time.monotonic()))
        self._ticker.kick()
        self.points_changed.emit()

    # ── input ────────────────────────────────────────────────────────
    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = self._last = event.position()
            self._moved = 0.0
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        pos = event.position()
        if self._last is not None and event.buttons() & Qt.MouseButton.LeftButton:
            dx, dy = pos.x() - self._last.x(), pos.y() - self._last.y()
            self._last = pos
            self._moved += abs(dx) + abs(dy)
            if self.mode == "surf":
                self.yaw += dx * 0.008
                self.pitch = min(1.45, max(-0.2, self.pitch + dy * 0.006))
                self.update()
            else:
                self.pan_px(dx, dy)
                self._set_hover(None)
            return
        self._hover_at(pos)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if self._press is not None and self._moved < 5 and self.mode != "surf":
            hov = self._hover
            if hov is not None and hov.get("point") is not None:
                self.toggle_pin(hov["point"])
            elif hov is not None:
                self.curve_clicked.emit(hov["uid"])
        self._press = self._last = None
        self.setCursor(Qt.CursorShape.CrossCursor)

    def leaveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self._set_hover(None)
        super().leaveEvent(event)

    def wheelEvent(self, event) -> None:  # noqa: N802 (Qt override)
        pixel = event.pixelDelta()
        ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if not pixel.isNull() and not ctrl and self.mode != "surf":
            # A trackpad scroll pans, the same way it moves the note canvas.
            self.pan_px(pixel.x(), pixel.y())
        else:
            steps = (event.angleDelta().y() or event.angleDelta().x()) / 120.0
            factor = 1.12 ** (-steps)
            self.zoom_by(factor, self._data_at(event.position()), animate=False)
        self._set_hover(None)
        event.accept()

    def _data_at(self, pos: QPointF) -> tuple[float, float]:
        x0, x1, y0, y1 = self.view()
        return (x0 + pos.x() / max(1, self.width()) * (x1 - x0),
                y1 - pos.y() / max(1, self.height()) * (y1 - y0))

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.NativeGesture:
            if event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
                # The gesture's own position is unmapped on some platforms.
                pos = self.mapFromGlobal(event.globalPosition().toPoint())
                self.zoom_by(1.0 / (1.0 + event.value()), self._data_at(QPointF(pos)), animate=False)
            return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        key = event.key()
        step = 0.3 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 0.08
        moves = {Qt.Key.Key_Left: (1, 0), Qt.Key.Key_Right: (-1, 0), Qt.Key.Key_Up: (0, 1), Qt.Key.Key_Down: (0, -1)}
        if key in moves and self.mode != "surf":
            mx, my = moves[key]
            self.pan_px(mx * self.width() * step, my * self.height() * step, animate=True)
        elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom_by(1 / 1.4)
        elif key == Qt.Key.Key_Minus:
            self.zoom_by(1.4)
        elif key == Qt.Key.Key_F:
            self.fit()
        elif key == Qt.Key.Key_0:
            self.go_home()
        else:
            super().keyPressEvent(event)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        old = event.oldSize()
        if not self._homed or old.width() <= 0 or old.height() <= 0:
            self._homed = False
            if self.width() > 0 and self.height() > 0:
                self.go_home()
            return
        # Keep the scale: a resize shows more or less of the plane, never stretches it.
        x0, x1, y0, y1 = self.view()
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        hx = (x1 - x0) / 2 * self.width() / old.width()
        hy = (y1 - y0) / 2 * self.height() / old.height()
        self.set_view((cx - hx, cx + hx, cy - hy, cy + hy))

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt override)
        return QSize(640, 480)

    # ── export ───────────────────────────────────────────────────────
    def export_view(self, aspect: float, x_range: tuple[float, float] | None = None):
        """The current view reshaped to *aspect* at the same units per pixel."""
        x0, x1, y0, y1 = self.target_view()
        if x_range is not None and x_range[1] > x_range[0]:
            x0, x1 = x_range
        ratio = ((y1 - y0) / max(1, self.height())) / ((self.target_view()[1] - self.target_view()[0]) / max(1, self.width()))
        cy = (y0 + y1) / 2
        half = (x1 - x0) / aspect / 2 * ratio
        return x0, x1, cy - half, cy + half

    def render_image(self, w: int, h: int, view, *, scale: float = 2.0, **opts) -> QImage:
        image = QImage(round(w * scale), round(h * scale), QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(scale)
        image.fill(Qt.GlobalColor.transparent)
        self.paint_into(QPainter(image), w, h, view, **opts)
        return image

    def paint_into(self, p: QPainter, w: int, h: int, view, **opts) -> None:
        samples, points = self.sample(view, w)
        opts.setdefault("dots", False)
        self.paint_plot(p, w, h, view, samples, points, **opts)
        p.end()
