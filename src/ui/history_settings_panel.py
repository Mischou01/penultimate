"""Floating glass panel holding every "when does this reach the disk" setting.

These settings used to be rows of chips inside the settings popup, which made
the popup read as a wall of numbers. They are ranges, not modes, so they are
sliders here: one card, one topic, and the same open/close contract as
:class:`~src.ui.history_panel.HistoryPanel` and :class:`TrashPanel` so the host
positions and dismisses it with machinery that already exists.

Autosave joins them because it answers the same question as the snapshot
interval — the two used to sit under separate headers a scroll apart, which
invited setting one and forgetting the other.

A slider commits on release rather than on every step: dragging retention from
30 days down to 1 would otherwise prune the whole store on the way past.
"""

from __future__ import annotations

from PyQt6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSignalBlocker,
    Qt,
    pyqtSignal,
)
from PyQt6.QtGui import QColor, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.glass_popup import css_color, css_radius, mean_color, paint_glass, tinted
from ..core.glass_slider import GlassSlider
from ..core.emoji_font import font_stack_css
from ..core.island import paint_shadow
from ..core.sliding_pill import hover_colors, spring_curve

_DEFAULTS = {
    True: dict(
        bg="#262624",
        text="#e8e5dc",
        muted="#9a978d",
        accent="#d97757",
        track="#3a3a37",
        handle="#d97757",
    ),
    False: dict(
        bg="#faf9f5",
        text="#3d3929",
        muted="#83827d",
        accent="#c96442",
        track="#dad9d4",
        handle="#c96442",
    ),
}

# (label, stored value). "Off"/"Forever" are the zero sentinels the preferences
# already use; they sit at the end of the ramp they belong to.
AUTOSAVE_STOPS = [
    ("Off", 0),
    ("15 sec", 15_000),
    ("30 sec", 30_000),
    ("60 sec", 60_000),
    ("2 min", 120_000),
]
INTERVAL_STOPS = [
    ("Off", 0),
    ("5 min", 5),
    ("10 min", 10),
    ("15 min", 15),
    ("30 min", 30),
    ("60 min", 60),
]
RETENTION_STOPS = [
    ("1 day", 1),
    ("3 days", 3),
    ("7 days", 7),
    ("14 days", 14),
    ("30 days", 30),
    ("90 days", 90),
]
BUDGET_STOPS = [
    ("100 MB", 100),
    ("250 MB", 250),
    ("500 MB", 500),
    ("1 GB", 1024),
    ("2 GB", 2048),
]
TRASH_STOPS = [
    ("7 days", 7),
    ("14 days", 14),
    ("30 days", 30),
    ("90 days", 90),
    ("Forever", 0),
]


