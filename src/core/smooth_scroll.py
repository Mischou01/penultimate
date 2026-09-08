"""Eased mouse-wheel scrolling for scroll areas and graphics views.

Qt's default wheel handling jumps the scrollbar in discrete chunks, which reads
as fast and jittery. ``SmoothScroller`` intercepts wheel events on a scroll
area's viewport and animates the scrollbar toward an accumulating target with
exponential easing, so the content glides to rest. Touchpads already deliver
pixel-precise (smooth) deltas, so those — and Ctrl+wheel zoom — pass straight
through untouched.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QTimer, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QAbstractScrollArea


class SmoothScroller(QObject):
    _INTERVAL_MS = 15  # ~66 fps animation tick

    def __init__(
        self,
        area: QAbstractScrollArea,
        *,
        px_per_notch: float = 80.0,
        smoothing: float = 0.22,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent or area)
        self._area = area
        self._px_per_notch = px_per_notch
        self._smoothing = smoothing
        self._target = {
            Qt.Orientation.Vertical: 0.0,
            Qt.Orientation.Horizontal: 0.0,
        }
        self._active = {
            Qt.Orientation.Vertical: False,
            Qt.Orientation.Horizontal: False,
        }
        # The scrollbar value we last wrote ourselves. If the bar has moved to
        # anything else between ticks, some other source scrolled it (item-view
        # auto-scroll on click/drag, ensureVisible, a Wayland resize nudge) and
        # the easing must yield instead of yanking the view back to its target.
        self._expected = {
            Qt.Orientation.Vertical: None,
            Qt.Orientation.Horizontal: None,
        }
        self._timer = QTimer(self)
        self._timer.setInterval(self._INTERVAL_MS)
        self._timer.timeout.connect(self._step)
        viewport = area.viewport()
        if viewport is not None:
            viewport.installEventFilter(self)

    def _bar(self, orient: Qt.Orientation):
        if orient == Qt.Orientation.Vertical:
            return self._area.verticalScrollBar()
        return self._area.horizontalScrollBar()

    def cancel(self) -> None:
        """Abort any in-flight eased scroll.

        A direct scrollbar move (drag/touch/trackpad pan, zoom anchoring) must
        win immediately; without this the easing timer keeps stepping toward its
        stale target on the next tick and yanks the view back.
        """
        self._active[Qt.Orientation.Vertical] = False
        self._active[Qt.Orientation.Horizontal] = False
        self._expected[Qt.Orientation.Vertical] = None
        self._expected[Qt.Orientation.Horizontal] = None
        self._timer.stop()

    def eventFilter(self, obj, event):  # noqa: N802 (Qt signature)
        if (
            event is not None
            and event.type() == QEvent.Type.Wheel
            and obj is self._area.viewport()
            and isinstance(event, QWheelEvent)
            and self._on_wheel(event)
        ):
            return True
        return super().eventFilter(obj, event)

    def _on_wheel(self, event: QWheelEvent) -> bool:
        # Ctrl+wheel is zoom; pixel deltas are already-smooth touchpad scrolling.
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            return False
        if not event.pixelDelta().isNull():
            return False

        angle = event.angleDelta()
        horizontal = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier) or (
            abs(angle.x()) > abs(angle.y())
        )
        orient = (
            Qt.Orientation.Horizontal if horizontal else Qt.Orientation.Vertical
        )
        delta = angle.x() if horizontal else angle.y()
        if delta == 0:
            return False

        bar = self._bar(orient)
        if bar is None or bar.maximum() == bar.minimum():
            return False  # nothing to scroll here — let a parent try

        if not self._active[orient]:
            self._target[orient] = float(bar.value())
            self._expected[orient] = bar.value()
        self._target[orient] -= delta / 120.0 * self._px_per_notch
        self._target[orient] = max(
            bar.minimum(), min(bar.maximum(), self._target[orient])
        )
        self._active[orient] = True
        if not self._timer.isActive():
            self._timer.start()
        return True

    def _step(self) -> None:
        for orient in (Qt.Orientation.Vertical, Qt.Orientation.Horizontal):
            if not self._active[orient]:
                continue
            bar = self._bar(orient)
            if bar is None:
                self._active[orient] = False
                continue
            # Another scroll source moved the bar since our last write — yield.
            expected = self._expected[orient]
            if expected is not None and bar.value() != expected:
                self._active[orient] = False
                self._expected[orient] = None
                continue
            target = max(bar.minimum(), min(bar.maximum(), self._target[orient]))
            self._target[orient] = target
            current = bar.value()
            diff = target - current
            if abs(diff) <= 1.0:
                bar.setValue(round(target))
                self._expected[orient] = bar.value()
                self._active[orient] = False
                continue
            stepv = diff * self._smoothing
            if abs(stepv) < 1.0:
                stepv = 1.0 if stepv > 0 else -1.0
            bar.setValue(round(current + stepv))
            self._expected[orient] = bar.value()

        if not (
            self._active[Qt.Orientation.Vertical]
            or self._active[Qt.Orientation.Horizontal]
        ):
            self._timer.stop()


def attach_smooth_scrolling(
    area: QAbstractScrollArea,
    *,
    px_per_notch: float = 80.0,
    smoothing: float = 0.22,
) -> SmoothScroller:
    """Enable eased wheel scrolling on ``area`` and return the scroller."""
    return SmoothScroller(
        area, px_per_notch=px_per_notch, smoothing=smoothing, parent=area
    )


def hide_scrollbars(area: QAbstractScrollArea) -> None:
    """Scroll ``area`` on the wheel and the finger, with no bar down its side.

    The floating cards are short columns you read top to bottom, and a groove
    pinned to their glass reads as a seam in it — the wheel and the touch
    gesture are how anyone gets down them anyway. The bars themselves stay
    alive and Qt keeps scrolling through them; they are simply never drawn, and
    the width they were reserving goes back to the content.
    """
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
