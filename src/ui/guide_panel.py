"""The Guide (F1): every feature by topic, with what you have not tried yet.

A centred glass card over the canvas, like the shortcuts panel: a rail of
topics on the left, cards on the right. Each card says what the feature does,
its key, and either that it is used or a Try it button.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core import feature_use, motion
from ..core.emoji_font import font_stack_css
from ..core.glass_popup import css_color, css_radius, paint_glass, radius_for
from ..core.island import paint_shadow
from ..core.smooth_scroll import attach_smooth_scrolling, hide_scrollbars
from ..core.theme import SANS, Theme, build
from . import gesture_demo
from .guide_content import CATEGORIES, FEATURES, Feature, recently_added
from .overlay_panel import OverlayPanel

UNTRIED = "untried"
NEW = "new"


class _Picture(QWidget):
    """The top of a card: a tinted band with the finished gesture, played
    while the card is pointed at; the feature's glyph where there is none."""

    def __init__(self, uid: str, glyph: str, is_new: bool, tint: QColor, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFixedHeight(76)
        self._glyph, self._new, self._tint = glyph, is_new, tint
        self._demo = gesture_demo.demo_for(uid)
        self._t = gesture_demo.HOLD
        self._anim: QVariantAnimation | None = None
        self._ink = QColor("#7d3a24")
        self._chip = QColor(253, 252, 248, 215)
        self._accent = QColor("#c96442")

    def set_colours(self, tint: QColor, ink: QColor, chip: QColor, accent: QColor) -> None:
        self._tint, self._ink, self._chip, self._accent = tint, ink, chip, accent
        self.update()

    def play(self) -> None:
        if self._demo is None or motion.factor() == 0:
            return
        if self._anim is None:
            self._anim = QVariantAnimation(self)
            self._anim.setStartValue(0.0)
            self._anim.setEndValue(1.0)
            self._anim.setLoopCount(-1)
            self._anim.setDuration(self._demo.duration_ms + 600)
            self._anim.valueChanged.connect(self._on_t)
        self._anim.start()

    def rest(self) -> None:
        if self._anim is not None:
            self._anim.stop()
        self._t = gesture_demo.HOLD
        self.update()

    def _on_t(self, value) -> None:
        # The last part of each loop is a pause on the empty band.
        self._t = min(1.0, float(value) * (self._demo.duration_ms + 600) / self._demo.duration_ms)
        self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), self._tint)
        font = p.font()
        if self._demo is not None:
            playing = self._anim is not None and self._anim.state() == QVariantAnimation.State.Running
            p.setOpacity(gesture_demo.envelope(self._t) if playing else 1.0)
            gesture_demo.paint(
                p, self._demo, self._t, QRectF(self.rect()).adjusted(8, 4, -8, -4),
                gesture_demo.Colours(self._ink, self._accent, self._chip, self._chip),
            )
            p.setOpacity(1.0)
        else:
            font.setPixelSize(15)
            font.setWeight(font.Weight.DemiBold)
            p.setFont(font)
            width = p.fontMetrics().horizontalAdvance(self._glyph) + 26
            chip = QRectF((self.width() - width) / 2, (self.height() - 32) / 2, width, 32)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self._chip)
            p.drawRoundedRect(chip, 9, 9)
            p.setPen(self._ink)
            p.drawText(chip, Qt.AlignmentFlag.AlignCenter, self._glyph)
        if self._new:
            font.setPixelSize(10)
            font.setWeight(font.Weight.Bold)
            p.setFont(font)
            badge = QRectF(10, 10, p.fontMetrics().horizontalAdvance("New") + 14, 18)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self._accent)
            p.drawRoundedRect(badge, 8, 8)
            p.setPen(QColor("#ffffff"))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, "New")


class _NavButton(QPushButton):
    """A rail entry with its count at the right edge."""

    def __init__(self, label: str, parent: QWidget) -> None:
        super().__init__(label, parent)
        self.count = 0
        self.count_colour = QColor("#5a5850")

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().paintEvent(a0)
        p = QPainter(self)
        font = p.font()
        font.setPixelSize(11)
        p.setFont(font)
        p.setPen(self.count_colour)
        p.drawText(
            self.rect().adjusted(0, 0, -10, 0),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            str(self.count),
        )


