"""Presenting with a second screen: the room's copy, and the presenter's strip.

The pen stays where the presenter is. The laptop keeps the canvas they write on,
with a strip down its right edge holding the clock, the next slide and their
notes; the other screen gets :class:`AudienceView`, a bare copy of the same
scene that follows the laptop's view — flights, zooms and ink as it is drawn.

The copy is a second view on the *same* scene rather than a mirror of pixels:
it renders at the projector's own resolution and aspect, and anything that
changes the page reaches it the way it reaches the canvas.
"""

from __future__ import annotations

import time

from PySide6.QtCore import QEvent, QObject, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen, QScreen, QTransform
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsView,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..core.glass_popup import css_radius
from ..core.render_buffer import ViewportRenderBuffer
from ..core.theme import Theme, build
from ..model.frame import Frame
from .presentation_minimap import render_frames
from .presentation_pacing import _mmss

# Room for centerOn to put any scene point anywhere: a view whose scene rect
# fits inside it ignores centerOn and centres the rect instead.
_REACH = 1e7


def audience_screen(window: QWidget) -> QScreen | None:
    """A screen other than the window's for the room to watch, if one exists.

    A mirrored display can be reported as two screens with one geometry; that
    is the same picture twice, not a second screen.
    """
    own = window.screen()
    if own is None:
        return None
    for screen in QGuiApplication.screens():
        if screen is not own and screen.geometry() != own.geometry():
            return screen
    return None


class AudienceView(QGraphicsView):
    """A frameless fullscreen copy of what the presenter's canvas shows."""

    def __init__(self, canvas) -> None:
        super().__init__(canvas.scene())
        self._canvas = canvas
        self._aspect = 16 / 9
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setWindowTitle("Penultimate — audience")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # Whole frames, for the reason the canvas paints them: see render_buffer.
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setInteractive(False)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setSceneRect(QRectF(-_REACH, -_REACH, 2 * _REACH, 2 * _REACH))
        self.viewport().setCursor(Qt.CursorShape.BlankCursor)

        self._buffer = ViewportRenderBuffer(self)
        canvas.scene().changed.connect(self._buffer.invalidate)
        # The pen, the laser and the lasso draw over the canvas without
        # touching the scene, so the scene never says they changed; the canvas
        # repainting is the one signal they all give.
        canvas.viewport().installEventFilter(self)
        canvas.horizontalScrollBar().valueChanged.connect(self.follow)
        canvas.verticalScrollBar().valueChanged.connect(self.follow)
        canvas.zoom_changed.connect(self.follow)

    def show_on(self, screen: QScreen) -> None:
        self.setGeometry(screen.geometry())
        self.winId()  # a native window, so it can be told its screen
        handle = self.windowHandle()
        if handle is not None:
            handle.setScreen(screen)
        self.showFullScreen()
        self.follow()

    def close_view(self) -> None:
        canvas = self._canvas
        canvas.scene().changed.disconnect(self._buffer.invalidate)
        canvas.viewport().removeEventFilter(self)
        canvas.horizontalScrollBar().valueChanged.disconnect(self.follow)
        canvas.verticalScrollBar().valueChanged.disconnect(self.follow)
        canvas.zoom_changed.disconnect(self.follow)
        self.hide()
        self.setScene(None)
        self.deleteLater()

    def set_frame(self, frame: Frame | None) -> None:
        """The slide on screen, whose shape the room's copy is cut to."""
        if frame is not None and frame.width > 0 and frame.height > 0:
            self._aspect = frame.width / frame.height
        self.follow()

    # ── following the canvas ─────────────────────────────────────────
    def follow(self, *_args) -> None:
        """Show what the presenter sees, cut to the slide's shape.

        Standing on a frame, the canvas shows it filling one axis of the space
        beside the strip, centred; cutting that view to the frame's aspect
        about its centre gives back exactly the frame, which is then filled
        into this screen. In a flight or a zoom the same rule tracks the
        canvas smoothly, so nothing here has to animate on its own.
        """
        canvas = self._canvas
        port = canvas.viewport().rect()
        usable = QRect(0, 0, port.width() - canvas._flight_inset_right, port.height())
        seen = canvas.mapToScene(usable).boundingRect()
        if seen.width() <= 0 or seen.height() <= 0:
            return
        width = min(seen.width(), seen.height() * self._aspect)
        target = QRectF(0, 0, width, width / self._aspect)
        target.moveCenter(seen.center())
        mine = self.viewport().rect()
        if mine.isEmpty():
            return
        scale = min(mine.width() / target.width(), mine.height() / target.height())
        self.setTransform(QTransform.fromScale(scale, scale))
        self.centerOn(target.center())

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(event)
        self.follow()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Paint:
            self.viewport().update()
        return False

    # ── painting ─────────────────────────────────────────────────────
    def begin_render_bypass(self, key: str) -> None:
        self._buffer.begin_bypass(key)

    def end_render_bypass(self, key: str) -> None:
        self._buffer.end_bypass(key)
        self.viewport().update()

    def _renders_live(self) -> bool:
        """Live whenever the canvas is: the same gestures cost the same here."""
        canvas = self._canvas
        buffer = canvas._render_buffer
        return (
            canvas._live_render_required() or buffer is None or not buffer.is_engaged()
        )

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if not self._renders_live():
            painter = QPainter(self.viewport())
            try:
                if self._buffer.paint(painter):
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                    painter.setTransform(self.viewportTransform())
                    self._paint_overlay(
                        painter, self.mapToScene(self.viewport().rect()).boundingRect()
                    )
                    return
            finally:
                painter.end()
        super().paintEvent(event)

    def drawForeground(self, painter: QPainter, rect) -> None:  # noqa: N802
        # The add-page button, the ruler and search flashes are the
        # presenter's; the room sees the page and the ink going onto it.
        with self._canvas.scene().suppress_foreground():
            super().drawForeground(painter, rect)
        self._paint_overlay(painter, rect)

    def _paint_overlay(self, painter: QPainter, rect: QRectF) -> None:
        self._canvas.current_tool().paint_overlay(painter, rect)


