"""A finger on the Start page.

The page takes every touch, because one let through starts a stroke on the
canvas underneath, and Qt only turns touches nobody took into mouse events. So
what a finger does to the page and the cards on it is decided here: a tap is a
click, a drag scrolls what is under it, a sideways swipe over the calendar
turns the day, and resting on an event or a to-do picks it up.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, QPointF, Qt, QTimer
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget

from ..core import motion
from ..core.qt_compat import is_deleted

if TYPE_CHECKING:
    from .start_page import StartPage

TOUCH_EVENTS = (
    QEvent.Type.TouchBegin, QEvent.Type.TouchUpdate, QEvent.Type.TouchEnd, QEvent.Type.TouchCancel,
)

_SLOP = 12.0  # a finger never lands quite still
_SWIPE = 60.0
_HOLD_MS = 450
_TICK_MS = 16
_FRICTION = 0.95  # of a flick's speed, kept each tick
_SLOWEST = 30.0  # px/s: below it a flick has come to rest


class StartTouch(QObject):
    def __init__(self, page: StartPage) -> None:
        super().__init__(page)
        self._page = page
        self._start: QPointF | None = None  # None: no finger, or a gesture given up on
        self._last = QPointF()
        self._child: QWidget = page
        self._caught = False  # the finger came down on a page still gliding
        self._dragging = False
        self._held = False
        self._scroll: Callable[[float], bool] | None = None
        self._trail: list[tuple[float, float]] = []  # (when, y), the last moments of a drag
        self._speed = 0.0

        self._hold = QTimer(self)
        self._hold.setSingleShot(True)
        self._hold.setInterval(_HOLD_MS)
        self._hold.timeout.connect(self._on_hold)
        self._flick = QTimer(self)
        self._flick.setTimerType(Qt.TimerType.PreciseTimer)
        self._flick.setInterval(_TICK_MS)
        self._flick.timeout.connect(self._on_flick)

    def handle(self, e) -> None:
        points = e.points()
        if e.type() == QEvent.Type.TouchCancel or len(points) != 1:
            self._give_up()
            return
        pos = QPointF(self._page.mapFromGlobal(points[0].globalPosition()))
        if e.type() == QEvent.Type.TouchBegin:
            self._begin(pos)
        elif self._start is None:
            return
        elif e.type() == QEvent.Type.TouchUpdate:
            self._move(pos)
        else:
            self._end()

    def stop(self) -> None:
        """Leave the page where it is: the wheel has taken over."""
        self._flick.stop()
        self._give_up()

    def _begin(self, pos: QPointF) -> None:
        self._give_up()
        self._caught = self._flick.isActive()
        self._flick.stop()
        self._start = self._last = pos
        self._child = self._page.childAt(pos.toPoint()) or self._page
        self._dragging = False
        self._scroll = None
        self._trail = []
        self._hold.start()

    def _move(self, pos: QPointF) -> None:
        panel = self._page._today
        travel = pos - self._start
        if not self._dragging:
            if max(abs(travel.x()), abs(travel.y())) < _SLOP:
                return
            self._dragging = True
            self._hold.stop()
            if not self._held:
                self._release_focus()
            self._last = pos
        if self._held:
            panel.touch_drag(self._page.mapToGlobal(pos))
            return
        if self._scroll is None and abs(travel.x()) > abs(travel.y()) and panel.schedule.isAncestorOf(self._under()):
            self._last = pos
            if abs(travel.x()) >= _SWIPE:
                self._start = None
                panel.step(1 if travel.x() < 0 else -1)
            return
        dy = pos.y() - self._last.y()
        self._last = pos
        now = time.perf_counter()
        self._trail = [(t, y) for t, y in self._trail if now - t < 0.1] + [(now, pos.y())]
        if not dy:
            return
        if self._scroll is not None:
            self._scroll(dy)
            return
        # The innermost thing with room to move that way keeps the whole drag.
        self._scroll = next((scroll for scroll in self._scrollers() if scroll(dy)), None)

    def _scrollers(self) -> list[Callable[[float], bool]]:
        page, child = self._page, self._under()
        inner = page._today.touch_scroller(child)
        scrollers = [inner] if inner is not None else []
        stack = page._stack_area()
        if child is page and stack is not None and stack.contains(self._start):
            scrollers.append(page.scroll_stack_by)
        return [*scrollers, page.scroll_by]

    def _end(self) -> None:
        self._hold.stop()
        child, self._start = self._under(), None
        if self._held:
            self._held = False
            self._page._today.touch_drop()
        elif self._dragging:
            self._let_go()
        elif not self._caught:
            self._tap(child)

    def _let_go(self) -> None:
        now = time.perf_counter()
        trail = [(t, y) for t, y in self._trail if now - t < 0.1]
        if self._scroll is None or len(trail) < 2 or motion.factor() == 0:
            return
        (t0, y0), (t1, y1) = trail[0], trail[-1]
        self._speed = (y1 - y0) / max(t1 - t0, 0.008)
        self._flick.start()

    def _on_flick(self) -> None:
        if abs(self._speed) < _SLOWEST or not self._scroll(self._speed * _TICK_MS / 1000):
            self._flick.stop()
            return
        self._speed *= _FRICTION

    def _tap(self, child: QWidget) -> None:
        taker = child
        # A click moves the focus too, which Qt only does for a real one.
        while taker is not self._page and not taker.focusPolicy() & Qt.FocusPolicy.ClickFocus:
            taker = taker.parentWidget()
        if taker is not self._page:
            taker.setFocus(Qt.FocusReason.MouseFocusReason)
        for kind, buttons in (
            (QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton),
            (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton),
        ):
            if is_deleted(child):
                return
            at = self._page.mapToGlobal(self._last)
            QApplication.sendEvent(child, QMouseEvent(
                kind, child.mapFromGlobal(at), at,
                Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier,
            ))

    def _on_hold(self) -> None:
        if self._start is None:
            return
        self._held = self._page._today.touch_hold(self._under(), self._page.mapToGlobal(self._start))
        if self._held:
            self._release_focus()

    def _under(self) -> QWidget:
        """What the finger came down on. The to-dos can be rebuilt under it
        by a sync: then it is the new row in the same place."""
        if is_deleted(self._child) or not self._child.isVisible():
            self._child = self._page.childAt(self._start.toPoint()) or self._page
        return self._child

    def _release_focus(self) -> None:
        """Qt gave a text under the finger the focus as it came down, before
        this was known to be no tap."""
        focused, child = QApplication.focusWidget(), self._under()
        if focused is not None and (focused is child or focused.isAncestorOf(child)):
            focused.clearFocus()

    def _give_up(self) -> None:
        self._hold.stop()
        self._start = None
        if self._held:
            self._held = False
            self._page._today.touch_drop(keep=False)
