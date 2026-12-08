"""Where the app is allowed to put things, per platform.

Every lookup of a standard folder comes from here, and ``QStandardPaths`` is
what knows the answer on Linux, Windows and macOS alike.

This module deliberately returns directories that already exist: a caller that
has to remember to mkdir is a caller that will eventually forget.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QStandardPaths

WORKSPACE_DIR_NAME = "Penultimate"
# What it was called before 0.31; setup still finds a notebook kept there.
LEGACY_WORKSPACE_DIR_NAME = "penultimate_workspace"


def _standard(location: QStandardPaths.StandardLocation) -> Path:
    """A writable standard location, as a Path.

    ``writableLocation`` can return an empty string when a location has no
    meaning on the platform. Falling back to the app data directory keeps
    callers from having to handle an empty path, since that one is always
    defined wherever Qt runs.
    """
    raw = QStandardPaths.writableLocation(location)
    if not raw:
        raw = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.AppDataLocation
        )
    return Path(raw)


def _ensure(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def documents_dir() -> Path:
    """Where a user's own documents live."""
    return _standard(QStandardPaths.StandardLocation.DocumentsLocation)


def default_workspace_dir() -> Path:
    """The workspace used when the user has not chosen one.

    Created on demand. This is the fallback the first-run flow lands on.
    """
    return _ensure(documents_dir() / WORKSPACE_DIR_NAME)


def cache_dir() -> Path:
    """Scratch space the system may reclaim. Never put anything durable here."""
    return _ensure(_standard(QStandardPaths.StandardLocation.CacheLocation))


def app_data_dir() -> Path:
    """Durable app-private storage."""
    return _ensure(_standard(QStandardPaths.StandardLocation.AppDataLocation))


def history_dir() -> Path:
    """Version-history snapshots kept outside the notebook folder.

    Settings offers this so history does not have to sync alongside the notes.
    It is app data rather than cache: losing it loses restorable versions.
    """
    return _ensure(app_data_dir() / "history")


def export_dir() -> Path:
    """Where an export lands when the user has not named a location."""
    return _ensure(documents_dir())
