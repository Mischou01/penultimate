"""Opt-in paint-pipeline instrumentation (PENULTIMATE_PAINT_STATS=1).

Prints one summary line per second to stdout while there is activity, e.g.:

    [paint] paint.live 58/s avg 3.1ms max 27.4ms | bg avg 0.4ms | pan_events 238/s | pan_flushes 60/s

Call sites guard with `if paint_stats.ENABLED:` so the disabled path costs a
single falsy check and no imports beyond this module.
"""

from __future__ import annotations

import os

from PySide6.QtCore import QTimer

ENABLED = os.environ.get("PENULTIMATE_PAINT_STATS") == "1"

# name -> [count, total_ms, max_ms]
_timings: dict[str, list[float]] = {}
# name -> count
_counts: dict[str, int] = {}
_timer: QTimer | None = None


def record(name: str, ms: float) -> None:
    entry = _timings.get(name)
    if entry is None:
        _timings[name] = [1, ms, ms]
    else:
        entry[0] += 1
        entry[1] += ms
        if ms > entry[2]:
            entry[2] = ms
    _arm()


def count(name: str, n: int = 1) -> None:
    _counts[name] = _counts.get(name, 0) + n
    _arm()


def _arm() -> None:
    # Lazy: the QTimer needs a running QApplication, which doesn't exist at
    # import time in tests or during early startup.
    global _timer
    if _timer is None:
        _timer = QTimer()
        _timer.setInterval(1000)
        _timer.timeout.connect(_report)
    if not _timer.isActive():
        _timer.start()


def _report() -> None:
    if not _timings and not _counts:
        if _timer is not None:
            _timer.stop()  # go quiet while idle instead of printing empty lines
        return
    parts = []
    for name in sorted(_timings):
        n, total, peak = _timings[name]
        parts.append(f"{name} {n:.0f}/s avg {total / n:.1f}ms max {peak:.1f}ms")
    for name in sorted(_counts):
        n = _counts[name]
        parts.append(f"{name} {n / 1e6:.1f}M/s" if n >= 1e6 else f"{name} {n}/s")
    print("[paint] " + " | ".join(parts), flush=True)
    _timings.clear()
    _counts.clear()
