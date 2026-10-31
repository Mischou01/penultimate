"""Hand-drawn stroke to clean shape, for the pen's hold-to-snap.

Pure geometry over model points, no Qt. ``recognize_shape`` answers
``(shape, points)``: the shape's name and the clean points that replace the
ink, or ``None`` when the stroke should stay as drawn. An open stroke can
become a line, an arrow (single, double or curved), a pair of axes or a
smoothed curve; a closed one a rectangle, triangle or ellipse, made a square
or circle when it nearly is one.
"""

from __future__ import annotations

import math
from typing import NamedTuple

from ..model.stroke import Point

# A recognised rectangle keeps the angle it was drawn at, except this close
# to a quarter turn: nobody draws a "straight" box within a couple of
# degrees by hand, so that residual tilt is a wobble, not an intent.
ORIENTATION_SNAP_DEG = 7.0

# Open shapes: the angle is the one their two ends make.
DIRECTIONAL_SHAPES = {"line", "arrow", "double_arrow", "curved_arrow", "curve"}
# Shapes with an inside, which can be filled.
CLOSED_SHAPES = {"rectangle", "ellipse", "triangle"}


def _ends_meet(chord: float, path_len: float, diagonal: float) -> bool:
    return chord <= max(17.0, diagonal * 0.24) or (
        # A path twice its chord that ends near its start was meant to close.
        path_len / chord >= 2.0 and chord <= max(28.0, diagonal * 0.32)
    )


def encloses_area(points: list[Point], shape: str | None) -> bool:
    """Whether a stroke has an inside: a closed shape, or a loop of ink."""
    if shape is not None:
        return shape in CLOSED_SHAPES
    if len(points) < 3:
        return False
    xs = [p.x for p in points]
    ys = [p.y for p in points]
    diagonal = math.hypot(max(xs) - min(xs), max(ys) - min(ys))
    if diagonal < 8.0:
        return False
    chord = math.hypot(points[-1].x - points[0].x, points[-1].y - points[0].y)
    return _ends_meet(chord, _polyline_length(points), diagonal)


class _Ink(NamedTuple):
    """What a clean shape's points inherit from the stroke they replace."""

    pressure: float
    t0: float
    t1: float


def recognize_shape(points: list[Point]) -> tuple[str, list[Point]] | None:
    """The clean shape *points* were drawn as, or ``None`` to keep the ink."""
    if len(points) < 3:
        return None

    dense_points = _preprocess(points)
    if len(dense_points) < 3:
        return None

    start = dense_points[0]
    end = dense_points[-1]
    # How far apart the ends are: a line's length, a closed shape's gap.
    chord = math.hypot(end.x - start.x, end.y - start.y)
    path_len = _polyline_length(dense_points)

    xs = [p.x for p in dense_points]
    ys = [p.y for p in dense_points]
    bbox = (min(xs), min(ys), max(xs), max(ys))
    diagonal = math.hypot(bbox[2] - bbox[0], bbox[3] - bbox[1])
    if diagonal < 8.0:
        return None

    ink = _Ink(
        sum(p.pressure for p in points) / len(points),
        points[0].timestamp,
        points[-1].timestamp,
    )
    if _ends_meet(chord, path_len, diagonal):
        return _recognize_closed(dense_points, bbox, chord, path_len, ink)
    return (
        _recognize_line(dense_points, points, chord, path_len, diagonal)
        or _recognize_arrow(dense_points, diagonal, ink)
        or _recognize_axes(dense_points, diagonal, ink)
        or _recognize_curve(dense_points, chord, path_len, diagonal, ink)
    )