class PresenterStrip(QWidget):
    """The presenter's column beside the slide: clock, next slide, notes."""

    WIDTH = 320
    MARGIN = 14
    _THUMB_W = WIDTH - 2 * 16
    _TICK_MS = 500

    def __init__(self, scene, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("presenterStrip")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setFixedWidth(self.WIDTH)
        self._scene = scene
        self._started = 0.0
        self._fill = QColor(38, 38, 36, 225)
        self._edge = QColor(255, 255, 255, 30)
        self.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(6)

        self._clock = QLabel(self)
        self._clock.setObjectName("stripClock")
        layout.addWidget(self._clock)
        self._position = QLabel(self)
        self._position.setObjectName("stripFaint")
        layout.addWidget(self._position)

        layout.addSpacing(8)
        self._next_label = QLabel("Next", self)
        self._next_label.setObjectName("stripFaint")
        layout.addWidget(self._next_label)
        self._next_thumb = QLabel(self)
        self._next_thumb.setObjectName("stripThumb")
        self._next_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._next_thumb)
        self._next_title = QLabel(self)
        self._next_title.setObjectName("stripFaint")
        layout.addWidget(self._next_title)

        layout.addSpacing(8)
        notes_head = QLabel("Notes", self)
        notes_head.setObjectName("stripFaint")
        layout.addWidget(notes_head)
        self._notes = QLabel(self)
        self._notes.setObjectName("stripNotes")
        self._notes.setWordWrap(True)
        self._notes.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self._notes.setTextFormat(Qt.TextFormat.PlainText)
        scroll = QScrollArea(self)
        scroll.setObjectName("stripScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(self._notes)
        scroll.viewport().setAutoFillBackground(False)
        scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        layout.addWidget(scroll, 1)

        self._tick = QTimer(self)
        self._tick.setInterval(self._TICK_MS)
        self._tick.timeout.connect(self._refresh_clock)
        self.set_theme(build(dark=True))

    # ── lifecycle ────────────────────────────────────────────────────
    def start(self) -> None:
        self._started = time.monotonic()
        self._refresh_clock()
        self._tick.start()
        self.show()
        self.raise_()

    def stop(self) -> None:
        self._tick.stop()
        self.hide()

    def inset(self) -> int:
        """Viewport pixels the strip takes off the right edge, air included."""
        return self.WIDTH + 2 * self.MARGIN

    def pin(self, top: int = 0) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        y = top + self.MARGIN
        self.setGeometry(
            parent.width() - self.WIDTH - self.MARGIN,
            y,
            self.WIDTH,
            max(0, parent.height() - y - self.MARGIN),
        )

    # ── content ──────────────────────────────────────────────────────
    def show_frame(self, frames: list[Frame], index: int) -> None:
        if not (0 <= index < len(frames)):
            return
        frame = frames[index]
        self._position.setText(f"{index + 1} / {len(frames)}  ·  {_title(frame, index)}")
        self._notes.setText(frame.notes or "No notes for this slide.")
        self._notes.setProperty("empty", not frame.notes)
        self._notes.style().polish(self._notes)
        if index + 1 < len(frames):
            upcoming = frames[index + 1]
            self._next_title.setText(_title(upcoming, index + 1))
            self._next_thumb.setPixmap(self._thumbnail(upcoming))
        else:
            self._next_title.setText("End of the deck")
            self._next_thumb.clear()
        self._next_thumb.setVisible(index + 1 < len(frames))

    def _thumbnail(self, frame: Frame):
        width = float(self._THUMB_W)
        aspect = frame.width / frame.height if frame.height > 0 else 16 / 9
        height = max(1.0, min(width / aspect, width))
        return render_frames(
            self._scene, [frame], width, height, self.devicePixelRatioF()
        )[frame.uid]

    def notes_text(self) -> str:
        return self._notes.text()

    def clock_text(self) -> str:
        return self._clock.text()

    def _refresh_clock(self) -> None:
        elapsed = time.monotonic() - self._started if self._started else 0.0
        self._clock.setText(f"{_mmss(elapsed)}   ·   {time.strftime('%H:%M')}")

    # ── theme ────────────────────────────────────────────────────────
    def set_theme(self, theme: Theme) -> None:
        self._fill = theme.card_tint(225, 225)
        self._edge = QColor(theme.border)
        r = css_radius
        self.setStyleSheet(f"""
            QLabel#stripClock {{
                color: {theme.text}; font-size: 22px; font-weight: 600;
            }}
            QLabel#stripFaint {{ color: {theme.faint}; font-size: 12px; }}
            QLabel#stripThumb {{
                border: 1px solid {theme.border}; border-radius: {r(6)}px;
            }}
            QLabel#stripNotes {{
                color: {theme.text}; font-size: 16px; background: transparent;
            }}
            QLabel#stripNotes[empty="true"] {{ color: {theme.faint}; }}
            QScrollArea#stripScroll {{ background: transparent; }}
        """)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(self._edge, 1.0))
        painter.setBrush(self._fill)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 14, 14)
        painter.end()


def _title(frame: Frame, index: int) -> str:
    return frame.title or f"Frame {index + 1}"
