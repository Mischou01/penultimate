"""Floating glass panel for viewing and rebinding keyboard shortcuts.

An in-window overlay (a child of the canvas viewport, like the find panel)
rather than a dialog: Wayland won't let us position or slide a top-level
window, and a child widget gets the frosted backdrop for free — the host
snapshots the canvas behind :meth:`card_geometry` and feeds it back in via
:meth:`set_backdrop`.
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
    Qt,
    pyqtSignal,
)
from PyQt6.QtGui import QColor, QKeySequence, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.glass_popup import css_color, css_radius, mean_color, paint_glass, tinted
from ..core.emoji_font import font_stack_css
from ..core.island import paint_shadow
from ..core.shortcuts import ShortcutManager
from ..core.sliding_pill import hover_colors, spring_curve
from ..core.smooth_scroll import attach_smooth_scrolling

# Fallbacks used until set_theme() supplies the live palette.
_DEFAULTS = {
    True: dict(bg="#262624", text="#e8e5dc", muted="#9a978d", accent="#d97757"),
    False: dict(bg="#faf9f5", text="#3d3929", muted="#83827d", accent="#c96442"),
}


class ShortcutsPanel(QWidget):
    """A frosted, floating shortcut editor. Bindings apply live through the
    :class:`ShortcutManager`; closing is just closing, there is no cancel.

    Like the find panel, the widget is :attr:`PAD` larger than the glass card
    it draws — that slack is where the painted shadow falls. Position it with
    :meth:`move_card` and snapshot :meth:`card_geometry` for the backdrop.
    """

    closed = pyqtSignal()

    CARD_W = 470
    PAD = 12  # shadow slack around the card
    RADIUS = 16.0
    FADE_MS = 170
    RISE = 10  # how far the card drifts on open/close

    def __init__(
        self, manager: ShortcutManager, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setObjectName("shortcutsPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self._manager = manager
        self._edits: dict[str, QKeySequenceEdit] = {}
        # The whole row, so a switched-off feature can grey out its name and its
        # Default button too, not only refuse the rebind.
        self._rows: dict[str, tuple[QLabel, QKeySequenceEdit, QPushButton]] = {}
        self._requires: dict[str, str] = {}
        self._build_ui()
        # The panel is built once and kept, so switching a feature off while it
        # exists has to reach it — otherwise it goes on showing a live-looking
        # key for something that has been stood down.
        manager.availability_changed.connect(
            lambda action_id, _available: self._apply_availability(action_id)
        )

        # Frosted-glass backdrop, painted in paintEvent (set by the host).
        self._backdrop: QPixmap | None = None
        self._backdrop_mean: QColor | None = None
        self._tint = QColor(38, 38, 36, 208)

        # Only enabled while opening or closing: a live opacity effect would
        # re-render the whole panel into a pixmap on every repaint.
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
        title = QLabel("Keyboard Shortcuts")
        title.setObjectName("scTitle")
        header.addWidget(title)
        header.addStretch()
        close_btn = QToolButton(self)
        close_btn.setObjectName("scClose")
        close_btn.setText("✕")
        close_btn.setFixedSize(26, 26)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.close_animated)
        header.addWidget(close_btn)
        root.addLayout(header)

        intro = QLabel(
            "Click a shortcut and press the new key combination. "
            "Press Backspace to clear. A greyed-out row belongs to a feature "
            "that is switched off."
        )
        intro.setObjectName("scIntro")
        intro.setWordWrap(True)
        root.addWidget(intro)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.viewport().setAutoFillBackground(False)
        attach_smooth_scrolling(scroll, px_per_notch=55.0, smoothing=0.25)
        content = QWidget()
        content.setObjectName("scContent")
        scroll.setWidget(content)
        root.addWidget(scroll, stretch=1)

        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 6, 0)  # room for the scrollbar
        body.setSpacing(6)

        current_category: str | None = None
        grid: QGridLayout | None = None
        for d in self._manager.definitions():
            if d.category != current_category:
                current_category = d.category
                header_lbl = QLabel(d.category)
                header_lbl.setProperty("scSection", "true")
                body.addWidget(header_lbl)
                grid = QGridLayout()
                grid.setHorizontalSpacing(8)
                grid.setVerticalSpacing(6)
                grid.setColumnStretch(0, 1)
                body.addLayout(grid)

            assert grid is not None
            row = grid.rowCount()

            label = QLabel(d.label)
            grid.addWidget(label, row, 0)

            edit = QKeySequenceEdit()
            edit.setMaximumSequenceLength(1)
            edit.setKeySequence(QKeySequence(self._manager.binding(d.id)))
            edit.editingFinished.connect(
                lambda action_id=d.id: self._on_edited(action_id)
            )
            self._edits[d.id] = edit
            grid.addWidget(edit, row, 1)

            reset_btn = QPushButton("Default")
            reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            reset_btn.clicked.connect(
                lambda _checked, action_id=d.id: self._reset_one(action_id)
            )
            grid.addWidget(reset_btn, row, 2)

            self._rows[d.id] = (label, edit, reset_btn)
            self._requires[d.id] = d.requires
            self._apply_availability(d.id)

        body.addStretch()

        footer = QHBoxLayout()
        reset_all = QPushButton("Reset all to defaults")
        reset_all.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_all.clicked.connect(self._reset_all)
        footer.addWidget(reset_all)
        footer.addStretch()
        root.addLayout(footer)

    # ── public API (mirrors the find panel's) ────────────────────────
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
            self._slide.setEndValue(target)
            return
        self.move(target)

    def contains_global(self, pos: QPoint) -> bool:
        """Is *pos* (global) over the card? The shadow slack doesn't count."""
        return self.card_rect().contains(self.mapFromGlobal(pos))

    def open_animated(self) -> None:
        self._transition.stop()
        self._closing = False
        self._refresh_bindings()
        self._refresh_availability()
        self._fade_effect.setEnabled(True)
        self._fade_effect.setOpacity(0.0)
        self.show()
        self.raise_()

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

    def set_backdrop(self, pixmap: QPixmap | None) -> None:
        self._backdrop = pixmap
        self._backdrop_mean = mean_color(pixmap)
        self.update()

    # ── handlers ─────────────────────────────────────────────────────
    def _refresh_bindings(self) -> None:
        """Reflect the manager's current bindings (they can drift while hidden)."""
        for action_id, edit in self._edits.items():
            edit.blockSignals(True)
            edit.setKeySequence(QKeySequence(self._manager.binding(action_id)))
            edit.blockSignals(False)

    def _refresh_availability(self) -> None:
        for action_id in self._rows:
            self._apply_availability(action_id)

    def _apply_availability(self, action_id: str) -> None:
        """Grey out a shortcut whose feature is switched off, and say so.

        The binding is still stored and still shown — it is what comes back
        when the feature does — but nothing here can be pressed, because the key
        itself does nothing while the feature is down."""
        row = self._rows.get(action_id)
        if row is None:
            return
        available = self._manager.is_available(action_id)
        feature = self._requires.get(action_id) or self._manager.label(action_id)
        tip = (
            ""
            if available
            else f"{feature} is switched off in Settings ▸ Tools, so this key "
            "does nothing. Switch it on to use or rebind it."
        )
        label, edit, reset_btn = row
        label.setProperty("scOff", "true" if not available else "false")
        # A property a stylesheet selects on is only re-read on a repolish.
        style = label.style()
        if style is not None:
            style.unpolish(label)
            style.polish(label)
        for widget in (edit, reset_btn):
            widget.setEnabled(available)
        for widget in (label, edit, reset_btn):
            widget.setToolTip(tip)

    def _on_edited(self, action_id: str) -> None:
        edit = self._edits[action_id]
        seq = edit.keySequence()
        key = seq.toString(QKeySequence.SequenceFormat.PortableText)

        if key:
            conflict = self._manager.find_conflict(action_id, key)
            if conflict is not None:
                # Reclaim the combo: clear it from the other shortcut.
                self._manager.set_binding(conflict, "")
                other = self._edits.get(conflict)
                if other is not None:
                    other.blockSignals(True)
                    other.clear()
                    other.blockSignals(False)

        self._manager.set_binding(action_id, key)
        # Reflect the canonical stored value back into the field.
        edit.blockSignals(True)
        edit.setKeySequence(QKeySequence(self._manager.binding(action_id)))
        edit.blockSignals(False)

    def _reset_one(self, action_id: str) -> None:
        self._manager.reset(action_id)
        edit = self._edits[action_id]
        edit.blockSignals(True)
        edit.setKeySequence(QKeySequence(self._manager.binding(action_id)))
        edit.blockSignals(False)

    def _reset_all(self) -> None:
        self._manager.reset_all()
        self._refresh_bindings()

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

        # The same thin pours of hover glass the settings chips use.
        hover_fill, hover_edge = hover_colors(dark)
        chip_fill = QColor(hover_fill)
        chip_fill.setAlpha(round(hover_fill.alpha() * 0.55))
        chip_edge = QColor(hover_edge)
        chip_edge.setAlpha(round(hover_edge.alpha() * 0.6))
        scroll_handle = (
            "rgba(255, 255, 255, 60)" if dark else "rgba(61, 57, 41, 60)"
        )

        self._tint = QColor(p("settings_bg", d["bg"]))
        self._tint.setAlpha(208 if dark else 200)
        r = css_radius
        self.setStyleSheet(f"""
            QWidget#shortcutsPanel, QWidget#scContent {{ background: transparent; }}
            QLabel {{
                color: {text};
                font-family: {font_stack_css("'Segoe UI', 'Inter', sans-serif")};
                font-size: 13px;
                background: transparent;
            }}
            QLabel#scTitle {{ font-size: 16px; font-weight: bold; }}
            QLabel#scIntro {{ color: {muted}; font-size: 12px; }}
            QLabel[scOff="true"] {{ color: {muted}; font-style: italic; }}
            QLabel[scSection="true"] {{
                font-weight: 700;
                font-size: 12px;
                color: {accent};
                text-transform: uppercase;
                letter-spacing: 0.5px;
                margin-top: 8px;
            }}
            QKeySequenceEdit {{ background: transparent; }}
            QKeySequenceEdit QLineEdit {{
                background: {css_color(chip_fill)};
                border: 1px solid {css_color(chip_edge)};
                border-radius: {r(8)}px;
                color: {text};
                padding: 4px 8px;
                min-width: 120px;
                selection-background-color: {accent};
                selection-color: #fffaf6;
            }}
            QKeySequenceEdit QLineEdit:focus {{ border-color: {accent}; }}
            QKeySequenceEdit QLineEdit:disabled {{
                background: transparent;
                border-color: {css_color(chip_edge)};
                color: {muted};
            }}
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
                border-color: {css_color(hover_edge)};
            }}
            QPushButton:disabled {{
                background: transparent;
                border-color: {css_color(chip_edge)};
                color: {muted};
            }}
            QToolButton#scClose {{
                background: transparent; border: none; color: {muted};
                font-size: 14px; border-radius: {r(13)}px;
            }}
            QToolButton#scClose:hover {{
                color: {text}; background: {css_color(hover_fill)};
            }}
            QScrollArea {{ border: none; background: transparent; }}
            QScrollBar:vertical {{
                border: none;
                /* "transparent" would expose the palette pre-fill, not the
                   glass — paint a deliberate groove instead. */
                background: {"rgba(0, 0, 0, 45)" if dark else "rgba(61, 57, 41, 28)"};
                border-radius: {r(4)}px;
                width: 8px;
                margin: 0px;
            }}
            QScrollBar::handle:vertical {{
                background: {scroll_handle}; min-height: 20px; border-radius: {r(4)}px;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0px;
            }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
                background: transparent;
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
