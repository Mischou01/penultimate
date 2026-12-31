"""Rendering of a single stroke as a QGraphicsItem.

This is the most performance-critical piece.  Each stroke is drawn as
a filled polygon whose width varies with pressure, giving a natural
"calligraphy" feel.  Smoothing is applied via Catmull-Rom splines.
"""

from __future__ import annotations

import math
import struct
from itertools import accumulate
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QByteArray, QDataStream, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QPixmap,
    QTransform,
)
from PySide6.QtWidgets import QGraphicsItem, QStyle, QStyleOptionGraphicsItem, QWidget

from . import paint_stats
from .canvas_of import as_canvas, canvas_of
from .render_buffer import repaint_cached

if TYPE_CHECKING:
    from ..model.stroke import Stroke


# Centripetal Catmull-Rom (alpha=0.5).  Uniform CR overshoots / forms cusps on
# unevenly-spaced samples — i.e. exactly the variable-speed points handwriting
# produces; the centripetal knot spacing eliminates that, matching Xournal/Rnote.
_CR_ALPHA = 0.5

# Ink stored as pure black or white is the *default* pen colour, which follows
# the theme; anything else is a deliberate pick and is left alone.
_DEFAULT_INK = {"#000000", "#ffffff"}


def is_theme_ink(color: str) -> bool:
    return QColor(color).name().lower() in _DEFAULT_INK


def theme_ink(color: str, dark: bool) -> str:
    """The colour ink stored as *color* actually comes out as under *dark*.

    Anything that has to agree with drawn ink — the pen cursor above all — must
    resolve through here rather than reading the raw pen colour, or it ends up
    promising black while the stroke lands white.
    """
    if is_theme_ink(color):
        return "#ffffff" if dark else "#000000"
    return color


# How strongly a filled shape's inside is tinted: see-through, so writing
# under or inside it stays readable.
FILL_ALPHA = 70


def picked_ink(color: str) -> str:
    """How a deliberately picked *color* is stored, so it stays that colour.

    Pure black and white are reserved for theme ink, so a white chosen on a
    light page would be drawn black. A step off the pure value reads the same
    and is left alone by theme_ink.
    """
    return {"#000000": "#010101", "#ffffff": "#fefefe"}.get(
        QColor(color).name().lower(), color
    )


# This is the hottest arithmetic in the app — every rebuilt stroke runs it once
# per input point, and it dominated page-open time (81%) when it was written
# against QPointF: ~14 QPointF allocations and ~70 binding crossings per point,
# ~30x the cost of the arithmetic itself.  Hence plain floats end to end, with
# QPointF built only for the two control points that actually leave the loop.
# Any edit here must keep tests/test_stroke_bezier_equivalence.py passing — it
# pins the output bit-for-bit against the original QPointF implementation.
def _cr_controls(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    x3: float,
    y3: float,
    t1: float,
    t2: float,
    t3: float,
) -> tuple[float, float, float, float]:
    """Cubic-Bézier control points (b1, b2) for the centripetal CR span p1→p2.

    *t1/t2/t3* are the span's knot times (t0 is 0), i.e. the running sum of the
    ``|Δp|**alpha`` chord lengths — the caller shares those between neighbouring
    spans.  The span is sampled at t=1/3 and 2/3 by the usual three-stage
    Barry-Goldman lerp pyramid; the unique cubic interpolating (p1, c⅓, c⅔, p2)
    at those equally-spaced parameters has the closed-form controls below.

    No zero-denominator guard: every chord length is clamped to >= 1e-9 by the
    caller, so each lerp denominator is a sum of one or two of them.
    """
    dx01, dy01 = x1 - x0, y1 - y0
    dx12, dy12 = x2 - x1, y2 - y1
    dx23, dy23 = x3 - x2, y3 - y2
    span = t2 - t1
    samples = []
    for t in (1.0 / 3.0, 2.0 / 3.0):
        tt = t1 + span * t
        w1 = tt / t1
        w2 = (tt - t1) / span
        w3 = (tt - t2) / (t3 - t2)
        w4 = tt / t2
        w5 = (tt - t1) / (t3 - t1)
        a1x, a1y = x0 + dx01 * w1, y0 + dy01 * w1
        a2x, a2y = x1 + dx12 * w2, y1 + dy12 * w2
        a3x, a3y = x2 + dx23 * w3, y2 + dy23 * w3
        b1x, b1y = a1x + (a2x - a1x) * w4, a1y + (a2y - a1y) * w4
        b2x, b2y = a2x + (a3x - a2x) * w5, a2y + (a3y - a2y) * w5
        # The final lerp's weight is (tt - t1) / (t2 - t1), which is w2 again.
        samples.append((b1x + (b2x - b1x) * w2, b1y + (b2y - b1y) * w2))
    (c1x, c1y), (c2x, c2y) = samples
    return (
        (-5.0 * x1 + 18.0 * c1x - 9.0 * c2x + 2.0 * x2) / 6.0,
        (-5.0 * y1 + 18.0 * c1y - 9.0 * c2y + 2.0 * y2) / 6.0,
        (2.0 * x1 - 9.0 * c1x + 18.0 * c2x - 5.0 * x2) / 6.0,
        (2.0 * y1 - 9.0 * c1y + 18.0 * c2y - 5.0 * y2) / 6.0,
    )


# A smoothed centerline is kept as cubic Bézier *spans* (one per input segment)
# rather than a tessellated polyline.  Qt flattens the cubics at stroke/draw time,
# so the geometry stays compact and resolution-independent — no fixed-density
# resampling that facets when zoomed in or wastes points/CPU when zoomed out — and
# the live tail rebuilds far fewer Python objects per frame.
def _bezier_spans(
    qpts: list[QPointF], pressures: list[float], *, smooth: bool
) -> tuple[QPointF, list[tuple[QPointF, QPointF, QPointF]], list[float]]:
    """Return (start_point, [(ctrl1, ctrl2, end), ...], node_pressures).

    ``smooth`` → centripetal Catmull-Rom control points; otherwise straight
    segments (degenerate cubics) for the raw, un-interpolated preview.  Node
    pressures has one entry per node (len(spans) + 1).
    """
    n = len(qpts)
    if n < 2:
        return (qpts[0] if n else QPointF()), [], list(pressures)
    # Cross the binding once per point, then stay in floats (see _cr_controls).
    xs = [p.x() for p in qpts]
    ys = [p.y() for p in qpts]
    spans: list[tuple[QPointF, QPointF, QPointF]] = []
    node_pr: list[float] = [pressures[0]]
    last = n - 2
    if smooth and n >= 3:
        # Span i is defined by points i-1..i+2, so it needs chord lengths
        # i-1..i+1 — neighbouring spans share two of every three.  Computing the
        # whole run up front drops two thirds of the hypot/pow work.
        chord = [
            max(math.hypot(xs[i + 1] - xs[i], ys[i + 1] - ys[i]) ** _CR_ALPHA, 1e-9)
            for i in range(n - 1)
        ]
        for i in range(n - 1):
            # The first and last spans clamp p0 onto p1 (resp. p3 onto p2), so
            # that outer chord is zero-length and floors at the same 1e-9.
            j0 = i - 1 if i else 0
            j3 = i + 2 if i < last else n - 1
            t1 = chord[i - 1] if i else 1e-9
            t2 = t1 + chord[i]
            t3 = t2 + (chord[i + 1] if i < last else 1e-9)
            b1x, b1y, b2x, b2y = _cr_controls(
                xs[j0], ys[j0],
                xs[i], ys[i],
                xs[i + 1], ys[i + 1],
                xs[j3], ys[j3],
                t1, t2, t3,
            )
            spans.append((QPointF(b1x, b1y), QPointF(b2x, b2y), qpts[i + 1]))
            node_pr.append(pressures[i + 1])
    else:
        for i in range(n - 1):
            x1, y1, x2, y2 = xs[i], ys[i], xs[i + 1], ys[i + 1]
            dx = (x2 - x1) / 3.0
            dy = (y2 - y1) / 3.0
            spans.append(
                (QPointF(x1 + dx, y1 + dy), QPointF(x2 - dx, y2 - dy), qpts[i + 1])
            )
            node_pr.append(pressures[i + 1])
    return qpts[0], spans, node_pr