class _StopSlider(QWidget):
    """A captioned glass slider that snaps to a named list of stops."""

    committed = pyqtSignal(int)

    def __init__(
        self,
        title: str,
        stops: list[tuple[str, int]],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._labels = [label for label, _value in stops]
        self._values = [value for _label, value in stops]
        self._last: int | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(1)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        caption = QLabel(title, self)
        caption.setObjectName("hsCaption")
        head.addWidget(caption)
        head.addStretch()
        self._value_label = QLabel(self._labels[0], self)
        self._value_label.setObjectName("hsValue")
        head.addWidget(self._value_label)
        root.addLayout(head)

        self._slider = GlassSlider(Qt.Orientation.Horizontal, self)
        self._slider.setRange(0, len(stops) - 1)
        self._slider.setPageStep(1)
        self._slider.valueChanged.connect(self._on_value)
        self._slider.sliderReleased.connect(self._commit)
        root.addWidget(self._slider)

    def set_slider_theme(self, track: QColor, fill: QColor, dark: bool) -> None:
        self._slider.set_theme(track, fill, dark)

    def set_value(self, value: int) -> None:
        index = self._index_for(value)
        blocker = QSignalBlocker(self._slider)
        self._slider.setValue(index)
        del blocker
        self._last = self._values[index]
        self._value_label.setText(self._labels[index])

    def _index_for(self, value: int) -> int:
        if value in self._values:
            return self._values.index(value)
        # A value from an older build (or a hand-edited config) lands on the
        # nearest real duration; the zero sentinel is a mode, not a neighbour.
        real = [i for i, v in enumerate(self._values) if v > 0]
        if not real:
            return 0
        return min(real, key=lambda i: abs(self._values[i] - value))

    def _on_value(self, index: int) -> None:
        self._value_label.setText(self._labels[index])
        if not self._slider.isSliderDown():  # keyboard or wheel — no release
            self._commit()

    def _commit(self) -> None:
        value = self._values[self._slider.value()]
        if value == self._last:
            return
        self._last = value
        self.committed.emit(value)


class HistorySettingsPanel(QWidget):
    """Frosted card of version-history and recently-deleted settings."""

    closed = pyqtSignal()
    autosave_changed = pyqtSignal(int)  # milliseconds; 0 is off
    interval_changed = pyqtSignal(int)  # minutes; 0 is off
    retention_changed = pyqtSignal(int)  # days
    budget_changed = pyqtSignal(int)  # megabytes
    trash_retention_changed = pyqtSignal(int)  # days; 0 keeps forever
    external_toggled = pyqtSignal(bool)
    snapshot_now_requested = pyqtSignal()

    CARD_W = 400
    PAD = 12  # shadow slack around the card
    RADIUS = 16.0
    FADE_MS = 170
    RISE = 10

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("historySettingsPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        # The card is a child of the canvas viewport, and the viewport wears the
        # tool cursor — a pen or eraser bitmap. A widget with no cursor of its
        # own inherits its parent's, so without this the pen glyph is painted
        # over the whole panel and every label and slider in it.
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._build_ui()

        self._backdrop: QPixmap | None = None
        self._backdrop_mean: QColor | None = None
        self._tint = QColor(38, 38, 36, 208)

        self._fade_effect = QGraphicsOpacityEffect(self)
        self._fade_effect.setOpacity(1.0)
        self._fade_effect.setEnabled(False)
        self.setGraphicsEffect(self._fade_effect)

        self._fade = QPropertyAnimation(self._fade_effect, b"opacity", self)
        self._fade.setDuration(self.FADE_MS)
        self._slide = QPropertyAnimation(self, b"pos", self)
        self._slide.setDuration(self.FADE_MS)
        self._transition = QParallelAnimationGroup(self)
        self._transition.addAnimation(self._fade)
        self._transition.addAnimation(self._slide)
        self._transition.finished.connect(self._on_transition_done)
        self._closing = False

        self._dark = True
        self.set_theme(True, {})

    def _build_ui(self) -> None:
        inset = self.PAD + 14
        root = QVBoxLayout(self)
        root.setContentsMargins(inset, inset, inset, inset)
        root.setSpacing(10)

        header = QHBoxLayout()
        title = QLabel("Autosave & History", self)
        title.setObjectName("hsTitle")
        header.addWidget(title)
        header.addStretch()
        close_btn = QToolButton(self)
        close_btn.setObjectName("hsClose")
        close_btn.setText("✕")
        close_btn.setFixedSize(26, 26)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.close_animated)
        header.addWidget(close_btn)
        root.addLayout(header)

        self._autosave = self._slider_row(
            root, "Save changes every", AUTOSAVE_STOPS, self.autosave_changed
        )
        self._autosave.setToolTip(
            "How long unsaved work can sit before it is written to the notebook "
            "folder. Off saves only when you ask (Ctrl+S)."
        )

        section = QLabel("Version History", self)
        section.setObjectName("hsSection")
        root.addWidget(section)

        intro = QLabel(
            "Snapshots are copies of the whole notebook, taken while you work. "
            "Open a page's history from the sidebar to restore one.",
            self,
        )
        intro.setObjectName("hsIntro")
        intro.setWordWrap(True)
        root.addWidget(intro)

        self._interval = self._slider_row(
            root, "Snapshot every", INTERVAL_STOPS, self.interval_changed
        )
        self._interval.setToolTip(
            "The shortest gap between two snapshots while the notebook has "
            "unsaved changes. Off stores nothing."
        )
        self._retention = self._slider_row(
            root, "Keep versions for", RETENTION_STOPS, self.retention_changed
        )
        self._budget = self._slider_row(
            root, "Disk budget", BUDGET_STOPS, self.budget_changed
        )
        self._budget.setToolTip(
            "A backstop: the oldest snapshots are dropped once the store "
            "passes this size."
        )

        self._status = QLabel("", self)
        self._status.setObjectName("hsStatus")
        self._status.setWordWrap(True)
        root.addWidget(self._status)

        trash_section = QLabel("Recently Deleted", self)
        trash_section.setObjectName("hsSection")
        root.addWidget(trash_section)
        self._trash = self._slider_row(
            root,
            "Keep deleted pages for",
            TRASH_STOPS,
            self.trash_retention_changed,
        )

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self._external_btn = QPushButton("Store outside notebook", self)
        self._external_btn.setObjectName("hsToggle")
        self._external_btn.setCheckable(True)
        self._external_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._external_btn.setToolTip(
            "Keep version history in your data folder instead of the notebook "
            "folder, so it never syncs with the notebook."
        )
        self._external_btn.toggled.connect(self.external_toggled.emit)
        footer.addWidget(self._external_btn)
        snapshot_btn = QPushButton("Snapshot now", self)
        snapshot_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        snapshot_btn.clicked.connect(self.snapshot_now_requested.emit)
        footer.addWidget(snapshot_btn)
        footer.addStretch()
        root.addLayout(footer)

    def _slider_row(
        self,
        root: QVBoxLayout,
        title: str,
        stops: list[tuple[str, int]],
        signal,
    ) -> _StopSlider:
        row = _StopSlider(title, stops, self)
        row.committed.connect(signal.emit)
        root.addWidget(row)
        return row

    # ── contents ─────────────────────────────────────────────────────
    def set_options(
        self,
        *,
        autosave_ms: int,
        interval_min: int,
        retention_days: int,
        budget_mb: int,
        external: bool,
        trash_retention_days: int,
    ) -> None:
        self._autosave.set_value(autosave_ms)
        self._interval.set_value(interval_min)
        self._retention.set_value(retention_days)
        self._budget.set_value(budget_mb)
        self._trash.set_value(trash_retention_days)
        blocker = QSignalBlocker(self._external_btn)
        self._external_btn.setChecked(external)
        del blocker

    def set_status(self, text: str) -> None:
        """The live "what history is costing you" line."""
        self._status.setText(text)

    # ── public API (mirrors the history panel's) ─────────────────────
    def is_open(self) -> bool:
        return self.isVisible() and not self._closing

    def card_rect(self) -> QRect:
        return self.rect().adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)

    def card_geometry(self) -> QRect:
        return self.card_rect().translated(self.pos())

    def set_card_size(self, width: int, height: int) -> None:
        self.setFixedSize(width + 2 * self.PAD, height + 2 * self.PAD)

    def move_card(self, x: int, y: int) -> None:
        target = QPoint(x - self.PAD, y - self.PAD)
        if self._slide.state() == QAbstractAnimation.State.Running:
            self._slide.setEndValue(target)
            return
        self.move(target)

    def preferred_card_height(self) -> int:
        """Height that shows the whole card. The host clamps it to the window."""
        layout = self.layout()
        hint = layout.sizeHint().height() if layout is not None else 0
        # The layout sizes the whole widget, which is PAD bigger than the card
        # on every side.
        return max(240, hint - 2 * self.PAD)

    def contains_global(self, pos: QPoint) -> bool:
        return self.card_rect().contains(self.mapFromGlobal(pos))

    def open_animated(self) -> None:
        self._transition.stop()
        self._closing = False
        self._fade_effect.setEnabled(True)
        self._fade_effect.setOpacity(0.0)
        self.show()
        self.raise_()

    def play_open(self) -> None:
        end = self.pos()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide.setStartValue(end - QPoint(0, self.RISE))
        self._slide.setEndValue(end)
        self._slide.setEasingCurve(spring_curve())
        self._transition.start()
        # Esc is handled below, and keys only reach the widget holding focus.
        self.setFocus()

    def close_animated(self) -> None:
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

    def set_backdrop(self, pixmap: QPixmap | None) -> None:
        self._backdrop = pixmap
        self._backdrop_mean = mean_color(pixmap)
        self.update()

    def _on_transition_done(self) -> None:
        self._fade_effect.setEnabled(False)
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

    # ── theming / painting ───────────────────────────────────────────
    def set_theme(self, dark: bool, palette: dict) -> None:
        self._dark = dark
        d = _DEFAULTS[dark]

        def p(key, fallback):
            value = palette.get(key) if palette else None
            return value or fallback

        text = p("text", d["text"])
        muted = p("muted_text", d["muted"])
        accent = p("checked_border", d["accent"])
        checked = p("checked", d["accent"])

        for row in (
            self._autosave,
            self._interval,
            self._retention,
            self._budget,
            self._trash,
        ):
            row.set_slider_theme(
                QColor(p("slider", d["track"])),
                QColor(p("slider_handle", d["handle"])),
                dark,
            )

        hover_fill, hover_edge = hover_colors(dark)
        chip_fill = QColor(hover_fill)
        chip_fill.setAlpha(round(hover_fill.alpha() * 0.55))
        chip_edge = QColor(hover_edge)
        chip_edge.setAlpha(round(hover_edge.alpha() * 0.6))
        toggle_fill = QColor(checked)
        toggle_fill.setAlpha(150)

        self._tint = QColor(p("settings_bg", d["bg"]))
        self._tint.setAlpha(208 if dark else 200)
        r = css_radius
        self.setStyleSheet(f"""
            QWidget#historySettingsPanel {{ background: transparent; }}
            QLabel {{
                color: {text};
                font-family: {font_stack_css("'Segoe UI', 'Inter', sans-serif")};
                font-size: 13px;
                background: transparent;
            }}
            QLabel#hsTitle {{ font-size: 16px; font-weight: bold; }}
            QLabel#hsIntro, QLabel#hsStatus {{ color: {muted}; font-size: 12px; }}
            QLabel#hsSection {{
                color: {accent};
                font-size: 12px;
                font-weight: 700;
                text-transform: uppercase;
                letter-spacing: 0.5px;
                margin-top: 4px;
            }}
            QLabel#hsValue {{ color: {accent}; font-weight: 600; }}
            QPushButton {{
                background: {css_color(chip_fill)};
                border: 1px solid {css_color(chip_edge)};
                border-radius: {r(8)}px;
                color: {text};
                padding: 6px 12px;
                font-size: 12px;
            }}
            QPushButton:hover {{
                background: {css_color(hover_fill)};
                border-color: {accent};
            }}
            QPushButton#hsToggle:checked {{
                background: {css_color(toggle_fill)};
                border-color: {accent};
                color: {p("checked_text", text)};
            }}
            QToolButton#hsClose {{
                background: transparent; border: none; color: {muted};
                font-size: 13px; border-radius: {r(12)}px;
            }}
            QToolButton#hsClose:hover {{
                color: {text}; background: {css_color(hover_fill)};
            }}
        """)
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
