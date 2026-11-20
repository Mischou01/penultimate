"""The two widgets a guided tour is made of: a dimming scrim and a glass card.

Both are children of the *main window*, not of the canvas viewport like the
find and shortcut panels. That is deliberate: an unhandled tablet event on a
viewport child propagates up to the canvas, which then accepts it as ink — a
pen user could not press "Next" (see CanvasView._overlay_under). Parenting to
the window keeps the tour out of that path entirely.

They are separate widgets rather than one so a step can hand the app back to
the user: the scrim goes click-through while the card stays live.
"""

from __future__ import annotations

from PySide6.QtCore import (
    QEasingCurve,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap, QRegion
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

class TourScrim(QWidget):
    """Dims the whole window except a rounded cut-out over the step's target.

    The cut-out is punched in an offscreen pixmap rather than straight onto the
    widget: CompositionMode_Clear on a child widget's share of the backing
    store clears to black, not to the window behind it.
    """

    HOLE_RADIUS = 14.0
    HOLE_PAD = 8.0
    MOVE_MS = 260
    # One ring every half period, each growing this far out as it fades.
    PULSE_MS = 1500
    PULSE_REACH = 22.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("tourScrim")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._hole = QRectF()
        self._dark = False
        self._dim = 150
        self._cache: QPixmap | None = None
        self._accent = QColor("#c96442")
        self._pulse_phase: float | None = None

        # Pointing something out, not motion: like a search flash, it keeps
        # its own time whatever the Motion setting says.
        self._pulse = QVariantAnimation(self)
        self._pulse.setStartValue(0.0)
        self._pulse.setEndValue(1.0)
        self._pulse.setDuration(self.PULSE_MS)
        self._pulse.setLoopCount(-1)
        self._pulse.valueChanged.connect(self._on_pulse)

        # Sliding the hole between steps reads as one continuous spotlight
        # rather than a cut; without it the eye has to re-find the target.
        self._slide = QVariantAnimation(self)
        motion.timed(self._slide, self.MOVE_MS)
        self._slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide.valueChanged.connect(self._on_slide)

    def set_theme(self, dark: bool, accent: str | QColor | None = None) -> None:
        if accent is not None:
            self._accent = QColor(accent)
        if dark != self._dark:
            self._dark = dark
            self._invalidate()

    def set_pulse(self, on: bool) -> None:
        """Rings around the hole, and the hole takes clicks through to the app."""
        if on == (self._pulse_phase is not None):
            return
        if on:
            self._pulse_phase = 0.0
            self._pulse.start()
        else:
            self._pulse.stop()
            self._pulse_phase = None
        self._sync_mask()
        self.update()

    def _on_pulse(self, value) -> None:
        self._pulse_phase = float(value)
        if not self._hole.isNull():
            reach = self.PULSE_REACH + 4
            self.update(self._hole.adjusted(-reach, -reach, reach, reach).toAlignedRect())

    def _sync_mask(self) -> None:
        if self._pulse_phase is None or self._hole.isNull():
            self.clearMask()
            return
        # The hole's own rounded shape: a square cut would leave its corners
        # undimmed.
        path = QPainterPath()
        path.addRoundedRect(self._hole, self.HOLE_RADIUS, self.HOLE_RADIUS)
        hole = QRegion(path.toFillPolygon().toPolygon())
        self.setMask(QRegion(self.rect()).subtracted(hole))

    def set_dim(self, alpha: int) -> None:
        """0 = no dimming (used by hands-on steps), 255 = blackout."""
        alpha = max(0, min(int(alpha), 255))
        if alpha != self._dim:
            self._dim = alpha
            self._invalidate()

    def hole(self) -> QRectF:
        return QRectF(self._hole)

    def set_hole(self, rect: QRectF | None, animate: bool = True) -> None:
        target = QRectF() if rect is None else QRectF(rect)
        if not target.isNull():
            target = target.adjusted(
                -self.HOLE_PAD, -self.HOLE_PAD, self.HOLE_PAD, self.HOLE_PAD
            )
        if target == self._hole:
            return
        self._slide.stop()
        # Growing out of nothing (or shrinking to it) looks like a glitch, so
        # the first and last holes just appear.
        if animate and not self._hole.isNull() and not target.isNull():
            self._slide.setStartValue(QRectF(self._hole))
            self._slide.setEndValue(target)
            self._slide.start()
            return
        self._hole = target
        self._sync_mask()
        self._invalidate()

    def _on_slide(self, value) -> None:
        self._hole = QRectF(value)
        self._sync_mask()
        self._invalidate()

    def _invalidate(self) -> None:
        self._cache = None
        self.update()

    def resizeEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self._cache = None
        self._sync_mask()
        super().resizeEvent(a0)

    def _render_cache(self) -> QPixmap:
        dpr = self.devicePixelRatioF()
        pm = QPixmap(round(self.width() * dpr), round(self.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)

        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        shade = QColor(0, 0, 0, self._dim) if self._dark else QColor(24, 22, 18, self._dim)
        p.fillRect(QRectF(0, 0, self.width(), self.height()), shade)

        if not self._hole.isNull():
            path = QPainterPath()
            path.addRoundedRect(self._hole, self.HOLE_RADIUS, self.HOLE_RADIUS)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            p.fillPath(path, Qt.GlobalColor.black)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            # A hairline rim, so the cut-out reads as a spotlight and not as a
            # hole where the dimming failed.
            rim = QColor(255, 255, 255, 70 if self._dark else 120)
            p.setPen(rim)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
        p.end()
        return pm

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if self.width() <= 0 or self.height() <= 0:
            return
        if self._cache is None:
            self._cache = self._render_cache()
        p = QPainter(self)
        p.drawPixmap(0, 0, self._cache)
        if self._pulse_phase is not None and not self._hole.isNull():
            self._paint_rings(p)

    def _paint_rings(self, p: QPainter) -> None:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for offset in (0.0, 0.5):
            t = (self._pulse_phase + offset) % 1.0
            grow = self.PULSE_REACH * (1 - (1 - t) ** 2)  # eases out
            color = QColor(self._accent)
            color.setAlphaF(0.85 * (1 - t))
            p.setPen(QPen(color, 2.5 - 1.5 * t))
            ring = self._hole.adjusted(-grow, -grow, grow, grow)
            radius = self.HOLE_RADIUS + grow
            p.drawRoundedRect(ring, radius, radius)
        # A steady accent rim under the rings, so the target reads as "here"
        # between beats as well.
        rim = QColor(self._accent)
        rim.setAlphaF(0.9)
        p.setPen(QPen(rim, 2.0))
        p.drawRoundedRect(self._hole, self.HOLE_RADIUS, self.HOLE_RADIUS)

    def mousePressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()  # swallow clicks aimed at the app behind us

    def mouseReleaseEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()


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
