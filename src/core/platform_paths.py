"""Where the app is allowed to put things, per platform.

The desktop build hardcodes ``~/Documents`` and the XDG cache directory in a
handful of places. Neither exists on Android, where an app writes to the
directories the system hands it and nowhere else — so every one of those
lookups has to come from here instead, and ``QStandardPaths`` is what knows the
answer on all three platforms.

This module deliberately returns directories that already exist: a caller that
has to remember to mkdir is a caller that will eventually forget, and on
Android the failure mode is a permission error rather than a missing folder.
"""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QStandardPaths, QSysInfo

_WORKSPACE_DIR_NAME = "penultimate_workspace"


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


def on_android() -> bool:
    return QSysInfo.productType().lower() == "android"


def documents_dir() -> Path:
    """Where a user's own documents live.

    On Android this is app-scoped rather than the shared Documents folder: the
    workspace starts out as the app's own data, and a folder other apps can
    see — see :func:`browse_root` — is something the user chooses.
    """
    return _standard(QStandardPaths.StandardLocation.DocumentsLocation)


def default_workspace_dir() -> Path:
    """The workspace used when the user has not chosen one.

    Created on demand. This is the fallback the first-run flow lands on, and
    on Android the only location available without all-files access.
    """
    return _ensure(documents_dir() / _WORKSPACE_DIR_NAME)


def browse_root() -> Path:
    """Where choosing a folder for the notebook starts.

    On Android, the phone's shared storage: the storage a sync app such as
    Syncthing reaches too. Anywhere else, the home folder.
    """
    if not on_android():
        return Path.home()
    for candidate in ("/storage/emulated/0", os.environ.get("EXTERNAL_STORAGE", "")):
        if candidate and Path(candidate).is_dir():
            return Path(candidate)
    return Path("/sdcard")


def is_app_private(path: str | Path) -> bool:
    """Whether *path* is somewhere no other app can see, and so nothing can sync.

    Both of an Android app's own areas count: its internal storage under
    /data, and its folder under Android/data, which other apps lost access to
    in Android 11.
    """
    if not on_android():
        return False
    text = str(path)
    return text.startswith("/data/") or "/Android/data/" in text


def cache_dir() -> Path:
    """Scratch space the system may reclaim. Never put anything durable here."""
    return _ensure(_standard(QStandardPaths.StandardLocation.CacheLocation))


def app_data_dir() -> Path:
    """Durable app-private storage, backed up with the app on Android."""
    return _ensure(_standard(QStandardPaths.StandardLocation.AppDataLocation))


def secrets_dir() -> Path:
    """Where a saved token or key goes when there is no keyring.

    App data, except on Android: its automatic backup copies the app's files
    to the user's Google account, and ``no_backup`` beside them is the one
    folder it never copies.
    """
    if on_android():
        return _ensure(app_data_dir().parent / "no_backup")
    return app_data_dir()


def history_dir() -> Path:
    """Version-history snapshots kept outside the notebook folder.

    Settings offers this so history does not have to sync alongside the notes.
    It is app data rather than cache: losing it loses restorable versions.
    """
    return _ensure(app_data_dir() / "history")


def export_dir() -> Path:
    """Where an export lands when the user has not named a location."""
    return _ensure(documents_dir())
