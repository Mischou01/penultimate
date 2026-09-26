"""The AppImage's entry in the applications menu.

An AppImage installs nothing, so nothing puts it in the menu: the app offers
to, once. The entry is named after the desktop file name the app reports
(``penultimate``), which is how a Wayland compositor matches the window to its
icon. A source install's launcher from install.sh has the same name and is
left alone — that person already has a menu entry.
"""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

_ICON_SOURCE = Path(__file__).resolve().parents[1] / "assets" / "app_icon.png"
# Marks the entry as this feature's, so a moved AppImage can repoint it and a
# source install's launcher is never mistaken for it.
_MARK = "X-Penultimate-AppImage=true"


def _data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")


def entry_path() -> Path:
    return _data_home() / "applications" / "penultimate.desktop"


def _quote(path: str) -> str:
    """*path* as one Exec argument.

    The Desktop Entry spec unescapes the file's strings before it reads the
    Exec quoting, so each backslash the quoting adds is doubled once more.
    """
    for ch in '\\"`$':
        path = path.replace(ch, "\\" + ch)
    return '"' + path.replace("%", "%%").replace("\\", "\\\\") + '"'


def state(appimage: str) -> str:
    """"absent", "current", "moved" (ours, pointing elsewhere) or "other"."""
    try:
        text = entry_path().read_text(encoding="utf-8")
    except FileNotFoundError:
        return "absent"
    except OSError:
        return "other"
    if _MARK not in text:
        return "other"
    return "current" if f"Exec={_quote(appimage)}\n" in text else "moved"


def write(appimage: str) -> None:
    """Write (or repoint) the entry and its icon. Raises OSError on failure."""
    icon_dir = _data_home() / "icons" / "hicolor" / "256x256" / "apps"
    icon_dir.mkdir(parents=True, exist_ok=True)
    icon = QImage(str(_ICON_SOURCE)).scaled(
        256,
        256,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    if not icon.save(str(icon_dir / "penultimate.png")):
        raise OSError(f"could not write the icon to {icon_dir}")
    entry = entry_path()
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Penultimate\n"
        "Comment=Another note-taking app\n"
        f"Exec={_quote(appimage)}\n"
        "Icon=penultimate\n"
        "Terminal=false\n"
        "Categories=Utility;\n"
        "StartupWMClass=penultimate\n"
        f"{_MARK}\n",
        encoding="utf-8",
    )
