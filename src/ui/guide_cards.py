"""The small glass card a hint is shown on, beside the button it is about.

A child of the *main window*, not of the canvas viewport: an unhandled tablet
event on a viewport child reaches the canvas as ink, so a pen user could not
press its buttons (see CanvasView._overlay_under). It takes no keyboard focus
and dims nothing.
"""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core import motion
from ..core.emoji_font import font_stack_css
from ..core.glass_menu import GlassMenu
from ..core.glass_popup import css_color, css_radius, paint_glass, radius_for
from ..core.island import paint_shadow
from ..core.theme import SANS, Theme, build


def _keep_paths_whole(text: str) -> str:
    """Never wrap a line in front of a ▸."""
    return text.replace(" ▸", " ▸")


class GlassCard(QWidget):
    """A glass card :attr:`PAD` smaller than the widget (the slack is its
    shadow), on an opaque base: it sits on live UI, not a blurred backdrop."""

    PAD = 14
    RADIUS = 16.0
    CARD_W = 320
    FADE_MS = 160

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._theme = build(dark=False)
        self._fade_effect = QGraphicsOpacityEffect(self)
        self._fade_effect.setEnabled(False)
        self.setGraphicsEffect(self._fade_effect)
        self._fade = QPropertyAnimation(self._fade_effect, b"opacity", self)
        motion.timed(self._fade, self.FADE_MS)
        self._fade.finished.connect(self._on_fade_done)
        self._fading_out = False

    def card_geometry(self) -> QRect:
        return self.geometry().adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)

    def move_card(self, x: int, y: int) -> None:
        self.move(int(x) - self.PAD, int(y) - self.PAD)

    def fit(self) -> None:
        """Size to the content at the card's width. adjustSize asks the
        wrapping labels for their height before they know their width, and
        the text then overlaps."""
        width = self.CARD_W + 2 * self.PAD
        layout = self.layout()
        layout.activate()
        if layout.hasHeightForWidth():
            height = layout.totalHeightForWidth(width)
        else:
            height = layout.totalSizeHint().height()
        self.resize(width, height)

    def card_size(self) -> QSize:
        self.fit()
        return self.size() - QSize(2 * self.PAD, 2 * self.PAD)

    def set_theme(self, theme: Theme) -> None:
        self._theme = theme
        t, r = theme, css_radius
        self.setStyleSheet(f"""
            QLabel {{
                background: transparent;
                font-family: {font_stack_css(SANS)};
                color: {t.text};
                font-size: 13px;
            }}
            QLabel[role="title"] {{ font-size: 15px; font-weight: 700; }}
            QLabel[role="body"] {{ color: {t.muted}; }}
            QLabel[role="faint"] {{ color: {t.faint}; font-size: 12px; }}
            QLabel[role="key"] {{
                color: {t.muted}; font-size: 11px;
                background: {css_color(t.chip_fill)};
                border-radius: {r(6)}px; padding: 2px 7px;
            }}
            QPushButton, QToolButton {{
                font-family: {font_stack_css(SANS)};
                font-size: 12px;
                border-radius: {r(9)}px;
                padding: 6px 12px;
                background: transparent;
                border: none;
                color: {t.muted};
            }}
            QPushButton:hover, QToolButton:hover {{
                background: {css_color(t.hover_fill)}; color: {t.text};
            }}
            QPushButton[primary="true"] {{
                background: {t.accent}; color: #ffffff; font-weight: 600;
                padding: 6px 16px;
            }}
            QPushButton[primary="true"]:hover {{ background: {t.accent}; }}
            QPushButton[link="true"] {{ color: {t.accent}; padding: 6px 4px; }}
            QToolButton::menu-indicator {{ image: none; width: 0; }}
        """)
        self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        rect = QRectF(self.rect()).adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint_shadow(p, rect, self.RADIUS, self._theme.dark)
        base = QPainterPath()
        corner = radius_for(self.RADIUS)
        base.addRoundedRect(rect, corner, corner)
        p.fillPath(base, QColor(self._theme.card))
        paint_glass(
            p, rect.adjusted(0.5, 0.5, -0.5, -0.5), self.RADIUS, None,
            self._theme.card_tint(212, 205), self._theme.dark,
        )

    # ── Coming and going ─────────────────────────────────────────────

    def fade_in(self) -> None:
        self._fading_out = False
        self._fade.stop()
        self._fade_effect.setEnabled(True)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.show()
        self.raise_()
        self._fade.start()

    def fade_out(self) -> None:
        if not self.isVisible() or self._fading_out:
            return
        self._fading_out = True
        self._fade.stop()
        self._fade_effect.setEnabled(True)
        self._fade.setStartValue(self._fade_effect.opacity())
        self._fade.setEndValue(0.0)
        self._fade.setEasingCurve(QEasingCurve.Type.InCubic)
        self._fade.start()

    def _on_fade_done(self) -> None:
        self._fade_effect.setEnabled(False)
        self._fade_effect.setOpacity(1.0)
        if self._fading_out:
            self._fading_out = False
            self.hide()


