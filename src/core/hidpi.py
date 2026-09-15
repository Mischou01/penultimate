"""Pixmaps painted for the screen they end up on.

A ``QPixmap(24, 24)`` holds one pixel per point. A screen with two or three
device pixels to the point stretches it to fit, and every edge of an icon goes
soft. Painting at the screen's own ratio keeps the art at full resolution; the
drawing code is unchanged, because a painter on a pixmap that carries a device
pixel ratio still works in points.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QPixmap


def screen_ratio() -> float:
    """Device pixels per point on the densest screen the app draws to."""
    app = QGuiApplication.instance()
    return max(1.0, float(app.devicePixelRatio())) if app is not None else 1.0


def blank_pixmap(width: int, height: int | None = None) -> QPixmap:
    """A transparent pixmap *width* by *height* points, at full screen density."""
    ratio = screen_ratio()
    pix = QPixmap(round(width * ratio), round((height or width) * ratio))
    pix.setDevicePixelRatio(ratio)
    pix.fill(Qt.GlobalColor.transparent)
    return pix