def principal_angle(shape: str, points: list[Point]) -> float:
    """Which way a freshly recognised shape points, in canvas degrees.

    Snapping the *turn* alone would only line up shapes that came out
    axis-aligned; a line snapped at 37° would go to 127°, not upright.
    Adding this in makes "on an axis" mean the canvas's axes for
    everything.

    A triangle is deliberately absent: its vertices are ordered by angle
    about the centroid, so "vertex 0" is one of three arbitrary choices and
    a quarter-turn latch on it would land somewhere unrelated to its base.
    """
    if len(points) < 2:
        return 0.0
    if shape in DIRECTIONAL_SHAPES:
        tail, head = points[0], points[-1]
    elif shape == "rectangle":
        tail, head = points[0], points[1]  # one side of the box
    elif shape == "ellipse":
        # Vertex 0 sits on one end of the major axis and the opposite
        # vertex on the other; the ring's closing duplicate is not a vertex.
        tail, head = points[(len(points) - 1) // 2], points[0]
    else:
        return 0.0
    return math.degrees(math.atan2(head.y - tail.y, head.x - tail.x))


# ── Open strokes ─────────────────────────────────────────────────────


def _recognize_line(
    points: list[Point],
    raw_points: list[Point],
    chord: float,
    path_len: float,
    diagonal: float,
) -> tuple[str, list[Point]] | None:
    """A straight stroke, kept at the ends as drawn rather than as smoothed."""
    if path_len / chord > 1.08 or path_len < 24.0:
        return None
    start, end = points[0], points[-1]
    max_dev = max(_distance_to_line(p, start, end) for p in points)
    if max_dev > max(3.2, diagonal * 0.04):
        return None
    ends = (raw_points[0], raw_points[-1])
    return ("line", [Point(p.x, p.y, p.pressure, p.timestamp) for p in ends])


def _recognize_arrow(
    points: list[Point], diagonal: float, ink: _Ink
) -> tuple[str, list[Point]] | None:
    """Detect a single-stroke arrow from an open path.

    RDP-simplify, then peel an arrowhead off the END of the stroke (1–2 barbs
    folding back from the shaft's local end direction).  If the START carries
    a head too and the shaft between them is straight ⇒ ``"double_arrow"``.
    Otherwise a straight shaft ⇒ ``"arrow"`` and a bent one ⇒
    ``"curved_arrow"`` (smoothed shaft control points; head synthesised at the
    last point).  Returns ``None`` when it isn't arrow-shaped so ambiguous
    strokes fall through to curve recognition.
    """
    epsilon = max(2.0, diagonal * 0.045)
    verts = _rdp_simplify(points, epsilon)
    n = len(verts)
    if n < 3:
        return None
    min_shaft = max(26.0, diagonal * 0.22)

    end = _peel_arrowhead(verts, min_shaft)
    if end is None:
        return None
    end_tip = end[0]

    # A head at the START as well ⇒ candidate double arrow (peel the reversed
    # list, then map the tip index back into the original orientation).
    start = _peel_arrowhead(list(reversed(verts)), min_shaft)
    start_tip = (n - 1 - start[0]) if start is not None else 0
    if start is not None and start_tip >= end_tip:
        start = None
        start_tip = 0

    tail = verts[start_tip]
    tip = verts[end_tip]
    shaft_verts = verts[start_tip : end_tip + 1]
    if len(shaft_verts) < 2:
        return None
    chord = math.hypot(tip.x - tail.x, tip.y - tail.y)
    max_dev = (
        max(_distance_to_line(v, tail, tip) for v in shaft_verts)
        if chord > 1e-6
        else 0.0
    )
    straight = max_dev <= max(3.5, _polyline_length(shaft_verts) * 0.06)

    if start is not None and straight:
        return ("double_arrow", _spread([(tail.x, tail.y), (tip.x, tip.y)], ink))
    if straight:
        return ("arrow", _spread([(tail.x, tail.y), (tip.x, tip.y)], ink))

    # Curved single arrow: head at the end, shaft is the (curved) run from the
    # drawn start to the tip.  A spurious start-head on a curved shaft is
    # ignored — double curved arrows aren't something people draw in one go.
    shaft_verts = verts[: end_tip + 1]
    turn = _total_abs_turn(shaft_verts, closed=False) / (2.0 * math.pi)
    if turn > 1.1:
        return None
    tip_dense = min(
        range(len(points)),
        key=lambda i: math.hypot(points[i].x - tip.x, points[i].y - tip.y),
    )
    shaft_dense = points[: tip_dense + 1]
    if len(shaft_dense) < 3:
        return None
    xs = [p.x for p in shaft_dense]
    ys = [p.y for p in shaft_dense]
    shaft_diag = math.hypot(max(xs) - min(xs), max(ys) - min(ys))
    control = _smooth_curve_control_points(shaft_dense, shaft_diag)
    if len(control) < 2:
        return None
    control[-1] = (tip.x, tip.y)  # crisp head anchor for the synthesised barbs
    return ("curved_arrow", _spread(control, ink))


def _peel_arrowhead(verts: list[Point], min_shaft: float) -> tuple[int, int] | None:
    """Peel a 1–2 barb arrowhead off the END of *verts*.

    Returns ``(tip_index, barb_count)`` for the smallest split where
    ``verts[tip_index:]`` is a valid head — short segments folding back
    against the shaft's *local* end direction — and ``verts[:tip_index + 1]``
    is a shaft of at least *min_shaft* path length.  Using the local end
    direction rather than the global tail→tip chord is what lets a *curved*
    shaft's head be found: the barbs fold back from the end tangent, which on
    a bent shaft points nowhere near the chord.  ``None`` if there's no head.
    """
    n = len(verts)
    # The head is at most three trailing vertices: barb, return-to-tip, barb.
    for tip_idx in range(max(1, n - 4), n - 1):
        shaft = verts[: tip_idx + 1]
        shaft_len = _polyline_length(shaft)
        if shaft_len < min_shaft:
            continue
        tip = verts[tip_idx]
        fx = tip.x - verts[tip_idx - 1].x
        fy = tip.y - verts[tip_idx - 1].y
        flen = math.hypot(fx, fy)
        if flen <= 1e-6:
            continue
        fx /= flen
        fy /= flen
        # A barb is identified by *folding back*, not by length: on a curved
        # shaft the head is small next to the long arc, so a length-scaled
        # floor would wrongly swallow it. min_barb only fends off tiny
        # pen-lift hooks; return_tol skips the near-tip return of a V head.
        min_barb = max(9.0, 0.05 * shaft_len)
        return_tol = max(14.0, 0.12 * shaft_len)
        barb_count = 0
        valid = True
        for hv in verts[tip_idx + 1 :]:
            bx = hv.x - tip.x
            by = hv.y - tip.y
            blen = math.hypot(bx, by)
            if blen > 0.65 * shaft_len:
                valid = False
                break  # spills past the head ⇒ wrong tip, not an arrowhead
            cos_fwd = (bx * fx + by * fy) / blen if blen > 1e-6 else 1.0
            # ~10°–72° off the reverse axis ⇒ cos ∈ [-0.985, -0.30]; rejects
            # the gentler splay of ✓ / V / L corners and a straight backtrack.
            if -0.985 <= cos_fwd <= -0.30 and blen >= min_barb:
                barb_count += 1
            elif blen <= return_tol:
                continue  # near-tip return between two barbs, or a tiny hook
            else:
                valid = False
                break  # long & non-folding ⇒ shaft, not part of the head
        if valid and 1 <= barb_count <= 2:
            return tip_idx, barb_count
    return None


def _recognize_axes(
    points: list[Point], diagonal: float, ink: _Ink
) -> tuple[str, list[Point]] | None:
    """Detect a single-stroke L-corner and snap it to coordinate axes.

    An L drawn in one stroke reduces to three RDP vertices — two arms meeting
    at a ~right angle.  Arms are snapped to the nearest screen axis when they
    are roughly axis-aligned (the usual case for a coordinate frame), else
    orthogonalised at the drawn orientation, and each gets an arrowhead at its
    far tip.  Returned points are ``[armA_tip, origin, armB_tip]``.
    """
    epsilon = max(2.5, diagonal * 0.05)
    verts = _rdp_simplify(points, epsilon)
    if len(verts) != 3:
        return None
    a, corner, b = verts[0], verts[1], verts[2]

    ax, ay = a.x - corner.x, a.y - corner.y
    bx, by = b.x - corner.x, b.y - corner.y
    la = math.hypot(ax, ay)
    lb = math.hypot(bx, by)
    if min(la, lb) < max(26.0, diagonal * 0.28):
        return None
    if max(la, lb) > 4.0 * min(la, lb):
        return None  # one tiny arm → an arrow/line, not an L

    cos_corner = (ax * bx + ay * by) / (la * lb)
    # ~65°–115° corner (cos ≈ ±0.42); tighter than that and it's not an L.
    if abs(cos_corner) > 0.42:
        return None

    def snap_to_axis(vx: float, vy: float) -> tuple[float, float] | None:
        angle = math.atan2(vy, vx)
        snapped = round(angle / (math.pi / 2.0)) * (math.pi / 2.0)
        delta = abs(math.atan2(math.sin(angle - snapped), math.cos(angle - snapped)))
        if delta <= math.radians(24.0):
            return (math.cos(snapped), math.sin(snapped))
        return None

    snap_a = snap_to_axis(ax, ay)
    snap_b = snap_to_axis(bx, by)
    if (
        snap_a is not None
        and snap_b is not None
        and abs(snap_a[0] * snap_b[0] + snap_a[1] * snap_b[1]) < 0.1
    ):
        dir_a = snap_a
        dir_b = snap_b
    else:
        # Keep arm A as drawn; orthogonalise arm B toward the side it was drawn.
        dir_a = (ax / la, ay / la)
        perp = (-dir_a[1], dir_a[0])
        if perp[0] * bx + perp[1] * by < 0.0:
            perp = (-perp[0], -perp[1])
        dir_b = perp

    arm_a = (corner.x + dir_a[0] * la, corner.y + dir_a[1] * la)
    arm_b = (corner.x + dir_b[0] * lb, corner.y + dir_b[1] * lb)
    return (
        "axes",
        [
            Point(arm_a[0], arm_a[1], ink.pressure, ink.t0),
            Point(corner.x, corner.y, ink.pressure, (ink.t0 + ink.t1) / 2.0),
            Point(arm_b[0], arm_b[1], ink.pressure, ink.t1),
        ],
    )


def _recognize_curve(
    points: list[Point], chord: float, path_len: float, diagonal: float, ink: _Ink
) -> tuple[str, list[Point]] | None:
    """A deliberate open curve, beautified but keeping its drawn shape.

    The min-deviation rejects what was essentially a straight line; the turn
    limit rejects scribbles/loops and is measured on the *smoothed* control
    points so hand-wobble can't inflate it past the threshold.
    """
    if path_len < 30.0 or not 1.02 <= path_len / chord <= 4.0:
        return None
    start, end = points[0], points[-1]
    max_dev = max(_distance_to_line(p, start, end) for p in points)
    if max_dev < max(3.0, diagonal * 0.03):
        return None
    control = _smooth_curve_control_points(points, diagonal)
    if len(control) < 2:
        return None
    control_points = _spread(control, ink)
    open_turn = _total_abs_turn(control_points, closed=False) / (2.0 * math.pi)
    return ("curve", control_points) if open_turn <= 1.25 else None


# ── Closed strokes ───────────────────────────────────────────────────


def _recognize_closed(  # noqa: C901
    points: list[Point],
    bbox: tuple[float, float, float, float],
    end_gap: float,
    path_len: float,
    ink: _Ink,
) -> tuple[str, list[Point]] | None:
    """A rectangle, triangle or ellipse, read off the outline's radial profile.

    The outline is resampled evenly, turned onto its principal axes and
    stretched to a unit box. There an ellipse is a flat radius, a box has
    four radial peaks (its corners) and a triangle three.
    """
    x_min, y_min, x_max, y_max = bbox
    w = x_max - x_min
    h = y_max - y_min
    if w < 12.0 or h < 12.0:
        return None

    closed_points = (
        points[:-1]
        if len(points) >= 4 and end_gap <= max(12.0, math.hypot(w, h) * 0.08)
        else points
    )
    if len(closed_points) < 4:
        return None
    if (path_len + end_gap) / (2.0 * (w + h)) > 2.75:
        return None

    resampled_world = _resample_closed_path(closed_points, 64)
    if len(resampled_world) != 64:
        return None
    # Measured on the even resampling, not on the samples as drawn: summed
    # over a unit or two per step, a stylus's tremor alone adds up to turns.
    turn_complexity = _total_abs_turn(
        [Point(x, y) for x, y in resampled_world], closed=True
    ) / (2.0 * math.pi)

    center_x = sum(x for x, _ in resampled_world) / len(resampled_world)
    center_y = sum(y for _, y in resampled_world) / len(resampled_world)

    cov_xx = 0.0
    cov_xy = 0.0
    cov_yy = 0.0
    for x, y in resampled_world:
        dx = x - center_x
        dy = y - center_y
        cov_xx += dx * dx
        cov_xy += dx * dy
        cov_yy += dy * dy
    inv_n = 1.0 / len(resampled_world)
    cov_xx *= inv_n
    cov_xy *= inv_n
    cov_yy *= inv_n

    trace = cov_xx + cov_yy
    det = cov_xx * cov_yy - cov_xy * cov_xy
    discr = max(0.0, 0.25 * trace * trace - det)
    eig1 = 0.5 * trace + math.sqrt(discr)

    if abs(cov_xy) > 1e-9:
        ux = eig1 - cov_yy
        uy = cov_xy
    elif cov_xx >= cov_yy:
        ux, uy = 1.0, 0.0
    else:
        ux, uy = 0.0, 1.0
    norm_u = math.hypot(ux, uy)
    if norm_u <= 1e-12:
        return None
    ux /= norm_u
    uy /= norm_u
    vx = -uy
    vy = ux

    local_points: list[tuple[float, float]] = []
    extent_x = 0.0
    extent_y = 0.0
    for x, y in resampled_world:
        dx = x - center_x
        dy = y - center_y
        lx = dx * ux + dy * uy
        ly = dx * vx + dy * vy
        local_points.append((lx, ly))
        extent_x = max(extent_x, abs(lx))
        extent_y = max(extent_y, abs(ly))

    if extent_x <= 1e-6 or extent_y <= 1e-6:
        return None

    # Spaced evenly around the *stretched* outline: spaced around the drawn
    # one, a long thin box gave each short side so few samples that its two
    # corners merged into one peak, and it read as an ellipse.
    normalized = _resample_closed_path(
        [Point(lx / extent_x, ly / extent_y) for lx, ly in local_points], 64
    )
    if len(normalized) != 64:
        return None
    radial = [math.hypot(nx, ny) for nx, ny in normalized]
    radial = _circular_smooth(radial, 5)
    mean_r = sum(radial) / len(radial)
    if mean_r <= 1e-6:
        return None
    std_r = math.sqrt(sum((r - mean_r) ** 2 for r in radial) / len(radial))
    flatness = std_r / mean_r
    amplitude = (max(radial) - min(radial)) / mean_r

    peak_indices = _strong_peak_indices(radial)

    signed_area = 0.0
    sample_count = len(normalized)
    for idx in range(sample_count):
        x0, y0 = normalized[idx]
        x1, y1 = normalized[(idx + 1) % sample_count]
        signed_area += (x0 * y1) - (x1 * y0)
    normalized_fill_ratio = abs(0.5 * signed_area) / 4.0

    if turn_complexity > 3.4 and not (
        flatness <= 0.11
        and amplitude <= 0.14
        and normalized_fill_ratio >= 0.66
        and len(peak_indices) <= 6
    ):
        return None

    peak_gap_cv: float | None = None
    if len(peak_indices) == 3:
        sorted_peaks = sorted(peak_indices)
        cyclic_gaps = [
            sorted_peaks[1] - sorted_peaks[0],
            sorted_peaks[2] - sorted_peaks[1],
            sample_count - sorted_peaks[2] + sorted_peaks[0],
        ]
        mean_gap = sum(cyclic_gaps) / len(cyclic_gaps)
        if mean_gap > 1e-9:
            std_gap = math.sqrt(
                sum((gap - mean_gap) ** 2 for gap in cyclic_gaps) / len(cyclic_gaps)
            )
            peak_gap_cv = std_gap / mean_gap

    four_corners = (
        len(peak_indices) == 4 and amplitude >= 0.2 and turn_complexity <= 1.9
    )
    # A box with one corner too rounded to peak: three uneven peaks around a
    # box's fill, where a triangle's would be even around less.
    rounded_corner = (
        len(peak_indices) == 3
        and normalized_fill_ratio >= 0.72
        and turn_complexity <= 1.9
        and amplitude >= 0.18
        and flatness >= 0.15
        and peak_gap_cv is not None
        and peak_gap_cv >= 0.20
    )
    if four_corners or rounded_corner:
        corners = _rectangle_vertices(resampled_world, bbox)
        return ("rectangle", _closed_ring(corners, ink))

    if (
        len(peak_indices) == 3
        and amplitude >= 0.24
        and flatness >= 0.14
        and normalized_fill_ratio <= 0.66
        and turn_complexity <= 2.05
        and (peak_gap_cv is None or peak_gap_cv <= 0.35)
    ):
        tri_vertices = [
            (
                center_x + nx * extent_x * ux + ny * extent_y * vx,
                center_y + nx * extent_x * uy + ny * extent_y * vy,
            )
            for nx, ny in (normalized[idx] for idx in peak_indices)
        ]
        tri_cx = sum(x for x, _ in tri_vertices) / 3.0
        tri_cy = sum(y for _, y in tri_vertices) / 3.0
        tri_vertices.sort(key=lambda p: math.atan2(p[1] - tri_cy, p[0] - tri_cx))
        return ("triangle", _closed_ring(tri_vertices, ink))

    ellipse_primary = (
        flatness <= 0.14
        and amplitude <= 0.33
        and len(peak_indices) <= 4
        and turn_complexity <= 2.55
        and normalized_fill_ratio >= 0.65
    )
    ellipse_fallback = (
        flatness <= 0.25
        and amplitude <= 0.42
        and len(peak_indices) <= 7
        and turn_complexity <= 3.05
        and normalized_fill_ratio >= 0.60
        and not (len(peak_indices) >= 4 and amplitude >= 0.22)
    )
    ellipse_high_turn_smooth = (
        turn_complexity <= 6.2
        and flatness <= 0.035
        and amplitude <= 0.08
        and normalized_fill_ratio >= 0.70
        and len(peak_indices) <= 2
    )
    if not (ellipse_primary or ellipse_fallback or ellipse_high_turn_smooth):
        return None

    diff = abs(extent_x - extent_y)
    max_extent = max(extent_x, extent_y)
    if max_extent > 0 and (diff / max_extent) <= 0.15:
        avg_extent = (extent_x + extent_y) / 2.0
        extent_x = avg_extent
        extent_y = avg_extent

    ellipse_vertices: list[tuple[float, float]] = []
    segments = 64
    for idx in range(segments):
        angle = (2.0 * math.pi * idx) / segments
        lx = math.cos(angle) * extent_x
        ly = math.sin(angle) * extent_y
        ellipse_vertices.append(
            (center_x + lx * ux + ly * vx, center_y + lx * uy + ly * vy)
        )
    return ("ellipse", _closed_ring(ellipse_vertices, ink))


def _rectangle_vertices(
    samples: list[tuple[float, float]], bbox: tuple[float, float, float, float]
) -> list[tuple[float, float]]:
    """The box's four corners, at its drawn angle, squared up when nearly square.

    Built on the tightest enclosing box rather than the axis-aligned one,
    which used to stand every tilted rectangle upright.  The ellipse branch
    has always kept its drawn angle (it rides the principal axes); this is the
    same promise for corners.
    """
    fit = _min_area_rect(samples)
    if fit is None:
        x_min, y_min, x_max, y_max = bbox
        fit = (
            (x_min + x_max) / 2.0,
            (y_min + y_max) / 2.0,
            1.0,
            0.0,
            (x_max - x_min) / 2.0,
            (y_max - y_min) / 2.0,
        )
    cx, cy, ux, uy, half_u, half_v = fit

    angle = math.degrees(math.atan2(uy, ux))
    residual = angle - round(angle / 90.0) * 90.0
    if abs(residual) <= ORIENTATION_SNAP_DEG:
        angle -= residual
    ux = math.cos(math.radians(angle))
    uy = math.sin(math.radians(angle))
    vx, vy = -uy, ux

    # Snap a near-square box to a perfect square, mirroring the
    # ellipse→circle snap.  Measured along the box's own sides,
    # so a tilted square reads as square.
    longer = max(half_u, half_v)
    if longer > 0 and (longer - min(half_u, half_v)) / longer <= 0.18:
        half_u = half_v = (half_u + half_v) / 2.0

    return [
        (
            cx + su * half_u * ux + sv * half_v * vx,
            cy + su * half_u * uy + sv * half_v * vy,
        )
        for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1))
    ]