def _button(text: str, parent: QWidget, *, primary: bool = False, link: bool = False) -> QPushButton:
    button = QPushButton(text, parent)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if primary:
        button.setProperty("primary", True)
    if link:
        button.setProperty("link", True)
    return button


def _label(text: str, parent: QWidget, role: str = "", wrap: bool = False) -> QLabel:
    label = QLabel(text, parent)
    if role:
        label.setProperty("role", role)
    label.setWordWrap(wrap)
    return label


# ── A hint ──────────────────────────────────────────────────────────


class HintCard(GlassCard):
    """One hint: what, how, why it came up, and Try it / Got it / ⋯."""

    got_it = Signal()
    try_it = Signal()
    no_more = Signal()
    ignored = Signal()  # faded on its own, unanswered

    CARD_W = 300
    LINGER_MS = 15_000

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("hintCard")
        inset = self.PAD + 16
        root = QVBoxLayout(self)
        root.setContentsMargins(inset, inset - 2, inset, inset - 4)
        root.setSpacing(6)
        self._title = _label("", self, "title", wrap=True)
        self._body = _label("", self, "body", wrap=True)
        self._why = _label("", self, "faint", wrap=True)
        root.addWidget(self._title)
        root.addWidget(self._body)
        root.addWidget(self._why)
        root.addSpacing(2)
        row = QHBoxLayout()
        row.setSpacing(4)
        more = QToolButton(self)
        more.setText("⋯")
        more.setCursor(Qt.CursorShape.PointingHandCursor)
        more.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = GlassMenu(more)
        menu.addAction("No more hints").triggered.connect(self.no_more.emit)
        more.setMenu(menu)
        row.addWidget(more)
        row.addStretch()
        self._try = _button("Try it", self)
        self._try.clicked.connect(self.try_it.emit)
        row.addWidget(self._try)
        got = _button("Got it", self, primary=True)
        got.clicked.connect(self.got_it.emit)
        row.addWidget(got)
        root.addLayout(row)

        self._linger = QTimer(self)
        self._linger.setSingleShot(True)
        self._linger.setInterval(self.LINGER_MS)
        self._linger.timeout.connect(self._fade_unanswered)

    def set_hint(self, title: str, body: str, why: str, can_try: bool, action: str = "Try it") -> None:
        self._title.setText(title)
        self._body.setText(_keep_paths_whole(body))
        self._why.setText(why)
        self._try.setText(action)
        self._try.setVisible(can_try)
        self.fit()

    def fade_in(self) -> None:
        super().fade_in()
        self._linger.start()

    def fade_out(self) -> None:
        self._linger.stop()
        super().fade_out()

    def enterEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self._linger.stop()  # being read
        super().enterEvent(event)

    def leaveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if self.isVisible() and not self._fading_out:
            self._linger.start()
        super().leaveEvent(a0)

    def _fade_unanswered(self) -> None:
        self.ignored.emit()
        self.fade_out()
