"""Python's cycle collector, run on the GUI thread only.

Left automatic, the collector runs on whichever thread happens to allocate
past its threshold — the cloud sync, the OCR indexer, a download — and frees
whatever unreachable cycle it finds there. When that cycle holds a Qt object
Python owns (a thumbnail scene nobody parented, say), the object's C++
destructor runs on that worker thread. A QGraphicsScene's index keeps a
QBasicTimer, and stopping one from the wrong thread unregisters nothing: the
GUI thread's timer outlives the index and its next tick lands on freed memory.
That was a segfault in the test suite, and the same race in the app.

So the automatic collector is off, and the GUI thread checks the same
thresholds on a timer and collects there — the arrangement pyqtgraph ships as
its GarbageCollector. Reference counting still frees everything that is not in
a cycle the moment it goes, on any thread; only cycles wait for the tick.
"""

from __future__ import annotations

import gc

from PySide6.QtCore import QObject, QTimer

_INTERVAL_MS = 1000
_collector: QTimer | None = None


def collect_if_due() -> None:
    """Collect each generation whose threshold has been passed, youngest first."""
    young, middle, old = gc.get_count()
    t_young, t_middle, t_old = gc.get_threshold()
    if young > t_young:
        gc.collect(0)
        if middle > t_middle:
            gc.collect(1)
            if old > t_old:
                gc.collect(2)


def install(parent: QObject) -> None:
    """Hand collection to the GUI thread for the rest of the process."""
    global _collector
    if _collector is not None:
        return
    gc.disable()
    _collector = QTimer(parent)
    _collector.timeout.connect(collect_if_due)
    _collector.start(_INTERVAL_MS)
