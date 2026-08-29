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

from ..io.publish import (
    PublishError,
    Target,
    enable_pages,
    ensure_repo,
    gh_account,
    live_site,
    publish_site,
)


def _answer(signals: QObject, name: str, *args) -> None:
    """Emit *signals.name* unless the window that asked has gone.

    These questions outlive their asker: someone opens the settings window,
    closes it and quits inside the second the network takes, and the carrier
    the answer was going to arrive on has been deleted underneath us. Reaching
    for the signal is itself what raises, so the lookup is inside the guard.
    """
    try:
        getattr(signals, name).emit(*args)
    except RuntimeError:
        pass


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


class _StatusSignals(QObject):
    checked = pyqtSignal(bool, str)  # could we tell, the address being served


class _StatusTask(QRunnable):
    """Ask GitHub what it is serving for a repository we published before.

    The account is looked up here rather than handed in, so the settings page
    can ask this question without a single blocking call on its own thread.
    """

    def __init__(self, signals: _StatusSignals, repo: str, branch: str) -> None:
        super().__init__()
        self._signals = signals
        self._repo = repo
        self._branch = branch

    def run(self) -> None:
        try:
            owner = gh_account()
            if owner is None:
                _answer(self._signals, "checked", False, "")
                return
            known, url = live_site(
                Target(owner=owner, repo=self._repo, branch=self._branch)
            )
        except Exception:  # noqa: BLE001 - nothing may escape a pool thread
            known, url = False, ""
        _answer(self._signals, "checked", known, url)


class _AccountSignals(QObject):
    found = pyqtSignal(str)  # the login, or "" for nobody


class _AccountTask(QRunnable):
    """Who is signed in to the GitHub CLI.

    `gh api user` is a network round-trip — a third of a second on a good
    connection — so asking it on the GUI thread stalls whatever the user was
    doing. The answer is still measured rather than remembered; it just
    arrives a moment after the page it fills in.
    """

    def __init__(self, signals: _AccountSignals) -> None:
        super().__init__()
        self._signals = signals

    def run(self) -> None:
        try:
            login = gh_account() or ""
        except Exception:  # noqa: BLE001 - nothing may escape a pool thread
            login = ""
        _answer(self._signals, "found", login)


class Publisher(QObject):
    """Runs one publish at a time and says how it is going."""

    step = pyqtSignal(str)
    finished = pyqtSignal(object)  # PublishResult
    busy_changed = pyqtSignal(bool)
    site_checked = pyqtSignal(bool, str)  # could we tell, the address served
    account_found = pyqtSignal(str)  # the login, or "" for nobody

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._busy = False
        self._asking_account = False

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

    def check_site(self, repo: str, branch: str) -> None:
        """Ask whether *repo* is still serving a site; answer on site_checked."""
        if self._busy or not repo:
            return
        signals = _StatusSignals()
        signals.checked.connect(self.site_checked)
        self._status_signals = signals
        QThreadPool.globalInstance().start(_StatusTask(signals, repo, branch))

    def check_account(self) -> None:
        """Ask who is signed in; answer on account_found. One at a time."""
        if self._asking_account:
            return
        self._asking_account = True
        signals = _AccountSignals()
        signals.found.connect(self._on_account_found)
        self._account_signals = signals
        QThreadPool.globalInstance().start(_AccountTask(signals))

    def _on_account_found(self, login: str) -> None:
        self._asking_account = False
        self.account_found.emit(login)

    def _on_finished(self, result: PublishResult) -> None:
        self._busy = False
        self.busy_changed.emit(False)
        self.finished.emit(result)
