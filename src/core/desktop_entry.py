"""Penultimate's entry in the Linux applications menu, written in one place.

Three things need the same entry: ``install.sh`` for a source install, the
AppImage build (which carries one inside the image), and the AppImage itself,
which installs nothing and so offers to add its own. All three come through
:func:`render`, so they cannot drift apart.

The entry is named after the desktop file name the app reports
(``penultimate``), which is how a Wayland compositor matches the window to its
icon. Only the AppImage's own entry carries :data:`_MARK`: that is what lets a
moved AppImage repoint it, and what keeps it from ever mistaking a source
install's launcher for its own: that one it replaces only when the user says so.

Run as a module it is the command line the shell scripts use::

    python -m src.core.desktop_entry install <program>   # entry + icons
    python -m src.core.desktop_entry print <program>     # the entry, to stdout
    python -m src.core.desktop_entry remove <program>    # entry + icons, if ours
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

_ICON_SOURCE = Path(__file__).resolve().parents[1] / "assets" / "app_icon.png"
_MARK = "X-Penultimate-AppImage=true"
# Resampled per size: one large file under every size reads as mush in a panel.
_ICON_SIZES = (512, 256, 128, 64, 48)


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


def render(exec_line: str, *, appimage: bool = False) -> str:
    """The entry's text, with *exec_line* as its already-quoted Exec value."""
    # StartupWMClass ties the running window back to this entry; without it a
    # taskbar shows the window as an unknown app with a generic icon.
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        "Name=Penultimate",
        "Comment=Another note-taking app",
        f"Exec={exec_line}",
        "Icon=penultimate",
        "Terminal=false",
        "Categories=Utility;",
        "StartupWMClass=penultimate",
    ]
    if appimage:
        lines.append(_MARK)
    return "\n".join(lines) + "\n"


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


def install_icons() -> None:
    """Put the icon into the user's hicolor theme. Raises OSError on failure.

    By name, never by an absolute Icon= path: several desktops, and every
    Wayland compositor, only look the name up in the theme.
    """
    image = QImage(str(_ICON_SOURCE))
    if image.isNull():
        raise OSError(f"could not read the icon at {_ICON_SOURCE}")
    theme = _data_home() / "icons" / "hicolor"
    for size in _ICON_SIZES:
        target = theme / f"{size}x{size}" / "apps"
        target.mkdir(parents=True, exist_ok=True)
        scaled = image.scaled(
            size,
            size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        if not scaled.save(str(target / "penultimate.png")):
            raise OSError(f"could not write the icon to {target}")


def write(program: str, *, appimage: bool = True) -> None:
    """Write (or repoint) the entry for *program*, and its icons.

    Raises OSError on failure.
    """
    install_icons()
    entry = entry_path()
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text(render(_quote(program), appimage=appimage), encoding="utf-8")


def remove(program: str) -> bool:
    """Take the entry and its icons back off, if the entry is *program*'s.

    Another install's entry is left alone: the AppImage must not remove a
    source install's launcher, nor the other way round. True when removed.
    """
    try:
        text = entry_path().read_text(encoding="utf-8")
    except OSError:
        return False
    # Bare too: launchers from before the Exec line was quoted.
    if not any(f"Exec={e}\n" in text for e in (_quote(program), program)):
        return False
    entry_path().unlink()
    theme = _data_home() / "icons" / "hicolor"
    for size in _ICON_SIZES:
        (theme / f"{size}x{size}" / "apps" / "penultimate.png").unlink(missing_ok=True)
    return True


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in ("install", "print", "remove"):
        print("usage:" + __doc__.split("::", 1)[1].rstrip(), file=sys.stderr)
        return 2
    command, program = argv
    if command == "print":
        # Bare, for the copy inside an AppImage: there the program is found on
        # the image's own PATH, and appimagetool validates the line as written.
        sys.stdout.write(render(program))
        return 0
    if command == "remove":
        if remove(program):
            print(entry_path())
        return 0
    try:
        write(program, appimage=False)
    except OSError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(entry_path())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