def _min_area_rect(
    samples: list[tuple[float, float]],
) -> tuple[float, float, float, float, float, float] | None:
    """Tightest enclosing box as ``(cx, cy, ux, uy, half_u, half_v)``.

    Rotating calipers over the convex hull: a minimum-area rectangle always
    shares a side with a hull edge, so trying each edge in turn is exact.
    PCA is no substitute here — on a square the covariance is isotropic and
    its principal axis is whichever way the sampling noise leans.

    The frame is canonical: ``u`` is whichever of the box's four side
    directions lies within 45° of the canvas +x axis, so a box's angle is
    stable to read (and an upright one reports 0) rather than depending on
    which hull edge happened to win the tie.

    ``None`` when the samples are degenerate (collinear or coincident),
    which leaves the caller its axis-aligned fallback.
    """
    pts = sorted(set(samples))
    if len(pts) < 3:
        return None

    def hull_half(seq: list[tuple[float, float]]) -> list[tuple[float, float]]:
        out: list[tuple[float, float]] = []
        for px, py in seq:
            while len(out) >= 2:
                (ax, ay), (bx, by) = out[-2], out[-1]
                if (bx - ax) * (py - ay) - (by - ay) * (px - ax) > 0.0:
                    break
                out.pop()
            out.append((px, py))
        return out

    hull = hull_half(pts)[:-1] + hull_half(pts[::-1])[:-1]
    if len(hull) < 3:
        return None

    best: tuple[float, float, float, float, float, float] | None = None
    best_area = float("inf")
    for idx, (ax, ay) in enumerate(hull):
        bx, by = hull[(idx + 1) % len(hull)]
        ex = bx - ax
        ey = by - ay
        edge_len = math.hypot(ex, ey)
        if edge_len <= 1e-9:
            continue
        ex /= edge_len
        ey /= edge_len
        us = [x * ex + y * ey for x, y in hull]
        vs = [y * ex - x * ey for x, y in hull]
        u_min, u_max = min(us), max(us)
        v_min, v_max = min(vs), max(vs)
        area = (u_max - u_min) * (v_max - v_min)
        if area < best_area:
            best_area = area
            cu = (u_min + u_max) * 0.5
            cv = (v_min + v_max) * 0.5
            best = (
                cu * ex - cv * ey,
                cu * ey + cv * ex,
                ex,
                ey,
                (u_max - u_min) * 0.5,
                (v_max - v_min) * 0.5,
            )
    if best is None:
        return None

    cx, cy, ux, uy, half_u, half_v = best
    angle = math.atan2(uy, ux)
    quarter = round(angle / (math.pi * 0.5))
    if quarter % 2:  # u and v traded places
        half_u, half_v = half_v, half_u
    angle -= quarter * math.pi * 0.5
    return (cx, cy, math.cos(angle), math.sin(angle), half_u, half_v)


