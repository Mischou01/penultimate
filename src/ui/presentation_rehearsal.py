"""Rehearsal chrome: the running clock, and the times the run-through came to.

The clock takes the top-right corner the pacing bar's countdown has in a real
talk. A rehearsal runs without that bar, because a countdown cannot pause.

The results card is the keep-annotations card with a table in it: the same
material, the same place, and Esc or a click elsewhere changes nothing.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QWidget,
)

from ..core.glass_popup import css_radius
from ..core.rehearsal import RehearsalClock
from ..model.frame import Frame, plan_durations
from .presentation_pacing import _OVER_COLOR, _mmss
from .presentation_save_panel import _DEFAULTS, PresentationSavePanel

_TICK_MS = 250
_PAD_X = 12.0
_PAD_Y = 6.0
_ROW_H = 24
_MAX_ROWS = 10


class RehearsalReadout(QWidget):
    """This frame's time against its plan, and the whole run so far."""

    MARGIN = 14

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        # The corner is still canvas: a presenter may annotate up there.
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()
        self._clock: RehearsalClock | None = None
        self._plan_s: list[float] = []
        self._text = ""
        self._over = False
        self._fill = QColor(38, 38, 36, 200)
        self._ink = QColor("#e8e5dc")
        self._tick = QTimer(self)
        self._tick.setInterval(_TICK_MS)
        self._tick.timeout.connect(self._refresh)

    def start(
        self, clock: RehearsalClock, frames: list[Frame], total_minutes: float
    ) -> None:
        self._clock = clock
        self._plan_s = [
            minutes * 60.0 for minutes in plan_durations(frames, total_minutes)
        ]
        self._text = ""
        self.show()
        self.raise_()
        self._refresh()
        self._tick.start()

    def stop(self) -> None:
        self._tick.stop()
        self._clock = None
        self.hide()

    def text(self) -> str:
        return self._text

    def set_theme(self, dark: bool, palette: dict) -> None:
        d = _DEFAULTS[dark]
        self._fill = QColor((palette or {}).get("settings_bg") or d["bg"])
        self._fill.setAlpha(200)
        self._ink = QColor((palette or {}).get("text") or d["text"])
        self.update()

    def pin(self) -> None:
        parent = self.parentWidget()
        if parent is not None:
            self.move(parent.width() - self.width() - self.MARGIN, self.MARGIN)

    def _font(self) -> QFont:
        font = QFont(self.font())
        font.setPointSizeF(max(1.0, font.pointSizeF() * 0.9))
        font.setWeight(QFont.Weight.DemiBold)
        return font

    def _refresh(self) -> None:
        clock = self._clock
        if clock is None:
            return
        seconds = clock.seconds()
        index = clock.index()
        spent = seconds[index] if 0 <= index < len(seconds) else 0.0
        plan = self._plan_s[index] if 0 <= index < len(self._plan_s) else 0.0
        here = _mmss(spent) + (f" / {_mmss(plan)}" if plan > 0 else "")
        state = "Paused · P" if clock.is_paused() else f"Frame {index + 1}"
        text = f"{state}   {here}   ·   {_mmss(sum(seconds))}"
        over = plan > 0 and spent > plan
        if text == self._text and over == self._over:
            return
        self._text, self._over = text, over
        metrics = QFontMetricsF(self._font())
        self.setFixedSize(
            int(metrics.horizontalAdvance(text) + 2 * _PAD_X + 1),
            int(metrics.height() + 2 * _PAD_Y),
        )
        self.pin()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._fill)
        rect = QRectF(self.rect())
        p.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        p.setFont(self._font())
        # The colour is the alarm, as on the pacing bar.
        p.setPen(QColor(_OVER_COLOR) if self._over else self._ink)
        p.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), self._text)
        p.end()


