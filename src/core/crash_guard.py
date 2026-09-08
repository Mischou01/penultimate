"""Keeping one mistake from taking the window down with it.

An unhandled Python exception inside an event handler or a paint has to be
caught somewhere, or a stray ``AttributeError`` costs the user everything drawn
since the last autosave. PySide6 prints such a traceback and lets the loop turn
again, which keeps the window up but leaves the failure unsaid and unsaved —
and a page that fails to paint fails on every frame. The ``sys.excepthook``
installed here is what makes the app say something and save what is open
instead. It fires for both routes out of Python: a slot invoked by Qt, and an
override Qt calls back into (measured; the override case announces itself as
"Error calling Python override of ..." first, then comes here).

Nothing here decides what to do about a failure. It writes the traceback down
and hands it to whoever registered — the window, which saves what is open and
then says so — on the next turn of the event loop rather than inside the call
that failed, because that call is usually a paint or an event handler Qt is in
the middle of, and a dialog opened from inside one re-enters it.
"""

from __future__ import annotations

import sys
import threading
import traceback
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from types import TracebackType

from PySide6.QtCore import QCoreApplication, QStandardPaths, QTimer

#: A page that fails to paint fails again on every frame. Each distinct
#: traceback is written down and reported once; identical ones after that are
#: neither logged nor shown, and after this many distinct ones the app stops
#: interrupting altogether — by then the news is that it is broken, not what
#: broke — while the log keeps every first occurrence.
_MAX_REPORTS = 3

#: Enough to hold a session's worth of failures without growing forever.
_MAX_LOG_BYTES = 256 * 1024

Handler = Callable[[str, str], None]

_handlers: list[Handler] = []
_seen: set[str] = set()
_reports = 0
_in_hook = False
_previous_hook: Callable | None = None


def log_path() -> Path:
    """Where tracebacks are kept — outside the notebook, which is the user's."""
    root = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppDataLocation
    )
    base = Path(root) if root else Path.home() / ".penultimate"
    return base / "crash.log"


def on_crash(handler: Handler) -> None:
    """Register something to run after a failure has been written down.

    Called with a one-line summary and the whole traceback, on the GUI thread,
    from the event loop rather than from the failing call.
    """
    _handlers.append(handler)


def install() -> None:
    """Take over the exception hooks. Safe to call more than once."""
    global _previous_hook
    if sys.excepthook is _hook:
        return
    _previous_hook = sys.excepthook
    sys.excepthook = _hook
    threading.excepthook = _thread_hook


def _fingerprint(kind: type[BaseException], tb: TracebackType | None) -> str:
    """Name the failure by where it happened, not by what it said.

    The message often carries a coordinate or a page title that differs every
    frame; the frames it came from do not, which is what makes "the same bug
    again" recognisable.
    """
    frames = traceback.extract_tb(tb)
    where = ";".join(f"{frame.filename}:{frame.lineno}" for frame in frames)
    return f"{kind.__name__}@{where}"


def _write(text: str) -> None:
    path = log_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Truncating beats rotating here: the file is read by a person who was
        # just told about a crash, and the recent ones are the ones they want.
        if path.exists() and path.stat().st_size > _MAX_LOG_BYTES:
            path.unlink()
        with path.open("a", encoding="utf-8") as log:
            log.write(f"\n=== {datetime.now().isoformat(timespec='seconds')} ===\n")
            log.write(text)
    except OSError:
        pass  # a crash report that cannot be saved must not become a crash


def _notify(handler: Handler, summary: str, detail: str) -> None:
    try:
        handler(summary, detail)
    except Exception:  # noqa: BLE001 - the handler failing must not recurse
        traceback.print_exc()


def _hook(
    kind: type[BaseException],
    value: BaseException,
    tb: TracebackType | None,
) -> None:
    global _in_hook, _reports

    if issubclass(kind, (KeyboardInterrupt, SystemExit)):
        if _previous_hook is not None:
            _previous_hook(kind, value, tb)
        return

    if _in_hook:
        # Something in here failed. Print it plainly and stop: recursing
        # through the reporting path is how a bug becomes a hang.
        traceback.print_exception(kind, value, tb)
        return

    _in_hook = True
    try:
        text = "".join(traceback.format_exception(kind, value, tb))
        sys.stderr.write(text)
        sys.stderr.flush()

        fingerprint = _fingerprint(kind, tb)
        if fingerprint in _seen:
            return
        _seen.add(fingerprint)
        _write(text)

        if _reports >= _MAX_REPORTS:
            return
        _reports += 1
        summary = f"{kind.__name__}: {value}" if str(value) else kind.__name__
        for handler in list(_handlers):
            if QCoreApplication.instance() is None:
                _notify(handler, summary, text)
            else:
                QTimer.singleShot(
                    0,
                    lambda h=handler, s=summary, t=text: _notify(h, s, t),
                )
    finally:
        _in_hook = False


def _thread_hook(args) -> None:
    """A worker thread dying, which ``sys.excepthook`` never hears about.

    Written down but not shown: the handlers put a dialog on the screen, and
    the screen belongs to the GUI thread. Every worker in the app already
    catches its own failures, so anything reaching here is a bug to read about
    in the log after the fact — the recogniser quietly stopping answering, say
    — rather than something the person drawing can act on.
    """
    if issubclass(args.exc_type, SystemExit):
        return
    text = "".join(
        traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)
    )
    name = getattr(args.thread, "name", "?")
    sys.stderr.write(f"[{name}] {text}")
    fingerprint = f"{name}/{_fingerprint(args.exc_type, args.exc_traceback)}"
    if fingerprint in _seen:
        return
    _seen.add(fingerprint)
    _write(f"thread {name}\n{text}")


def _reset_for_tests() -> None:
    """Forget what has been seen, so one test's crash is not another's."""
    global _reports, _in_hook
    _handlers.clear()
    _seen.clear()
    _reports = 0
    _in_hook = False
