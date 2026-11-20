"""Transitions painted from snapshots, so nothing live re-lays out per frame.

A :class:`MorphOverlay` sits over part of a window and paints still pictures
of what was there and what is coming — each one moving from one rect to
another and fading — while the real widgets underneath change once, at the
start. It follows a spring, so the Motion setting reaches it, and it deletes
itself when it lands.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QPoint, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap, QRegion
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

from . import motion
from .qt_compat import is_deleted
from .spring import Spring, SpringTicker


@dataclass
class Layer:
    pixmap: QPixmap
    start: QRectF  # in the host's coordinates, like the overlay's own rect
    end: QRectF
    fade: tuple[float, float] = (1.0, 1.0)  # opacity at progress 0 and 1
    # The stretch of progress the fade happens over: a card can be gone
    # before it has finished growing.
    span: tuple[float, float] = (0.0, 1.0)

    def opacity(self, p: float) -> float:
        a, b = self.span
        t = min(1.0, max(0.0, (p - a) / max(b - a, 1e-6)))
        return self.fade[0] + (self.fade[1] - self.fade[0]) * t

    def rect(self, p: float) -> QRectF:
        s, e = self.start, self.end
        return QRectF(
            s.x() + (e.x() - s.x()) * p,
            s.y() + (e.y() - s.y()) * p,
            s.width() + (e.width() - s.width()) * p,
            s.height() + (e.height() - s.height()) * p,
        )


def snapshot(widget: QWidget) -> QPixmap:
    """A picture of *widget* with its see-through parts left see-through:
    ``grab()`` fills them with the palette's window colour, which shows as a
    grey slab on a widget that sits transparent over a glass island."""
    dpr = widget.devicePixelRatioF()
    picture = QPixmap(round(widget.width() * dpr), round(widget.height() * dpr))
    picture.setDevicePixelRatio(dpr)
    picture.fill(Qt.GlobalColor.transparent)
    widget.render(picture, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
    return picture


def hide_painting(widget: QWidget) -> None:
    """Keep *widget* in the layout but stop it drawing: Qt skips a fully
    transparent opacity effect outright, so this costs nothing per frame."""
    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(0.0)
    widget.setGraphicsEffect(effect)


def restore_painting(widget: QWidget) -> None:
    try:
        if isinstance(widget.graphicsEffect(), QGraphicsOpacityEffect):
            widget.setGraphicsEffect(None)
    except RuntimeError:  # the widget went first
        pass


def finish_running(owner: object, attr: str) -> None:
    """Land the overlay kept in ``owner.<attr>`` at once, if it is still
    running: a second toggle mid-flight starts from where things really are."""
    overlay = getattr(owner, attr, None)
    setattr(owner, attr, None)
    if overlay is not None and not is_deleted(overlay):
        overlay.finish()


class MorphOverlay(QWidget):
    def __init__(
        self,
        host: QWidget,
        rect: QRect | None = None,
        *,
        response: float = 0.36,
        damping: float = 1.0,
        base: QColor | None = None,
        on_done: Callable[[], None] | None = None,
        land_at: float | None = None,
    ) -> None:
        super().__init__(host)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setGeometry(rect if rect is not None else host.rect())
        self.layers: list[Layer] = []
        self._base = base
        self._on_done = on_done
        self._done = False
        # A spring spends most of its time creeping over the last few percent;
        # once every layer has finished changing, that tail is a frozen still.
        self._land_at = land_at
        self._spring = Spring(0.0, response, damping)
        self._ticker = SpringTicker(self._frame, self)
        self.raise_()
        self.show()

    def add(self, layer: Layer) -> MorphOverlay:
        self.layers.append(layer)
        self.update()
        return self

    def start(self) -> None:
        if motion.factor() <= 0.0:
            self.finish()
            return
        self._spring.target = 1.0
        self._ticker.kick()

    def finish(self) -> None:
        if self._done:
            return
        self._done = True
        self._ticker.stop()
        self.hide()
        self.deleteLater()
        if self._on_done is not None:
            self._on_done()

    def _frame(self, dt: float) -> bool:
        self._spring.step(dt)
        self.update()
        landed = self._land_at is not None and self._spring.value >= self._land_at
        if landed or self._spring.at_rest(0.002):
            self.finish()
            return False
        return True

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self._base is not None:
            p.fillRect(self.rect(), self._base)
        p.translate(-self.x(), -self.y())
        progress = self._spring.value
        for layer in self.layers:
            opacity = layer.opacity(progress)
            if opacity <= 0.0:
                continue
            p.setOpacity(opacity)
            p.drawPixmap(layer.rect(progress), layer.pixmap, QRectF(layer.pixmap.rect()))
        p.end()