class RehearsalPanel(PresentationSavePanel):
    """What the run-through came to, frame by frame, and whether to plan by it."""

    apply_requested = Signal(object)  # [seconds per frame]

    def __init__(self, parent: QWidget | None = None) -> None:
        self._seconds: list[float] = []
        self._plan_s: list[float] = []
        self._planned_s = 0.0
        super().__init__(parent)

    def _build_ui(self) -> None:
        super()._build_ui()
        self._discard_btn.setText("Not now")
        self._keep_btn.setText("Use these times")
        # A long deck is a long table; the card must still fit the window.
        layout = self.layout()
        index = layout.indexOf(self._list)
        layout.removeWidget(self._list)
        self._list.setObjectName("rehearsalList")
        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("rehearsalScroll")
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setWidget(self._list)
        self._scroll.viewport().setAutoFillBackground(False)
        layout.insertWidget(index, self._scroll)

    def open_for(  # type: ignore[override]
        self, seconds: list[float], frames: list[Frame], total_minutes: float
    ) -> None:
        self._seconds = list(seconds)
        plan = plan_durations(frames, total_minutes)
        self._plan_s = [minutes * 60.0 for minutes in plan]
        self._planned_s = max(total_minutes * 60.0, sum(self._plan_s))
        super().open_for({}, frames)

    def _rebuild(self) -> None:
        while self._list_layout.count():
            widget = self._list_layout.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()

        total = sum(self._seconds)
        self._title.setText(f"Rehearsal  ·  {_mmss(total)}")
        gap = total - self._planned_s
        planned = _mmss(self._planned_s)
        if self._planned_s <= 0:
            verdict = "Use these times and the talk is paced by them."
        elif gap > 0.5:
            verdict = f"{_mmss(gap)} over the {planned} you planned."
        elif gap < -0.5:
            verdict = f"{_mmss(-gap)} to spare of the {planned} you planned."
        else:
            verdict = f"Right on the {planned} you planned."
        self._subtitle.setText(verdict)

        for index, spent in enumerate(self._seconds):
            self._list_layout.addWidget(self._row(index, spent))
        rows = min(len(self._seconds), _MAX_ROWS)
        self._scroll.setFixedHeight(rows * (_ROW_H + self._list_layout.spacing()) + 4)
        self.adjustSize()
        self.setFixedWidth(self.CARD_W + 2 * self.PAD)

    def _row(self, index: int, spent: float) -> QWidget:
        row = QWidget(self._list)
        row.setFixedHeight(_ROW_H)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(8)

        title = ""
        if index < len(self._frames):
            title = (self._frames[index].title or "").strip()
        name = QLabel(f"Frame {index + 1}" + (f" · {title}" if title else ""), row)
        name.setObjectName("rehearsalName")
        # Clipped rather than widening the card for one long title.
        name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(name, 1)

        plan = self._plan_s[index] if index < len(self._plan_s) else 0.0
        timing = "skipped" if spent < 1.0 else _mmss(spent)
        if plan > 0:
            timing += f" / {_mmss(plan)}"
        label = QLabel(timing, row)
        label.setObjectName(
            "rehearsalOver" if plan > 0 and spent > plan + 0.5 else "rehearsalTime"
        )
        layout.addWidget(label, 0)
        return row

    def _on_keep(self) -> None:
        self.apply_requested.emit(list(self._seconds))
        self.close_animated()

    def _on_discard(self) -> None:
        self.close_animated()

    def set_theme(self, dark: bool, palette: dict) -> None:
        super().set_theme(dark, palette)
        d = _DEFAULTS[dark]
        text = (palette or {}).get("text") or d["text"]
        self.setStyleSheet(self.styleSheet() + f"""
            QScrollArea#rehearsalScroll, QWidget#rehearsalList {{
                background: transparent;
            }}
            QScrollArea#rehearsalScroll QScrollBar:vertical {{
                width: 6px; background: transparent; margin: 0;
            }}
            QScrollArea#rehearsalScroll QScrollBar::handle:vertical {{
                background: {d['border']}; border-radius: {css_radius(3)}px;
                min-height: 24px;
            }}
            QScrollArea#rehearsalScroll QScrollBar::add-line:vertical,
            QScrollArea#rehearsalScroll QScrollBar::sub-line:vertical {{
                height: 0;
            }}
            QScrollArea#rehearsalScroll QScrollBar::add-page:vertical,
            QScrollArea#rehearsalScroll QScrollBar::sub-page:vertical {{
                background: transparent;
            }}
            QLabel#rehearsalName {{ color: {text}; font-size: 12px; }}
            QLabel#rehearsalTime {{ color: {d['muted']}; font-size: 12px; }}
            QLabel#rehearsalOver {{
                color: {_OVER_COLOR}; font-size: 12px; font-weight: 600;
            }}
        """)