def _resample_closed_path(
    poly_points: list[Point], sample_count: int
) -> list[tuple[float, float]]:
    """*sample_count* points evenly spaced around the closed outline."""
    vertices = [(point.x, point.y) for point in poly_points]
    if (
        len(vertices) >= 2
        and math.hypot(
            vertices[0][0] - vertices[-1][0],
            vertices[0][1] - vertices[-1][1],
        )
        <= 1e-6
    ):
        vertices = vertices[:-1]
    if len(vertices) < 3:
        return []

    segment_lengths: list[float] = []
    cumulative = [0.0]
    for idx in range(len(vertices)):
        x0, y0 = vertices[idx]
        x1, y1 = vertices[(idx + 1) % len(vertices)]
        length = math.hypot(x1 - x0, y1 - y0)
        segment_lengths.append(length)
        cumulative.append(cumulative[-1] + length)
    total_length = cumulative[-1]
    if total_length <= 1e-6:
        return []

    step = total_length / sample_count
    samples: list[tuple[float, float]] = []
    seg_idx = 0
    for k in range(sample_count):
        target = k * step
        while seg_idx < len(segment_lengths) - 1 and cumulative[seg_idx + 1] < target:
            seg_idx += 1
        seg_len = segment_lengths[seg_idx]
        start_d = cumulative[seg_idx]
        ratio = 0.0 if seg_len <= 1e-12 else (target - start_d) / seg_len
        x0, y0 = vertices[seg_idx]
        x1, y1 = vertices[(seg_idx + 1) % len(vertices)]
        samples.append((x0 + (x1 - x0) * ratio, y0 + (y1 - y0) * ratio))
    return samples


