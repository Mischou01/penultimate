"""Application entry point."""

import os
import sys
import time
from pathlib import Path

from PyQt6.QtCore import QEvent, QObject, QTimer
from PyQt6.QtGui import QIcon, QPixmapCache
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


def main() -> None:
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

    # Strokes use a per-item DeviceCoordinateCache; at moderate zoom (~150%+) a
    # dense page's cached pixmaps blow past Qt's 10 MB default, evicting and
    # re-rendering every pan frame (the panning lag). 256 MB holds the working
    # set without thrashing while staying bounded.
    QPixmapCache.setCacheLimit(262144)

    tooltip_suppressor = _TabletToolTipSuppressor(app)
    app.installEventFilter(tooltip_suppressor)

    icon_path = Path(__file__).parent / "assets" / "app_icon.svg"
    app.setWindowIcon(QIcon(str(icon_path)))

    window = MainWindow()
    window.show()

    # If a user opts back into xcb (see above), Qt 6 under XWayland may not
    # present the first frame, mapping the window blank until a relayout forces
    # an expose. Nudge the geometry once it has mapped; both resizes run in the
    # same tick so it isn't visible. (Native Wayland needs none of this.)
    if os.environ.get("QT_QPA_PLATFORM") == "xcb":

        def _present_nudge() -> None:
            size = window.size()
            window.resize(size.width(), size.height() + 1)
            window.resize(size)
            window.raise_()
            window.activateWindow()

        QTimer.singleShot(60, _present_nudge)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
