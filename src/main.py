"""Application entry point.

Copyright (C) 2026 Mischou

Penultimate is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version. It is distributed in the hope that it will be useful, but WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
PARTICULAR PURPOSE. See the GNU General Public License for more details. You
should have received a copy of it along with this program, in LICENSE; if not,
see <https://www.gnu.org/licenses/>.
"""

import os
import sys
from pathlib import Path

# numpy's OpenBLAS starts a thread per core the moment it loads, and each one
# busy-waits a tenth of a second before sleeping: ~2 s of CPU across 16 cores
# at every launch, for a pool nothing here uses (our numpy work is element-wise,
# and ONNX brings its own threads). Must be set before numpy is first imported.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap, QPixmapCache
from PySide6.QtWidgets import QApplication


def _app_icon() -> QIcon:
    """The window/taskbar icon, pre-scaled to the sizes desktops ask for.

    A PNG rather than an SVG: rendering SVG needs Qt's svg image plugin, which
    a distro-packaged Qt binding leaves in a separate package — without it
    ``QIcon`` loads nothing and the window shows the toolkit's blank default.
    Handing Qt one 1024px source and letting it scale to 16px on demand also
    reads as mush, so the sizes are baked here.
    """
    source = Path(__file__).parent / "assets" / "app_icon.png"
    icon = QIcon()
    pixmap = QPixmap(str(source))
    if pixmap.isNull():
        return icon
    for size in (16, 24, 32, 48, 64, 128, 256, 512):
        icon.addPixmap(
            pixmap.scaled(
                size,
                size,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
    return icon


def _run_subcommand(argv: list[str]) -> int | None:
    """Handle the terminal-only commands; None means "start the app"."""
    from .updater import USAGE, installed_version, run_update

    if not argv:
        return None
    if argv[0] == "update":
        return run_update(argv[1:])
    if argv[0] == "remove-data":
        from .core.app_files import main as remove_data

        return remove_data(argv[1:])
    if argv[0] in ("--version", "-V", "version"):
        print(f"penultimate {installed_version()}")
        return 0
    if argv[0] in ("--help", "-h", "help"):
        print(
            "Usage: penultimate [command]\n\n"
            "With no command, Penultimate opens.\n\n"
            "Commands:\n"
            "  update      pull the latest version into this checkout\n"
            "  version     print the installed version\n"
            "  remove-data [--settings] [--models] [--keep-history]\n"
            "              before uninstalling: forget saved API keys, and with\n"
            "              the flags settings and downloaded models. Notes only\n"
            "              go when named with --notebook (Settings ▸ Help &\n"
            "              About ▸ Danger zone does this, after asking)\n\n"
            + USAGE
        )
        return 0
    return None


def main() -> None:
    subcommand_status = _run_subcommand(sys.argv[1:])
    if subcommand_status is not None:
        sys.exit(subcommand_status)

    from .ui.main_window import MainWindow

    # Platform: prefer xcb (XWayland) on Linux/Wayland. Under native Wayland the
    # compositor draws its own stylus cursor that Qt can neither hide nor restyle,
    # so the custom per-tool pen cursor doesn't work and a second OS dot is always
    # shown; xcb honors the custom cursor (single, correct, per-tool). A Qt 6.10
    # update briefly made xcb render this window fully black (QTBUG-68263-class),
    # which is why we defaulted to native Wayland for a while — that has since been
    # resolved on this setup. If a future update regresses xcb to a black window
    # again, force native Wayland with PENULTIMATE_QT_PLATFORM=wayland.
    _forced_platform = os.environ.get("PENULTIMATE_QT_PLATFORM")
    if _forced_platform:
        os.environ["QT_QPA_PLATFORM"] = _forced_platform
    elif sys.platform.startswith("linux") and (
        os.environ.get("XDG_SESSION_TYPE") == "wayland"
    ):
        # wayland after the ';' is Qt's fallback: a system missing one of the
        # xcb plugin's libraries then still starts, natively, instead of aborting.
        os.environ.setdefault("QT_QPA_PLATFORM", "xcb;wayland")

    app = QApplication(sys.argv)
    app.setApplicationName("penultimate")
    app.setOrganizationName("penultimate")

    # Before any worker thread exists: a cycle freed on one takes its Qt
    # objects down off the GUI thread (see core/gui_gc).
    from .core import gui_gc

    gui_gc.install(app)

    # Before anything is built: an unhandled exception in a slot or a paint
    # otherwise goes to stderr and nowhere else, which in a note-taking app
    # means a broken page failing silently on every frame with the last few
    # minutes of writing unsaved. Installed here, a failure is written down,
    # reported, and what is open is saved (see core/crash_guard).
    from .core import crash_guard

    crash_guard.install()

    # Emoji: named on the application font before any widget or canvas item is
    # built, so everything that inherits it (page titles, notes, sidebar names)
    # can draw them. Must happen before the first layout — see core/emoji_font.
    from .core import note_font
    from .core.emoji_font import with_emoji

    app.setFont(with_emoji(app.font()))
    note_font.register()

    # Strokes use a per-item DeviceCoordinateCache; at moderate zoom (~150%+) a
    # dense page's cached pixmaps blow past Qt's 10 MB default, evicting and
    # re-rendering every pan frame (the panning lag). 256 MB holds the working
    # set without thrashing while staying bounded.
    QPixmapCache.setCacheLimit(262144)

    # Tooltips are the app's own from here on: the toolbar's material rather
    # than the platform's yellow label, one dwell rather than Qt's two-second
    # awake window, and nothing at all while a stylus is in use.
    from .core.glass_tooltip import install as install_tooltips

    install_tooltips(app)

    app.setWindowIcon(_app_icon())
    # Wayland has no per-window icon protocol: the compositor finds the icon by
    # matching this name against the installed .desktop file. Harmless on xcb.
    app.setDesktopFileName("penultimate")

    # A first launch sets up before the app opens; closed, it leaves no trace.
    from .ui.setup_window import needs_setup, run_setup

    just_set_up = needs_setup()
    if just_set_up and not run_setup():
        sys.exit(0)
    window = MainWindow(just_set_up=just_set_up)
    window.show()

    # Logging out, rebooting or Ctrl+C would otherwise kill the process where
    # it stands, taking whatever was drawn since the last autosave tick with
    # it. Answered as an ordinary close instead — see core/quit_signal.
    from .core import quit_signal

    quit_signal.install(window.close_for_session)

    # If a user opts back into xcb (see above), Qt 6 under XWayland may not
    # present the first frame, mapping the window blank until a relayout forces
    # an expose. Nudge the geometry once it has mapped; both resizes run in the
    # same tick so it isn't visible. (Native Wayland needs none of this.)
    if app.platformName() == "xcb":

        def _present_nudge() -> None:
            # A client-side resize drops a maximized window back to normal on
            # most Linux WMs, which is how the launch-maximized state was being
            # lost — nudge those windows with a repaint instead.
            if window.isMaximized() or window.isFullScreen():
                window.repaint()
            else:
                size = window.size()
                window.resize(size.width(), size.height() + 1)
                window.resize(size)
            window.raise_()
            window.activateWindow()

        QTimer.singleShot(60, _present_nudge)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
