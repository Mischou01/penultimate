"""Which features have been used, and the counts hints wait on.

The First steps card ticks from here, the Guide marks what has been used, and a
hint for a feature already in use is never shown. Call sites are one line
(``feature_use.mark("split_view")``) wherever the feature actually happens, so
a feature reached by key, menu, palette or toolbar is counted once, at the
same place.

:func:`note` is the other half: things that are not a feature being used but
that a hint watches for (an undo with nothing left, a page switch). They go to
whoever :func:`listen` ed, which is the hint engine; nothing is stored.
"""

from __future__ import annotations

import json
from collections.abc import Callable

from . import preferences
from .preferences import add_to_pref_set, get_pref, get_pref_set, set_pref

_used: set[str] | None = None
_counts: dict[str, int] | None = None
_read_from: object = None  # the settings store the two above came from
_listeners: list[Callable[[str, object], None]] = []


def _fresh() -> None:
    """Drop what was read from another settings file (tests move it)."""
    global _used, _counts, _read_from
    store = preferences._settings()
    if store is not _read_from:
        _used = _counts = None
        _read_from = store


def _used_set() -> set[str]:
    global _used
    _fresh()
    if _used is None:
        _used = get_pref_set("features_used")
    return _used


def is_used(uid: str) -> bool:
    return uid in _used_set()


def used() -> frozenset[str]:
    return frozenset(_used_set())


def mark(uid: str) -> None:
    """Record that *uid* was used. Cheap after the first time."""
    used_now = _used_set()
    if uid in used_now:
        return
    used_now.add(uid)
    add_to_pref_set("features_used", uid)
    _tell("used", uid)


def note(event: str, value: object = None) -> None:
    """Something a hint watches for happened."""
    _tell(event, value)


def listen(callback: Callable[[str, object], None]) -> Callable[[], None]:
    """Hear every :func:`mark` (as ``("used", uid)``) and :func:`note`.
    Returns the call that stops listening."""
    _listeners.append(callback)
    return lambda: _listeners.remove(callback) if callback in _listeners else None


def _tell(event: str, value: object) -> None:
    for callback in list(_listeners):
        callback(event, value)


def _count_map() -> dict[str, int]:
    global _counts
    _fresh()
    if _counts is None:
        try:
            loaded = json.loads(str(get_pref("feature_counts")))
        except ValueError:
            loaded = {}
        _counts = {k: int(v) for k, v in loaded.items()} if isinstance(loaded, dict) else {}
    return _counts


def count(name: str) -> int:
    return _count_map().get(name, 0)


def bump(name: str, by: int = 1) -> int:
    """Add to a count kept across launches; returns the new total."""
    counts = _count_map()
    counts[name] = counts.get(name, 0) + by
    set_pref("feature_counts", json.dumps(counts, separators=(",", ":")))
    return counts[name]

