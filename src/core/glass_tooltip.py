"""The app's own tooltip: a small island, shown on the app's own timing.

Qt's tip is the platform's — a pale yellow label with a square border that
belongs to nothing else on screen — and its timing is stranger than its look.
Once a tip has been shown Qt stays "awake" for two seconds, so every control
the pointer brushes past inside that window fires instantly: crossing a toolbar
becomes a run of boxes chasing the cursor.

Both halves are therefore ours. The look is the toolbar's own material
(:func:`island.paint_island`), and the timing is one dwell, every time,
measured from whichever happened last — arriving at the widget, or the previous
tip going away.

What a tip *says* is still Qt's answer, asked the way Qt asks it: a widget's
``toolTip``, an item view's ``ToolTipRole``, the topmost graphics item under
the pointer that has one. We intercept the help event Qt sends to resolve that
and answer it the same way.
"""
from __future__ import annotations

import time

from .qt_compat import is_deleted
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QAbstractItemView, QApplication, QGraphicsView, QWidget

from .glass_popup import usable_area
from .island import paint_island
from .theme import Theme

RADIUS = 10.0
SHADOW_PAD = 9  # room around the glass for the shadow to fade into
PAD_X, PAD_Y = 11, 7
MAX_W = 300
FONT_PX = 13

#: How long the pointer must rest before a tip appears — the same wait for the
#: first one and the tenth, which is the whole point of owning this.
WAKE_MS = 550
#: Qt's help event arrives on its own schedule; when the pointer has already
#: waited out the dwell there is no reason to make it wait again.
MIN_MS = 90
HOLD_MS = 9000

#: A stylus does not warp the pointer, so after the pen taps a button the
#: pointer stays parked over it and the tip would appear while the pen is
#: already drawing on the canvas. Mouse users never see this window.
TABLET_QUIET_S = 1.0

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

_DISMISS = frozenset(
    {
        QEvent.Type.MouseButtonPress,
        QEvent.Type.MouseButtonDblClick,
        QEvent.Type.Wheel,
        QEvent.Type.KeyPress,
        QEvent.Type.WindowDeactivate,
    }
)

#: Everything else — mouse moves, paints — is on the hot path of an app that
#: draws, so the filter's first act is one set lookup that lets it go.
_WATCHED = (
    _TABLET_TYPES
    | _DISMISS
    | {
        QEvent.Type.Enter,
        QEvent.Type.Leave,
        QEvent.Type.Hide,
        QEvent.Type.ToolTip,
        QEvent.Type.MouseMove,
        QEvent.Type.HoverMove,
    }
)

_dark = False
_tint = QColor("#f5f4ee")
_text_color = QColor("#3d3929")
_manager: _Tips | None = None


def set_theme(theme: Theme) -> None:
    """Wear the toolbar's surface, so a tip reads as a piece of the chrome."""
    global _dark, _tint, _text_color
    _dark = theme.dark
    _tint = QColor(theme.toolbar)
    _text_color = QColor(theme.text)
    hide_now()


def install(app: QApplication) -> None:
    """Take the application's tooltips over. Safe to call twice."""
    global _manager
    if _manager is None:
        _manager = _Tips(app)
        app.installEventFilter(_manager)


def hide_now() -> None:
    """Put any tip away at once — a stray one outlives what it described."""
    if _manager is not None:
        _manager.dismiss()


class _Tip(QWidget):
    """The panel itself: one wrapped line or three, on a floating island."""

    def __init__(self) -> None:
        super().__init__(
            None, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint
        )
        # Both must be set before the native window exists, or the corners keep
        # painting the opaque window background (see GlassMenu).
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        # The compositor traces the *window* rect, so its shadow would show up
        # as a straight grey edge outside our rounded one.
        self.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._text = ""
        self._font = QFont(QApplication.font())
        self._font.setPixelSize(FONT_PX)

    _FLAGS = int(
        Qt.TextFlag.TextWordWrap
        | Qt.AlignmentFlag.AlignLeft
        | Qt.AlignmentFlag.AlignVCenter
    )

    def set_text(self, text: str) -> None:
        self._text = text
        # A real height to lay out in: measuring inside a zero-height rect
        # wraps the text and then reports the one line that fits it.
        bounds = QFontMetrics(self._font).boundingRect(
            QRect(0, 0, MAX_W, 1 << 16), self._FLAGS, text
        )
        self.resize(
            bounds.width() + 2 * (PAD_X + SHADOW_PAD),
            bounds.height() + 2 * (PAD_Y + SHADOW_PAD),
        )
        self.update()

    def show_near(self, cursor: QPoint) -> None:
        """Below and right of the pointer, folded back onto the screen."""
        pos = cursor + QPoint(14 - SHADOW_PAD, 20 - SHADOW_PAD)
        screen = QApplication.screenAt(cursor) or QApplication.primaryScreen()
        if screen is not None:
            area = usable_area(screen)
            x = max(area.left(), min(pos.x(), area.right() - self.width() + 1))
            y = pos.y()
            if y + self.height() > area.bottom():
                y = cursor.y() - self.height() + SHADOW_PAD - 6
            pos = QPoint(x, max(area.top(), y))
        self.move(pos)
        self.show()
        self.raise_()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        painter = QPainter(self)
        glass = QRectF(
            self.rect().adjusted(SHADOW_PAD, SHADOW_PAD, -SHADOW_PAD, -SHADOW_PAD)
        ).adjusted(0.5, 0.5, -0.5, -0.5)
        paint_island(painter, glass, _tint, _dark, RADIUS)
        painter.setFont(self._font)
        painter.setPen(_text_color)
        # Laid out in whole pixels, not in the half-pixel-inset glass rect:
        # rounding that one back down loses a pixel of width, and a pixel is
        # enough to wrap a line that was measured to fit.
        inset = SHADOW_PAD + PAD_X, SHADOW_PAD + PAD_Y
        painter.drawText(
            self.rect().adjusted(inset[0], inset[1], -inset[0], -inset[1]),
            self._FLAGS,
            self._text,
        )