# Gentle taper: per-sample width spans _WIDTH_MIN_FRAC..1.0 of base_width*pressure,
# and the profile is moving-average smoothed (±_WIDTH_SMOOTH_RADIUS samples) so the
# stroke tapers softly at the ends instead of showing a lumpy, pressure-pulsing
# "rope" edge.  Tuning knobs if the taper reads too strong/weak.
_WIDTH_MIN_FRAC = 0.75
_WIDTH_SMOOTH_RADIUS = 8
# The stroke is rendered by stroking the smoothed centerline in short, *overlapping*
# chunks with QPainterPathStroker, each chunk at its own (chunk-averaged) width.
# QPainterPathStroker gives exact round caps/joins that stay crisp at any zoom — no
# disc-stamp scalloping on the edges and, crucially, no *beading* on thin strokes
# (the disc-spacing failure mode).  Every chunk's stroke outline is consistently
# wound, so the WindingFill union can never cancel into a hole the way an
# offset-ribbon's flips-with-curvature outline does (the white-stripe bug).  The
# overlap fuses adjacent chunks into one solid ribbon so width can vary seamlessly.
# Chunk size trades width granularity against the number of subpaths.
_STROKE_CHUNK = 18
_STROKE_OVERLAP = 4


def _effective_pressure(pressure: float) -> float:
    """Map raw pressure onto the width fraction the taper actually paints.

    Freehand ink never gets thinner than _WIDTH_MIN_FRAC of base_width, so a
    snapped shape that scales base_width by *raw* pressure comes out up to 4x
    thinner than the ink it replaced — which reads as the shape changing size.
    """
    return _WIDTH_MIN_FRAC + (1.0 - _WIDTH_MIN_FRAC) * pressure


def _smooth_series(values: list[float], radius: int) -> list[float]:
    """Symmetric moving average over a 1-D series.

    Runs off prefix sums, so each window costs two lookups instead of slicing
    and re-adding 2*radius+1 values (2.6x at n=2000; this is a page-load cost,
    once per stroke rebuild).  Prefix subtraction rounds differently from the
    windowed sum — measured under 2e-14 of a stroke width, which is three
    orders of magnitude below the rasteriser's 1/64-px grid.
    """
    n = len(values)
    if n < 3 or radius < 1:
        return list(values)
    prefix = [0.0, *accumulate(values)]
    out: list[float] = []
    for i in range(n):
        a = i - radius if i > radius else 0
        b = i + radius + 1 if i + radius + 1 < n else n
        out.append((prefix[b] - prefix[a]) / (b - a))
    return out


def _build_stroke(
    start: QPointF,
    spans: list[tuple[QPointF, QPointF, QPointF]],
    node_pressures: list[float],
    base_width: float,
) -> tuple[QPainterPath, QPainterPath]:
    """Build (filled stroke path, center line path) from cubic Bézier spans.

    The cubic centerline is stroked in short, overlapping chunks
    (QPainterPathStroker), each at its own chunk-averaged width.  Round caps/joins
    keep edges smooth (no scalloping, no beading on thin strokes); every chunk
    outline is consistently wound, so the WindingFill union of the chunks — and of
    separate committed segments — can never cancel into a hole.
    """
    if not spans:
        return QPainterPath(), QPainterPath()

    nodes = [start] + [s[2] for s in spans]

    center = QPainterPath()
    center.moveTo(start)
    for b1, b2, end in spans:
        center.cubicTo(b1, b2, end)

    poly = QPainterPath()
    poly.setFillRule(Qt.FillRule.WindingFill)
    stroker = _round_stroker()
    for i, j_end, width in _chunk_plan(node_pressures, base_width):
        seg = QPainterPath()
        seg.moveTo(nodes[i])
        for b1, b2, end in spans[i:j_end]:
            seg.cubicTo(b1, b2, end)
        stroker.setWidth(width)
        poly.addPath(stroker.createStroke(seg))

    return poly, center


def _round_stroker() -> QPainterPathStroker:
    stroker = QPainterPathStroker()
    stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
    stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return stroker


def _chunk_plan(
    node_pressures: list[float], base_width: float
) -> list[tuple[int, int, float]]:
    """The overlapping chunks a stroke is stroked in: (first span, end span, width)."""
    p_eff = [_effective_pressure(p) for p in node_pressures]
    p_eff = _smooth_series(p_eff, _WIDTH_SMOOTH_RADIUS)
    widths = [max(base_width * pe, 0.4) for pe in p_eff]
    nspans = len(node_pressures) - 1
    advance = max(1, _STROKE_CHUNK - _STROKE_OVERLAP)
    plan = []
    for i in range(0, nspans, advance):
        j_end = min(i + _STROKE_CHUNK, nspans)  # spans [i, j_end); chunks overlap
        plan.append((i, j_end, sum(widths[i : j_end + 1]) / (j_end + 1 - i)))
    return plan


def _center_chunks(
    center: QPainterPath, node_pressures: list[float], base_width: float
) -> list[tuple[QPainterPath, float]] | None:
    """Cut a built center line back into the chunks _build_stroke stroked.

    Read off the path rather than refitted from the points: the fit is the
    expensive half of a rebuild. None if the path is not one span per point.
    """
    count = center.elementCount()
    if count < 4 or count != 3 * (len(node_pressures) - 1) + 1:
        return None
    # One serialisation reads every element; elementAt is a binding call each.
    # The stream holds a count, then (type, x, y) per element, big-endian.
    data = QByteArray()
    QDataStream(data, QIODevice.OpenModeFlag.WriteOnly) << center
    flat = struct.unpack_from(">" + "idd" * count, data.data(), 4)
    xs, ys = flat[1::3], flat[2::3]
    chunks = []
    for i, j_end, width in _chunk_plan(node_pressures, base_width):
        seg = QPainterPath()
        k = 3 * i
        seg.moveTo(xs[k], ys[k])
        for k in range(3 * i + 1, 3 * j_end + 1, 3):
            seg.cubicTo(xs[k], ys[k], xs[k + 1], ys[k + 1], xs[k + 2], ys[k + 2])
        chunks.append((seg, width))
    return chunks


