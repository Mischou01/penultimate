"""The glass card the guided tour used, kept for the cards built on it: the
model download card and the Year in ink offer.

It is a child of the *main window*, not of the canvas viewport: an unhandled
tablet event on a viewport child propagates up to the canvas, which then
accepts it as ink — a pen user could not press its buttons (see
CanvasView._overlay_under).
"""

from __future__ import annotations

from PySide6.QtCore import (
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core import motion
from ..core.glass_popup import css_color, css_radius, paint_glass, radius_for
from ..core.emoji_font import font_stack_css
from ..core.island import paint_shadow
from ..core.theme import SANS, Theme, build



def _keep_paths_whole(text: str) -> str:
    """Never wrap a line in front of a ▸: "≡ ▸ Settings" split as "≡" / "▸
    Settings" reads as two things."""
    return text.replace(" ▸", "\u00a0▸")

class TourCard(QWidget):
    """The glass explanation card: step counter, title, body, buttons.

    Like ShortcutsPanel the widget is :attr:`PAD` larger than the card it
    paints; that slack is where the shadow falls. Position it with
    :meth:`move_card`.
    """

    next_clicked = Signal()
    back_clicked = Signal()
    skip_chapter_clicked = Signal()
    skip_all_clicked = Signal()

    CARD_W = 340
    PAD = 14
    RADIUS = 16.0
    FADE_MS = 160
    RISE = 8

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("tourCard")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self._dark = False
        self._tint = QColor(38, 38, 36, 208)
        self._base = QColor(build(dark=False).card)
        self._build_ui()

        self._fade_effect = QGraphicsOpacityEffect(self)
        self._fade_effect.setOpacity(1.0)
        self._fade_effect.setEnabled(False)
        self.setGraphicsEffect(self._fade_effect)
        self._fade = QPropertyAnimation(self._fade_effect, b"opacity", self)
        motion.timed(self._fade, self.FADE_MS)
        self._fade.finished.connect(self._on_fade_done)

    def _build_ui(self) -> None:
        inset = self.PAD + 16
        root = QVBoxLayout(self)
        root.setContentsMargins(inset, inset, inset, inset)
        root.setSpacing(8)

        self._counter = QLabel()
        self._counter.setObjectName("tourCounter")
        root.addWidget(self._counter)

        self._title = QLabel()
        self._title.setObjectName("tourTitle")
        self._title.setWordWrap(True)
        root.addWidget(self._title)

        self._body = QLabel()
        self._body.setObjectName("tourBody")
        self._body.setWordWrap(True)
        root.addWidget(self._body)

        root.addSpacing(4)

        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        self._skip_all_btn = QPushButton("Skip tour")
        self._skip_all_btn.setObjectName("tourGhost")
        self._skip_all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._skip_all_btn.clicked.connect(self.skip_all_clicked.emit)
        buttons.addWidget(self._skip_all_btn)

        self._skip_chapter_btn = QPushButton("Skip section")
        self._skip_chapter_btn.setObjectName("tourGhost")
        self._skip_chapter_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._skip_chapter_btn.clicked.connect(self.skip_chapter_clicked.emit)
        buttons.addWidget(self._skip_chapter_btn)

        buttons.addStretch()

        self._back_btn = QPushButton("Back")
        self._back_btn.setObjectName("tourGhost")
        self._back_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._back_btn.clicked.connect(self.back_clicked.emit)
        buttons.addWidget(self._back_btn)

        self._next_btn = QPushButton("Next")
        self._next_btn.setObjectName("tourPrimary")
        self._next_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._next_btn.setDefault(True)
        self._next_btn.clicked.connect(self.next_clicked.emit)
        buttons.addWidget(self._next_btn)

        root.addLayout(buttons)

    # ── Content ──────────────────────────────────────────────────────

    def set_step(
        self,
        *,
        title: str,
        body: str,
        counter: str,
        next_label: str,
        can_go_back: bool,
        can_skip_chapter: bool,
    ) -> None:
        self._counter.setText(counter)
        self._counter.setVisible(bool(counter))
        self._title.setText(title)
        self._body.setText(_keep_paths_whole(body))
        self._next_btn.setText(next_label)
        self._back_btn.setVisible(can_go_back)
        self._skip_chapter_btn.setVisible(can_skip_chapter)
        self.adjustSize()

    def set_skip_all_label(self, label: str) -> None:
        self._skip_all_btn.setText(label)

    def sizeHint(self):  # noqa: N802 (Qt override)
        base = super().sizeHint()
        return base.expandedTo(
            QRect(0, 0, self.CARD_W + 2 * self.PAD, 0).size()
        )

    def card_geometry(self) -> QRect:
        return self.geometry().adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)

    def move_card(self, x: int, y: int) -> None:
        self.move(int(x) - self.PAD, int(y) - self.PAD)

    # ── Appearance ───────────────────────────────────────────────────

    def set_theme(self, theme: Theme) -> None:
        t = theme
        self._dark = t.dark
        self._base = QColor(t.card)
        self._tint = t.card_tint(212, 205)
        ghost_hover = css_color(t.hover_fill)
        r = css_radius
        self.setStyleSheet(f"""
            QWidget#tourCard {{ background: transparent; }}
            QLabel {{
                background: transparent;
                font-family: {font_stack_css(SANS)};
                color: {t.text};
            }}
            QLabel#tourCounter {{
                color: {t.muted};
                font-size: 11px;
                font-weight: 600;
                letter-spacing: 0.6px;
            }}
            QLabel#tourTitle {{ font-size: 16px; font-weight: 700; }}
            QLabel#tourBody {{ font-size: 13px; color: {t.muted}; }}
            QPushButton {{
                font-family: {font_stack_css(SANS)};
                font-size: 12px;
                border-radius: {r(9)}px;
                padding: 7px 13px;
            }}
            QPushButton#tourGhost {{
                background: transparent;
                border: none;
                color: {t.muted};
            }}
            QPushButton#tourGhost:hover {{
                background: {ghost_hover};
                color: {t.text};
            }}
            QPushButton#tourPrimary {{
                background: {t.accent};
                border: none;
                color: #ffffff;
                font-weight: 600;
                padding: 7px 17px;
            }}
            QPushButton#tourPrimary:hover {{ background: {t.accent}; }}
        """)
        self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        rect = QRectF(self.card_geometry().translated(-self.pos()))
        p = QPainter(self)
        paint_shadow(p, rect, self.RADIUS, self._dark)
        # An opaque base under the glass. Elsewhere the material gets a blurred
        # backdrop to sit on; here it sits on dimmed UI, and at glass alpha the
        # widgets underneath read straight through the copy.
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        base = QPainterPath()
        # The material tightens its own corners; an untouched radius here would
        # leave this base bulging past them.
        corner = radius_for(self.RADIUS)
        base.addRoundedRect(rect, corner, corner)
        p.fillPath(base, self._base)
        paint_glass(
            p, rect.adjusted(0.5, 0.5, -0.5, -0.5), self.RADIUS, None,
            self._tint, self._dark,
        )

    # ── Transitions ──────────────────────────────────────────────────

    def play_in(self) -> None:
        self._fade.stop()
        self._fade_effect.setEnabled(True)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()

    def _on_fade_done(self) -> None:
        self._fade_effect.setEnabled(False)


class TourTip(TourCard):
    """A one-off nudge for a feature the user has not found yet.

    Same material as a tour card, but it is a single beat: no counter, no
    back, and its two buttons are "got it" and "stop showing these".
    """

    dismissed = Signal()
    disable_tips = Signal()

    CARD_W = 300

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("tourCard")
        self._skip_all_btn.setText("Don't show tips")
        self._skip_all_btn.clicked.disconnect()
        self._skip_all_btn.clicked.connect(self.disable_tips.emit)
        self._next_btn.setText("Got it")
        self._next_btn.clicked.disconnect()
        self._next_btn.clicked.connect(self.dismissed.emit)
        self._skip_chapter_btn.hide()
        self._back_btn.hide()
        self._counter.hide()

    def set_tip(self, title: str, body: str) -> None:
        self._title.setText(title)
        self._body.setText(_keep_paths_whole(body))
        self.adjustSize()