def _tip_text(obj: QObject, pos: QPoint) -> tuple[str, QWidget | None]:
    """What this help event is asking about, resolved the way Qt resolves it.

    Item views and graphics views answer per position rather than per widget,
    and both send the event to their viewport. A graphics scene picks the
    topmost item that actually *has* a tip rather than the topmost item, which
    is what makes a labelled thing under a plain stroke still describe itself.
    """
    if not isinstance(obj, QWidget):
        return "", None
    view = obj.parentWidget()
    if isinstance(view, QAbstractItemView) and obj is view.viewport():
        index = view.indexAt(pos)
        text = index.data(Qt.ItemDataRole.ToolTipRole) if index.isValid() else None
        if text:
            return str(text).strip(), obj
    elif isinstance(view, QGraphicsView) and obj is view.viewport():
        tip_at = getattr(view, "tool_tip_at", None)
        text = tip_at(pos) if callable(tip_at) else ""
        if text:
            return text, obj
        for item in view.items(pos):
            if item.toolTip():
                return item.toolTip().strip(), obj
    return obj.toolTip().strip(), obj


class _Tips(QObject):
    """One application-wide filter: it owns the dwell and the panel."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._tip: _Tip | None = None
        self._target: QWidget | None = None
        self._text = ""
        self._entered: QObject | None = None
        self._entered_at = 0.0
        self._hidden_at = 0.0
        self._last_tablet = 0.0
        self._wake = QTimer(self)
        self._wake.setSingleShot(True)
        self._wake.timeout.connect(self._reveal)
        self._hold = QTimer(self)
        self._hold.setSingleShot(True)
        self._hold.timeout.connect(self.dismiss)

    def eventFilter(self, a0, a1) -> bool:  # noqa: N802 (Qt override)
        etype = a1.type()
        if etype not in _WATCHED:
            return False
        if etype in _TABLET_TYPES:
            self._last_tablet = time.monotonic()
            self.dismiss()
        elif etype == QEvent.Type.Enter:
            self._entered, self._entered_at = a0, time.monotonic()
        elif etype == QEvent.Type.ToolTip:
            return self._on_help(a0, a1)
        elif etype in (QEvent.Type.MouseMove, QEvent.Type.HoverMove):
            # A graph node or a list row is one spot in a widget, and leaving
            # the spot is not leaving the widget: ask again what is under the
            # pointer, and call the tip off once it is something else.
            if a0 is self._target and self._text:
                text, _widget = _tip_text(a0, a1.position().toPoint())
                if text != self._text:
                    self.dismiss()
        elif etype in _DISMISS:
            self.dismiss()
        elif etype in (QEvent.Type.Leave, QEvent.Type.Hide) and a0 is self._target:
            self.dismiss()
        return False

    def dismiss(self) -> None:
        self._wake.stop()
        self._hold.stop()
        if self._tip is not None and self._tip.isVisible():
            self._tip.hide()
            self._hidden_at = time.monotonic()
        self._target = None
        self._text = ""

    def _on_help(self, obj: QObject, event) -> bool:
        """True swallows the event: Qt's own tip must never get a look in.

        A widget with nothing to say is left alone, so the event goes on up the
        parent chain exactly as it would have.
        """
        text, widget = _tip_text(obj, event.pos())
        if not text or widget is None:
            return False
        if time.monotonic() - self._last_tablet < TABLET_QUIET_S:
            return True
        if widget is self._target and text == self._text:
            return True  # already up, or already on its way
        self._target, self._text = widget, text
        self._wake.start(self._delay())
        return True

    def _delay(self) -> int:
        """What is left of the dwell, counted from the pointer's arrival.

        Qt's help event carries the only clock we have on how long the pointer
        has been still: it comes ~700 ms after a fresh hover but immediately
        while Qt is awake. Subtracting what has already been waited turns both
        into the same pause.
        """
        arrived = self._hidden_at
        if self._entered is self._target:
            arrived = max(arrived, self._entered_at)
        if not arrived:
            return MIN_MS
        waited = (time.monotonic() - arrived) * 1000.0
        return int(max(MIN_MS, WAKE_MS - waited))

    def _reveal(self) -> None:
        widget = self._target
        if widget is None or is_deleted(widget) or not widget.isVisible():
            return
        cursor = QCursor.pos()
        # The pointer may have moved on, or off the window entirely, while the
        # dwell ran; a tip for somewhere else is worse than none.
        if not widget.rect().contains(widget.mapFromGlobal(cursor)):
            return
        if self._tip is None:
            self._tip = _Tip()
        self._tip.set_text(self._text)
        self._tip.show_near(cursor)
        self._hold.start(HOLD_MS)
