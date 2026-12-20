"""A floating glass card over the canvas, and the way it comes and goes.

Every in-window overlay — trash, history, settings, search, shortcuts and the
presentation panels — is one of these: a widget a little bigger than its card
(the slack is the shadow), painted as frosted glass over a blurred snapshot of
the canvas behind it (:meth:`OverlayPanel.set_backdrop`), drifting down and
fading in to open, back up and out to close. Subclasses build their contents
and theme them; the lifecycle lives here.

The host's half is ``MainWindow._present_overlay``: open, position, play.
"""

from __future__ import annotations

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

from ..core import motion
from ..core.glass_popup import mean_color, paint_glass, tinted
from ..core.island import paint_shadow
from ..core.sliding_pill import spring_curve
from ..core.theme import Theme


class OverlayPanel(QWidget):
    """A glass card that fades and drifts in and out; Esc closes it."""

    closed = Signal()

    PAD = 12  # shadow slack around the card
    RADIUS = 16.0
    FADE_MS = 170
    RISE = 10  # how far the card drifts on open/close
    TINT_ALPHA = (208, 200)  # the card's opacity, dark and light
    #: Whether :meth:`play_open` takes keyboard focus. A panel that hands it to
    #: one of its own children instead turns this off.
    FOCUS_ON_OPEN = True

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self._backdrop: QPixmap | None = None
        self._backdrop_mean: QColor | None = None
        self._tint = QColor(38, 38, 36, 208)
        self._dark = True
        self._closing = False

        # Only enabled while opening or closing: a live opacity effect would
        # re-render the whole panel into a pixmap on every repaint.
        self._fade_effect = QGraphicsOpacityEffect(self)
        self._fade_effect.setOpacity(1.0)
        self._fade_effect.setEnabled(False)
        self.setGraphicsEffect(self._fade_effect)
        self._fade = QPropertyAnimation(self._fade_effect, b"opacity", self)
        motion.timed(self._fade, self.FADE_MS)
        self._slide = QPropertyAnimation(self, b"pos", self)
        motion.timed(self._slide, self.FADE_MS)
        self._transition = QParallelAnimationGroup(self)
        self._transition.addAnimation(self._fade)
        self._transition.addAnimation(self._slide)
        self._transition.finished.connect(self._on_transition_done)

    # ── Geometry ─────────────────────────────────────────────────────

    def is_open(self) -> bool:
        """Visible and not already animating away."""
        return self.isVisible() and not self._closing

    def card_rect(self) -> QRect:
        """The glass card, in local coordinates (the widget is bigger)."""
        return self.rect().adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)

    def card_geometry(self) -> QRect:
        """The glass card, in the parent's coordinates — what the backdrop covers."""
        return self.card_rect().translated(self.pos())

    def set_card_size(self, width: int, height: int) -> None:
        self.setFixedSize(width + 2 * self.PAD, height + 2 * self.PAD)

    def move_card(self, x: int, y: int) -> None:
        """Put the card's top-left at (*x*, *y*) in the parent's coordinates."""
        target = QPoint(x - self.PAD, y - self.PAD)
        if self._slide.state() == QAbstractAnimation.State.Running:
            # Re-aim the flight instead of snapping: a resize mid-open would
            # otherwise cancel the drift and teleport the panel.
            self._slide.setEndValue(target)
            return
        self.move(target)

    def contains_global(self, pos: QPoint) -> bool:
        """Is *pos* (global) over the card? The shadow slack doesn't count."""
        return self.card_rect().contains(self.mapFromGlobal(pos))

    # ── Coming and going ─────────────────────────────────────────────

    def open_animated(self) -> None:
        """Put the card on screen, hidden, for :meth:`play_open` to bring in.

        A panel that is already open comes back through here whenever its
        contents are rebuilt, and that one must keep the opacity it has:
        nothing would play it back in, and it would sit there invisible but
        still clickable.
        """
        was_open = self.is_open()
        self._transition.stop()
        self._closing = False
        self._fade_effect.setEnabled(not was_open)
        if not was_open:
            self._fade_effect.setOpacity(0.0)
        self.show()
        self.raise_()

    def when_settled(self, callback) -> None:
        """Run *callback* once the card has stopped moving.

        For heavy work a panel fills itself with: started mid-entrance, it
        holds up the animation frames and the card stutters in. Checked a tick
        late, because a panel is filled before :meth:`play_open` starts.
        """

        def check() -> None:
            if self._transition.state() == QAbstractAnimation.State.Running:
                self._transition.finished.connect(
                    callback, Qt.ConnectionType.SingleShotConnection
                )
            else:
                callback()

        QTimer.singleShot(0, self, check)

    def play_open(self) -> None:
        """Run the entrance. Call once the panel has been positioned."""
        end = self.pos()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide.setStartValue(end - QPoint(0, self.RISE))
        self._slide.setEndValue(end)
        self._slide.setEasingCurve(spring_curve())
        self._transition.start()
        if self.FOCUS_ON_OPEN:
            # Esc is handled below, and keys only reach the widget holding focus.
            self.setFocus()

    def close_animated(self) -> None:
        """Drift up and fade out, then hide and emit :attr:`closed`."""
        if not self.isVisible() or self._closing:
            return
        self._closing = True
        self._transition.stop()
        self._fade_effect.setEnabled(True)
        start = self.pos()
        self._fade.setStartValue(self._fade_effect.opacity())
        self._fade.setEndValue(0.0)
        self._fade.setEasingCurve(QEasingCurve.Type.InCubic)
        self._slide.setStartValue(start)
        self._slide.setEndValue(start - QPoint(0, self.RISE))
        self._slide.setEasingCurve(QEasingCurve.Type.InCubic)
        self._transition.start()

    def _on_transition_done(self) -> None:
        self._fade_effect.setEnabled(False)  # back to painting straight to screen
        self._fade_effect.setOpacity(1.0)
        if self._closing:
            self._closing = False
            self.hide()
            self.closed.emit()

    def keyPressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if a0 is not None and a0.key() == Qt.Key.Key_Escape:
            self.close_animated()
            return
        super().keyPressEvent(a0)

    # ── Glass ────────────────────────────────────────────────────────

    def set_theme(self, theme: Theme) -> None:
        """Wear *theme*'s glass. Subclasses add their stylesheet after this."""
        self._dark = theme.dark
        self._tint = theme.card_tint(*self.TINT_ALPHA)
        self.update()

    def set_backdrop(self, pixmap: QPixmap | None) -> None:
        self._backdrop = pixmap
        self._backdrop_mean = mean_color(pixmap)
        self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = QRectF(self.card_rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        paint_shadow(painter, card, self.RADIUS, self._dark)
        paint_glass(
            painter,
            card,
            self.RADIUS,
            self._backdrop,
            tinted(self._tint, self._backdrop_mean),
            self._dark,
        )
        painter.end()
