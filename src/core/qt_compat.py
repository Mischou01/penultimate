"""Binding-level helpers that differ between Qt for Python and PyQt.

The app runs on PySide6 because it is the only binding with an Android build
(``pyside6-android-deploy``), and a core shared by the desktop and mobile shells
cannot be split across two bindings. Almost all of the Qt API is spelled the
same either way — the exceptions live here rather than at each call site.

The one that matters in practice is liveness. A ``QObject`` owned by C++ can be
destroyed while Python still holds a reference, and calling into the corpse
raises. PyQt answers that with ``sip.isdeleted``; PySide6 answers it with
``shiboken6.isValid``, which is the same question inverted. Wrapping it keeps
the call sites reading the way they always did, so the checks did not have to
have their logic flipped one by one during the migration.
"""

from __future__ import annotations

import atexit

import shiboken6


def is_deleted(obj: object) -> bool:
    """True when the C++ side of ``obj`` is gone and touching it would raise.

    ``shiboken6.isValid`` rejects anything that is not a wrapped object at all,
    including ``None``, which would make a plain inversion report a bare
    ``None`` as a destroyed object. Callers guard for ``None`` separately and
    mean something narrower by this — "I had a real object, is it still there"
    — so a non-wrapper is reported as not-deleted and left to those guards.
    """
    try:
        return not shiboken6.isValid(obj)
    except TypeError:
        return False


def parent_item(item):
    """``item.parentItem()``, without handing *item* over to Python.

    PySide6 (6.11) declares ``parentItem()`` as making the item a child of
    whatever it returns, and when that is None it records the item as owned by
    Python. The next time nothing in Python holds its wrapper, the item is
    deleted: gone from the scene and the screen while the page still holds its
    model, back on the next load. That is how ink vanished. ``topLevelItem()``
    carries no such rule, and with a real parent the rule is harmless. Call this
    instead of ``parentItem()``, always (a test holds the source to it).
    """
    if item.topLevelItem() is item:
        return None
    return item.parentItem()


_clipboard_release_armed = False


def hand_clipboard_back() -> None:
    """Make sure a ``QMimeData`` we built does not outlive the interpreter.

    ``QClipboard.setMimeData`` gives the object to C++, and Qt frees it from a
    library destructor that runs at ``exit()`` — by which point Python has been
    finalised. Freeing it there walks shiboken into deallocating the wrapper
    with no interpreter left to do it in, and the process dies on the way out:
    under PySide6 6.11 a copy followed by a quit was enough, and it took the
    test suite with it too. Anything Qt made itself is unaffected, which is why
    an ordinary text copy never showed this.

    ``atexit`` rather than a hook in ``main``: it runs while the interpreter is
    still up, and it covers every way out of the process — the test suite and
    the CLI entry points included — instead of the one path that remembered to
    ask. What survives the swap is the text, which is all another application
    was ever going to take from us; the app's own private formats go with the
    object that carried them.
    """
    global _clipboard_release_armed
    if _clipboard_release_armed:
        return
    _clipboard_release_armed = True
    atexit.register(_release_clipboard)


def _release_clipboard() -> None:
    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication.instance()
    clipboard = app.clipboard() if app is not None else None
    if clipboard is None:
        return
    data = clipboard.mimeData()
    if data is None or not shiboken6.createdByPython(data):
        return
    clipboard.setText(data.text())


def named_enum(enum_type: type, data: object):
    """The enum member *data* stands for, or ``None`` if it stands for none.

    A widget's stored ``userData`` makes a round trip through ``QVariant``, and
    PySide6 does not bring a ``str``-valued enum member back as the member: it
    hands over a plain ``str`` with the same text, where sip used to return the
    member itself. So ``isinstance(combo.itemData(i), PageLayout)`` is False for
    every item on PySide6, and a picker guarded that way quietly does nothing at
    all. Name the value again instead of trusting what Qt gives back.
    """
    try:
        return enum_type(data)
    except (ValueError, TypeError):
        return None
