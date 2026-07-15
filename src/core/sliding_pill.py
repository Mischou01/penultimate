"""A selection pill that slides between positions instead of blinking on.

Qt paints a checked button by swapping its background, which reads as a hard
state change. Apple's segmented controls instead move a single lozenge to the
new segment, so the eye tracks *one* object. This widget is that lozenge: park
it behind a row of siblings, hand it a callable that reports where the
selection currently is, and it springs there whenever you call :meth:`sync`.
"""
from __future__ import annotations

from typing import Callable

from PyQt6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QEvent,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QVariantAnimation,
)
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPen
from PyQt6.QtWidgets import QWidget

_DURATION_MS = 280
_HOVER_MS = 170


def hover_colors(dark: bool) -> tuple[QColor, QColor]:
    """Fill and edge of the shared hover lozenge (the one GlassMenu wears)."""
    if dark:
        return QColor(255, 255, 255, 22), QColor(255, 255, 255, 40)
    return QColor(120, 110, 95, 40), QColor(255, 255, 255, 120)


def paint_pill(
    p: QPainter, rect: QRectF, radius: float, fill: QColor, edge: QColor
) -> None:
    """Draw the lozenge itself. Shared with views that paint it under their rows."""
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    # Lit from above, like the glass panels.
    body = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    top = QColor(fill)
    top.setAlpha(min(255, round(top.alpha() * 1.25)))
    body.setColorAt(0.0, top)
    body.setColorAt(1.0, fill)
    p.setBrush(body)

    line = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    line.setColorAt(0.0, edge)
    faded = QColor(edge)
    faded.setAlpha(round(faded.alpha() * 0.35))
    line.setColorAt(1.0, faded)
    p.setPen(QPen(line, 1.0))

    p.drawRoundedRect(rect, radius, radius)


def spring_curve() -> QEasingCurve:
    """The shared easing: a hint of spring, not a bounce."""
    curve = QEasingCurve(QEasingCurve.Type.OutBack)
    curve.setOvershoot(1.1)
    return curve


class HoverPill:
    """The menus' hover lozenge, for item views: appears in place on entry,
    springs between rows, vanishes on leave.

    Views own the painting (they draw it under their rows via
    :func:`paint_pill`); this just animates the rect. Read :attr:`rect` from
    ``paintEvent``, feed it targets via :meth:`move_to`.
    """

    def __init__(self, owner: QWidget, on_change: Callable[[], None]) -> None:
        self.rect: QRectF | None = None
        self._target: QRectF | None = None
        self._on_change = on_change
        self._anim = QVariantAnimation(owner)
        self._anim.setDuration(_HOVER_MS)
        self._anim.setEasingCurve(spring_curve())
        self._anim.valueChanged.connect(self._on_frame)

    def _on_frame(self, value) -> None:
        self.rect = QRectF(value)
        self._on_change()

    def move_to(self, rect: QRectF | None) -> None:
        if rect == self._target:
            return
        self._target = rect
        self._anim.stop()
        if rect is None or self.rect is None:
            self.rect = rect  # appear/vanish in place, spring only between rows
            self._on_change()
            return
        self._anim.setStartValue(QRectF(self.rect))
        self._anim.setEndValue(QRectF(rect))
        self._anim.start()

    def clear(self) -> None:
        """Forget the pill without repainting (e.g. before a list rebuild)."""
        self._anim.stop()
        self.rect = None
        self._target = None


class SlidingPill(QWidget):
    """Glassy lozenge that animates to wherever the selection went.

    *target* returns the selection's rect in the parent's coordinates, or None
    when nothing is selected (the pill hides).
    """

    def __init__(
        self,
        parent: QWidget,
        target: Callable[[], QRect | None],
        radius: float = 9.0,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self._target = target
        self._radius = radius
        self._fill = QColor(120, 110, 95, 60)
        self._edge = QColor(255, 255, 255, 60)
        self._anim = QPropertyAnimation(self, b"geometry", self)
        self._anim.setDuration(_DURATION_MS)
        self._anim.setEasingCurve(spring_curve())
        self.lower()
        parent.installEventFilter(self)
        self.hide()

    def set_colors(self, fill: QColor, edge: QColor) -> None:
        self._fill = QColor(fill)
        self._edge = QColor(edge)
        self.update()

    def sync(self, animate: bool = True) -> None:
        """Move to the current selection. Call after the selection changes."""
        rect = self._target()
        if rect is None or rect.isEmpty():
            self.hide()
            return
        self._anim.stop()
        if not self.isVisible() or self.geometry().isEmpty():
            animate = False  # never spring in from the top-left corner
        if animate:
            self._anim.setStartValue(self.geometry())
            self._anim.setEndValue(rect)
            self._anim.start()
        else:
            self.setGeometry(rect)
        self.show()
        self.lower()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt override)
        if obj is self.parentWidget() and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Show,
            QEvent.Type.LayoutRequest,
        ):
            if self._anim.state() == QAbstractAnimation.State.Running:
                # Restyling the siblings to reflect the new selection posts a
                # LayoutRequest, which lands *after* sync() has already started
                # the spring. Snapping here would cancel it — the pill would
                # teleport instead of slide. Retarget the flight instead, so a
                # genuine resize mid-animation still lands in the right place.
                rect = self._target()
                if rect is not None and not rect.isEmpty():
                    self._anim.setEndValue(rect)
                return False
            self.sync(animate=False)
        return False

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        paint_pill(p, rect, self._radius, self._fill, self._edge)
        p.end()
