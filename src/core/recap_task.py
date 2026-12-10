"""Reading the year off the GUI thread.

A year across several notebooks is every page file parsed once — seconds on a
big notebook, and far too long to hold the window still. The scan runs on a
pool thread, reports how far it has got, and keeps its last answer so opening
the recap again in the same sitting costs a directory listing, not a re-read.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from .recap import Recap, Source, scan, year_has_ink


class _ScanSignals(QObject):
    progress = Signal(int, int)
    finished = Signal(object)  # Recap | Exception


class _ScanTask(QRunnable):
    def __init__(
        self, signals: _ScanSignals, sources: list[Source], previous: Recap | None
    ) -> None:
        super().__init__()
        self._signals = signals
        self._sources = sources
        self._previous = previous

    def _emit(self, name: str, *args) -> None:
        try:
            getattr(self._signals, name).emit(*args)
        except RuntimeError:
            pass  # the window closed mid-scan; nobody is left to tell

    def run(self) -> None:
        # Nothing may escape a pool thread: an exception there aborts the app.
        try:
            result: Recap | Exception = scan(
                self._sources,
                progress=lambda done, total: self._emit("progress", done, total),
                previous=self._previous,
                # Measured on a 585-page year: the snow behind the loading card
                # got a frame every 56 ms without it, every 32 ms with it, for
                # half a second more of scanning.
                pause=0.001,
            )
        except Exception as exc:  # noqa: BLE001 - see above
            result = exc
        self._emit("finished", result)


class _CheckSignals(QObject):
    checked = Signal(int, bool)


class _CheckTask(QRunnable):
    def __init__(self, signals: _CheckSignals, sources: list[Source], year: int) -> None:
        super().__init__()
        self._signals, self._sources, self._year = signals, sources, year

    def run(self) -> None:
        try:
            found = year_has_ink(self._sources, self._year, pause=0.001)
        except Exception:  # noqa: BLE001 - nothing may escape a pool thread
            found = False
        try:
            self._signals.checked.emit(self._year, found)
        except RuntimeError:
            pass  # the window closed meanwhile


class RecapScanner(QObject):
    """Owns the scan in flight and the last one that finished."""

    progress = Signal(int, int)
    finished = Signal(object)  # Recap | Exception
    checked = Signal(int, bool)  # year, whether it has ink

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._check_signals = _CheckSignals(self)
        self._check_signals.checked.connect(self.checked)
        self._signals = _ScanSignals(self)
        self._signals.progress.connect(self.progress)
        self._signals.finished.connect(self._on_finished)
        self._busy = False
        self._last: Recap | None = None

    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def last(self) -> Recap | None:
        return self._last

    def start(self, sources: list[Source]) -> bool:
        """Begin a scan. False when one is already running — its answer is
        on the way and will arrive through :attr:`finished` all the same."""
        if self._busy:
            return False
        self._busy = True
        QThreadPool.globalInstance().start(
            _ScanTask(self._signals, sources, self._last)
        )
        return True

    def check(self, sources: list[Source], year: int) -> None:
        """Find out, cheaply, whether *year* has any ink; the answer comes
        through :attr:`checked`."""
        QThreadPool.globalInstance().start(_CheckTask(self._check_signals, sources, year))

    def _on_finished(self, result: object) -> None:
        self._busy = False
        if isinstance(result, Recap):
            self._last = result
        self.finished.emit(result)