def _stroke_paths(
    qpts: list[QPointF], pressures: list[float], base_width: float, *, smooth: bool
) -> tuple[QPainterPath, QPainterPath]:
    """Raw points/pressures → (filled stroke path, cubic center path)."""
    start, spans, node_pr = _bezier_spans(qpts, pressures, smooth=smooth)
    return _build_stroke(start, spans, node_pr, base_width)


def _path_length(pts: list[QPointF]) -> float:
    return sum(
        math.hypot(pts[i + 1].x() - pts[i].x(), pts[i + 1].y() - pts[i].y())
        for i in range(len(pts) - 1)
    )


# Recognised shapes are rendered from a fixed geometry rather than the raw input
# points (see _rebuild). "arrow"/"double_arrow" store the two shaft endpoints and
# synthesise the head; "curve"/"curved_arrow" store spline control points (head
# synthesised at the last point for "curved_arrow"); "axes" stores
# [armA_tip, origin, armB_tip, *further arm tips].
_SHAPE_KINDS = {
    "line",
    "rectangle",
    "ellipse",
    "triangle",
    "arrow",
    "double_arrow",
    "curve",
    "curved_arrow",
    "axes",
}

# paint() runs per item per cache re-fill; pre-invert the flag so the hot path
# skips a Python enum negation each call.  Even the remaining ``&=`` is worth
# not doing: an enum AND crosses into Python's Flag machinery and measures
# 0.92 us against 0.095 for the isSelected() that can rule it out, and on a
# busy page this line runs several hundred times a frame.
_STATE_NOT_SELECTED = ~QStyle.StateFlag.State_Selected


def view_device_scale(view: Any) -> float:
    """Device pixels per scene unit in *view*: the zoom times the screen ratio.

    What DeviceCoordinateCache allocates is a pixmap in real device pixels, so
    a HiDPI screen doubles what any given zoom costs it.  Sizing that against
    the zoom alone let an item sail past the guard below at half the span that
    actually tears.
    """
    return (abs(view.transform().m11()) or 1.0) * view.devicePixelRatioF()


