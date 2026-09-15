"""Rehearsing a talk: how long each frame actually took.

Time is kept per frame, not per visit. Going back to frame 2 to say a sentence
again adds to frame 2, which is where that time will go on the day too.
Pausing stops the clock for whatever interrupted the run-through.
"""

from __future__ import annotations

import time
from collections.abc import Callable

# Less than this on a frame is flicking past it, not presenting it.
_SKIPPED_S = 1.0


class RehearsalClock:
    """Seconds spent on each frame of one run-through."""

    def __init__(
        self, frame_count: int, now: Callable[[], float] = time.monotonic
    ) -> None:
        self._now = now
        self._seconds = [0.0] * frame_count
        self._index = 0
        self._since: float | None = None  # None while paused

    def start(self, index: int) -> None:
        self._index = index
        self._since = self._now()

    def enter(self, index: int) -> None:
        self._bank()
        self._index = index

    def toggle_pause(self) -> None:
        if self._since is None:
            self._since = self._now()
        else:
            self._bank()
            self._since = None

    def is_paused(self) -> bool:
        return self._since is None

    def index(self) -> int:
        return self._index

    def seconds(self) -> list[float]:
        """Seconds on each frame so far, the one on screen included."""
        self._bank()
        return list(self._seconds)

    def _bank(self) -> None:
        if self._since is None:
            return
        now = self._now()
        if 0 <= self._index < len(self._seconds):
            self._seconds[self._index] += now - self._since
        self._since = now


def rehearsed_minutes(seconds: list[float]) -> list[float]:
    """Frame durations in the tenth-of-a-minute steps the panel edits.

    A frame flicked past goes back to 0, a share of whatever the others leave.
    One that was presented gets at least a tenth, so it keeps a time of its own.
    """
    return [
        max(0.1, round(spent / 60.0, 1)) if spent >= _SKIPPED_S else 0.0
        for spent in seconds
    ]
