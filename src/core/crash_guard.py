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

Two quieter records sit beside the crash log. A segfault ends the process
before any Python runs, so ``faulthandler`` writes the stacks from the signal
handler into ``fault.log``, folded into the crash log at the next launch. And
Qt's own warnings, with Python's, go to ``warnings.log``: they only ever reach
stderr, which nobody sees when the app is started from its icon.
"""

from __future__ import annotations

import faulthandler
import re
import sys
import threading
import warnings
import traceback
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from types import TracebackType

from PySide6.QtCore import QCoreApplication, QStandardPaths, QtMsgType, QTimer, qInstallMessageHandler

#: A page that fails to paint fails again on every frame. Each distinct
#: traceback is written down and reported once; identical ones after that are
#: neither logged nor shown, and after this many distinct ones the app stops
#: interrupting altogether — by then the news is that it is broken, not what
#: broke — while the log keeps every first occurrence.
_MAX_REPORTS = 3

#: Enough to hold a session's worth of failures without growing forever.
_MAX_LOG_BYTES = 256 * 1024

#: Distinct warnings written per session; past this the log would only be noise.
_MAX_WARNINGS = 100

Handler = Callable[[str, str], None]

_handlers: list[Handler] = []
_seen: set[str] = set()
_reports = 0
_in_hook = False
_previous_hook: Callable | None = None
_warnings_seen: set[str] = set()
_previous_showwarning: Callable | None = None
# faulthandler writes to the descriptor from inside the signal handler, so the
# file has to be open, and stay open, before anything goes wrong.
_fault_file = None


def log_path() -> Path:
    """Where tracebacks are kept — outside the notebook, which is the user's."""
    root = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppDataLocation
    )
    base = Path(root) if root else Path.home() / ".penultimate"
    return base / "crash.log"


def fault_path() -> Path:
    return log_path().with_name("fault.log")


def warnings_path() -> Path:
    return log_path().with_name("warnings.log")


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
    _install_fault_handler()
    _install_warning_hooks()


def _install_fault_handler() -> None:
    global _fault_file
    path = fault_path()
    try:
        if path.exists() and path.stat().st_size:
            when = datetime.fromtimestamp(path.stat().st_mtime)
            text = path.read_text(encoding="utf-8", errors="replace")
            _write(f"fatal signal in the previous run\n{text}", when=when)
        path.parent.mkdir(parents=True, exist_ok=True)
        _fault_file = path.open("w", encoding="utf-8")
        faulthandler.enable(_fault_file, all_threads=True)
    except (OSError, ValueError):
        pass


def _install_warning_hooks() -> None:
    global _previous_showwarning
    qInstallMessageHandler(_qt_message)
    _previous_showwarning = warnings.showwarning
    warnings.showwarning = _show_warning


def _note_warning(text: str) -> None:
    # Coordinates, sizes and addresses differ every time; the warning does not.
    key = re.sub(r"0x[0-9a-fA-F]+|\d+", "#", text)
    if key in _warnings_seen or len(_warnings_seen) >= _MAX_WARNINGS:
        return
    _warnings_seen.add(key)
    _write(text + "\n", warnings_path())


def _qt_message(mode: QtMsgType, context, message: str) -> None:
    # An exception escaping a message handler aborts the process.
    try:
        # Installing a handler silences Qt's default output; keep it.
        sys.stderr.write(message + "\n")
        if mode not in (QtMsgType.QtDebugMsg, QtMsgType.QtInfoMsg):
            where = f" ({context.file}:{context.line})" if context.file else ""
            # A Qt warning raised by a Python call is only findable by who made it.
            stack = "".join(traceback.format_stack(limit=8)[:-1])
            _note_warning(
                f"Qt {mode.name.removeprefix('Qt').removesuffix('Msg')}: {message}{where}"
                + (f"\n{stack.rstrip()}" if stack else "")
            )
    except Exception:  # noqa: BLE001
        pass


def _show_warning(message, category, filename, lineno, file=None, line=None) -> None:
    if _previous_showwarning is not None:
        _previous_showwarning(message, category, filename, lineno, file, line)
    try:
        _note_warning(f"{category.__name__}: {message} ({filename}:{lineno})")
    except Exception:  # noqa: BLE001
        pass


def _fingerprint(kind: type[BaseException], tb: TracebackType | None) -> str:
    """Name the failure by where it happened, not by what it said.

    The message often carries a coordinate or a page title that differs every
    frame; the frames it came from do not, which is what makes "the same bug
    again" recognisable.
    """
    frames = traceback.extract_tb(tb)
    where = ";".join(f"{frame.filename}:{frame.lineno}" for frame in frames)
    return f"{kind.__name__}@{where}"


def _write(text: str, path: Path | None = None, when: datetime | None = None) -> None:
    path = path or log_path()
    when = when or datetime.now()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Truncating beats rotating here: the file is read by a person who was
        # just told about a crash, and the recent ones are the ones they want.
        if path.exists() and path.stat().st_size > _MAX_LOG_BYTES:
            path.unlink()
        with path.open("a", encoding="utf-8") as log:
            log.write(f"\n=== {when.isoformat(timespec='seconds')} ===\n")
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
    _warnings_seen.clear()
    _reports = 0
    _in_hook = False
