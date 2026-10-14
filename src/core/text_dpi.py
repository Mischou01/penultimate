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



def _print_scale() -> float:
    """What Qt multiplies a layout's pixel lengths by: the layout device's dpi
    over the screen's, meant for printing. 1 on a desktop, 4/3 on a phone."""
    screen = QGuiApplication.primaryScreen()
    return DPI / round(screen.logicalDotsPerInchY()) if screen is not None else 1.0


def image_size(width: int, height: int) -> tuple[int, int]:
    """The size of image a layout gives *width* × *height* of room.

    Qt scales an inline image by :func:`_print_scale` and rounds to whole
    pixels, so the image is the smallest whose rounded size is not short of
    the room: exact on the phone for three widths in four, a pixel over for
    the rest. Rounding up instead overshot by a pixel more often.
    """
    scale = _print_scale()
    if scale == 1.0:
        return width, height
    return _fit(width, scale), _fit(height, scale)


def _fit(px: int, scale: float) -> int:
    return max(1, math.ceil((px - 0.5) / scale))


def length(px: float) -> float:
    """The length to give a document setting so its layout comes out *px*.

    Qt scales indents like images, which made every indent a third wider on
    the phone.
    """
    return px / _print_scale()


def tab_stop(px: float) -> float:
    """The tab stop distance that spaces a layout's tabs *px* apart.

    Scaled like an indent, but by the ratio held in 64ths (Qt's fixed point):
    4/3 there is 85/64, and stops a hair short drifted across the line until a
    tab after a formula jumped to the next one.
    """
    return px / (round(_print_scale() * 64) / 64)
