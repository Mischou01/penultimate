"""What the app is doing in the background, as a few lit pixels.

Sits beside the save square in the toolbar and speaks its language: square
pixels, the same warm red and muted green. Most of the time it is not there at
all. It grows out when something worth knowing runs on its own — handwriting
being read, a model downloading behind a hidden card, a sync that failed — and
folds away again when that is done.

Only the first activity is drawn; the caller orders them by how much they
matter. The tooltip lists every one.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

from PySide6.QtCore import QEasingCurve, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

from ..core import motion

#: The save square's red and green, so the pair reads as one family, and an
#: amber for work under way — the accent is often that same red, and a page
#: being read must never look like something gone wrong.
_TONES = {"alert": "#d97757", "ok": "#7faa7f", "work": "#c99a3e"}

_COLS, _ROWS = 12, 2
_PIXEL, _GAP = 3, 1  # logical px; snapped to whole device pixels when drawn
_PAD_X, _PAD_Y = 5, 4
_WIDTH = _COLS * _PIXEL + (_COLS - 1) * _GAP + 2 * _PAD_X
_FRAME_MS = 33
_FINISH_S = 0.7  # the lit-up flourish when a job completes, before folding away


@dataclass(frozen=True)
class Activity:
    """One thing running in the background."""

    key: str
    #: "progress" fills by *fraction*; "busy" runs a light along; "alert" glows.
    kind: str
    #: "work" (amber), "ok" (green) or "alert" (red).
    tone: str
    #: One line for the tooltip.
    label: str
    fraction: float = 0.0


class ActivityPill(QWidget):
    #: The key of the activity that was showing when it was clicked.
    clicked = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(0, 36)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._shown: Activity | None = None
        self._finishing_until = 0.0
        self._started = time.monotonic()
        self._width = QVariantAnimation(self)
        motion.timed(self._width, 260)
        self._width.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._width.valueChanged.connect(lambda value: self.setFixedWidth(round(value)))
        self._width.finished.connect(self._on_slid)
        # Hidden, not merely zero wide: a layout still spaces out an empty
        # widget, which widened the bar and left a gap by the save square.
        self.hide()
        self._frames = QTimer(self)
        self._frames.setInterval(_FRAME_MS)
        self._frames.timeout.connect(self._tick)
        self._pending: list[Activity] = []

    # ── What to show ─────────────────────────────────────────────────

    def set_activities(self, activities: list[Activity]) -> None:
        self._pending = list(activities)
        self.setToolTip("\n".join(a.label for a in activities))
        if self._finishing_until:
            return  # the flourish lands first; _tick picks up the rest
        top = activities[0] if activities else None
        previous = self._shown
        if (
            top is None
            and previous is not None
            and previous.kind == "progress"
            and motion.factor() > 0
        ):
            # Done rather than abandoned: light every pixel before folding away.
            self._shown = Activity(previous.key, "progress", previous.tone, previous.label, 1.0)
            self._finishing_until = time.monotonic() + _FINISH_S
            self._started = time.monotonic()
            self._frames.start()
            self.update()
            return
        self._show(top)

    def is_open(self) -> bool:
        """Showing something, and done sliding out."""
        return self._shown is not None and self.isVisible() and self.width() == _WIDTH

    def _show(self, activity: Activity | None) -> None:
        was_visible = self._shown is not None
        self._shown = activity
        if activity is None:
            self._frames.stop()
            if was_visible:
                self._slide_to(0)
            return
        if not was_visible:
            self._started = time.monotonic()
            self._slide_to(_WIDTH)
        if motion.factor() > 0:
            self._frames.start()
        self.update()

    def _slide_to(self, width: int) -> None:
        if width:
            self.show()
        self._width.stop()
        self._width.setStartValue(float(self.width()))
        self._width.setEndValue(float(width))
        self._width.start()

    def _on_slid(self) -> None:
        if self._shown is None and self.width() == 0:
            self.hide()

    def _tick(self) -> None:
        if self._finishing_until and time.monotonic() >= self._finishing_until:
            self._finishing_until = 0.0
            self._show(self._pending[0] if self._pending else None)
            return
        if not self.isVisible() or self.width() == 0:
            return
        self.update()

    # ── Input ────────────────────────────────────────────────────────

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._shown is not None:
            self.clicked.emit(self._shown.key)
        super().mouseReleaseEvent(event)

    # ── Painting ─────────────────────────────────────────────────────

    def _tone(self, activity: Activity) -> QColor:
        return QColor(_TONES.get(activity.tone, _TONES["work"]))

    def paintEvent(self, event) -> None:
        activity = self._shown
        if activity is None or self.width() < 2 * _PAD_X:
            return
        painter = QPainter(self)
        # Drawn in device pixels so every pixel is the same whole number of
        # them; at 2.6x a 3 px square would otherwise come out 7 or 8 wide.
        dpr = self.devicePixelRatioF()
        painter.scale(1.0 / dpr, 1.0 / dpr)
        pixel = max(2, round(_PIXEL * dpr))
        gap = max(1, round(_GAP * dpr))
        grid_w = _COLS * pixel + (_COLS - 1) * gap
        grid_h = _ROWS * pixel + (_ROWS - 1) * gap
        pad_x, pad_y = round(_PAD_X * dpr), round(_PAD_Y * dpr)
        full_w = grid_w + 2 * pad_x
        # Grows out from the save square on its right, so the grid is pinned
        # there and the left edge uncovers it.
        right = round(self.width() * dpr)
        left = right - full_w
        top = round((self.height() * dpr - grid_h) / 2) - pad_y
        clip_left = max(left, 0)

        tone = self._tone(activity)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setClipRect(clip_left, 0, right - clip_left, round(self.height() * dpr))
        back = QColor(tone)
        back.setAlpha(34)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(back)
        radius = 3.5 * dpr
        painter.drawRoundedRect(
            QRectF(left, top, full_w, grid_h + 2 * pad_y), radius, radius
        )
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        t = time.monotonic() - self._started
        moving = motion.factor() > 0
        for col in range(_COLS):
            for row in range(_ROWS):
                alpha = self._pixel_alpha(activity, col, row, t, moving)
                colour = QColor(tone)
                colour.setAlphaF(max(0.0, min(1.0, alpha)))
                painter.fillRect(
                    left + pad_x + col * (pixel + gap),
                    top + pad_y + row * (pixel + gap),
                    pixel,
                    pixel,
                    colour,
                )
        painter.end()

    def _pixel_alpha(self, activity: Activity, col: int, row: int, t: float, moving: bool) -> float:
        dim = 0.22
        if activity.kind == "alert":
            # A slow breath: there, and asking to be looked at, not flashing.
            return 0.95 if not moving else 0.62 + 0.33 * (0.5 + 0.5 * math.cos(t * math.tau / 2.4))
        if activity.kind == "busy":
            if not moving:
                return 0.6
            # A short comet running left to right along both rows.
            head = (t / 1.1) % 1.0 * (_COLS + 3) - 1.5
            behind = head - col
            return dim + (0.85 * math.exp(-behind * 0.7) if behind >= 0 else 0.0)

        # Progress fills column by column, top pixel then bottom, like reading.
        index = col * _ROWS + row
        lit = round(max(0.0, min(1.0, activity.fraction)) * _COLS * _ROWS)
        if self._finishing_until:
            # The finish: a bright wave across the full grid.
            wave = t / _FINISH_S * (_COLS + 4) - 2
            return 0.75 + 0.25 * math.exp(-((col - wave) ** 2) / 2.0)
        if index < lit:
            if not moving:
                return 0.85
            # A sheen travels over what has been read.
            sweep = (t / 1.8) % 1.0 * (_COLS + 6) - 3
            return 0.72 + 0.28 * math.exp(-((col - sweep) ** 2) / 1.5)
        if index == lit and moving:
            # The pixel being read blinks, a cursor on the page.
            return dim + 0.55 * (0.5 + 0.5 * math.sin(t * math.tau * 1.3))
        return dim
