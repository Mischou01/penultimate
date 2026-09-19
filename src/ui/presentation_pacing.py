"""The pacing bar: how much of the talk you have spent, and whether you are late.

A hairline across the top of the screen — the bottom edge belongs to the
in-presentation toolbar, and a presenter glancing up mid-sentence should find
this without it ever having asked for attention. It is deliberately not glass
and casts no shadow: chrome announces itself, and this must not.

Two facts are on it at once:

* the **fill** is the whole talk's elapsed fraction, and
* the **tick** is where that fill ought to be by the time the current frame
  ends (see ``plan_durations``).

So fill short of tick means time in hand, fill past tick means you are running
late on this frame — readable in a glance, with no numbers to parse. Over the
total the fill warms toward a deeper terracotta over a few seconds rather than
snapping: a hard colour flip mid-sentence is exactly the jolt this is trying
not to be.
"""

from __future__ import annotations

from PySide6.QtCore import QElapsedTimer, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter
from PySide6.QtWidgets import QWidget

from ..core.theme import Theme
from ..model.frame import Frame, plan_durations

_BAR_H = 3.0
_READOUT_H = 17.0
_PAD_X = 14.0
_TICK_MS = 500  # a countdown ticks in seconds; twice that is smooth enough
_WARM_MS = 4000
_OVER_COLOR = "#b8432f"  # deeper than the accent, which is itself already warm

HEIGHT = int(_BAR_H + _READOUT_H)


def _lerp(a: QColor, b: QColor, t: float) -> QColor:
    t = min(1.0, max(0.0, t))
    return QColor(
        round(a.red() + (b.red() - a.red()) * t),
        round(a.green() + (b.green() - a.green()) * t),
        round(a.blue() + (b.blue() - a.blue()) * t),
    )


def _mmss(seconds: float) -> str:
    """``M:SS``, signed. Negative reads as time owed, not time left."""
    sign = "-" if seconds < 0 else ""
    total = int(abs(seconds) + 0.5)
    return f"{sign}{total // 60}:{total % 60:02d}"


class PacingBar(QWidget):
    """Elapsed-time hairline for a timed presentation.

    Untimed decks (``total_minutes <= 0``) never show it — :meth:`start`
    reports whether it took, so the window can skip positioning it entirely.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("pacingBar")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        # Never eat a click: the top of the screen is still canvas, and the
        # presenter may well want to annotate up there.
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFixedHeight(HEIGHT)
        self.hide()

        self._plan: list[float] = []
        self._total_s = 0.0
        self._index = 0
        self._elapsed = QElapsedTimer()
        self._last_text = ""
        self._last_fill = -1.0

        self._tick = QTimer(self)
        self._tick.setInterval(_TICK_MS)
        self._tick.timeout.connect(self._on_tick)

        self._warmth = 0.0
        self._warming = False
        self._warm_anim = QVariantAnimation(self)
        self._warm_anim.setDuration(_WARM_MS)
        self._warm_anim.valueChanged.connect(self._on_warm)

        self._dark = True
        self._accent = QColor("#d97757")
        self._muted = QColor("#9a978d")
        self._track = QColor(255, 255, 255, 28)

    # ── lifecycle ────────────────────────────────────────────────────
    def start(self, frames: list[Frame], total_minutes: float) -> bool:
        """Begin timing. Returns False for an untimed deck (nothing shown)."""
        self._plan = plan_durations(frames, total_minutes)
        self._total_s = max(0.0, total_minutes) * 60.0
        if self._total_s <= 0.0 or not self._plan:
            self.hide()
            return False
        self._index = 0
        self._warm_anim.stop()
        self._warmth = 0.0
        self._warming = False
        self._last_fill = -1.0
        self._last_text = ""
        self._elapsed.start()
        self._tick.start()
        self.show()
        self.raise_()
        self.update()
        return True

    def stop(self) -> None:
        self._tick.stop()
        self._warm_anim.stop()
        self.hide()

    def is_running(self) -> bool:
        return self._tick.isActive()

    def set_index(self, index: int) -> None:
        if index != self._index:
            self._index = index
            self.update()  # the tick moved even though the fill did not

    def set_theme(self, theme: Theme) -> None:
        self._dark = theme.dark
        self._accent = QColor(theme.accent)
        self._muted = QColor(theme.faint)
        self._track = QColor(255, 255, 255, 28) if theme.dark else QColor(0, 0, 0, 24)
        self.update()

    # ── timing ───────────────────────────────────────────────────────
    def _elapsed_s(self) -> float:
        return self._elapsed.elapsed() / 1000.0 if self._elapsed.isValid() else 0.0

    def _target_s(self) -> float:
        """Seconds that *should* have gone by once the current frame is done."""
        return sum(self._plan[: self._index + 1]) * 60.0

    def _on_tick(self) -> None:
        remaining = self._total_s - self._elapsed_s()
        if remaining < 0 and not self._warming:
            self._warming = True
            self._warm_anim.setStartValue(0.0)
            self._warm_anim.setEndValue(1.0)
            self._warm_anim.start()
        # Repaint only when a painted value actually moved: this fires for the
        # whole talk, over a live canvas.
        text = _mmss(remaining)
        fill = round(min(1.0, max(0.0, self._elapsed_s() / self._total_s)), 4)
        if text != self._last_text or fill != self._last_fill:
            self._last_text, self._last_fill = text, fill
            self.update()

    def _on_warm(self, value) -> None:
        self._warmth = float(value)
        self.update()

    # ── paint ────────────────────────────────────────────────────────
    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if self._total_s <= 0.0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        elapsed = self._elapsed_s()
        width = float(self.width())
        fill_color = _lerp(self._accent, QColor(_OVER_COLOR), self._warmth)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._track)
        p.drawRect(QRectF(0, 0, width, _BAR_H))

        fraction = min(1.0, elapsed / self._total_s)
        if fraction > 0:
            p.setBrush(fill_color)
            p.drawRect(QRectF(0, 0, width * fraction, _BAR_H))

        # Where this frame is meant to leave us. Hidden once the fill reaches
        # the end — a tick pinned at the edge is noise, not information.
        target = self._target_s()
        if 0.0 < target < self._total_s:
            x = width * (target / self._total_s)
            p.setBrush(QColor(255, 255, 255, 150) if self._dark
                       else QColor(0, 0, 0, 90))
            p.drawRect(QRectF(x - 1.0, 0, 2.0, _BAR_H))

        readout = _mmss(self._total_s - elapsed)
        font = QFont(self.font())
        font.setPointSizeF(max(1.0, font.pointSizeF() * 0.78))
        font.setWeight(QFont.Weight.DemiBold)
        p.setFont(font)
        # Muted while there is time left; the colour is the alarm, not the size.
        p.setPen(_lerp(self._muted, fill_color, self._warmth))
        text_w = QFontMetricsF(font).horizontalAdvance(readout) + 4.0
        p.drawText(
            QRectF(width - _PAD_X - text_w, _BAR_H + 1.0, text_w, _READOUT_H - 2.0),
            int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
            readout,
        )
        p.end()
