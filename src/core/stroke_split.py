"""Cutting the part of a stroke an eraser swept over, keeping the rest.

The partial eraser's geometry, kept free of Qt items so it can be tested on
plain points. A swipe sample is a capsule — the segment the eraser travelled,
widened by its reach — and a stroke is a polyline through its points. What the
capsule covers is cut out exactly, at the capsule's edge rather than at the
nearest sample, so the gap is as wide as the eraser whatever the spacing of
the points.
"""

from __future__ import annotations

import math

from ..model.stroke import Point

# Pieces shorter than this (scene units) would be specks of ink left behind.
_MIN_PIECE = 0.75


def _lerp(p: Point, q: Point, t: float) -> Point:
    return Point(
        p.x + (q.x - p.x) * t,
        p.y + (q.y - p.y) * t,
        p.pressure + (q.pressure - p.pressure) * t,
        p.timestamp + (q.timestamp - p.timestamp) * t,
    )


def _disk_interval(
    px: float, py: float, dx: float, dy: float, cx: float, cy: float, r: float
) -> tuple[float, float] | None:
    """Where the line p + t·d lies inside the disk (c, r)."""
    a = dx * dx + dy * dy
    fx, fy = px - cx, py - cy
    b = 2.0 * (fx * dx + fy * dy)
    c = fx * fx + fy * fy - r * r
    if a < 1e-12:
        return (-math.inf, math.inf) if c <= 0.0 else None
    disc = b * b - 4.0 * a * c
    if disc < 0.0:
        return None
    root = math.sqrt(disc)
    return ((-b - root) / (2.0 * a), (-b + root) / (2.0 * a))


def _band_interval(
    px: float, py: float, dx: float, dy: float,
    ax: float, ay: float, ux: float, uy: float, length: float, r: float,
) -> tuple[float, float] | None:
    """Where the line p + t·d lies in the capsule's straight middle: along
    the axis between 0 and *length*, across it within *r*."""
    lo, hi = -math.inf, math.inf
    # Along (u) and across (v) the eraser's path: both linear in t.
    u0 = (px - ax) * ux + (py - ay) * uy
    du = dx * ux + dy * uy
    v0 = -(px - ax) * uy + (py - ay) * ux
    dv = -dx * uy + dy * ux
    for start, step, low, high in ((u0, du, 0.0, length), (v0, dv, -r, r)):
        if abs(step) < 1e-12:
            if not low <= start <= high:
                return None
            continue
        t1, t2 = (low - start) / step, (high - start) / step
        if t1 > t2:
            t1, t2 = t2, t1
        lo, hi = max(lo, t1), min(hi, t2)
        if lo > hi:
            return None
    return lo, hi


def covered_span(
    p: Point, q: Point, a: tuple[float, float], b: tuple[float, float], reach: float
) -> tuple[float, float] | None:
    """The part of segment p→q (as t in [0, 1]) inside the capsule a–b.

    The capsule is convex, so that part is a single interval: the union of
    what the two end disks and the band between them each cover.
    """
    px, py = p.x, p.y
    dx, dy = q.x - px, q.y - py
    ax, ay = a
    bx, by = b
    spans = [
        _disk_interval(px, py, dx, dy, ax, ay, reach),
        _disk_interval(px, py, dx, dy, bx, by, reach),
    ]
    length = math.hypot(bx - ax, by - ay)
    if length > 1e-9:
        ux, uy = (bx - ax) / length, (by - ay) / length
        spans.append(_band_interval(px, py, dx, dy, ax, ay, ux, uy, length, reach))
    spans = [s for s in spans if s is not None]
    if not spans:
        return None
    lo = max(0.0, min(s[0] for s in spans))
    hi = min(1.0, max(s[1] for s in spans))
    return (lo, hi) if lo < hi else None


def _length(points: list[Point]) -> float:
    return sum(
        math.hypot(q.x - p.x, q.y - p.y) for p, q in zip(points, points[1:])
    )


def cut(
    points: list[Point], a: tuple[float, float], b: tuple[float, float], reach: float
) -> list[list[Point]] | None:
    """*points* with the capsule a–b cut out: the pieces left, in order.

    None when the capsule misses the stroke, so the caller can leave it be;
    an empty list when nothing is left of it.
    """
    if not points:
        return None
    if len(points) == 1:
        lone = points[0]
        return [] if covered_span(lone, lone, a, b, reach) is not None else None
    pieces: list[list[Point]] = []
    current: list[Point] = [points[0]]
    touched = False
    for p, q in zip(points, points[1:]):
        span = covered_span(p, q, a, b, reach)
        if span is None:
            current.append(q)
            continue
        touched = True
        lo, hi = span
        if lo > 0.0:
            current.append(_lerp(p, q, lo))
        if len(current) >= 2 and _length(current) >= _MIN_PIECE:
            pieces.append(current)
        current = [_lerp(p, q, hi), q] if hi < 1.0 else [q]
    if not touched:
        return None
    if len(current) >= 2 and _length(current) >= _MIN_PIECE:
        pieces.append(current)
    first, last = points[0], points[-1]
    if (
        len(pieces) >= 2
        and (first.x, first.y) == (last.x, last.y)
        and pieces[0][0] is first
        and pieces[-1][-1] is last
    ):
        # A closed outline cut once is one piece, not two meeting where the
        # outline happened to start.
        pieces[0] = pieces.pop() + pieces[0][1:]
    return pieces


def densify(points: list[Point], spacing: float) -> list[Point]:
    """*points* with extra ones along any gap wider than *spacing*.

    A shape's straight sides are two points apart. Cut into freehand pieces
    they would be smoothed into curves; close-set points keep them straight.
    """
    if len(points) < 2:
        return list(points)
    out = [points[0]]
    for p, q in zip(points, points[1:]):
        steps = int(math.hypot(q.x - p.x, q.y - p.y) // spacing)
        for i in range(1, steps + 1):
            out.append(_lerp(p, q, i / (steps + 1)))
        out.append(q)
    return out