class StrokeItem(QGraphicsItem):
    """Renders a model Stroke as a variable-width filled path.

    The stroke is drawn as a filled polygon formed by two "edges"
    offset perpendicular to the stroke direction, with the offset
    distance controlled by pressure.
    """

    # During live drawing, only the last _TAIL_POINTS raw input points are
    # rebuilt each preview update (constant cost).  Older points are committed
    # to _path as small overlapping segments every _COMMIT_INTERVAL new points.
    _TAIL_POINTS = 80
    _COMMIT_INTERVAL = 50
    # Committed ink is flattened into a device-resolution pixmap during live
    # drawing, so each preview frame blits O(dirty-area) pixels instead of
    # re-rasterizing the whole (ever-growing) committed vector path — the latter
    # is O(stroke length) per frame, i.e. O(n²) overall, and is what made long /
    # tightly-packed strokes go laggy.  Capped to bound memory; past the cap we
    # fall back to drawing the committed vector (only huge strokes hit it, and
    # their ink is spread out enough that painter clipping keeps that cheap).
    _COMMITTED_PIX_MAX_AREA = 16_000_000  # device px (~64 MB ARGB32)
    _COMMITTED_PIX_MARGIN = 96.0          # scene-unit slack added per (re)alloc
    _COMMITTED_PIX_MAX_SCALE = 6.0        # device px per scene unit ceiling

    # DeviceCoordinateCache renders the whole item into a single device-resolution
    # pixmap sized boundingRect × zoom.  Scaling a stroke up (its off-screen extent
    # counts too) and/or zooming in pushes a side of that pixmap past what the
    # GL/driver paint engine will allocate as one surface — it then draws the
    # stroke torn into fragments (seen on Mesa/Arch; the software raster engine
    # tolerates far larger surfaces, so on other setups it only showed live during
    # rotate/scale, when the off-screen extent balloons the rect).  Past this
    # device-pixel span we drop to NoCache: an oversized stroke is rare and cheap
    # to re-fill, and drawing it whole beats keeping the pan-cache win.
    _CACHE_DEVICE_MAX_DIM = 4096  # device px per side

    def __init__(self, stroke: Stroke, parent: QGraphicsItem | None = None):
        super().__init__(parent)
        self.stroke = stroke
        self._path: QPainterPath | None = None
        self._tail_path: QPainterPath | None = None
        self._center_path: QPainterPath | None = None
        self._rect: QRectF = QRectF()
        self._committed_count: int = 0
        self._rect_expanded_upto: int = 0
        self._is_dot: bool = False
        # Live-drawing state (see begin_preview / update_path).
        self._preview_active: bool = False
        # Selection rotate/scale drag (see begin_transform_preview).
        self._transform_preview: bool = False
        # Selection resize drag (see begin_reshape): the chunks to re-stroke,
        # the center line they came from, and the last transform shown.
        self._reshape: tuple[list[tuple[QPainterPath, float]], QPainterPath, QTransform] | None = None
        self._fixed_bounds: QRectF | None = None
        self._prev_tail_rect: QRectF | None = None
        #: The region the last preview frame dirtied, for a tool drawing this
        #: stroke somewhere other than the scene (see preview_paint_rect).
        self._preview_paint_rect: QRectF | None = None
        self._last_commit_rect: QRectF | None = None
        # Flattened committed-ink raster used during live drawing (opaque ink).
        self._committed_pixmap: QPixmap | None = None
        self._committed_px_rect: QRectF = QRectF()  # item coords the pixmap covers
        self._committed_px_scale: float = 2.0       # device px per item unit
        self._committed_px_overflow: bool = False
        # Translucent ink only: the committed pixmap with the live tail laid
        # over it, both at full strength, blitted once at the ink's alpha.
        self._live_layer: QPixmap | None = None
        self._needs_simplify: bool = False
        self._resolve_color(dark=False)
        # The fill path and the center line it was closed from (see _fill_path).
        self._fill_cache: tuple[QPainterPath, QPainterPath] | None = None
        self._line_style = (
            stroke.line_style
            if stroke.line_style in {"solid", "dashed", "dotted"}
            else "solid"
        )
        # Dashed/dotted only: the hit-test outline and the pen that draws it.
        # Both derive from the model alone, so they survive until a rebuild.
        self._shape_path: QPainterPath | None = None
        self._styled_pen: QPen | None = None
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
        self._rebuild()
        self.refresh_cache_mode()

    # ── Path construction ────────────────────────────────────────────

    def _rebuild(self, *, preview: bool = False) -> None:  # noqa: C901
        """Rebuild the QPainterPath from the stroke's point list."""
        self._needs_simplify = False
        self._shape_path = None
        self._styled_pen = None
        pts = self.stroke.points
        if len(pts) == 0:
            self._is_dot = False
            self._path = None
            self._tail_path = None
            self._center_path = None
            self._rect = QRectF()
            return
        # A quick tap often records several samples on one spot; as a line
        # they make an empty path, and the full stop was never drawn.
        if self.stroke.shape is None and all(p.x == pts[0].x and p.y == pts[0].y for p in pts):
            self._render_dot(max(pts, key=lambda p: p.pressure))
            return

        self._is_dot = False
        base_w = self.stroke.base_width

        if self.stroke.shape in _SHAPE_KINDS:
            self._tail_path = None
            avg_pressure = sum(p.pressure for p in pts) / len(pts) if pts else 1.0
            shape_width = max(base_w * _effective_pressure(avg_pressure), 0.4)

            if self.stroke.shape in {"curve", "curved_arrow"}:
                # Beautified freehand curve: a clean centripetal spline through
                # the recognised control points, rendered like a normal stroke.
                centers = [QPointF(p.x, p.y) for p in pts]
                self._path, self._center_path = _stroke_paths(
                    centers, [avg_pressure] * len(pts), base_w, smooth=True
                )
                if self.stroke.shape == "curved_arrow" and len(centers) >= 2:
                    # Synthesise the head at the tip using a stable end tangent
                    # (walk back along the spline so brief end wobble can't skew it).
                    ux, uy = self._end_tangent(centers, max(shape_width * 3.0, 14.0))
                    head = QPainterPath()
                    self._append_arrowhead(
                        head, centers[-1], ux, uy, shape_width,
                        _path_length(centers),
                    )
                    stroker = QPainterPathStroker()
                    stroker.setWidth(shape_width)
                    stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
                    stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                    self._path = self._path.united(stroker.createStroke(head))
                self._rect = self._path.boundingRect().adjusted(-2, -2, 2, 2)
                self._needs_simplify = True
                return

            center_path = QPainterPath()
            if self.stroke.shape == "line":
                center_path.moveTo(QPointF(pts[0].x, pts[0].y))
                center_path.lineTo(QPointF(pts[-1].x, pts[-1].y))
            elif self.stroke.shape in {"arrow", "double_arrow"}:
                center_path = self._build_arrow_path(
                    QPointF(pts[0].x, pts[0].y),
                    QPointF(pts[-1].x, pts[-1].y),
                    shape_width,
                    double=self.stroke.shape == "double_arrow",
                )
            elif self.stroke.shape == "axes" and len(pts) >= 3:
                center_path = self._build_axes_path(
                    [QPointF(p.x, p.y) for p in pts], shape_width
                )
            else:  # triangle, rectangle, ellipse
                center_path.moveTo(QPointF(pts[0].x, pts[0].y))
                for point in pts[1:]:
                    center_path.lineTo(QPointF(point.x, point.y))
                center_path.closeSubpath()

            self._center_path = center_path

            stroker = QPainterPathStroker()
            stroker.setWidth(shape_width)
            stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
            stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            self._path = stroker.createStroke(center_path)
            if len({(p.x, p.y) for p in pts}) < len(pts) - 1:
                # A solid goes over its inner edges twice, and two outlines on
                # one spot smooth to a bolder line than one.
                self._path = self._path.simplified()
            self._rect = self._path.boundingRect().adjusted(-2, -2, 2, 2)
            return

        if preview and self._line_style == "solid":
            n = len(pts)

            # Rebuild only the live tail (constant cost regardless of stroke length).
            tail_start = max(0, n - self._TAIL_POINTS)
            # Overlap with committed prefix to hide the seam.
            if self._committed_count > 0:
                tail_start = min(tail_start, max(0, self._committed_count - 2))
            tail_pts = pts[tail_start:]
            if len(tail_pts) >= 2:
                tail_centers = [QPointF(p.x, p.y) for p in tail_pts]
                tail_pr = [p.pressure for p in tail_pts]
                self._tail_path, self._center_path = _stroke_paths(
                    tail_centers, tail_pr, base_w, smooth=True
                )

            # Append a new segment to the committed prefix every _COMMIT_INTERVAL points.
            self._last_commit_rect = None
            if n - self._committed_count >= self._COMMIT_INTERVAL:
                new_commit_end = n - self._TAIL_POINTS // 2
                if new_commit_end > self._committed_count + 2:
                    seg_start = max(0, self._committed_count - 2)
                    seg_pts = pts[seg_start:new_commit_end]
                    if len(seg_pts) >= 2:
                        seg_centers = [QPointF(p.x, p.y) for p in seg_pts]
                        seg_pr = [p.pressure for p in seg_pts]
                        seg_poly, _ = _stroke_paths(
                            seg_centers, seg_pr, base_w, smooth=True
                        )
                        if self._path is None or self._committed_count == 0:
                            # First commit: start a fresh accumulator, discarding
                            # any initial single-point dot path left by __init__.
                            # WindingFill (vs the QPainterPath default OddEvenFill)
                            # merges the overlapping committed segments into solid
                            # ink — OddEvenFill leaves white gaps at every seam and
                            # self-crossing.
                            self._path = QPainterPath()
                            self._path.setFillRule(Qt.FillRule.WindingFill)
                        self._path.addPath(seg_poly)
                        self._committed_count = new_commit_end
                        self._last_commit_rect = seg_poly.boundingRect()
                        self._stamp_committed(seg_poly)

            # Expand bounding rect incrementally (it only grows during drawing).
            margin = max(base_w, 0.4) / 2.0 + 2.0
            for p in pts[self._rect_expanded_upto:]:
                pt_r = QRectF(p.x - margin, p.y - margin, margin * 2.0, margin * 2.0)
                if self._rect.isNull():
                    self._rect = pt_r
                else:
                    self._rect = self._rect.united(pt_r)
            self._rect_expanded_upto = n
            return

        # Full rebuild (stroke release, or non-solid during drawing).
        self._tail_path = None
        self._committed_count = 0
        self._rect_expanded_upto = 0

        qpts = [QPointF(p.x, p.y) for p in pts]
        raw_pr = [p.pressure for p in pts]

        # Non-solid preview during drawing uses raw points (no smoothing); the
        # released stroke gets the centripetal Catmull-Rom Bézier centerline.
        self._path, self._center_path = _stroke_paths(
            qpts, raw_pr, base_w, smooth=not preview
        )
        self._rect = self._path.boundingRect().adjusted(-2, -2, 2, 2)
        self._needs_simplify = not preview and self._line_style == "solid"

    def _render_dot(self, p: Any) -> None:
        """A single-point stroke renders as a filled dot (a pen tap)."""
        # The pen's own taper: a dot no thinner than the thinnest line it draws.
        r = max(self.stroke.base_width * _effective_pressure(max(p.pressure, 0.0)) / 2.0, 0.6)
        path = QPainterPath()
        path.addEllipse(QPointF(p.x, p.y), r, r)
        self._is_dot = True
        self._path = path
        self._tail_path = None
        self._center_path = None
        self._committed_count = 0
        self._rect_expanded_upto = 0
        self._rect = path.boundingRect().adjusted(-1.0, -1.0, 1.0, 1.0)

    @staticmethod
    def _append_arrowhead(
        path: QPainterPath,
        tip: QPointF,
        ux: float,
        uy: float,
        width: float,
        ref_len: float,
    ) -> None:
        """Add an open V arrowhead at *tip*, barbs folding back from the unit
        direction ``(ux, uy)`` that points into the tip.  Head size scales with
        *ref_len* (shaft/arm length) so it reads at any length."""
        if ref_len <= 1e-6:
            return
        head_len = min(max(ref_len * 0.24, width * 2.4 + 6.0), ref_len * 0.55, 44.0)
        angle = math.radians(27.0)
        cos_a = math.cos(angle)
        sin_a = math.sin(angle)
        for sgn in (1.0, -1.0):
            rx = -ux * cos_a + uy * (sgn * sin_a)
            ry = -ux * (sgn * sin_a) - uy * cos_a
            path.moveTo(tip.x() + head_len * rx, tip.y() + head_len * ry)
            path.lineTo(tip)

    @staticmethod
    def _build_arrow_path(
        tail: QPointF, head: QPointF, width: float, *, double: bool
    ) -> QPainterPath:
        """Shaft tail→head plus an open V arrowhead at the head (and tail if
        *double*)."""
        path = QPainterPath()
        path.moveTo(tail)
        path.lineTo(head)
        shaft_len = math.hypot(head.x() - tail.x(), head.y() - tail.y())
        if shaft_len <= 1e-6:
            return path
        ux = (head.x() - tail.x()) / shaft_len
        uy = (head.y() - tail.y()) / shaft_len
        StrokeItem._append_arrowhead(path, head, ux, uy, width, shaft_len)
        if double:
            StrokeItem._append_arrowhead(path, tail, -ux, -uy, width, shaft_len)
        return path

    @staticmethod
    def _build_axes_path(points: list[QPointF], width: float) -> QPainterPath:
        """Axis arms from the origin, ``points[1]``, to every other point.

        Each has an arrowhead at its tip, but for one that carries an earlier
        arm on past the origin: that is the axis's negative end.
        """
        path = QPainterPath()
        origin = points[1]
        drawn: list[tuple[float, float]] = []
        for arm in (points[0], *points[2:]):
            length = math.hypot(arm.x() - origin.x(), arm.y() - origin.y())
            path.moveTo(origin)
            path.lineTo(arm)
            if length <= 1e-6:
                continue
            ux = (arm.x() - origin.x()) / length
            uy = (arm.y() - origin.y()) / length
            if all(ux * vx + uy * vy > -0.9999 for vx, vy in drawn):
                StrokeItem._append_arrowhead(path, arm, ux, uy, width, length)
            drawn.append((ux, uy))
        return path

    @staticmethod
    def _end_tangent(centers: list[QPointF], back_dist: float) -> tuple[float, float]:
        """Unit direction pointing into the last control point, measured over the
        final *back_dist* of path so a short noisy end segment can't skew it."""
        tip = centers[-1]
        acc = 0.0
        ref = centers[0]
        for i in range(len(centers) - 2, -1, -1):
            ref = centers[i]
            acc += math.hypot(centers[i + 1].x() - ref.x(), centers[i + 1].y() - ref.y())
            if acc >= back_dist:
                break
        dx = tip.x() - ref.x()
        dy = tip.y() - ref.y()
        norm = math.hypot(dx, dy)
        if norm <= 1e-6:
            return (1.0, 0.0)
        return (dx / norm, dy / norm)

    # ── Live drawing (preview) ───────────────────────────────────────

    # The announced bounding rect is frozen while drawing so
    # prepareGeometryChange (which dirties the entire item and trashes the
    # cache) fires once per growth step rather than per frame.  The margin is
    # the whole tradeoff: Qt IGNORES the rect passed to update() and dirties
    # the item's full boundingRect, so an oversized frozen box repaints the
    # viewport on every pen sample.  Keep it just big enough that growth is
    # occasional (~one step per 128 units of travel).
    _BOUNDS_GROW_MARGIN = 128.0

    def begin_preview(self, bounds: QRectF | None = None) -> None:
        """Enter live-drawing mode: drop the device cache (it would be
        reallocated every frame as the stroke grows) and freeze the bounds.

        The box starts tight around the first point and steps out via
        ``_grow_fixed_bounds``.  *bounds* (scene coords) only caps it — pass
        the page rect on fixed pages, ``None`` on infinite ones.
        """
        self.prepareGeometryChange()
        self._preview_active = True
        self._prev_tail_rect = None
        self._preview_paint_rect = None
        self._last_commit_rect = None
        self._committed_pixmap = None
        self._live_layer = None
        self._committed_px_rect = QRectF()
        self._committed_px_overflow = False
        self._committed_px_scale = self._committed_scale_from_view()
        m = self._BOUNDS_GROW_MARGIN
        start = self._rect if not self._rect.isNull() else QRectF(0.0, 0.0, 1.0, 1.0)
        box = start.adjusted(-m, -m, m, m)
        if bounds is not None:
            # *bounds* caps the box (no point dirtying past the page edge) but
            # must never clip below the ink itself.
            pad = self.stroke.base_width + 4.0
            box = box.intersected(bounds.adjusted(-pad, -pad, pad, pad)).united(start)
        self._fixed_bounds = box
        self.setCacheMode(QGraphicsItem.CacheMode.NoCache)

    def end_preview(self) -> None:
        """Leave live-drawing mode; restore the cheap-to-pan device cache."""
        # Announce the bounds change while boundingRect() still reports the
        # frozen preview box — flipping the flag first would let the scene
        # index/dirty-region bookkeeping go stale on the old huge rect.
        self.prepareGeometryChange()
        self._preview_active = False
        self._fixed_bounds = None
        self._prev_tail_rect = None
        self._preview_paint_rect = None
        self._last_commit_rect = None
        self._committed_pixmap = None
        self._live_layer = None
        self._committed_px_rect = QRectF()
        self._committed_px_overflow = False
        # A just-finished stroke may be oversized (drawn zoomed-in / very long);
        # let the size guard decide rather than blindly re-enabling the cache.
        self.refresh_cache_mode()

    def begin_transform_preview(self) -> None:
        """Enter a selection rotate/scale drag: drop the device cache.

        DeviceCoordinateCache holds one pixmap per *device* transform, so a drag
        that changes the transform every frame re-renders the whole item every
        frame — and unlike a normal repaint that render covers the item's full
        extent, off-screen part included, so it gets *more* expensive the bigger
        and more zoomed-in the stroke is (measured 21 ms/frame for an 800-point
        stroke at 2× against 9 ms uncached, 87 ms vs 3 ms at 2000 points).  It is
        also where the torn-fragment artifact comes from: rotating balloons the
        device rect past what the driver will allocate as one surface, and the
        guard in ``refresh_cache_mode`` runs on rebuilds, which a transform
        preview deliberately skips.
        """
        self._transform_preview = True
        self.setCacheMode(QGraphicsItem.CacheMode.NoCache)

    def end_transform_preview(self) -> None:
        """Leave the drag; let the size guard decide about the cache again."""
        self._transform_preview = False
        if self._reshape is not None:
            # A resize that never reached end_reshape: the points never moved.
            self._reshape = None
            self.update_path()
        self.refresh_cache_mode()

    def begin_reshape(self) -> bool:
        """Get ready for a resize drag that keeps the ink's width.

        The item transform can't carry a resize (it would scale the width too),
        and refitting the curve from the points every frame cost ~0.3 ms a
        stroke. Under the drag's affine map the fitted center line maps
        exactly, so it is mapped and re-stroked at the widths it had. Freehand
        only: shapes have a handful of points and rebuild cheaply.
        """
        if self.stroke.shape is not None or self._is_dot or self._center_path is None:
            return False
        chunks = _center_chunks(
            self._center_path,
            [p.pressure for p in self.stroke.points],
            self.stroke.base_width,
        )
        if chunks is None:
            return False
        self._reshape = (chunks, self._center_path, QTransform())
        return True

    def reshape(self, t: QTransform) -> None:
        """Show the ink as if its points were mapped by *t* (item-local)."""
        if self._reshape is None:
            return
        chunks, center, _ = self._reshape
        poly = QPainterPath()
        poly.setFillRule(Qt.FillRule.WindingFill)
        stroker = _round_stroker()
        for seg, width in chunks:
            stroker.setWidth(width)
            poly.addPath(stroker.createStroke(t.map(seg)))
        self.prepareGeometryChange()
        self._path = poly
        self._center_path = t.map(center)
        self._shape_path = None
        self._rect = poly.boundingRect().adjusted(-2, -2, 2, 2)
        self._reshape = (chunks, center, t)
        self.update()

    def end_reshape(self) -> None:
        """Move the points to where the drag left the ink.

        Centripetal Catmull-Rom commutes with rotation and uniform scale, so
        after a corner drag a refit would land on the outline already shown;
        only a one-axis stretch needs the rebuild.
        """
        if self._reshape is None:
            return
        _chunks, _center, t = self._reshape
        self._reshape = None
        m11, m12, m21, m22 = t.m11(), t.m12(), t.m21(), t.m22()
        dx, dy = t.dx(), t.dy()
        for p in self.stroke.points:
            x, y = p.x, p.y
            p.x = m11 * x + m21 * y + dx
            p.y = m12 * x + m22 * y + dy
        size = max(abs(m11), abs(m12), 1e-9)
        if abs(m11 - m22) > 1e-9 * size or abs(m12 + m21) > 1e-9 * size:
            self.update_path()
        else:
            self._needs_simplify = self._line_style == "solid"
            if self._needs_simplify:
                self._request_scene_simplify()

    def _grow_fixed_bounds(self) -> None:
        if self._fixed_bounds is not None and self._fixed_bounds.contains(self._rect):
            return
        self.prepareGeometryChange()
        base = (
            self._rect
            if self._fixed_bounds is None
            else self._fixed_bounds.united(self._rect)
        )
        m = self._BOUNDS_GROW_MARGIN
        self._fixed_bounds = base.adjusted(-m, -m, m, m)

    # ── Committed-ink pixmap (live-drawing fast path) ────────────────

    def _committed_scale_from_view(self) -> float:
        """Device px per item unit to rasterize committed ink at (current zoom)."""
        scene = self.scene()
        z = 2.0
        if scene is not None:
            views = scene.views()
            if views:
                z = abs(views[0].transform().m11()) or z
        return max(1.0, min(z, self._COMMITTED_PIX_MAX_SCALE))

    def _ensure_committed_pixmap(self, rect: QRectF) -> bool:
        """Make sure the committed pixmap covers *rect* (item coords); (re)alloc
        and carry over existing ink if not.  Returns False once the cap is hit."""
        if self._committed_pixmap is not None and self._committed_px_rect.contains(rect):
            return True
        s = self._committed_px_scale
        base = rect if self._committed_pixmap is None else self._committed_px_rect.united(rect)
        m = self._COMMITTED_PIX_MARGIN
        new_rect = base.adjusted(-m, -m, m, m)
        w = math.ceil(new_rect.width() * s)
        h = math.ceil(new_rect.height() * s)
        if w <= 0 or h <= 0 or w * h > self._COMMITTED_PIX_MAX_AREA:
            self._committed_px_overflow = True
            self._committed_pixmap = None
            self._live_layer = None
            return False
        new_pix = QPixmap(w, h)
        new_pix.fill(Qt.GlobalColor.transparent)
        if self._committed_pixmap is not None:
            off = (self._committed_px_rect.topLeft() - new_rect.topLeft()) * s
            p = QPainter(new_pix)
            p.drawPixmap(QPointF(off.x(), off.y()), self._committed_pixmap)
            p.end()
        self._committed_pixmap = new_pix
        self._committed_px_rect = new_rect
        self._live_layer = None
        return True

    def _stamp_committed(self, seg_poly: QPainterPath) -> None:
        """Flatten a just-committed segment onto the committed-ink pixmap.

        Always at full strength: translucent ink stamped at its own alpha would
        darken wherever segments overlap. Its alpha is applied once, when the
        live layer is blitted (see ``_refresh_live_layer``)."""
        if self._committed_px_overflow:
            return
        if not self._ensure_committed_pixmap(seg_poly.boundingRect()):
            return
        painter = QPainter(self._committed_pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setTransform(self._px_transform())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(self._opaque_color()))
        painter.drawPath(seg_poly)
        painter.end()

    def _opaque_color(self) -> QColor:
        color = QColor(self._color)
        color.setAlpha(255)
        return color

    def _px_transform(self) -> QTransform:
        """Item coords → committed-pixmap pixels."""
        s = self._committed_px_scale
        origin = self._committed_px_rect.topLeft()
        t = QTransform()
        t.scale(s, s)
        t.translate(-origin.x(), -origin.y())
        return t

    def _refresh_live_layer(self, dirty: QRectF) -> None:
        """Recomposite committed ink + tail into the live layer within *dirty*.

        Translucent ink cannot be painted as committed pixmap and tail one
        over the other — the overlap would composite twice — and painting the
        whole committed vector path instead costs the stroke's length every
        frame, which is what made the highlighter crawl once it doubled back
        over itself. Both go into one opaque layer here, touching only the
        pixels this frame moved, and ``paint`` blits it at the ink's alpha.
        """
        tail = self._tail_path
        if tail is None or self._committed_px_overflow:
            self._live_layer = None
            return
        if not self._ensure_committed_pixmap(tail.boundingRect()):
            return
        pix = self._committed_pixmap
        assert pix is not None
        if self._live_layer is None:
            self._live_layer = QPixmap(pix.size())
            region = pix.rect()
        else:
            region = (
                self._px_transform().mapRect(dirty).toAlignedRect().intersected(pix.rect())
            )
            if region.isEmpty():
                return
        painter = QPainter(self._live_layer)
        painter.setClipRect(region)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.drawPixmap(region, pix, region)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setTransform(self._px_transform())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(self._opaque_color()))
        painter.drawPath(tail)
        painter.end()

    def preview_paint_rect(self) -> QRectF | None:
        """What the last preview frame actually dirtied, in item coordinates.

        None when the last rebuild was a full one, which has to repaint
        everything.
        """
        return self._preview_paint_rect

    def _preview_dirty_rect(self) -> QRectF:
        """Region to repaint this frame: the whole tail (it re-smooths each
        frame, so all its pixels shift) unioned with last frame's tail and any
        segment just committed — never just the newly-added points."""
        cur = self._tail_path.boundingRect() if self._tail_path is not None else QRectF()
        dirty = QRectF(cur)
        if self._prev_tail_rect is not None:
            dirty = dirty.united(self._prev_tail_rect)
        if self._last_commit_rect is not None:
            dirty = dirty.united(self._last_commit_rect)
        self._prev_tail_rect = cur
        return dirty.adjusted(-2.0, -2.0, 2.0, 2.0)

    def update_path(self, *, preview: bool = False) -> None:
        """Call after mutating ``self.stroke.points`` to refresh visuals."""
        if (
            preview
            and self._preview_active
            and self._line_style == "solid"
            and self.stroke.shape is None
        ):
            self._rebuild(preview=True)
            self._grow_fixed_bounds()
            # Kept as well as used: _preview_dirty_rect consumes the previous
            # tail, so it may only be asked once per frame. A tool drawing the
            # stroke in the view's foreground instead needs this same region.
            self._preview_paint_rect = self._preview_dirty_rect()
            if self._color.alpha() < 255:
                self._refresh_live_layer(self._preview_paint_rect)
            self.update(self._preview_paint_rect)
            return
        self._preview_paint_rect = None
        self.prepareGeometryChange()
        self._rebuild(preview=preview)
        self.refresh_cache_mode()
        repaint_cached(self)
        if self._needs_simplify:
            self._request_scene_simplify()

    # ── Deferred path simplification ─────────────────────────────────

    def _request_scene_simplify(self) -> None:
        canvas = canvas_of(self)
        if canvas is not None:
            canvas.queue_stroke_simplification(self)

    def ensure_simplified(self) -> bool:
        """Resolve the chunk-union fill into a plain outline, once per rebuild.

        _build_stroke unions dozens of overlapping stroked chunks, and the
        raster engine pays for every subpath edge again on each re-render
        (every zoom step re-fills all device caches).  simplified() collapses
        the union to identical pixels at ~2.5x cheaper fills, but costs
        ~0.4 ms per stroke — so it runs from the scene's debounced idle batch,
        never inline in a rebuild.  Returns True if work was done.

        Skipped for a stroke mid-drag: the batch fires on any pause long enough
        to look idle, and the next frame throws the result away.
        """
        if (
            not self._needs_simplify
            or self._preview_active
            or self._transform_preview
            or self._path is None
        ):
            return False
        self._needs_simplify = False
        self._path = self._path.simplified()
        return True

    def itemChange(self, change, value):
        if (
            change == QGraphicsItem.GraphicsItemChange.ItemSceneHasChanged
            and value is not None
            and self._needs_simplify
        ):
            canvas = as_canvas(value)
            if canvas is not None:
                canvas.queue_stroke_simplification(self)
        return super().itemChange(change, value)

    # ── QGraphicsItem interface ──────────────────────────────────────

    def boundingRect(self) -> QRectF:
        if self._preview_active and self._fixed_bounds is not None:
            return self._fixed_bounds
        return self._rect

    def _view_scale(self) -> float:
        """Current device px per scene unit; 1.0 if not in a view."""
        scene = self.scene()
        if scene is not None:
            views = scene.views()
            if views:
                return view_device_scale(views[0])
        return 1.0

    def refresh_cache_mode(self, view_scale: float | None = None) -> None:
        """Pick DeviceCoordinateCache vs NoCache from the item's on-screen span.

        Runs after every geometry rebuild and, via the scene's idle batch, when
        the zoom settles — the two moments the device pixmap the cache would
        allocate can cross ``_CACHE_DEVICE_MAX_DIM``.  A no-op while a live
        preview or a transform drag owns the cache mode (both set NoCache
        themselves).

        The span measured is the item's rect *as the scene sees it*: a rotation
        the item carries on its own transform widens the axis-aligned device
        rect Qt allocates by up to √2, and reading the local rect alone let
        rotated strokes tear.
        """
        if self._preview_active or self._transform_preview:
            return
        if view_scale is None:
            view_scale = self._view_scale()
        scene_rect = self.sceneTransform().mapRect(self._rect)
        too_big = (
            scene_rect.width() * view_scale > self._CACHE_DEVICE_MAX_DIM
            or scene_rect.height() * view_scale > self._CACHE_DEVICE_MAX_DIM
        )
        want = (
            QGraphicsItem.CacheMode.NoCache
            if too_big
            else QGraphicsItem.CacheMode.DeviceCoordinateCache
        )
        if self.cacheMode() != want:
            self.setCacheMode(want)

    def shape(self) -> QPainterPath:
        if self._path is None:
            return QPainterPath()
        if self._line_style == "solid":
            return self._path
        center = self._center_path
        if center is None:
            return self._path
        # This is the hit-test path — the eraser asks every candidate item for
        # it once per input sample, and building a stroker each time was the
        # whole cost. Cleared by _rebuild, carried along by translate_by.
        if self._shape_path is None:
            stroker = QPainterPathStroker()
            stroker.setWidth(max(self.stroke.base_width, 1.0) + 4.0)
            stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
            stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            self._shape_path = stroker.createStroke(center)
        return self._shape_path

    def _styled_line_pen(self) -> QPen:
        """The pen dashed/dotted ink is drawn with.

        Depends only on the model and the resolved colour, so it is built once
        per rebuild instead of re-averaging every point's pressure and
        allocating a QPen on every paint.
        """
        pts = self.stroke.points
        avg_pressure = sum(p.pressure for p in pts) / len(pts) if pts else 1.0
        pen = QPen(self._color, max(self.stroke.base_width * avg_pressure, 0.4))
        if self._line_style == "dashed":
            pen.setStyle(Qt.PenStyle.DashLine)
            pen.setDashPattern([6.0, 4.0])
        else:
            pen.setStyle(Qt.PenStyle.DotLine)
            pen.setDashPattern([1.2, 3.2])
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        return pen

    def paint(
        self,
        painter: QPainter | None,
        option: QStyleOptionGraphicsItem | None,
        widget: QWidget | None = None,
    ) -> None:
        if painter is None or (self._path is None and self._tail_path is None):
            return
        if paint_stats.ENABLED:
            paint_stats.count("stroke_paints")
        # Suppress Qt's default selection indicator
        if option is not None and self.isSelected():
            option.state &= _STATE_NOT_SELECTED
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self.stroke.filled:
            fill = self._fill_path()
            if fill is not None:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(self._fill_brush)
                painter.drawPath(fill)
        if self._is_dot and self._path is not None:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self._brush)
            painter.drawPath(self._path)
            return
        if self._line_style == "solid":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self._brush)
            if self._tail_path is not None:
                self._paint_live(painter)
            elif self._path is not None:
                painter.drawPath(self._path)
        else:
            center = self._center_path
            if center is None:
                return

            if self._styled_pen is None:
                self._styled_pen = self._styled_line_pen()
            painter.setPen(self._styled_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(center)

    def _paint_live(self, painter: QPainter) -> None:
        """Live drawing: the committed prefix and the tail still moving."""
        assert self._tail_path is not None
        if self._live_layer is not None:
            opacity = painter.opacity()
            painter.setOpacity(opacity * self._color.alphaF())
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            painter.drawPixmap(
                self._committed_px_rect,
                self._live_layer,
                QRectF(self._live_layer.rect()),
            )
            painter.setOpacity(opacity)
        elif self._path is None:
            painter.drawPath(self._tail_path)
        elif self._color.alpha() < 255:
            # Translucent ink (highlighter): the tail overlaps the
            # committed prefix, so two drawPath calls would composite
            # the overlap twice and show dark seams.  Fill both as one
            # WindingFill path -> single coverage.  self._path may still
            # be the uncommitted __init__ dot (a short dab never reaches
            # _COMMIT_INTERVAL), whose default OddEvenFill would carve
            # holes out of the self-overlapping tail — force WindingFill.
            combined = QPainterPath(self._path)
            combined.setFillRule(Qt.FillRule.WindingFill)
            combined.addPath(self._tail_path)
            painter.drawPath(combined)
        elif self._committed_pixmap is not None:
            # Opaque ink: committed prefix is a flat raster blitted in
            # O(dirty-area) (Qt clips the blit to the exposed rect),
            # keeping per-frame cost flat as the stroke grows.
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            painter.drawPixmap(
                self._committed_px_rect,
                self._committed_pixmap,
                QRectF(self._committed_pixmap.rect()),
            )
            painter.drawPath(self._tail_path)
        else:
            # No pixmap yet (pre-first-commit) or cap exceeded: vector.
            painter.drawPath(self._path)
            painter.drawPath(self._tail_path)

    def translate_by(self, dx: float, dy: float, *, pos_compensates: bool = False) -> None:
        """Shift the stroke by (dx, dy) in item coordinates.

        Every step of path construction — the centripetal fit, the pressure
        profile, the chunked stroker — is translation-equivariant, so the built
        paths can simply be shifted.  A rebuild would re-run all of it to land
        on the identical geometry, which costs tens of ms on a long stroke.

        *pos_compensates*: the caller has just moved the item by (-dx, -dy), so
        on screen nothing changes and the device cache stays good — Qt reuses
        it across a pure translation. Without this a moved selection re-drew
        every stroke in it on release.
        """
        if abs(dx) < 1e-6 and abs(dy) < 1e-6:
            return
        for point in self.stroke.points:
            point.x += dx
            point.y += dy
        offset = QPointF(dx, dy)
        self.prepareGeometryChange()
        if self._path is not None:
            self._path = self._path.translated(offset)
        if self._center_path is not None:
            self._center_path = self._center_path.translated(offset)
        if self._tail_path is not None:
            self._tail_path = self._tail_path.translated(offset)
        if self._shape_path is not None:
            self._shape_path = self._shape_path.translated(offset)
        if not self._rect.isNull():
            self._rect = self._rect.translated(offset)
        if not pos_compensates:
            self.update()

    def turn_by(self, t: QTransform) -> None:
        """Carry the stroke through a rigid motion *t* (item coordinates).

        A turn keeps every length and angle between points, so like a shift
        it leaves the fit, the pressure profile and the stroker landing on the
        same outline, turned: the built paths are turned instead of rebuilt.
        """
        for point in self.stroke.points:
            point.x, point.y = t.map(point.x, point.y)
        self.prepareGeometryChange()
        if self._path is not None:
            self._path = t.map(self._path)
            margin = 1.0 if self._is_dot else 2.0
            self._rect = self._path.boundingRect().adjusted(-margin, -margin, margin, margin)
        if self._center_path is not None:
            self._center_path = t.map(self._center_path)
        if self._tail_path is not None:
            self._tail_path = t.map(self._tail_path)
        if self._shape_path is not None:
            self._shape_path = t.map(self._shape_path)
        self.update()

    def replace_points(self, points: list[QPointF]) -> None:
        """Replace model points. Input points are in SCENE coordinates."""
        if len(points) != len(self.stroke.points):
            return
        for model_point, point in zip(self.stroke.points, points):
            local_pt = self.mapFromScene(point)
            model_point.x = local_pt.x()
            model_point.y = local_pt.y()
        self.update_path()

    def set_color(self, color: str) -> None:
        self.stroke.color = color
        # Through the theme, or black picked for a stroke on a dark page is
        # drawn black until the page is next opened.
        canvas = canvas_of(self)
        self.set_theme_mode(canvas is not None and canvas.theme_is_dark)

    def set_theme_mode(self, dark: bool) -> None:
        self._resolve_color(dark)
        self._styled_pen = None  # holds the old colour
        repaint_cached(self)

    def _resolve_color(self, dark: bool) -> None:
        self._color = QColor(theme_ink(self.stroke.color, dark))
        if self.stroke.tool == "highlighter":
            self._color.setAlpha(90)
        self._brush = QBrush(self._color)
        own = self.stroke.fill_color
        fill = QColor(theme_ink(own, dark)) if own else QColor(self._color)
        fill.setAlpha(FILL_ALPHA)
        self._fill_brush = QBrush(fill)

    def set_filled(self, filled: bool) -> None:
        self.stroke.filled = filled
        repaint_cached(self)

    def _fill_path(self) -> QPainterPath | None:
        """The stroke's center line, closed: the inside a fill tints.

        Every change of geometry replaces the center path object, so keying
        the cache on it needs no invalidation of its own.
        """
        center = self._center_path
        if center is None:
            return None
        if self._fill_cache is None or self._fill_cache[0] is not center:
            fill = QPainterPath(center)
            fill.closeSubpath()
            fill.setFillRule(Qt.FillRule.WindingFill)
            self._fill_cache = (center, fill)
        return self._fill_cache[1]
