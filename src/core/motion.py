"""How fast the interface moves: one factor every animation is timed by.

Durations are written at normal speed and pass through :func:`timed`, which
remembers them so a change of speed reaches animations that already exist —
most are built once, with their widget. Off is a duration of nothing: the
animation still runs, and lands on its end value at once.

Flashes that point something out (a search hit, a dropped page) and delays
that mean something (resting on a folded section opens it) are not motion,
and keep their own time.
"""

from __future__ import annotations

import weakref

from PySide6.QtCore import QVariantAnimation

MODES = {"off": 0.0, "quick": 0.6, "normal": 1.0, "relaxed": 1.5}

_factor = 1.0
_timed: weakref.WeakKeyDictionary[QVariantAnimation, int] = weakref.WeakKeyDictionary()


def set_mode(mode: str) -> None:
    global _factor
    _factor = MODES.get(mode, 1.0)
    for anim, base in list(_timed.items()):
        try:
            anim.setDuration(ms(base))
        except RuntimeError:  # its widget went first
            pass


def factor() -> float:
    """Seconds of motion per second of normal-speed motion; 0 is off."""
    return _factor


def ms(base: int) -> int:
    return round(base * _factor)


def timed(anim: QVariantAnimation, base_ms: int) -> None:
    """Give *anim* a normal-speed duration of *base_ms*, scaled from now on."""
    _timed[anim] = int(base_ms)
    anim.setDuration(ms(base_ms))
