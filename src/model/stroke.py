"""Data model for pen strokes.

A stroke is a sequence of points captured from a stylus or mouse,
with optional pressure at each point. Strokes are the atomic drawing
unit on the canvas.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Self


@dataclass(slots=True)
class Point:
    """A single sampled point in a stroke."""

    x: float
    y: float
    pressure: float = 1.0  # 0.0–1.0
    timestamp: float = 0.0  # seconds since stroke start


@dataclass
class Stroke:
    """A complete pen stroke (pen-down → pen-up).

    Attributes:
        uid:        Unique identifier.
        points:     Raw sampled points.
        color:      Hex color string, e.g. "#000000".
        base_width: Base pen width in scene units.  The rendered width
                    at any point equals ``base_width * point.pressure``.
        tool:       Which tool produced this ("pen", "highlighter").
        filled:     A closed stroke's inside is tinted.
        fill_color: The tint, when it is not the stroke's own colour.
        created_at: Unix timestamp of creation.
    """

    uid: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    points: list[Point] = field(default_factory=list)
    color: str = "#000000"
    base_width: float = 2.5
    tool: str = "pen"
    line_style: str = "solid"
    shape: str | None = None
    # Total turn applied since the stroke was drawn.  The points are already
    # rotated — this is what the selection overlay reads back so a second
    # rotation continues from where the last one left off instead of from 0.
    rotation: float = 0.0
    filled: bool = False
    fill_color: str | None = None
    parent_uid: str | None = None
    created_at: float = field(default_factory=time.time)

    # ── Mutation helpers ─────────────────────────────────────────────
    def add_point(self, x: float, y: float, pressure: float = 1.0) -> None:
        t = time.time() - self.created_at
        self.points.append(Point(x, y, pressure, t))

    def is_empty(self) -> bool:
        # A single point is a valid dot; only zero points is "nothing drawn".
        return len(self.points) == 0

    # ── Bounding box (for spatial indexing / culling) ────────────────
    def bounding_rect(self) -> tuple[float, float, float, float]:
        """Return (x, y, w, h) bounding rectangle."""
        if not self.points:
            return (0.0, 0.0, 0.0, 0.0)
        xs = [p.x for p in self.points]
        ys = [p.y for p in self.points]
        pad = self.base_width
        x_min, x_max = min(xs) - pad, max(xs) + pad
        y_min, y_max = min(ys) - pad, max(ys) + pad
        return (x_min, y_min, x_max - x_min, y_max - y_min)

    # ── Serialization ────────────────────────────────────────────────
    def to_dict(self) -> dict:
        d = {
            "uid": self.uid,
            "color": self.color,
            "base_width": self.base_width,
            "tool": self.tool,
            "line_style": self.line_style,
            "shape": self.shape,
            "rotation": self.rotation,
            "parent_uid": self.parent_uid,
            "created_at": self.created_at,
        }
        if self.filled:
            d["filled"] = True
        if self.fill_color:
            d["fill_color"] = self.fill_color
        d["points"] = [(p.x, p.y, p.pressure, p.timestamp) for p in self.points]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> Self:
        s = cls(
            uid=d["uid"],
            color=d["color"],
            base_width=d["base_width"],
            tool=d.get("tool", "pen"),
            line_style=d.get("line_style", "solid"),
            shape=d.get("shape"),
            rotation=float(d.get("rotation", 0.0)),
            filled=bool(d.get("filled", False)),
            fill_color=d.get("fill_color") or None,
            parent_uid=d.get("parent_uid"),
            created_at=d.get("created_at", 0.0),
        )
        s.points = []
        for t in d["points"]:
            x, y = t[0], t[1]
            pressure = t[2] if len(t) >= 3 else 1.0
            timestamp = t[3] if len(t) >= 4 else 0.0
            s.points.append(Point(x, y, pressure, timestamp))
        return s
