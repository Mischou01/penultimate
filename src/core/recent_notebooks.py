"""The notebooks you have been in, so going back to one is a click.

A notebook is a folder, and the app used to remember exactly one of them —
``last_workspace_path``, the one to reopen at launch. Every other notebook had
to be found in a file dialog again, which is a poor way to keep a school
notebook, a journal and a pile of personal notes side by side.

Kept as JSON in a single preference rather than the comma-joined shape the
onboarding keys use: a folder name may contain a comma, and unlike those this
list is ordered — the order *is* the feature.

Paths are normalised as text and never resolved. ``Path.resolve()`` follows
symlinks and stats every component, which on a notebook that lives on a drive
that is not plugged in — the exact case this list has to survive — is where a
menu goes to hang.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .preferences import get_pref, set_pref

#: Enough to hold the notebooks somebody actually moves between. The menu
#: shows fewer than this; the rest are kept so a notebook does not fall off
#: the list over a fortnight spent inside one of the others.
LIMIT = 12

_KEY = "recent_notebooks"


def _normalise(path: Path | str | None) -> str:
    if not path:
        return ""
    return os.path.normpath(str(Path(path).expanduser()))


def is_notebook(path: Path | str) -> bool:
    """True if the folder is one this app can open."""
    try:
        return (Path(path) / "workspace.json").is_file()
    except OSError:
        return False


def _load() -> list[dict]:
    try:
        raw = json.loads(str(get_pref(_KEY)) or "[]")
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(raw, list):
        return []
    seen: set[str] = set()
    kept: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        path = _normalise(item.get("path"))
        if not path or path in seen:
            continue
        seen.add(path)
        try:
            opened_at = float(item.get("opened_at", 0.0))
        except (TypeError, ValueError):
            opened_at = 0.0
        kept.append(
            {
                "path": path,
                "name": str(item.get("name") or Path(path).name),
                "opened_at": opened_at,
            }
        )
    return kept[:LIMIT]


def remember(path: Path | str, *, name: str | None = None) -> None:
    """Put a notebook at the front of the list, or move it there."""
    key = _normalise(path)
    if not key:
        return
    kept = [entry for entry in _load() if entry["path"] != key]
    kept.insert(
        0,
        {
            "path": key,
            "name": name or Path(key).name or key,
            "opened_at": time.time(),
        },
    )
    set_pref(_KEY, json.dumps(kept[:LIMIT]))


def forget(path: Path | str) -> None:
    """Drop one — a notebook that has been moved away, or was never wanted."""
    key = _normalise(path)
    set_pref(_KEY, json.dumps([e for e in _load() if e["path"] != key]))


def entries(current: Path | str | None = None) -> list[dict]:
    """Most recent first, each with ``path``, ``name``, ``opened_at``,
    ``missing`` and ``current``.

    A notebook on a drive that is not plugged in stays on the list and is
    marked ``missing``: dropping it would mean the list quietly emptying
    itself every time somebody works from a laptop.
    """
    key = _normalise(current)
    return [
        {**entry, "missing": not is_notebook(entry["path"]), "current": entry["path"] == key}
        for entry in _load()
    ]
