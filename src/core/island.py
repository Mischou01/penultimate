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

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap

from .glass_popup import is_plain, paint_glass, radius_for

MARGIN = 10  # gap from the window edge; also the room the shadow falls into
RADIUS = 18.0

_SPREAD = 7  # how far the shadow reaches, in px
_PEAK_ALPHA = 34
# Plain mode keeps a shadow, just a tight one. Dropping it entirely was worse:
# with no blur either, a panel over the canvas has nothing left to say it is in
# front, and the hairline alone reads as a rectangle drawn *on* the page.
_PLAIN_SPREAD = 3
_PLAIN_PEAK_ALPHA = 18
# The shadow is static per size, but repainted on every pill-animation frame —
# stroking its 7 antialiased rings dominated those frames, so render once and
# blit. Few distinct sizes are ever live (toolbar, sidebar, a menu or two).
_cache: dict[tuple, QPixmap] = {}
_CACHE_MAX = 12
_PAD = _SPREAD + 2


def _spread() -> tuple[int, int]:
    """How far the shadow reaches and how dark it starts, per interface style."""
    if is_plain():
        return _PLAIN_SPREAD, _PLAIN_PEAK_ALPHA
    return _SPREAD, _PEAK_ALPHA


def _stroke_rings(p: QPainter, rect: QRectF, radius: float, dark: bool) -> None:
    p.setBrush(Qt.BrushStyle.NoBrush)
    spread, peak_alpha = _spread()
    peak = peak_alpha * (1.6 if dark else 1.0)
    # The rings hang 1.5 px low, so under the bottom edge the first one starts
    # a pixel and a half clear of the panel: without this fill that strip of
    # bare paper read as a second outline.
    gap = QPainterPath()
    gap.addRoundedRect(rect.adjusted(-0.5, 1.0, 0.5, 2.0), radius + 0.5, radius + 0.5)
    panel = QPainterPath()
    panel.addRoundedRect(rect, radius, radius)
    p.fillPath(gap.subtracted(panel), QColor(0, 0, 0, round(peak * (spread / (spread + 1.0)) ** 2.0)))
    for i in range(spread, 0, -1):
        alpha = peak * (1.0 - i / (spread + 1.0)) ** 2.0
        p.setPen(QPen(QColor(0, 0, 0, round(alpha)), 1.0))
        ring = rect.adjusted(-i, -i + 1.5, i, i + 1.5)
        p.drawRoundedRect(ring, radius + i, radius + i)


def paint_shadow(p: QPainter, rect: QRectF, radius: float, dark: bool) -> None:
    """Soft drop shadow around *rect*, faded quadratically outward."""
    radius = radius_for(radius)
    device = p.device()
    dpr = device.devicePixelRatioF() if device is not None else 1.0
    key = (
        round(rect.width() * 4),
        round(rect.height() * 4),
        round(radius * 2),
        dark,
        round(dpr * 100),
        is_plain(),  # or the old spread survives the switch as a stale pixmap
    )
    pm = _cache.get(key)
    if pm is None:
        w = math.ceil(rect.width()) + 2 * _PAD
        h = math.ceil(rect.height()) + 2 * _PAD
        pm = QPixmap(round(w * dpr), round(h * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        _stroke_rings(
            painter, QRectF(_PAD, _PAD, rect.width(), rect.height()), radius, dark
        )
        painter.end()
        if len(_cache) >= _CACHE_MAX:
            _cache.clear()
        _cache[key] = pm
    p.drawPixmap(QPointF(rect.x() - _PAD, rect.y() - _PAD), pm)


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
