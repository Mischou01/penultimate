"""Running a publish off the GUI thread.

A push is a network call over an unknown amount of data — the first publish of
a notebook with PDFs in it moves a few megabytes — so it cannot happen on the
thread painting the window. This wraps :mod:`io.publish` the way
:mod:`core.update_check` wraps the updater: a ``QRunnable`` on the global pool,
one signal back, and every exception caught inside ``run`` because one escaping
a Qt override takes the whole application down with it.

The steps are reported as they finish rather than as a percentage. There is no
honest percentage available — ``git push`` does not tell us how far along it is
— and three named steps say more than a bar that jumps.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal

from ..io.publish import PublishError, Target, ensure_repo, enable_pages, publish_site


@dataclass
class PublishResult:
    """What happened, in a form the window can show without interpreting."""

    target: Target
    url: str | None = None
    error: str = ""
    #: True when the push worked but Pages would not turn on — a private
    #: repository on a free plan. The site is uploaded and ready; it is only
    #: not being served.
    pages_declined: bool = False

    @property
    def ok(self) -> bool:
        return not self.error


class _Signals(QObject):
    step = pyqtSignal(str)
    finished = pyqtSignal(object)  # PublishResult


class _PublishTask(QRunnable):
    def __init__(self, signals: _Signals, site: Path, target: Target) -> None:
        super().__init__()
        self._signals = signals
        self._site = site
        self._target = target

    def run(self) -> None:
        try:
            self._signals.step.emit("Preparing the repository…")
            ensure_repo(self._target)

            self._signals.step.emit("Uploading the site…")
            publish_site(self._site, self._target)

            self._signals.step.emit("Turning on the web page…")
            url = enable_pages(self._target)

            self._signals.finished.emit(
                PublishResult(
                    target=self._target,
                    url=url or self._target.url,
                    pages_declined=url is None,
                )
            )
        except PublishError as exc:
            self._signals.finished.emit(
                PublishResult(target=self._target, error=str(exc))
            )
        except Exception as exc:  # noqa: BLE001 - nothing may escape a pool thread
            self._signals.finished.emit(
                PublishResult(target=self._target, error=f"{type(exc).__name__}: {exc}")
            )


class Publisher(QObject):
    """Runs one publish at a time and says how it is going."""

    step = pyqtSignal(str)
    finished = pyqtSignal(object)  # PublishResult
    busy_changed = pyqtSignal(bool)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._busy = False

    def busy(self) -> bool:
        return self._busy

    def start(self, site: Path | str, target: Target) -> bool:
        """Begin publishing; False when one is already running."""
        if self._busy:
            return False
        self._busy = True
        self.busy_changed.emit(True)

        signals = _Signals()
        signals.step.connect(self.step)
        signals.finished.connect(self._on_finished)
        # Held on self so the carrier outlives start(); a QObject that goes out
        # of scope takes its queued connections with it.
        self._signals = signals

        QThreadPool.globalInstance().start(_PublishTask(signals, Path(site), target))
        return True

    def _on_finished(self, result: PublishResult) -> None:
        self._busy = False
        self.busy_changed.emit(False)
        self.finished.emit(result)
