"""The app's half of updating: ask quietly, apply only when told.

:mod:`src.updater` does the git work; this wraps it in the two things a GUI
needs. It runs the check on a pool thread, because a ``git fetch`` is a network
call and the window is not going to wait for it. And it remembers the answer in
the preferences, so the dot on the burger button is on screen the moment the
window opens rather than a few seconds later when the network replies.

The check is automatic; applying never is. See :mod:`src.updater` for why an
update is applied by a process that outlives the app rather than by the app
itself.
"""

from __future__ import annotations

import time

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal

from ..updater import (
    UpdateStatus,
    check_for_update,
    download_update,
    installed_version,
)
from .preferences import get_pref, set_pref

# An hour between automatic checks, at launch and while the window stays open.
# A check is one fetch; a daily one missed a release made the same evening.
CHECK_INTERVAL_S = 60 * 60
POLL_MS = 15 * 60 * 1000


class _CheckSignals(QObject):
    finished = Signal(object)  # UpdateStatus
    downloaded = Signal(bool, str)  # ok, why not


class _CheckTask(QRunnable):
    """One ``git fetch`` and the comparison that follows it."""

    def __init__(self, signals: _CheckSignals) -> None:
        super().__init__()
        self._signals = signals

    def run(self) -> None:
        # An exception escaping a Qt override aborts the whole application, and
        # this one runs unattended on a pool thread — so nothing gets out.
        try:
            status = check_for_update()
        except Exception as exc:  # noqa: BLE001 — see above
            status = UpdateStatus(state="error", message=str(exc))
        try:
            self._signals.finished.emit(status)
        except RuntimeError:
            pass  # the window closed during the fetch; nobody is left to tell


class _DownloadTask(QRunnable):
    """The next release, fetched the way this build updates (see updater)."""

    def __init__(self, signals: _CheckSignals, url: str) -> None:
        super().__init__()
        self._signals = signals
        self._url = url

    def run(self) -> None:
        try:
            ok, message = download_update(self._url)
        except Exception as exc:  # noqa: BLE001 — as in _CheckTask
            ok, message = False, str(exc)
        try:
            self._signals.downloaded.emit(ok, message)
        except RuntimeError:
            pass


class UpdateChecker(QObject):
    """Owns the "is there a new version" question and its cached answer."""

    status_changed = Signal(object)  # UpdateStatus
    busy_changed = Signal(bool)
    downloaded = Signal(bool, str)  # ok, why not

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._signals = _CheckSignals(self)
        # Emitted from the pool thread to a receiver that lives here, so Qt
        # delivers it queued — the handler runs on the GUI thread.
        self._signals.finished.connect(self._on_finished)
        self._signals.downloaded.connect(self._on_downloaded)
        self._busy = False
        self._busy_text = ""
        self._status: UpdateStatus | None = None
        self._reconcile()
        # A window left open for days still hears about a release; check()
        # declines until the interval is up.
        self._poll = QTimer(self)
        self._poll.setInterval(POLL_MS)
        self._poll.timeout.connect(self.check)
        self._poll.start()

    # ── state ────────────────────────────────────────────────────────
    @property
    def status(self) -> UpdateStatus | None:
        """The last result this session, or None until one arrives."""
        return self._status

    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def busy_text(self) -> str:
        """What the busy state is doing, for the About page."""
        return self._busy_text

    def pending_version(self) -> str:
        """A waiting update remembered from a previous session, or ""."""
        return str(get_pref("update_pending_version"))

    def _reconcile(self) -> None:
        """Forget a pending update that has since been installed.

        Otherwise the dot outlives the update it was announcing: applying one
        restarts the app, and nothing else would clear the flag until the next
        check came round.
        """
        pending = self.pending_version()
        if pending and pending == installed_version():
            set_pref("update_pending_version", "")

    # ── checking ─────────────────────────────────────────────────────
    def check(self, force: bool = False) -> bool:
        """Start a check. Returns whether one actually began.

        Unforced calls are the automatic path and decline politely: switched
        off, checked within the hour, or one already in flight.
        """
        if self._busy:
            return False
        if not force:
            if not bool(get_pref("update_check_on_launch")):
                return False
            last = int(get_pref("update_last_check"))
            if last and (time.time() - last) < CHECK_INTERVAL_S:
                return False

        self._busy_text = "Checking…"
        self._set_busy(True)
        QThreadPool.globalInstance().start(_CheckTask(self._signals))
        return True

    def download(self, url: str) -> bool:
        """Fetch the release at *url*; ``downloaded`` says how it went."""
        if self._busy:
            return False
        self._busy_text = "Downloading the update…"
        self._set_busy(True)
        QThreadPool.globalInstance().start(_DownloadTask(self._signals, url))
        return True

    def _on_downloaded(self, ok: bool, message: str) -> None:
        self._set_busy(False)
        self.downloaded.emit(ok, message)

    def _set_busy(self, busy: bool) -> None:
        if self._busy == busy:
            return
        self._busy = busy
        self.busy_changed.emit(busy)

    def _on_finished(self, status: UpdateStatus) -> None:
        self._set_busy(False)
        self._status = status
        # Only a conclusive answer is worth remembering. An unreachable remote
        # says nothing about whether an update exists, so it must not reset the
        # check timer (we would stop retrying) or clear a known-pending one.
        if status.state in ("available", "current"):
            set_pref("update_last_check", int(time.time()))
            set_pref(
                "update_pending_version",
                status.remote_version if status.available else "",
            )
        self.status_changed.emit(status)

    def forget_pending(self) -> None:
        """Clear the waiting-update flag — the update is being applied now."""
        set_pref("update_pending_version", "")
