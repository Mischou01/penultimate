"""Keep the screen's last pixel inside a scaled window's widgets.

At 2x scaling the last physical column of a maximized window sits at x =
width - 0.5, and Qt (6.11) counts any point past width - 1 as outside every
child widget. A pointer pushed against the screen edge then reaches only the
bare window, never what is drawn there (the sidebar's edge toggle). Points in
that last sliver are pulled back to width - 1 before Qt picks a widget.
"""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPointF
from PySide6.QtGui import QMouseEvent, QTabletEvent, QWindow

_MOUSE = {
    QEvent.Type.MouseMove,
    QEvent.Type.MouseButtonPress,
    QEvent.Type.MouseButtonRelease,
    QEvent.Type.MouseButtonDblClick,
}
_TABLET = {
    QEvent.Type.TabletMove,
    QEvent.Type.TabletPress,
    QEvent.Type.TabletRelease,
}


def _pulled_in(window: QWindow, point: QPointF) -> QPointF | None:
    x = min(point.x(), window.width() - 1.0)
    y = min(point.y(), window.height() - 1.0)
    if x == point.x() and y == point.y():
        return None
    return QPointF(x, y)


def _moved(event, local: QPointF):
    shift = local - event.position()
    globe = event.globalPosition() + shift
    if event.type() in _MOUSE:
        clone = QMouseEvent(
            event.type(), local, local, globe,
            event.button(), event.buttons(), event.modifiers(), event.pointingDevice(),
        )
    else:
        clone = QTabletEvent(
            event.type(), event.pointingDevice(), local, globe,
            event.pressure(), event.xTilt(), event.yTilt(),
            event.tangentialPressure(), event.rotation(), event.z(),
            event.modifiers(), event.button(), event.buttons(),
        )
    clone.setTimestamp(event.timestamp())
    return clone


class _EdgeGuard(QObject):
    def eventFilter(self, window, event) -> bool:
        kind = event.type()
        if kind not in _MOUSE and kind not in _TABLET:
            return False
        local = _pulled_in(window, event.position())
        if local is None:
            return False
        clone = _moved(event, local)
        QCoreApplication.sendEvent(window, clone)
        event.setAccepted(clone.isAccepted())
        return True


def keep_last_pixel(window: QWindow) -> None:
    """Install the guard on *window* once."""
    if window.property("edge_guarded"):
        return
    guard = _EdgeGuard(window)
    window.installEventFilter(guard)
    window.setProperty("edge_guarded", True)