class _FeatureCard(QFrame):
    try_requested = Signal(str)

    def __init__(
        self, feature: Feature, is_new: bool, used: bool, can_try: bool, tint: QColor, parent: QWidget
    ) -> None:
        super().__init__(parent)
        self.setObjectName("guideCard")
        self.feature = feature
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.picture = _Picture(feature.uid, feature.glyph, is_new, tint, self)
        root.addWidget(self.picture)
        text = QVBoxLayout()
        text.setContentsMargins(14, 12, 14, 14)
        text.setSpacing(6)
        title = QLabel(feature.title, self)
        title.setObjectName("guideCardTitle")
        title.setWordWrap(True)
        text.addWidget(title)
        body = QLabel(feature.body.replace(" ▸", " ▸"), self)
        body.setObjectName("guideCardBody")
        body.setWordWrap(True)
        body.setAlignment(Qt.AlignmentFlag.AlignTop)
        text.addWidget(body, stretch=1)
        foot = QHBoxLayout()
        key = QLabel(feature.key, self)
        key.setObjectName("guideKey")
        foot.addWidget(key)
        foot.addStretch()
        if used:
            mark = QLabel("✓ Used", self)
            mark.setObjectName("guideUsed")
            foot.addWidget(mark)
        elif can_try:
            button = QPushButton("Try it", self)
            button.setObjectName("guideTry")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda: self.try_requested.emit(feature.uid))
            foot.addWidget(button)
        text.addLayout(foot)
        root.addLayout(text, stretch=1)

    def enterEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self.picture.play()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self.picture.rest()
        super().leaveEvent(event)


