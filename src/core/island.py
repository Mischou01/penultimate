"""Floating chrome: the toolbar and sidebar drawn as detached glass islands.

The panels sit *beside* the canvas rather than over it, so nothing they cover
has to be repainted while the canvas pans — the shadow falls on the window
background, which is static. That also rules out ``QGraphicsDropShadowEffect``:
it re-renders its whole source widget into a pixmap and Gaussian-blurs it on
every repaint, which the sliding pill would trigger on each animation frame.
Stroking a handful of fading rounded rects costs a fraction of that and is
indistinguishable at these radii.
"""
from __future__ import annotations

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen

from .glass_popup import paint_glass

MARGIN = 10  # gap from the window edge; also the room the shadow falls into
RADIUS = 18.0

_SPREAD = 7  # how far the shadow reaches, in px
_PEAK_ALPHA = 34


def paint_shadow(p: QPainter, rect: QRectF, radius: float, dark: bool) -> None:
    """Soft drop shadow around *rect*, faded quadratically outward."""
    p.setBrush(Qt.BrushStyle.NoBrush)
    peak = _PEAK_ALPHA * (1.6 if dark else 1.0)
    for i in range(_SPREAD, 0, -1):
        alpha = peak * (1.0 - i / (_SPREAD + 1.0)) ** 2.0
        p.setPen(QPen(QColor(0, 0, 0, round(alpha)), 1.0))
        ring = rect.adjusted(-i, -i + 1.5, i, i + 1.5)
        p.drawRoundedRect(ring, radius + i, radius + i)


def paint_island(
    p: QPainter,
    rect: QRectF,
    tint: QColor,
    dark: bool,
    radius: float = RADIUS,
) -> None:
    """Paint a floating panel: shadow, then the shared glass material."""
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    paint_shadow(p, rect, radius, dark)
    paint_glass(p, rect, radius, None, tint, dark)
