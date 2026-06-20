"""Frosted-glass floating panel (Apple-style 'vibrancy').

Qt stylesheets have no ``backdrop-filter``, so a real blur is faked: the caller
hands us a snapshot of whatever sits behind the panel, we Gaussian-blur it and
paint it under a translucent tint inside a rounded, frameless window.
"""
from __future__ import annotations

from PyQt6.QtCore import Qt, QRectF
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import QVBoxLayout, QWidget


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
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, self._radius, self._radius)

        p.setClipPath(path)
        if self._backdrop is not None and not self._backdrop.isNull():
            p.drawPixmap(self.rect(), self._backdrop)
        # Frosted tint over the blurred backdrop — see-through but legible.
        tint = QColor(28, 28, 26, 170) if self._dark else QColor(252, 251, 247, 165)
        p.fillRect(self.rect(), tint)
        p.setClipping(False)

        # Hairline edge so the glass reads as a distinct surface.
        border = QColor(255, 255, 255, 50) if self._dark else QColor(120, 110, 95, 80)
        p.setPen(QPen(border, 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        p.end()
