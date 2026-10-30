"""Spring-driven values: motion that follows its target like something physical.

A spring keeps its velocity when the target moves, so a value chased by a
target that keeps changing (the view on a page map, a card being resized
mid-resize) never stops and restarts the way a fixed-duration easing does.
Stepped by real elapsed time, so a late frame costs a skipped picture, not
a slower animation.

Tuned the way SwiftUI tunes its springs: *response* is roughly how long the
motion takes, in seconds, and *damping* is the damping fraction — 1.0 settles
without overshoot, below it the value overshoots and settles back.
"""

from __future__ import annotations

import math
from collections.abc import Callable

from PySide6.QtCore import QElapsedTimer, QObject, Qt, QTimer

from . import motion

_SUBSTEP_S = 1.0 / 240.0  # integration step: stable for any response used here
_MAX_DT_S = 1.0 / 20.0  # a stalled frame jumps at most this far


class Spring:
    """One float chasing ``target``."""

    def __init__(self, value: float, response: float, damping: float = 1.0) -> None:
        self.value = self.target = float(value)
        self.velocity = 0.0
        self.tune(response, damping)

    def tune(self, response: float, damping: float = 1.0) -> None:
        omega = 2.0 * math.pi / max(response, 1e-3)
        self._stiffness = omega * omega
        self._friction = 2.0 * damping * omega

    def snap(self, value: float) -> None:
        self.value = self.target = float(value)
        self.velocity = 0.0

    def step(self, dt: float) -> None:
        speed = motion.factor()
        if speed <= 0.0:
            self.snap(self.target)
            return
        dt /= speed
        steps = max(1, math.ceil(dt / _SUBSTEP_S))
        h = dt / steps
        for _ in range(steps):
            accel = (
                -self._stiffness * (self.value - self.target)
                - self._friction * self.velocity
            )
            self.velocity += accel * h  # semi-implicit Euler: velocity first
            self.value += self.velocity * h

    def at_rest(self, tolerance: float) -> bool:
        return (
            abs(self.value - self.target) < tolerance
            and abs(self.velocity) < tolerance * 8.0
        )


class SpringTicker(QObject):
    """Calls *frame(dt)* every display frame until it returns False.

    One clock per animated widget: ``kick()`` wakes it, and it goes back to
    sleep by itself once everything has come to rest.
    """

    def __init__(self, frame: Callable[[float], bool], parent: QObject) -> None:
        super().__init__(parent)
        self._frame = frame
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def kick(self) -> None:
        if not self._timer.isActive():
            self._clock.start()
            self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def is_running(self) -> bool:
        return self._timer.isActive()

    def _tick(self) -> None:
        dt = min(self._clock.restart() / 1000.0, _MAX_DT_S)
        if not self._frame(max(dt, 1e-4)):
            self._timer.stop()
