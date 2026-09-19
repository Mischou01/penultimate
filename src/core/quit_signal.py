"""The quit nobody clicks.

Logging out, rebooting and ``systemctl --user stop`` all send SIGTERM and then
wait a handful of seconds before SIGKILL. Qt does not answer it, so the process
dies where it stands: ``closeEvent`` never runs, and everything written since
the last autosave tick goes with it. A notebook is the wrong sort of app to
lose a page to a reboot. Ctrl+C in a terminal is the same story told twice —
it arrives as SIGINT, and a Qt app parked in its event loop answers that about
as reliably.

The awkward part is that a Python signal handler cannot run while the
interpreter is parked inside Qt's loop; it is only queued, and for an idle
window "the next time Python runs" can be never. ``signal.set_wakeup_fd`` is
the way out — the C-level handler writes the signal number into a socket, and
a socket is something Qt's loop already knows how to wait on, so the callback
comes back as ordinary Python on the GUI thread.
"""

from __future__ import annotations

import contextlib
import os
import signal
import socket
from collections.abc import Callable

from PySide6.QtCore import QSocketNotifier

#: SIGTERM is the session ending; SIGINT is the same request typed by hand.
_SIGNALS = tuple(
    getattr(signal, name) for name in ("SIGTERM", "SIGINT") if hasattr(signal, name)
)

# All four are kept alive for the life of the process: the sockets are the
# channel the C handler writes into, and a notifier nobody holds stops watching.
_read: socket.socket | None = None
_write: socket.socket | None = None
_notifier: QSocketNotifier | None = None
_on_quit: Callable[[], None] | None = None
_previous: dict[int, object] = {}
_asked = False


def install(on_quit: Callable[[], None]) -> bool:
    """Run *on_quit* on the GUI thread when the session asks the app to stop.

    False if there was nothing to install — a platform without these signals,
    or a call from somewhere other than the main thread, which is the only one
    Python will take a signal handler from. The app runs fine without it; it
    just goes back to dying where it stands.
    """
    global _read, _write, _notifier, _on_quit

    _on_quit = on_quit
    if _notifier is not None:
        return True  # already watching — only the callback changed
    if not _SIGNALS:
        return False
    try:
        _read, _write = socket.socketpair()
        _read.setblocking(False)
        _write.setblocking(False)
        signal.set_wakeup_fd(_write.fileno())
        for number in _SIGNALS:
            # A Python handler has to exist or the default action ends the
            # process before the byte is ever read. It does nothing itself:
            # the work happens in _wake, which the event loop reaches in its
            # own time rather than in the middle of whatever was interrupted.
            _previous[number] = signal.getsignal(number)
            signal.signal(number, _noop)
    except (OSError, ValueError):
        _restore()
        return False
    _notifier = QSocketNotifier(_read.fileno(), QSocketNotifier.Type.Read)
    _notifier.activated.connect(_wake)
    return True


def _noop(*_args) -> None:
    """Deliberately empty — see :func:`install`."""


def _wake() -> None:
    global _asked

    try:
        arrived = _read.recv(4096) if _read is not None else b""
    except OSError:
        return
    number = next((n for n in arrived if n in _SIGNALS), None)
    if number is None:
        return

    if _asked:
        # Asked twice means the first one is not working. Stop being in the
        # way: hand the signal back to the default action, which is the whole
        # point of pressing it again.
        signal.signal(number, signal.SIG_DFL)
        os.kill(os.getpid(), number)
        return
    _asked = True
    if _on_quit is not None:
        _on_quit()


def _restore() -> None:
    """Put the interpreter back as it was found."""
    global _read, _write, _notifier, _asked
    with contextlib.suppress(OSError, ValueError):
        signal.set_wakeup_fd(-1)
    for number, handler in _previous.items():
        if handler is not None:
            signal.signal(number, handler)
    _previous.clear()
    if _notifier is not None:
        _notifier.setEnabled(False)
    _notifier = None
    for sock in (_read, _write):
        if sock is not None:
            sock.close()
    _read = _write = None
    _asked = False


def _reset_for_tests() -> None:
    """Uninstall, so one test's signals are not the next one's."""
    global _on_quit
    _restore()
    _on_quit = None
