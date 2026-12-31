"""Frosted-glass floating panel (Apple-style 'vibrancy').

Qt stylesheets have no ``backdrop-filter``, so a real blur is faked: the caller
hands us a snapshot of whatever sits behind the panel, we Gaussian-blur it and
paint it under a translucent tint inside a rounded, frameless window.

On top of the blur, the colour behind comes through, the edge bends what is
behind it like a lens (see :mod:`glass_lens`), and light catches the rim from
one direction instead of a flat 1px border tracing it.

:func:`paint_glass` is the shared material — any rounded, backdrop-fed widget
can call it from ``paintEvent``. It is also the switch: :func:`set_transparency`
at 0 puts every one of those widgets onto a flat surface instead, without any of
them knowing, which is why the plain interface costs no call-site changes.
"""
from __future__ import annotations

import math
from typing import Callable

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QConicalGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QScreen,
)
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

TINT_PICKUP = 0.22  # how far the tint drifts toward the backdrop's colour

# Plain mode keeps the corners rounded — square ones read as unfinished, not
# as restrained — but well short of the pill the glass UI runs at.
PLAIN_RADIUS_SCALE = 0.5
_PLAIN_RADIUS_MIN = 2.0

#: The interface's one look setting, 0–100. 0 is solid: the flat material, with
#: tighter corners and no backdrop to grab or blur. Anything above it is glass,
#: more of the page showing through the higher it goes.
TRANSPARENCY_DEFAULT = 50

#: Where the old Interface and Glass choices sit on that scale.
TRANSPARENCY_OF = {"plain": 0, "dense": 25, "frosted": 50, "clear": 100}

_transparency = TRANSPARENCY_DEFAULT
_plain = False


def usable_area(screen: QScreen | None) -> QRect:
    """What a popup may cover on *screen*.

    XWayland on a scaled display reports the space beside the top bar unscaled,
    so it reaches past the bottom of the screen, and Qt lines tall menus up
    with that. An area that isn't on the screen is not believed.
    """
    if screen is None:
        return QRect()
    area, whole = screen.availableGeometry(), screen.geometry()
    return area if whole.contains(area) else whole


def close_active_popups() -> None:
    """Take down any Qt popup that is up — a menu, or the burger card.

    A popup holds the mouse and keyboard grab for as long as it is open. A
    surface drawn *inside* the window and answered by a nested event loop —
    our dialogs — cannot receive a single click while one is held, so opening
    from a menu that stayed up freezes the app until it is killed. Whoever
    opens such a dialog should close their own menu first; this is the
    backstop, because that symptom costs the user their unsaved work.
    """
    popup = QApplication.activePopupWidget()
    while popup is not None:
        popup.close()
        following = QApplication.activePopupWidget()
        popup = following if following is not popup else None


def set_transparency(value: int) -> None:
    """Set the material: solid at 0, glass that thins as *value* rises to 100."""
    global _transparency, _plain
    _transparency = max(0, min(100, int(value)))
    _plain = _transparency == 0


def transparency() -> int:
    return _transparency


def is_plain() -> bool:
    return _plain


#: (transparency, how far a glass tint's alpha moves toward opaque, what the
#: blur radius is multiplied by), interpolated between. 50 is the look every
#: surface was tuned at; 25 and 100 are the old Dense and Clear.
_GLASS_CURVE = ((5, 0.85, 1.9), (25, 0.6, 1.6), (50, 0.0, 1.0), (100, -0.3, 0.6))


def _glass_mix() -> tuple[float, float]:
    t = max(_transparency, _GLASS_CURVE[0][0])
    for (t0, lift0, blur0), (t1, lift1, blur1) in zip(_GLASS_CURVE, _GLASS_CURVE[1:]):
        if t <= t1:
            k = (t - t0) / (t1 - t0)
            return lift0 + (lift1 - lift0) * k, blur0 + (blur1 - blur0) * k
    return _GLASS_CURVE[-1][1:]


def glass_alpha(alpha: int) -> int:
    """A glass tint's *alpha*, tuned at the default, at the live transparency."""
    lift = _glass_mix()[0]
    if lift >= 0:
        return round(alpha + (255 - alpha) * lift)
    return round(alpha * (1 + lift))


def radius_for(radius: float) -> float:
    """The corner radius *radius* becomes under the live interface style."""
    if not _plain:
        return radius
    return max(_PLAIN_RADIUS_MIN, round(radius * PLAIN_RADIUS_SCALE))


def css_radius(radius: float) -> int:
    """:func:`radius_for` as whole px, for a stylesheet literal.

    Most of this UI's corners are Qt stylesheet rules, which the material never
    sees — so every one of them is quoted through here at its glass radius,
    conventionally bound as a local ``r`` in the method building the sheet.
    An int, because Qt drops a rule that says ``2.0px``.
    """
    return round(radius_for(radius))


def blur_pixmap(src: QPixmap, radius: float = 18.0) -> QPixmap:
    """Soft-blur *src* by downscaling then upscaling with smooth filtering.

    Done in raw device pixels so it stays perfectly aligned (and correctly
    scaled) on HiDPI screens — unlike ``QGraphicsBlurEffect``, which shifts the
    image when the source has a device-pixel-ratio > 1.
    """
    if src.isNull():
        return src
    radius *= _glass_mix()[1]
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
    # A flat surface has nothing behind it to pick up, and callers cache their
    # tint — without this a mean sampled before the switch would tint it still.
    if _plain or mean is None or mean.alpha() == 0:
        return base
    return QColor(
        round(base.red() * (1 - k) + mean.red() * k),
        round(base.green() * (1 - k) + mean.green() * k),
        round(base.blue() * (1 - k) + mean.blue() * k),
        base.alpha(),
    )


