"""Coalesce per-input-event pan deltas into one scroll per display frame.

Stylus/touch/trackpad deliver 120-240 move events per second; writing the
scrollbars on every one triggers a backing-store blit plus an exposed-strip
repaint each time — several full paint cycles per displayed frame. This
throttle is leading+trailing edge: the first delta of a gesture is applied
immediately (zero added latency), later sub-frame deltas accumulate and land
on a single-shot timer at most one frame later — exactly the events the
display would have dropped anyway.
"""

from __future__ import annotations

import time
from typing import Callable

from PySide6.QtCore import QObject, QPointF, Qt, QTimer
from PySide6.QtWidgets import QWidget


class PanCoalescer(QObject):
    # Guards against a screen reporting a bogus refresh rate (0 on some
    # drivers): never flush slower than this.
    _MIN_HZ = 48.0

    def __init__(
        self,
        widget: QWidget,
        flush_cb: Callable[[QPointF], None],
        enabled: bool = True,
    ) -> None:
        super().__init__(widget)
        self._widget = widget
        self._flush_cb = flush_cb
        self.enabled = enabled
        self._pending = QPointF()
        self._last_flush = 0.0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self.flush_now)

    def _frame_interval(self) -> float:
        screen = self._widget.screen()
        hz = screen.refreshRate() if screen is not None else 0.0
        return 1.0 / max(self._MIN_HZ, hz)

    def add(self, delta: QPointF) -> None:
        self._pending += delta
        elapsed = time.perf_counter() - self._last_flush
        interval = self._frame_interval()
        if elapsed >= interval:
            self.flush_now()
        elif not self._timer.isActive():
            self._timer.start(max(1, round((interval - elapsed) * 1000.0)))

    def flush_now(self) -> None:
        self._timer.stop()
        if self._pending.isNull():
            return
        delta = self._pending
        self._pending = QPointF()
        self._last_flush = time.perf_counter()
        self._flush_cb(delta)
