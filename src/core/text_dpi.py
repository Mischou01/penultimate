"""The one resolution text boxes are laid out at, on every device.

A point size becomes pixels through the screen's logical dpi, and that differs
between devices: 96 on a desktop, 72 on Android. Laid out against the screen,
the same box set its text a quarter smaller on the phone — while equations,
which size themselves in pixels at 96 dpi, stayed put, so lines wrapped in
different places on each device. Measuring everything against one fixed device
keeps a page identical wherever it is opened.
"""

from __future__ import annotations

import math

from PySide6.QtGui import QFont, QFontMetricsF, QGuiApplication, QImage

DPI = 96

_device: QImage | None = None


def layout_device() -> QImage:
    global _device
    if _device is None:
        _device = QImage(1, 1, QImage.Format.Format_ARGB32_Premultiplied)
        dots_per_metre = round(DPI / 0.0254)
        _device.setDotsPerMeterX(dots_per_metre)
        _device.setDotsPerMeterY(dots_per_metre)
    return _device


def metrics(font: QFont) -> QFontMetricsF:
    """*font*'s metrics as a text box's layout measures them."""
    return QFontMetricsF(font, layout_device())


def image_size(width: int, height: int) -> tuple[int, int]:
    """The size of image a layout gives *width* × *height* of room.

    Qt scales an inline image by the layout device's dpi over the screen's —
    meant for printing — and truncates to whole screen pixels on the way, so
    the image is sized in screen pixels and rounded up.
    """
    screen = QGuiApplication.primaryScreen()
    scale = DPI / screen.logicalDotsPerInchY() if screen is not None else 1.0
    if scale == 1.0:
        return width, height
    return max(1, math.ceil(width / scale)), max(1, math.ceil(height / scale))