def _rim_light(rect: QRectF, dark: bool) -> QConicalGradient:
    """Light from the upper left: bright where the rim faces it, a fainter
    echo on the far corner, almost nothing along the sides between.

    The angle is taken from the centre, which for a wide panel isn't quite
    the edge's normal — close enough at the corners, which is where it shows.
    """
    grad = QConicalGradient(rect.center(), 135.0)
    peak, echo, low = (130, 60, 10) if dark else (255, 200, 40)
    for at, alpha in (
        (0.0, peak), (0.12, peak * 0.55), (0.25, low), (0.38, echo * 0.55),
        (0.5, echo), (0.62, echo * 0.55), (0.75, low), (0.88, peak * 0.55), (1.0, peak),
    ):
        grad.setColorAt(at, QColor(255, 255, 255, round(alpha)))
    return grad


def _paint_edge(p: QPainter, rect: QRectF, radius: float, dark: bool) -> None:
    """A quiet outline for definition, and the rim light just inside it."""
    p.setBrush(Qt.BrushStyle.NoBrush)
    outline = QPainterPath()
    outline.addRoundedRect(rect, radius, radius)
    # Light mode needs a line a shade *darker* than the paper, or a pale
    # panel on pale paper has no edge at all; dark mode separates on its own.
    p.setPen(QPen(QColor(0, 0, 0, 70) if dark else QColor(110, 96, 80, 50), 1.0))
    p.drawPath(outline)
    inner = rect.adjusted(1.0, 1.0, -1.0, -1.0)
    rim = QPainterPath()
    rim.addRoundedRect(inner, max(1.0, radius - 1.0), max(1.0, radius - 1.0))
    p.setPen(QPen(_rim_light(inner, dark), 1.2))
    p.drawPath(rim)


def plain_edge(surface: QColor, dark: bool) -> QColor:
    """A hairline one step off the surface.

    In plain mode this is the *only* thing separating a panel from what it sits
    on — the blur and most of the shadow are gone — so it is a definite line
    rather than the glass rim's suggestion of one. Shared, so that everything
    drawing a flat edge draws the same one.
    """
    # Mixed in RGB, deliberately. Stepping the HSL lightness instead turns a
    # near-white surface khaki: at L=248 its saturation is a large number over
    # a tiny denominator, and darkening lets that chroma out.
    k = 0.30 if dark else 0.22
    target = 255 if dark else 0
    return QColor(
        round(surface.red() * (1 - k) + target * k),
        round(surface.green() * (1 - k) + target * k),
        round(surface.blue() * (1 - k) + target * k),
        surface.alpha(),
    )


def _paint_plain(
    p: QPainter, rect: QRectF, radius: float, tint: QColor, dark: bool
) -> None:
    """Flat surface: one opaque fill, one hairline edge, nothing else.

    The fill is forced opaque because every caller's tint is sized to sit over
    a blurred backdrop; used straight over bare canvas those alphas read as
    washed out, and the ink on top of them stops being legible.
    """
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    surface = QColor(tint)
    surface.setAlpha(255)
    p.fillPath(path, surface)
    p.setPen(QPen(plain_edge(surface, dark), 1.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(path)


def paint_glass(
    p: QPainter,
    rect: QRectF,
    radius: float,
    backdrop: QPixmap | None,
    tint: QColor,
    dark: bool,
) -> None:
    """Paint the full glass material into *rect* (already inset by half a px)."""
    radius = radius_for(radius)
    if _plain:
        _paint_plain(p, rect, radius, tint, dark)
        return
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    p.setClipPath(path, Qt.ClipOperation.IntersectClip)
    if backdrop is not None and not backdrop.isNull():
        from .glass_lens import baked

        device = p.device()
        dpr = device.devicePixelRatioF() if device is not None else 1.0
        # Already at device size: a plain copy, not a filtered draw, which at
        # the half-pixel inset cost several times the rest of the material.
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        p.drawPixmap(
            QPointF(math.floor(rect.x()), math.floor(rect.y())),
            baked(backdrop, rect.width() + 1, rect.height() + 1, radius, dpr),
        )
    p.fillRect(rect, tint)  # frosted, but still legible
    p.restore()
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    _paint_edge(p, rect, radius, dark)
    p.restore()
    # Callers have long drawn their pills right after, counting on these.
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)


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
        self._alive: Callable[[], bool] | None = None
        self._watchdog: QTimer | None = None

    def keep_while(self, alive: Callable[[], bool]) -> None:
        """Hide on its own as soon as *alive* says no (or raises, its owner
        gone): a panel its owner forgot to hide would otherwise stay up for
        good. Checked for as long as it shows."""
        self._alive = alive
        if self._watchdog is None:
            self._watchdog = QTimer(self)
            self._watchdog.setInterval(300)
            self._watchdog.timeout.connect(self._check_alive)
        if self.isVisible():
            self._watchdog.start()

    def _check_alive(self) -> None:
        try:
            ok = self._alive is None or self._alive()
        except RuntimeError:  # the owner's C++ side is gone
            ok = False
        if not ok:
            self.hide()

    def hideEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if self._watchdog is not None:
            self._watchdog.stop()
        super().hideEvent(event)

    def set_content(self, widget: QWidget) -> None:
        self.layout().addWidget(widget)

    def showEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().showEvent(event)
        if self._watchdog is not None:
            self._watchdog.start()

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
