"""Application entry point."""

import os
import sys
import time
from pathlib import Path

from PyQt6.QtCore import QEvent, QObject, Qt, QTimer
from PyQt6.QtGui import QIcon, QPixmap, QPixmapCache
from PyQt6.QtWidgets import QApplication


class _TabletToolTipSuppressor(QObject):
    """Drop toolbar tooltips triggered by a parked pointer after a pen tap.

    A stylus does not warp the X pointer, so after the pen taps a toolbar
    button the pointer stays parked over it. Qt's tooltip wake-up timer then
    fires ~700 ms later and shows that button's tooltip while the pen is
    already over the canvas — "nowhere near" the toolbar. We swallow ToolTip
    events for a short window after any tablet activity, so pen users never
    see them while mouse users are unaffected.
    """

    _SUPPRESS_WINDOW_SEC = 1.0
    _TABLET_TYPES = frozenset(
        t
        for t in (
            getattr(QEvent.Type, name, None)
            for name in (
                "TabletMove",
                "TabletPress",
                "TabletRelease",
                "TabletEnterProximity",
                "TabletLeaveProximity",
            )
        )
        if t is not None
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self._last_tablet_ts = 0.0

    def eventFilter(self, obj, event):
        etype = event.type()
        if etype in self._TABLET_TYPES:
            self._last_tablet_ts = time.monotonic()
        elif etype == QEvent.Type.ToolTip:
            if time.monotonic() - self._last_tablet_ts < self._SUPPRESS_WINDOW_SEC:
                return True
        return super().eventFilter(obj, event)


def _app_icon() -> QIcon:
    """The window/taskbar icon, pre-scaled to the sizes desktops ask for.

    A PNG rather than an SVG: rendering SVG needs Qt's svg image plugin, which
    a distro-packaged PyQt6 (Arch's ``python-pyqt6``) leaves in a separate
    package — without it ``QIcon`` loads nothing and the window shows the
    toolkit's blank default. Handing Qt one 1024px source and letting it scale
    to 16px on demand also reads as mush, so the sizes are baked here.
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
    if argv[0] in ("--version", "-V", "version"):
        print(f"penultimate {installed_version()}")
        return 0
    if argv[0] in ("--help", "-h", "help"):
        print(
            "Usage: penultimate [command]\n\n"
            "With no command, Penultimate opens.\n\n"
            "Commands:\n"
            "  update      pull the latest version into this checkout\n"
            "  version     print the installed version\n\n" + USAGE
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
        os.environ.setdefault("QT_QPA_PLATFORM", "xcb")

    app = QApplication(sys.argv)
    app.setApplicationName("penultimate")
    app.setOrganizationName("penultimate")

    # Emoji: named on the application font before any widget or canvas item is
    # built, so everything that inherits it (page titles, notes, sidebar names)
    # can draw them. Must happen before the first layout — see core/emoji_font.
    from .core.emoji_font import with_emoji

    app.setFont(with_emoji(app.font()))

    # Strokes use a per-item DeviceCoordinateCache; at moderate zoom (~150%+) a
    # dense page's cached pixmaps blow past Qt's 10 MB default, evicting and
    # re-rendering every pan frame (the panning lag). 256 MB holds the working
    # set without thrashing while staying bounded.
    QPixmapCache.setCacheLimit(262144)

    tooltip_suppressor = _TabletToolTipSuppressor(app)
    app.installEventFilter(tooltip_suppressor)

    app.setWindowIcon(_app_icon())
    # Wayland has no per-window icon protocol: the compositor finds the icon by
    # matching this name against the installed .desktop file. Harmless on xcb.
    app.setDesktopFileName("penultimate")

    window = MainWindow()
    window.show()

    # If a user opts back into xcb (see above), Qt 6 under XWayland may not
    # present the first frame, mapping the window blank until a relayout forces
    # an expose. Nudge the geometry once it has mapped; both resizes run in the
    # same tick so it isn't visible. (Native Wayland needs none of this.)
    if os.environ.get("QT_QPA_PLATFORM") == "xcb":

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
