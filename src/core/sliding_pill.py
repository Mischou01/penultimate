"""A selection pill that slides between positions instead of blinking on.

Qt paints a checked button by swapping its background, which reads as a hard
state change. Apple's segmented controls instead move a single lozenge to the
new segment, so the eye tracks *one* object. This widget is that lozenge: park
it behind a row of siblings, hand it a callable that reports where the
selection currently is, and it springs there whenever you call :meth:`sync`.
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QEvent,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import QColor, QCursor, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QListWidget, QWidget

from . import motion
from .glass_popup import is_plain, radius_for
from .smooth_scroll import hide_scrollbars

_DURATION_MS = 280
_HOVER_MS = 170
_WATCHDOG_MS = 150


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
    radius = radius_for(radius)

    if is_plain():
        # Flat accent block, not a lit lozenge. The glass version gets its
        # presence from a brightened top stop; without that, the same alpha
        # came back washed out over an opaque light surface, so carry the
        # boost into the flat fill rather than dropping to full strength.
        solid = QColor(fill)
        solid.setAlpha(min(255, round(solid.alpha() * 1.35)))
        p.setBrush(solid)
        p.setPen(QPen(edge, 1.0))
        p.drawRoundedRect(rect, radius, radius)
        return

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


def pill_dirty_rect(old: QRectF | None, new: QRectF | None) -> QRect:
    """The region a pill move touches: both endpoints, padded for the
    antialiased 1px edge. Repainting just this band instead of the whole
    widget is what keeps the animations off the CPU graph."""
    r = QRectF()
    if old is not None:
        r = r.united(old)
    if new is not None:
        r = r.united(new)
    return r.toAlignedRect().adjusted(-3, -3, 3, 3)


class HoverPill:
    """The menus' hover lozenge, for item views: appears in place on entry,
    springs between rows, vanishes on leave.

    Views own the painting (they draw it under their rows via
    :func:`paint_pill`); this just animates the rect. Read :attr:`rect` from
    ``paintEvent``, feed it targets via :meth:`move_to`. *on_change* receives
    the dirty rect of each step (``QWidget.update`` fits the signature).
    """

    def __init__(
        self,
        owner: QWidget,
        on_change: Callable[[QRect], None],
        hovered: Callable[[], bool] | None = None,
    ) -> None:
        self.rect: QRectF | None = None
        self._target: QRectF | None = None
        self._owner = owner
        self._on_change = on_change
        self._hovered = hovered if hovered is not None else self._cursor_inside
        self._anim = QVariantAnimation(owner)
        motion.timed(self._anim, _HOVER_MS)
        self._anim.setEasingCurve(spring_curve())
        self._anim.valueChanged.connect(self._on_frame)
        # A Leave that never lands strands the lozenge wherever it was — most
        # visibly mid-flight, since a fast exit is exactly when one is in the
        # air. Rather than trust the event stream, ask where the pointer
        # actually is while a pill is up.
        self._watchdog = QTimer(owner)
        self._watchdog.setInterval(_WATCHDOG_MS)
        self._watchdog.timeout.connect(self._check_pointer)

    def _cursor_inside(self) -> bool:
        return self._owner.rect().contains(self._owner.mapFromGlobal(QCursor.pos()))

    def _check_pointer(self) -> None:
        if self.rect is None:
            self._watchdog.stop()
            return
        # A hidden owner cannot be under the pointer, and a pill left on it
        # would be waiting to paint itself the moment it is shown again.
        if not self._owner.isVisible() or not self._hovered():
            self.move_to(None)

    def _on_frame(self, value) -> None:
        old = self.rect
        self.rect = QRectF(value)
        self._on_change(pill_dirty_rect(old, self.rect))

    def move_to(self, rect: QRectF | None) -> None:
        if rect == self._target:
            return
        self._target = rect
        self._anim.stop()
        if rect is None:
            self._watchdog.stop()
        elif not self._watchdog.isActive():
            self._watchdog.start()
        if rect is None or self.rect is None:
            old = self.rect  # appear/vanish in place, spring only between rows
            self.rect = rect
            self._on_change(pill_dirty_rect(old, rect))
            return
        self._anim.setStartValue(QRectF(self.rect))
        self._anim.setEndValue(QRectF(rect))
        self._anim.start()

    def clear(self) -> None:
        """Forget the pill without repainting (e.g. before a list rebuild)."""
        self._anim.stop()
        self._watchdog.stop()
        self.rect = None
        self._target = None


class PillListWidget(QListWidget):
    """A list whose selection is a glass lozenge that slides between rows.

    Qt paints an item view's row background twice, so a rounded ``::item``
    background comes out as two lozenges stuck together — unfixable in QSS.
    Painting the selection ourselves, *under* the rows, sidesteps that and buys
    the sliding pill the rest of the app uses. Subclasses draw only their
    content and leave ``::item`` transparent.
    """

    _DURATION_MS = 260

    def __init__(self, parent: QWidget | None = None, radius: float = 10.0) -> None:
        super().__init__(parent)
        self._radius = radius
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        hide_scrollbars(self)

        self._fill = QColor(120, 110, 95, 150)
        self._edge = QColor(255, 255, 255, 60)
        self._hover_fill, self._hover_edge = hover_colors(True)
        self._pill: QRectF | None = None
        self._hover = HoverPill(self, lambda r: self.viewport().update(r))

        self._anim = QVariantAnimation(self)
        motion.timed(self._anim, self._DURATION_MS)
        self._anim.setEasingCurve(spring_curve())
        self._anim.valueChanged.connect(self._on_anim_tick)
        self.currentRowChanged.connect(lambda _row: self.sync_pill())
        self.verticalScrollBar().valueChanged.connect(
            lambda _v: self.sync_pill(animate=False)
        )

    def set_pill_colors(
        self, fill: QColor, edge: QColor, hover: QColor, hover_edge: QColor
    ) -> None:
        self._fill = QColor(fill)
        self._edge = QColor(edge)
        self._hover_fill = QColor(hover)
        self._hover_edge = QColor(hover_edge)
        self.viewport().update()

    def _row_rect(self, row_rect: QRect) -> QRectF | None:
        if not row_rect.isValid() or row_rect.height() <= 0:
            return None
        return QRectF(
            2.0,
            row_rect.y() + 2.0,
            self.viewport().width() - 4.0,
            row_rect.height() - 4.0,
        )

    def _selected_row_rect(self) -> QRectF | None:
        item = self.currentItem()
        if item is None:
            return None
        return self._row_rect(self.visualItemRect(item))

    def _on_anim_tick(self, value) -> None:
        old = self._pill
        self._pill = value
        self.viewport().update(pill_dirty_rect(old, value))

    def sync_pill(self, animate: bool = True) -> None:
        rect = self._selected_row_rect()
        self._anim.stop()
        if rect is None:
            self._pill = None
            self.viewport().update()
            return
        if animate and self._pill is not None:
            self._anim.setStartValue(self._pill)
            self._anim.setEndValue(rect)
            self._anim.start()
        else:
            self._pill = rect
            self.viewport().update()

    def drop_pill(self) -> None:
        """Forget where the pill was, so the next contents don't slide in from
        a row that no longer exists."""
        self._anim.stop()
        self._pill = None
        self._hover.clear()

    def mouseMoveEvent(self, e) -> None:  # noqa: N802 (Qt override)
        super().mouseMoveEvent(e)
        item = self.itemAt(e.pos())
        rect = self._row_rect(self.visualItemRect(item)) if item is not None else None
        self._hover.move_to(rect)

    def leaveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().leaveEvent(a0)
        self._hover.move_to(None)

    def resizeEvent(self, e) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(e)
        self.sync_pill(animate=False)

    def paintEvent(self, e) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._hover.rect is not None and self._hover.rect != self._pill:
            paint_pill(
                p,
                self._hover.rect.adjusted(0.5, 0.5, -0.5, -0.5),
                self._radius,
                self._hover_fill,
                self._hover_edge,
            )
        if self._pill is not None:
            paint_pill(
                p,
                self._pill.adjusted(0.5, 0.5, -0.5, -0.5),
                self._radius,
                self._fill,
                self._edge,
            )
        p.end()
        super().paintEvent(e)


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
        motion.timed(self._anim, _DURATION_MS)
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
