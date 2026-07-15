"""Frosted-glass floating panel (Apple-style 'vibrancy').

Qt stylesheets have no ``backdrop-filter``, so a real blur is faked: the caller
hands us a snapshot of whatever sits behind the panel, we Gaussian-blur it and
paint it under a translucent tint inside a rounded, frameless window.

On top of the blur, three cheap tricks sell it as *glass* rather than merely
translucent plastic: the tint picks up the average colour of the backdrop, the
rim re-draws the backdrop magnified so light appears to bend through the edge,
and the border is a specular gradient (lit from above) instead of a flat line.

:func:`paint_glass` is the shared material — any rounded, backdrop-fed widget
can call it from ``paintEvent``.
"""
from __future__ import annotations

from PyQt6.QtCore import Qt, QRectF
from PyQt6.QtGui import (
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import QVBoxLayout, QWidget

RIM = 9.0  # width of the refracting edge band, in px
RIM_MAGNIFY = 0.05  # how much the rim blows the backdrop up
TINT_PICKUP = 0.22  # how far the tint drifts toward the backdrop's colour


def blur_pixmap(src: QPixmap, radius: float = 18.0) -> QPixmap:
    """Soft-blur *src* by downscaling then upscaling with smooth filtering.

    Done in raw device pixels so it stays perfectly aligned (and correctly
    scaled) on HiDPI screens — unlike ``QGraphicsBlurEffect``, which shifts the
    image when the source has a device-pixel-ratio > 1.
    """
    if src.isNull():
        return src
    dpr = src.devicePixelRatio()
    img = src.toImage()
    img.setDevicePixelRatio(1.0)  # operate on real device pixels
    w, h = img.width(), img.height()
    factor = max(2, round(radius / 5) + 1)
    small = img.scaled(
        max(1, w // factor),
        max(1, h // factor),
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    blurred = small.scaled(
        w,
        h,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    out = QPixmap.fromImage(blurred)
    out.setDevicePixelRatio(dpr)
    return out


def mean_color(pixmap: QPixmap | None) -> QColor | None:
    """Average colour of *pixmap*, via a 1x1 smooth downscale.

    Call once per backdrop change and cache it — never from ``paintEvent``.
    """
    if pixmap is None or pixmap.isNull():
        return None
    one = pixmap.toImage().scaled(
        1,
        1,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    return one.pixelColor(0, 0)


def css_color(color: QColor) -> str:
    """The QSS literal for *color*, alpha included."""
    return f"rgba({color.red()}, {color.green()}, {color.blue()}, {color.alpha()})"


def tinted(base: QColor, mean: QColor | None, k: float = TINT_PICKUP) -> QColor:
    """Pull the frost part-way toward whatever colour sits behind it."""
    if mean is None or mean.alpha() == 0:
        return base
    return QColor(
        round(base.red() * (1 - k) + mean.red() * k),
        round(base.green() * (1 - k) + mean.green() * k),
        round(base.blue() * (1 - k) + mean.blue() * k),
        base.alpha(),
    )


def _paint_rim(
    p: QPainter, path: QPainterPath, rect: QRectF, radius: float, backdrop: QPixmap
) -> None:
    """Bend the backdrop through the edge, the way a real lens would."""
    inner_r = max(1.0, radius - RIM)
    inner = QPainterPath()
    inner.addRoundedRect(rect.adjusted(RIM, RIM, -RIM, -RIM), inner_r, inner_r)
    p.save()
    p.setClipPath(path.subtracted(inner))
    dx = rect.width() * RIM_MAGNIFY / 2
    dy = rect.height() * RIM_MAGNIFY / 2
    p.setOpacity(0.55)
    p.drawPixmap(rect.adjusted(-dx, -dy, dx, dy).toRect(), backdrop)
    p.restore()


def _edge_pen(rect: QRectF, dark: bool) -> QPen:
    """Lit from above: brightest along the top arc, a softer glint underneath.

    Both ends of the gradient stay bright — a dark bottom stop traces the
    lower arc as a hard grey outline, which reads as plastic, not glass.
    Definition below comes from the drop shadow instead.
    """
    grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    if dark:
        grad.setColorAt(0.0, QColor(255, 255, 255, 115))
        grad.setColorAt(0.5, QColor(255, 255, 255, 30))
        grad.setColorAt(1.0, QColor(255, 255, 255, 60))
    else:
        grad.setColorAt(0.0, QColor(255, 255, 255, 200))
        grad.setColorAt(0.5, QColor(150, 138, 120, 60))
        grad.setColorAt(1.0, QColor(255, 255, 255, 165))
    return QPen(grad, 1.2)


def paint_glass(
    p: QPainter,
    rect: QRectF,
    radius: float,
    backdrop: QPixmap | None,
    tint: QColor,
    dark: bool,
) -> None:
    """Paint the full glass material into *rect* (already inset by half a px)."""
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    # The rim blows the backdrop up, and callers may hand us one that isn't a
    # pixel-exact match for *rect*; without this those rescales come out blocky.
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)

    p.setClipPath(path)
    if backdrop is not None and not backdrop.isNull():
        p.drawPixmap(rect.toRect(), backdrop)
    p.fillRect(rect, tint)  # frosted, but still legible
    if backdrop is not None and not backdrop.isNull():
        _paint_rim(p, path, rect, radius, backdrop)
    sheen = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    sheen.setColorAt(0.0, QColor(255, 255, 255, 40 if dark else 90))
    sheen.setColorAt(0.45, QColor(255, 255, 255, 0))
    p.fillRect(rect, sheen)
    p.setClipping(False)

    p.setPen(_edge_pen(rect, dark))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(path)


class GlassPopup(QWidget):
    """Frameless, translucent, rounded panel showing a blurred backdrop.

    Put the real content (a list, etc.) inside via :meth:`set_content`; feed a
    fresh backdrop snapshot with :meth:`set_backdrop` each time it moves.
    """

    MARGIN = 6

    def __init__(self, radius: int = 13) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._radius = radius
        self._dark = False
        self._backdrop: QPixmap | None = None
        self._backdrop_mean: QColor | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(self.MARGIN, self.MARGIN, self.MARGIN, self.MARGIN)
        lay.setSpacing(0)

    def set_content(self, widget: QWidget) -> None:
        self.layout().addWidget(widget)

    def set_theme(self, dark: bool) -> None:
        if dark != self._dark:
            self._dark = dark
            self.update()

    def set_backdrop(self, pixmap: QPixmap | None) -> None:
        self._backdrop = pixmap
        self._backdrop_mean = mean_color(pixmap)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        base = QColor(28, 28, 26, 170) if self._dark else QColor(252, 251, 247, 165)
        paint_glass(
            p,
            QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5),
            self._radius,
            self._backdrop,
            tinted(base, self._backdrop_mean),
            self._dark,
        )
        p.end()