def _circular_smooth(values: list[float], window: int) -> list[float]:
    """Moving average over a closed sequence (it wraps around)."""
    radius = max(0, window // 2)
    if radius == 0:
        return values[:]
    size = len(values)
    out: list[float] = []
    for idx in range(size):
        total = 0.0
        count = 0
        for off in range(-radius, radius + 1):
            total += values[(idx + off) % size]
            count += 1
        out.append(total / count)
    return out


def _strong_peak_indices(values: list[float]) -> list[int]:
    """Indices of the prominent, well-separated maxima of a closed sequence."""
    size = len(values)
    if size < 3:
        return []
    mean_value = sum(values) / size
    std_value = math.sqrt(sum((value - mean_value) ** 2 for value in values) / size)
    lookaround = max(3, size // 12)
    min_sep = max(6, size // 7)
    prominence_threshold = max(mean_value * 0.08, std_value * 0.8)

    candidates: list[tuple[float, int]] = []
    for idx in range(size):
        prev_v = values[(idx - 1) % size]
        curr_v = values[idx]
        next_v = values[(idx + 1) % size]
        if not (curr_v > prev_v and curr_v >= next_v):
            continue

        left_min = min(values[(idx - off) % size] for off in range(1, lookaround + 1))
        right_min = min(values[(idx + off) % size] for off in range(1, lookaround + 1))
        prominence = curr_v - max(left_min, right_min)
        if prominence >= prominence_threshold:
            candidates.append((prominence, idx))

    candidates.sort(reverse=True)
    selected: list[int] = []
    for _, idx in candidates:
        if all(_wrap_distance(idx, prev, size) >= min_sep for prev in selected):
            selected.append(idx)
    selected.sort()
    return selected


def _wrap_distance(a: int, b: int, size: int) -> int:
    d = abs(a - b)
    return min(d, size - d)


# ── The points a shape is made of ────────────────────────────────────


def _closed_ring(vertices: list[tuple[float, float]], ink: _Ink) -> list[Point]:
    """*vertices* as a closed ring of points: the first repeats at the end."""
    out: list[Point] = []
    count = len(vertices)
    duration = ink.t1 - ink.t0
    for idx, (x, y) in enumerate(vertices):
        out.append(Point(x, y, ink.pressure, ink.t0 + duration * (idx / count)))
    first_x, first_y = vertices[0]
    out.append(Point(first_x, first_y, ink.pressure, ink.t1))
    return out


def _spread(coords: list[tuple[float, float]], ink: _Ink) -> list[Point]:
    """*coords* as an open run of points, timestamps spread end to end."""
    denom = max(1, len(coords) - 1)
    return [
        Point(x, y, ink.pressure, ink.t0 + (ink.t1 - ink.t0) * (i / denom))
        for i, (x, y) in enumerate(coords)
    ]


# ── Preparing the drawn points ───────────────────────────────────────


def _preprocess(points: list[Point]) -> list[Point]:
    """The stroke thinned, its trailing pen-lift hook cut, lightly smoothed."""
    prepped = _thin(points)
    if len(prepped) < 3:
        return prepped
    return _moving_average(_trim_trailing_hook(prepped))


def _thin(points: list[Point]) -> list[Point]:
    """About 128 samples at most, spaced evenly along the path, ends kept.

    Spacing is measured from the last sample *kept*.  Measuring from the
    previous raw sample instead let a stroke whose every step is short —
    a stylus at 120 Hz, zoomed in, moves under a unit per sample — creep
    into a single point, which is why hold-to-snap worked with a trackpad
    and hardly ever with a pen.
    """
    if len(points) <= 3:
        return points

    min_step = max(1.6, _polyline_length(points) / 128)
    kept: list[Point] = [points[0]]
    for point in points[1:-1]:
        last = kept[-1]
        if math.hypot(point.x - last.x, point.y - last.y) >= min_step:
            kept.append(point)
    end = points[-1]
    # A stub of a last segment is all direction noise; the end takes its place.
    if len(kept) > 1 and math.hypot(end.x - kept[-1].x, end.y - kept[-1].y) < min_step:
        kept[-1] = end
    else:
        kept.append(end)
    return kept


def _trim_trailing_hook(points: list[Point]) -> list[Point]:
    """Cut the little hook a pen often draws as it lifts off a closed shape."""
    if len(points) < 10:
        return points

    xs = [point.x for point in points]
    ys = [point.y for point in points]
    diagonal = math.hypot(max(xs) - min(xs), max(ys) - min(ys))
    if diagonal <= 1e-6:
        return points

    start = points[0]
    end = points[-1]
    end_to_start = math.hypot(end.x - start.x, end.y - start.y)
    window = max(6, min(len(points) // 5, 20))
    scan_start = len(points) - window - 1

    best_idx = -1
    best_dist = float("inf")
    for idx in range(scan_start, len(points) - 1):
        point = points[idx]
        dist = math.hypot(point.x - start.x, point.y - start.y)
        if dist < best_dist:
            best_dist = dist
            best_idx = idx

    if best_idx <= 0:
        return points

    hook_path_len = 0.0
    for idx in range(best_idx + 1, len(points)):
        a = points[idx - 1]
        b = points[idx]
        hook_path_len += math.hypot(b.x - a.x, b.y - a.y)

    close_threshold = max(15.0, diagonal * 0.22)
    hook_len_threshold = max(20.0, diagonal * 0.26)
    if (
        best_dist <= close_threshold
        and end_to_start > best_dist * 1.2
        and hook_path_len <= hook_len_threshold
    ):
        return points[: best_idx + 1]

    return points


def _moving_average(points: list[Point]) -> list[Point]:
    """A three-point weighted average, ends pinned; short strokes left alone."""
    point_count = len(points)
    if point_count <= 8:
        return points

    side_weight = 0.25
    if point_count <= 20:
        side_weight = 0.2
    center_weight = 1.0 - (2.0 * side_weight)

    smoothed = [points[0]]
    for idx in range(1, point_count - 1):
        prev = points[idx - 1]
        cur = points[idx]
        nxt = points[idx + 1]
        smoothed.append(
            Point(
                prev.x * side_weight + cur.x * center_weight + nxt.x * side_weight,
                prev.y * side_weight + cur.y * center_weight + nxt.y * side_weight,
                cur.pressure,
                cur.timestamp,
            )
        )
    smoothed.append(points[-1])
    return smoothed


# ── Polyline geometry ────────────────────────────────────────────────


def _polyline_length(points: list[Point]) -> float:
    return sum(
        math.hypot(points[i].x - points[i - 1].x, points[i].y - points[i - 1].y)
        for i in range(1, len(points))
    )


def _distance_to_line(p: Point, a: Point, b: Point) -> float:
    """Distance from *p* to the infinite line through *a* and *b*."""
    dx = b.x - a.x
    dy = b.y - a.y
    denom = math.hypot(dx, dy)
    if denom <= 1e-6:
        return math.hypot(p.x - a.x, p.y - a.y)
    return abs(dy * p.x - dx * p.y + b.x * a.y - b.y * a.x) / denom


def _distance_to_segment(point: Point, start: Point, end: Point) -> float:
    dx = end.x - start.x
    dy = end.y - start.y
    denom = dx * dx + dy * dy
    if denom <= 1e-12:
        return math.hypot(point.x - start.x, point.y - start.y)
    t = ((point.x - start.x) * dx + (point.y - start.y) * dy) / denom
    t = max(0.0, min(1.0, t))
    proj_x = start.x + dx * t
    proj_y = start.y + dy * t
    return math.hypot(point.x - proj_x, point.y - proj_y)


def _rdp_simplify(points: list[Point], epsilon: float) -> list[Point]:
    """Ramer–Douglas–Peucker: the vertices that keep within *epsilon* of the path."""
    if len(points) <= 2:
        return points

    max_dist = 0.0
    max_idx = -1
    for idx in range(1, len(points) - 1):
        dist = _distance_to_segment(points[idx], points[0], points[-1])
        if dist > max_dist:
            max_dist = dist
            max_idx = idx

    if max_idx <= 0 or max_dist <= epsilon:
        return [points[0], points[-1]]

    left = _rdp_simplify(points[: max_idx + 1], epsilon)
    right = _rdp_simplify(points[max_idx:], epsilon)
    return left[:-1] + right


def _total_abs_turn(points: list[Point], *, closed: bool) -> float:
    """Sum of the absolute turning angles along the path, in radians."""
    if len(points) < 3:
        return 0.0

    vectors: list[tuple[float, float]] = []
    for idx in range(1, len(points)):
        dx = points[idx].x - points[idx - 1].x
        dy = points[idx].y - points[idx - 1].y
        if math.hypot(dx, dy) > 1e-6:
            vectors.append((dx, dy))
    if closed:
        dx = points[0].x - points[-1].x
        dy = points[0].y - points[-1].y
        if math.hypot(dx, dy) > 1e-6:
            vectors.append((dx, dy))

    if len(vectors) < 2:
        return 0.0

    total = 0.0
    count = len(vectors)
    limit = count if closed else count - 1
    for idx in range(limit):
        v1x, v1y = vectors[idx]
        v2x, v2y = vectors[(idx + 1) % count]
        cross = v1x * v2y - v1y * v2x
        dot = v1x * v2x + v1y * v2y
        total += abs(math.atan2(cross, dot))
    return total


def _smooth_curve_control_points(
    points: list[Point], diagonal: float
) -> list[tuple[float, float]]:
    """Sparse, smooth control points for a beautified freehand curve.

    Arc-length resampling to a handful of nodes plus shrink-free Taubin
    smoothing keeps the curve's overall path while erasing hand-wobble and
    local hiccups — the renderer then draws a centripetal Catmull-Rom spline
    through these nodes."""
    path_len = _polyline_length(points)
    spacing = max(9.0, diagonal * 0.07)
    count = int(round(path_len / spacing)) + 1
    count = max(4, min(count, 40))
    sampled = _resample_by_arc_length(points, count)
    # More nodes = finer sampling = more high-frequency content to wash out,
    # so scale the iteration count with node density (bounded).
    passes = max(4, min(10, len(sampled) // 3))
    return _taubin_smooth(sampled, passes)


def _resample_by_arc_length(
    points: list[Point], count: int
) -> list[tuple[float, float]]:
    """Evenly redistribute *count* samples along the path by arc length.

    Endpoints are preserved exactly; this strips the speed-dependent point
    clustering of raw input so a spline through the result follows the drawn
    trajectory without inheriting its jitter."""
    if count < 2 or len(points) < 2:
        return [(p.x, p.y) for p in points]
    cumulative = [0.0]
    for i in range(1, len(points)):
        cumulative.append(
            cumulative[-1]
            + math.hypot(points[i].x - points[i - 1].x, points[i].y - points[i - 1].y)
        )
    total = cumulative[-1]
    if total <= 1e-9:
        return [(points[0].x, points[0].y), (points[-1].x, points[-1].y)]
    out: list[tuple[float, float]] = []
    step = total / (count - 1)
    seg = 0
    for k in range(count):
        target = total if k == count - 1 else k * step
        while seg < len(points) - 2 and cumulative[seg + 1] < target:
            seg += 1
        seg_len = cumulative[seg + 1] - cumulative[seg]
        ratio = 0.0 if seg_len <= 1e-12 else (target - cumulative[seg]) / seg_len
        x = points[seg].x + (points[seg + 1].x - points[seg].x) * ratio
        y = points[seg].y + (points[seg + 1].y - points[seg].y) * ratio
        out.append((x, y))
    return out


def _taubin_smooth(
    nodes: list[tuple[float, float]],
    passes: int,
    lam: float = 0.55,
    mu: float = -0.58,
) -> list[tuple[float, float]]:
    """Shrink-free low-pass smoothing of an open polyline (endpoints pinned).

    A plain moving average drags an arc toward its chord, flattening the very
    curvature we want to keep. Taubin's λ/μ pair (a positive smoothing step
    followed by a negative 'un-shrink' step) strips high-frequency wobble and
    local hiccups while preserving the overall trajectory, so the result reads
    as a clean curve rather than a slightly-less-jittery one."""
    if len(nodes) < 5:
        return nodes
    pts = list(nodes)
    for _ in range(passes):
        for factor in (lam, mu):
            updated = [pts[0]]
            for i in range(1, len(pts) - 1):
                lx = (pts[i - 1][0] + pts[i + 1][0]) * 0.5 - pts[i][0]
                ly = (pts[i - 1][1] + pts[i + 1][1]) * 0.5 - pts[i][1]
                updated.append((pts[i][0] + factor * lx, pts[i][1] + factor * ly))
            updated.append(pts[-1])
            pts = updated
    return pts
