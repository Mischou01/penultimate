"""The ready-made figures: their names, sizes and outlines.

Free of Qt, so the MCP server places the same ones the Insert menu does (see
core/figures). Each is one ordinary stroke of a kind both apps already draw:
"axes", "ellipse", "rectangle", or the closed polygon "triangle" stands for.
So a figure erases, fills, recolours and syncs like ink that snapped to a shape.
"""

from __future__ import annotations

import math

from .stroke import Point, Stroke

# kind: (name in the menu, size when placed with a tap)
FIGURES: dict[str, tuple[str, tuple[float, float]]] = {
    "axes_3d": ("3D axes", (260.0, 260.0)),
    "axes_2d": ("2D axes", (260.0, 260.0)),
    "rectangle": ("Rectangle", (200.0, 130.0)),
    "ellipse": ("Circle", (150.0, 150.0)),
    "triangle": ("Triangle", (160.0, 138.6)),
    "right_triangle": ("Right triangle", (180.0, 120.0)),
    "rhombus": ("Rhombus", (130.0, 180.0)),
    "trapezoid": ("Trapezoid", (200.0, 120.0)),
    "parallelogram": ("Parallelogram", (220.0, 120.0)),
    "pentagon": ("Pentagon", (152.2, 144.7)),
    "hexagon": ("Hexagon", (160.0, 138.6)),
    "star": ("Star", (152.2, 144.7)),
    "cube": ("Cube", (170.0, 170.0)),
    "cylinder": ("Cylinder", (130.0, 180.0)),
    "cone": ("Cone", (150.0, 180.0)),
    "sphere": ("Sphere", (150.0, 150.0)),
}
# Stretching one of these would stop it being regular.
_REGULAR = {"pentagon": 5, "hexagon": 6}
KEEPS_PROPORTIONS = {*_REGULAR, "star", "sphere"}
_AXES = {"axes_3d", "axes_2d"}
_SOLIDS = {"cube", "cylinder", "cone", "sphere"}


def _arc(
    cx: float, cy: float, rx: float, ry: float, start: int, end: int
) -> list[tuple[float, float]]:
    """From *start* to *end* degrees, 0 on the right and 90 at the foot."""
    count = abs(end - start) * 64 // 360
    angles = [math.radians(start + (end - start) * i / count) for i in range(count + 1)]
    return [(cx + rx * math.cos(a), cy + ry * math.sin(a)) for a in angles]


def _solid(kind: str, w: float, h: float) -> list[tuple[float, float]]:
    """A solid's visible edges as one line: round its outline once, and there
    and back along each edge inside, so that a fill covers all of it."""
    if kind == "cube":
        d = 0.3 * min(w, h)
        near = (w - d, d)  # the corner where the three faces meet
        return [
            (0.0, h), (w - d, h), near, (w - d, h), (w, h - d), (w, 0.0), near,
            (w, 0.0), (d, 0.0), (0.0, d), near, (0.0, d),
        ]
    if kind == "sphere":
        front = _arc(w / 2, h / 2, w / 2, h * 0.16, 0, 180)
        return _arc(w / 2, h / 2, w / 2, h / 2, 0, 360) + front + front[::-1]
    r = min(0.16 * w, 0.25 * h)
    foot = _arc(w / 2, h - r, w / 2, r, 0, 180)
    if kind == "cone":
        return [(w / 2, 0.0), *foot]
    rim = _arc(w / 2, r, w / 2, r, 0, 180)
    return [*_arc(w / 2, r, w / 2, r, 180, 360), *rim, *rim[::-1], *foot]


def corners(kind: str, w: float, h: float) -> list[tuple[float, float]]:
    if kind == "axes_3d":
        # The axis coming forward keeps its 45° whatever the proportions.
        d = 0.3 * min(w, h)
        return [(d, 0.0), (d, h - d), (w, h - d), (0.0, h)]
    if kind == "axes_2d":
        # Up and right come first: they get the arrowheads.
        x, y = w / 2, h / 2
        return [(x, 0.0), (x, y), (w, y), (x, h), (0.0, y)]
    if kind == "trapezoid":
        return [(0.22 * w, 0.0), (0.78 * w, 0.0), (w, h), (0.0, h)]
    if kind == "parallelogram":
        return [(0.25 * w, 0.0), (w, 0.0), (0.75 * w, h), (0.0, h)]
    if kind == "rectangle":
        return [(0.0, 0.0), (w, 0.0), (w, h), (0.0, h)]
    if kind == "ellipse":
        return _arc(w / 2, h / 2, w / 2, h / 2, 0, 360)[:-1]
    if kind == "triangle":
        return [(w / 2, 0.0), (w, h), (0.0, h)]
    if kind == "right_triangle":
        return [(0.0, 0.0), (w, h), (0.0, h)]
    if kind == "rhombus":
        return [(w / 2, 0.0), (w, h / 2), (w / 2, h), (0.0, h / 2)]
    if kind in _SOLIDS:
        return _solid(kind, w, h)
    n = 10 if kind == "star" else _REGULAR[kind]
    first = -90.0 if n % 2 or kind == "star" else -90.0 - 180.0 / n  # a side on the ground
    ring = [math.radians(first + 360.0 * i / n) for i in range(n)]
    # Every other point of a star is where two of its lines cross.
    reach = [0.382 if kind == "star" and i % 2 else 1.0 for i in range(n)]
    xs = [r * math.cos(a) for r, a in zip(reach, ring)]
    ys = [r * math.sin(a) for r, a in zip(reach, ring)]
    sx, sy = w / (max(xs) - min(xs)), h / (max(ys) - min(ys))
    return [((x - min(xs)) * sx, (y - min(ys)) * sy) for x, y in zip(xs, ys)]


def figure_stroke(kind: str, x: float, y: float, w: float, h: float, **style) -> Stroke:
    """*kind* filling that box; *style* is the stroke's colour, width and line."""
    line = corners(kind, w, h)
    if kind not in _AXES:
        line.append(line[0])
    points = [Point(x + px, y + py) for px, py in line]
    shape = "axes" if kind in _AXES else kind if kind in ("rectangle", "ellipse") else "triangle"
    return Stroke(points=points, shape=shape, **style)