class GuidePanel(OverlayPanel):
    """Every feature, by topic, marked as used or not."""

    try_requested = Signal(str)  # a feature uid

    CARD_W = 1000
    RAIL_W = 228
    CARD_MIN_W = 210

    def __init__(
        self,
        installed_version: str = "",
        triable: set[str] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._triable = set(triable or ())
        self.setObjectName("guidePanel")
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._new = {f.uid for f in recently_added(installed_version)}
        self._section = UNTRIED
        self._theme = build(dark=True)
        self._columns = 3
        self._cards: list[_FeatureCard] = []
        self._build_ui()
        self._stop_listening = feature_use.listen(self._on_feature_event)
        self.destroyed.connect(lambda: self._stop_listening())
        self.set_theme(self._theme)

    # ── Building ─────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(self.PAD, self.PAD, self.PAD, self.PAD)
        root.setSpacing(0)

        rail = QFrame(self)
        rail.setObjectName("guideRail")
        rail.setFixedWidth(self.RAIL_W)
        rail_layout = QVBoxLayout(rail)
        rail_layout.setContentsMargins(14, 20, 14, 16)
        rail_layout.setSpacing(2)
        title = QLabel("Guide", rail)
        title.setObjectName("guideTitle")
        title.setContentsMargins(8, 0, 0, 8)
        rail_layout.addWidget(title)
        self._search = QLineEdit(rail)
        self._search.setObjectName("guideSearch")
        self._search.setPlaceholderText("Search features")
        self._search.setClearButtonEnabled(True)
        self._search.setFixedHeight(34)
        self._search.textChanged.connect(lambda _t: self._fill())
        rail_layout.addWidget(self._search)
        rail_layout.addSpacing(10)
        self._nav = QButtonGroup(self)
        self._nav.setExclusive(True)
        self._nav_buttons: dict[str, _NavButton] = {}
        sections = [(UNTRIED, "Not tried yet"), (NEW, "Recently added"), *CATEGORIES]
        for index, (uid, label) in enumerate(sections):
            if index == 2:
                line = QFrame(rail)
                line.setObjectName("guideRule")
                line.setFixedHeight(1)
                rail_layout.addSpacing(6)
                rail_layout.addWidget(line)
                rail_layout.addSpacing(6)
            button = _NavButton(label, rail)
            button.setObjectName("guideNav")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFixedHeight(34)
            button.clicked.connect(lambda _c=False, u=uid: self.show_section(u))
            self._nav.addButton(button)
            self._nav_buttons[uid] = button
            rail_layout.addWidget(button)
        rail_layout.addStretch()
        root.addWidget(rail)

        main = QVBoxLayout()
        main.setContentsMargins(28, 22, 22, 18)
        main.setSpacing(14)
        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self._heading = QLabel(self)
        self._heading.setObjectName("guideHeading")
        self._subheading = QLabel(self)
        self._subheading.setObjectName("guideSub")
        self._subheading.setWordWrap(True)
        titles.addWidget(self._heading)
        titles.addWidget(self._subheading)
        head.addLayout(titles, stretch=1)
        usage = QVBoxLayout()
        usage.setSpacing(6)
        self._used_text = QLabel(self)
        self._used_text.setObjectName("guideSub")
        self._used_text.setAlignment(Qt.AlignmentFlag.AlignRight)
        usage.addWidget(self._used_text)
        self._progress = _Progress(self)
        usage.addWidget(self._progress, alignment=Qt.AlignmentFlag.AlignRight)
        head.addSpacing(16)
        head.addLayout(usage)
        close = QToolButton(self)
        close.setObjectName("guideClose")
        close.setText("✕")
        close.setFixedSize(26, 26)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(self.close_animated)
        head.addSpacing(8)
        head.addWidget(close, alignment=Qt.AlignmentFlag.AlignTop)
        main.addLayout(head)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        hide_scrollbars(self._scroll)
        self._scroll.viewport().setAutoFillBackground(False)
        attach_smooth_scrolling(self._scroll, px_per_notch=55.0, smoothing=0.25)
        content = QWidget()
        content.setObjectName("guideContent")
        self._grid = QGridLayout(content)
        self._grid.setContentsMargins(0, 0, 6, 0)
        self._grid.setSpacing(14)
        self._scroll.setWidget(content)
        main.addWidget(self._scroll, stretch=1)
        self._empty = QLabel(self)
        self._empty.setObjectName("guideSub")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        main.addWidget(self._empty)
        root.addLayout(main, stretch=1)

    # ── Contents ─────────────────────────────────────────────────────

    def show_section(self, uid: str) -> None:
        self._section = uid
        if self._search.text():
            self._search.blockSignals(True)
            self._search.clear()
            self._search.blockSignals(False)
        self._fill()

    def open_animated(self) -> None:
        # What is used changes while the panel is shut.
        if self._section == UNTRIED and not self._pick(UNTRIED):
            self._section = NEW if self._new else CATEGORIES[0][0]
        self._fill()
        super().open_animated()

    def _pick(self, section: str) -> list[Feature]:
        used = feature_use.used()
        if section == UNTRIED:
            return [f for f in FEATURES if f.uid not in used]
        if section == NEW:
            return [f for f in FEATURES if f.uid in self._new]
        return [f for f in FEATURES if f.category == section]

    def _matches(self, text: str) -> list[Feature]:
        words = text.lower().split()
        return [
            f for f in FEATURES
            if all(w in f"{f.title} {f.body} {f.key}".lower() for w in words)
        ]

    def _fill(self) -> None:
        query = self._search.text().strip()
        used = feature_use.used()
        labels = dict([(UNTRIED, "Not tried yet"), (NEW, "Recently added"), *CATEGORIES])
        for uid, button in self._nav_buttons.items():
            button.count = len(self._pick(uid))
            button.setChecked(uid == self._section and not query)
            button.update()
        if query:
            features = self._matches(query)
            self._heading.setText("Search")
            self._subheading.setText(f"{len(features)} found")
        else:
            features = self._pick(self._section)
            self._heading.setText(labels[self._section])
            if self._section == UNTRIED:
                self._subheading.setText(
                    "Features you have not used yet. A feature leaves this list "
                    "once you use it."
                )
            elif self._section == NEW:
                self._subheading.setText("Added in the last few releases.")
            else:
                self._subheading.setText(f"{len(features)} features")
        total = len(FEATURES)
        in_use = sum(1 for f in FEATURES if f.uid in used)
        self._used_text.setText(f"You use {in_use} of {total}")
        self._progress.set_fraction(in_use / total if total else 0.0)

        for card in self._cards:
            card.deleteLater()
        self._cards = []
        tints = self._tints()
        for index, f in enumerate(features):
            card = _FeatureCard(
                f, f.uid in self._new, f.uid in used, f.uid in self._triable,
                tints[index % len(tints)], self,
            )
            card.try_requested.connect(self.try_requested.emit)
            self._cards.append(card)
        self._lay_out_cards()
        self._empty.setVisible(not features)
        self._empty.setText(
            "Nothing matches." if query else "You have tried every feature."
        )
        self._scroll.verticalScrollBar().setValue(0)
        self._style_cards()

    def _lay_out_cards(self) -> None:
        while self._grid.count():
            self._grid.takeAt(0)
        for index, card in enumerate(self._cards):
            self._grid.addWidget(card, index // self._columns, index % self._columns)
        for column in range(3):
            self._grid.setColumnStretch(column, 1 if column < self._columns else 0)
        self._grid.setRowStretch(self._grid.rowCount(), 1)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(event)
        room = self.width() - self.RAIL_W - 2 * self.PAD - 50
        columns = max(1, min(3, room // self.CARD_MIN_W))
        if columns != self._columns:
            self._columns = columns
            self._lay_out_cards()

    def preferred_card_height(self) -> int:
        return 640

    def _on_feature_event(self, event: str, _value: object) -> None:
        if event == "used" and self.isVisible():
            self._fill()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        # Opaque, unlike other panels: the page showing through made the
        # cards hard to read.
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = QRectF(self.card_rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        paint_shadow(p, card, self.RADIUS, self._theme.dark)
        base = QPainterPath()
        corner = radius_for(self.RADIUS)
        base.addRoundedRect(card, corner, corner)
        p.fillPath(base, QColor(self._theme.card))
        paint_glass(p, card, self.RADIUS, None, self._theme.card_tint(*self.TINT_ALPHA), self._theme.dark)

    # ── Theme ────────────────────────────────────────────────────────

    def _tints(self) -> list[QColor]:
        accent = QColor(self._theme.accent)
        tints = []
        for alpha in (40, 26, 34, 20):
            c = QColor(accent)
            c.setAlpha(alpha)
            tints.append(c)
        return tints

    def _style_cards(self) -> None:
        t = self._theme
        ink = QColor(t.accent).darker(150) if not t.dark else QColor(t.accent).lighter(130)
        chip = QColor(t.card)
        chip.setAlpha(220)
        tints = self._tints()
        for index, card in enumerate(self._cards):
            card.picture.set_colours(tints[index % len(tints)], ink, chip, QColor(t.accent))

    def set_theme(self, theme: Theme) -> None:
        super().set_theme(theme)
        self._theme = t = theme
        r = css_radius
        self._progress.set_colours(QColor(t.accent), t.chip_fill)
        for button in self._nav_buttons.values():
            button.count_colour = QColor(t.faint)
        self.setStyleSheet(f"""
            QWidget#guidePanel, QWidget#guideContent {{ background: transparent; }}
            QFrame#guideRail {{
                background: {css_color(t.row_fill)};
                border-top-left-radius: {r(16)}px; border-bottom-left-radius: {r(16)}px;
            }}
            QFrame#guideRule {{ background: {css_color(t.chip_edge)}; }}
            QLabel {{
                color: {t.text}; background: transparent;
                font-family: {font_stack_css(SANS)}; font-size: 13px;
            }}
            QLabel#guideTitle {{ font-size: 19px; font-weight: 700; }}
            QLabel#guideHeading {{ font-size: 22px; font-weight: 700; }}
            QLabel#guideSub {{ color: {t.muted}; font-size: 13px; }}
            QLabel#guideCardTitle {{ font-size: 14px; font-weight: 600; }}
            QLabel#guideCardBody {{ color: {t.muted}; font-size: 12px; }}
            QLabel#guideKey {{
                color: {t.muted}; font-size: 11px;
                background: {css_color(t.chip_fill)};
                border-radius: {r(6)}px; padding: 3px 7px;
            }}
            QLabel#guideUsed {{ color: {t.accent}; font-size: 12px; font-weight: 600; }}
            QFrame#guideCard {{
                background: {css_color(t.row_fill)};
                border: 1px solid {css_color(t.chip_edge)};
                border-radius: {r(14)}px;
            }}
            QPushButton#guideTry {{
                background: {t.accent}; color: #ffffff; border: none;
                border-radius: {r(13)}px; padding: 5px 14px;
                font-family: {font_stack_css(SANS)}; font-size: 12px; font-weight: 600;
            }}
            QPushButton#guideNav {{
                text-align: left; padding: 0 10px; border: none;
                border-radius: {r(10)}px; background: transparent;
                color: {t.text}; font-family: {font_stack_css(SANS)}; font-size: 13px;
            }}
            QPushButton#guideNav:hover {{ background: {css_color(t.hover_fill)}; }}
            QPushButton#guideNav:checked {{
                background: {css_color(t.pill_fill)}; font-weight: 600;
            }}
            QLineEdit#guideSearch {{
                background: {t.field}; color: {t.text};
                border: 1px solid {css_color(t.chip_edge)};
                border-radius: {r(10)}px; padding: 0 10px;
                font-family: {font_stack_css(SANS)}; font-size: 13px;
                selection-background-color: {t.accent};
            }}
            QToolButton#guideClose {{
                background: transparent; border: none; color: {t.muted};
                font-size: 14px; border-radius: {r(13)}px;
            }}
            QToolButton#guideClose:hover {{ color: {t.text}; background: {css_color(t.hover_fill)}; }}
            QScrollArea {{ border: none; background: transparent; }}
        """)
        self._style_cards()
        self.update()


class _Progress(QWidget):
    """How much of the app is in use, as a thin bar."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFixedSize(120, 8)
        self._fraction = 0.0
        self._fill, self._track = QColor("#c96442"), QColor(0, 0, 0, 30)

    def set_fraction(self, fraction: float) -> None:
        self._fraction = max(0.0, min(1.0, fraction))
        self.update()

    def set_colours(self, fill: QColor, track: QColor) -> None:
        self._fill, self._track = fill, track
        self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._track)
        p.drawRoundedRect(QRectF(self.rect()), 4, 4)
        if self._fraction > 0:
            p.setBrush(self._fill)
            p.drawRoundedRect(QRectF(0, 0, self.width() * self._fraction, self.height()), 4, 4)
