"""The Guide (F1): every feature by topic, and a place to try each one.

A centred card over the canvas: a rail of topics, the topic's features, and
the one picked, with what it does and a practice area where it can be tried
(ui/guide_practice.py). What is about the window rather than the page shows a
picture of where it is instead, and a button that opens it.
"""

from __future__ import annotations

import html
from collections.abc import Callable

from PySide6.QtCore import QEvent, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedLayout,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core import feature_use
from ..core.emoji_font import font_stack_css
from ..core.glass_popup import css_color, css_radius, paint_glass, radius_for
from ..core.island import paint_shadow
from ..core.smooth_scroll import attach_smooth_scrolling, hide_scrollbars
from ..core.theme import SANS, Theme, build
from . import gesture_demo, guide_pictures
from .guide_content import (
    CATEGORIES,
    FEATURES,
    Feature,
    default_key,
    feature,
    key_of,
    recently_added,
    spelled,
)
from .guide_practice import EXERCISES, PracticeArea
from .overlay_panel import OverlayPanel

UNTRIED = "untried"
NEW = "new"
_LABELS = dict([*CATEGORIES, (UNTRIED, "Not tried yet"), (NEW, "Recently added")])


def _bound(value: float, low: int, high: int) -> int:
    return max(low, min(high, round(value)))


class _NavButton(QPushButton):
    """A rail entry with its count at the right edge."""

    def __init__(self, label: str, parent: QWidget) -> None:
        super().__init__(label, parent)
        self.count = 0
        self.count_colour = QColor("#5a5850")

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().paintEvent(a0)
        if self.fontMetrics().horizontalAdvance(self.text()) > self.width() - 40:
            return  # a narrow window has room for the name alone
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


class _Row(QPushButton):
    """A feature in the list: its title, and its key at the right."""

    def __init__(self, found: Feature, key: str, is_new: bool, parent: QWidget) -> None:
        super().__init__(parent)
        self.feature, self._key, self._new = found, key, is_new
        self.setObjectName("guideRow")
        self.setCheckable(True)
        self.setFixedHeight(46)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(found.title)
        self._colours = (QColor("#000000"),) * 3

    def set_colours(self, text: QColor, faint: QColor, accent: QColor) -> None:
        self._colours = (text, faint, accent)
        self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().paintEvent(a0)
        text, faint, accent = self._colours
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        inside = self.rect().adjusted(12, 0, -12, 0)
        middle = Qt.AlignmentFlag.AlignVCenter
        font = p.font()
        font.setPixelSize(11)
        p.setFont(font)
        small, width = QFont(font), p.fontMetrics().horizontalAdvance(self._key)
        if self._new:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(accent)
            p.drawEllipse(QRectF(inside.left() - 7, inside.center().y() - 1.5, 5, 5))
        font.setPixelSize(14)
        font.setWeight(font.Weight.DemiBold if self.isChecked() else font.Weight.Normal)
        p.setFont(font)
        room = inside
        # The key gives way to the title, which is what the list is read by.
        if width and p.fontMetrics().horizontalAdvance(self.feature.title) + width + 14 <= inside.width():
            room = inside.adjusted(0, 0, -width - 10, 0)
            p.setFont(small)
            p.setPen(faint)
            p.drawText(inside, middle | Qt.AlignmentFlag.AlignRight, self._key)
            p.setFont(font)
        p.setPen(text)
        p.drawText(room.adjusted(2, 0, 0, 0), middle, p.fontMetrics().elidedText(
            self.feature.title, Qt.TextElideMode.ElideRight, room.width() - 2))


class _Picture(QWidget):
    """Where a feature is, for one that is not practised here."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._uid, self._key = "", ""
        self._theme = build(dark=True)

    def show_feature(self, uid: str, key: str) -> None:
        self._uid, self._key = uid, key
        self.update()

    def set_theme(self, theme: Theme) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        frame = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QColor(self._theme.border))
        p.setBrush(QColor(self._theme.field))
        p.drawRect(frame)
        guide_pictures.paint(
            p, self._uid, frame.adjusted(52, 36, -52, -32),
            gesture_demo.colours_for(self._theme), self._key)


class GuidePanel(OverlayPanel):
    """Every feature, by topic, one shown at a time."""

    try_requested = Signal(str)  # a feature uid

    CARD_W = 1160
    CARD_H = 728

    def __init__(
        self,
        installed_version: str = "",
        triable: set[str] | None = None,
        parent: QWidget | None = None,
        *,
        make_tool: Callable | None = None,
        setup_canvas: Callable | None = None,
        binding: Callable[[str], str] = default_key,
    ) -> None:
        super().__init__(parent)
        self._triable = set(triable or ())
        self._binding = binding
        self._canvas_parts = (make_tool, setup_canvas)
        self.setObjectName("guidePanel")
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._new = {f.uid for f in recently_added(installed_version)}
        self._section = CATEGORIES[0][0]
        self._current: Feature | None = None
        self._theme = build(dark=True)
        self._rows: list[_Row] = []
        self._practice: PracticeArea | None = None
        self._build_ui()
        self._stop_listening = feature_use.listen(self._on_feature_event)
        self.destroyed.connect(lambda: self._stop_listening())
        self.closed.connect(self._on_closed)
        self.set_theme(self._theme)

    # ── Building ─────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(self.PAD, self.PAD, self.PAD, self.PAD)
        root.setSpacing(0)
        self._rail = self._build_rail()
        root.addWidget(self._rail)

        self._list = QFrame(self)
        self._list.setObjectName("guideList")
        column = QVBoxLayout(self._list)
        column.setContentsMargins(10, 24, 10, 10)
        column.setSpacing(10)
        self._heading = QLabel(self._list)
        self._heading.setObjectName("guideHeading")
        self._heading.setContentsMargins(12, 0, 0, 0)
        column.addWidget(self._heading)
        self._scroll = QScrollArea(self._list)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        hide_scrollbars(self._scroll)
        attach_smooth_scrolling(self._scroll, px_per_notch=55.0, smoothing=0.25)
        content = QWidget()
        content.setObjectName("guideContent")
        self._row_column = QVBoxLayout(content)
        self._row_column.setContentsMargins(0, 0, 0, 0)
        self._row_column.setSpacing(2)
        self._row_column.addStretch()
        self._scroll.setWidget(content)
        column.addWidget(self._scroll, stretch=1)
        self._empty = QLabel(self._list)
        self._empty.setObjectName("guideSub")
        self._empty.setWordWrap(True)
        self._empty.setContentsMargins(12, 0, 12, 12)
        column.addWidget(self._empty)
        root.addWidget(self._list)
        root.addWidget(self._build_detail(), stretch=1)

    def _build_rail(self) -> QFrame:
        rail = QFrame(self)
        rail.setObjectName("guideRail")
        column = QVBoxLayout(rail)
        column.setContentsMargins(12, 22, 12, 18)
        column.setSpacing(2)
        title = QLabel("Guide", rail)
        title.setObjectName("guideTitle")
        title.setContentsMargins(8, 0, 0, 8)
        column.addWidget(title)
        self._search = QLineEdit(rail)
        self._search.setObjectName("guideSearch")
        self._search.setPlaceholderText("Search")
        self._search.setClearButtonEnabled(True)
        self._search.setFixedHeight(34)
        self._search.textChanged.connect(lambda _t: self._fill())
        column.addWidget(self._search)
        column.addSpacing(10)
        self._nav = QButtonGroup(self)
        self._nav.setExclusive(True)
        self._nav_buttons: dict[str, _NavButton] = {}
        for uid, label in _LABELS.items():
            if uid == UNTRIED:
                line = QFrame(rail)
                line.setObjectName("guideRule")
                line.setFixedHeight(1)
                column.addSpacing(6)
                column.addWidget(line)
                column.addSpacing(6)
            button = _NavButton(label, rail)
            button.setObjectName("guideNav")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFixedHeight(34)
            button.clicked.connect(lambda _c=False, u=uid: self.show_section(u))
            self._nav.addButton(button)
            self._nav_buttons[uid] = button
            column.addWidget(button)
        column.addStretch()
        self._used_text = QLabel(rail)
        self._used_text.setObjectName("guideSub")
        self._used_text.setContentsMargins(8, 0, 0, 0)
        column.addWidget(self._used_text)
        return rail

    def _build_detail(self) -> QWidget:
        detail = QWidget(self)
        column = QVBoxLayout(detail)
        column.setContentsMargins(32, 24, 32, 22)
        column.setSpacing(0)
        head = QHBoxLayout()
        head.setSpacing(12)
        self._title = QLabel(detail)
        self._title.setObjectName("guideFeature")
        self._title.setWordWrap(True)
        head.addWidget(self._title, stretch=1)
        self._key = QLabel(detail)
        self._key.setObjectName("guideKey")
        head.addWidget(self._key, alignment=Qt.AlignmentFlag.AlignTop)
        close = QToolButton(detail)
        close.setObjectName("guideClose")
        close.setText("✕")
        close.setAccessibleName("Close")
        close.setFixedSize(28, 28)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(self.close_animated)
        head.addWidget(close, alignment=Qt.AlignmentFlag.AlignTop)
        column.addLayout(head)
        column.addSpacing(8)
        self._body = QLabel(detail)
        self._body.setObjectName("guideBody")
        self._body.setWordWrap(True)
        self._body.setTextFormat(Qt.TextFormat.RichText)
        column.addWidget(self._body)
        column.addSpacing(16)

        stage = QWidget(detail)
        stage.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        stage.setMinimumHeight(160)
        self._stage = QStackedLayout(stage)
        self._picture = _Picture(stage)
        self._stage.addWidget(self._picture)
        column.addWidget(stage, stretch=1)
        column.addSpacing(14)

        foot = QHBoxLayout()
        self._note = QLabel("Nothing you do here is saved.", detail)
        self._note.setObjectName("guideSub")
        foot.addWidget(self._note)
        foot.addStretch()
        self._go = QPushButton(detail)
        self._go.setObjectName("guideTry")
        self._go.setCursor(Qt.CursorShape.PointingHandCursor)
        self._go.setFixedHeight(36)
        self._go.clicked.connect(self._on_go)
        foot.addWidget(self._go)
        column.addLayout(foot)
        return detail

    # ── Contents ─────────────────────────────────────────────────────

    def show_section(self, uid: str) -> None:
        self._section = uid
        if self._search.text():
            self._search.blockSignals(True)
            self._search.clear()
            self._search.blockSignals(False)
        self._fill()

    def show_feature(self, uid: str) -> None:
        """Open its topic with *uid* picked."""
        found = feature(uid)
        if found is None:
            return
        self.show_section(found.category)
        self._pick(uid)

    def open_animated(self) -> None:
        # What is used, and which key does what, change while the panel is shut.
        self._fill(keep=True)
        super().open_animated()

    def _features(self, section: str) -> list[Feature]:
        used = feature_use.used()
        if section == UNTRIED:
            return [f for f in FEATURES if f.uid not in used]
        if section == NEW:
            return [f for f in FEATURES if f.uid in self._new]
        return [f for f in FEATURES if f.category == section]

    def _matches(self, text: str) -> list[Feature]:
        words = text.lower().split()

        def said(f: Feature) -> str:
            return f"{f.title} {spelled(f.body, self._binding)} {key_of(f, self._binding)}".lower()

        return [f for f in FEATURES if all(word in said(f) for word in words)]

    def _fill(self, keep: bool = False) -> None:
        """List the section or the search; *keep* stays on the feature shown."""
        query = self._search.text().strip()
        self._count(bool(query))
        features = self._matches(query) if query else self._features(self._section)
        self._heading.setText("Results" if query else _LABELS[self._section])
        for row in self._rows:
            self._row_column.removeWidget(row)
            row.hide()
            row.deleteLater()
        self._rows = []
        for index, found in enumerate(features):
            row = _Row(found, key_of(found, self._binding), found.uid in self._new, self)
            row.clicked.connect(lambda _c=False, u=found.uid: self._pick(u))
            self._row_column.insertWidget(index, row)
            self._rows.append(row)
        self._style_rows()
        self._empty.setVisible(not features)
        self._empty.setText("Nothing matches." if query else "You have tried every feature.")
        self._scroll.verticalScrollBar().setValue(0)
        shown = self._current.uid if self._current is not None else ""
        if keep and any(f.uid == shown for f in features):
            self._pick(shown)
        elif features:
            self._pick(features[0].uid)

    def _count(self, searching: bool) -> None:
        for uid, button in self._nav_buttons.items():
            button.count = len(self._features(uid))
            # An exclusive group refuses to leave nothing checked.
            self._nav.setExclusive(not searching)
            button.setChecked(uid == self._section and not searching)
            button.update()
        used = feature_use.used()
        self._used_text.setText(f"You use {sum(f.uid in used for f in FEATURES)} of {len(FEATURES)}")

    def _pick(self, uid: str) -> None:
        found = feature(uid)
        if found is None:
            return
        self._current = found
        for row in self._rows:
            row.setChecked(row.feature.uid == uid)
            if row.isChecked():
                self._scroll.ensureWidgetVisible(row, 0, 8)
        key = key_of(found, self._binding)
        self._title.setText(found.title)
        # A menu path must not break before its arrow, nor the arrow's own
        # font push the lines apart.
        words = html.escape(spelled(found.body, self._binding)).replace(" ▸", "\u00a0▸")
        self._body.setText(f'<p style="line-height:22px;">{words}</p>')
        self._key.setText(key)
        self._key.setVisible(bool(key))
        self._go.setText(found.button.replace("&", "&&"))
        self._go.setVisible(bool(found.button) and uid in self._triable)
        practised = uid in EXERCISES and self._canvas_parts[0] is not None
        self._note.setVisible(practised)
        if practised:
            self._stage.setCurrentWidget(self._practice_area())
            self._practice.show_exercise(uid)
        else:
            if self._practice is not None:
                self._practice.stop()
            chord = found.key.startswith("{")
            self._picture.show_feature(uid, key if chord else "")
            self._stage.setCurrentWidget(self._picture)

    def _practice_area(self) -> PracticeArea:
        if self._practice is None:
            self._practice = PracticeArea(*self._canvas_parts, self._binding, self)
            self._practice.set_theme(self._theme)
            self._stage.addWidget(self._practice)
        return self._practice

    def _on_go(self) -> None:
        if self._current is not None:
            self.try_requested.emit(self._current.uid)

    def _on_closed(self) -> None:
        if self._practice is not None:
            self._practice.stop()

    def _on_feature_event(self, event: str, _value: object) -> None:
        # Only the counts: the feature being tried stays where it is.
        if event == "used" and self.isVisible():
            self._count(bool(self._search.text().strip()))

    # ── Keys ─────────────────────────────────────────────────────────

    def event(self, event) -> bool:
        if event is not None and event.type() == QEvent.Type.ShortcutOverride:
            pressed = QKeySequence(event.keyCombination())
            key = self._binding("toggle_fullscreen")
            if not key or QKeySequence(key) != pressed:
                # Undo and the rest act on the page behind, which is covered.
                event.accept()
                return True
        return super().event(event)

    def keyPressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if a0 is None:
            return
        key = a0.key()
        guide = self._binding("guide")
        if key == Qt.Key.Key_Escape or (guide and QKeySequence(guide) == QKeySequence(a0.keyCombination())):
            self.close_animated()
        elif key in (Qt.Key.Key_Up, Qt.Key.Key_Down) and self._rows:
            at = next((i for i, row in enumerate(self._rows) if row.isChecked()), 0)
            at += 1 if key == Qt.Key.Key_Down else -1
            if 0 <= at < len(self._rows):
                self._pick(self._rows[at].feature.uid)
        a0.accept()  # nothing goes on to the canvas this lies on

    # ── Looks ────────────────────────────────────────────────────────

    def preferred_card_height(self) -> int:
        return self.CARD_H

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(event)
        width = self.width() - 2 * self.PAD
        self._rail.setFixedWidth(_bound(width * 0.19, 150, 220))
        self._list.setFixedWidth(_bound(width * 0.25, 160, 290))

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        # Opaque, unlike other panels: the page showing through made the
        # texts hard to read.
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = QRectF(self.card_rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        paint_shadow(p, card, self.RADIUS, self._theme.dark)
        base = QPainterPath()
        corner = radius_for(self.RADIUS)
        base.addRoundedRect(card, corner, corner)
        p.fillPath(base, QColor(self._theme.card))
        paint_glass(p, card, self.RADIUS, None, self._theme.card_tint(*self.TINT_ALPHA), self._theme.dark)

    def _style_rows(self) -> None:
        t = self._theme
        for row in self._rows:
            row.set_colours(QColor(t.text), QColor(t.faint), QColor(t.accent))

    def set_theme(self, theme: Theme) -> None:
        super().set_theme(theme)
        self._theme = t = theme
        r = css_radius
        for button in self._nav_buttons.values():
            button.count_colour = QColor(t.faint)
        sans = f"font-family: {font_stack_css(SANS)};"
        chosen = QColor(t.accent)
        chosen.setAlpha(62)
        picked = css_color(chosen if t.dark else t.pill_fill)  # the pill is lost on a dark card
        self.setStyleSheet(f"""
            QWidget#guidePanel, QWidget#guideContent {{ background: transparent; }}
            QFrame#guideRail {{
                background: {css_color(t.row_fill)};
                border-right: 1px solid {css_color(t.chip_edge)};
                border-top-left-radius: {r(16)}px; border-bottom-left-radius: {r(16)}px;
            }}
            QFrame#guideList {{ border-right: 1px solid {css_color(t.chip_edge)}; }}
            QFrame#guideRule {{ background: {css_color(t.chip_edge)}; }}
            QLabel {{ color: {t.text}; background: transparent; {sans} font-size: 13px; }}
            QLabel#guideTitle {{ font-size: 19px; font-weight: 700; }}
            QLabel#guideHeading {{ font-size: 17px; font-weight: 600; }}
            QLabel#guideFeature {{ font-size: 26px; font-weight: 700; }}
            QLabel#guideBody {{ font-size: 15px; }}
            QLabel#guideSub {{ color: {t.muted}; }}
            QLabel#guideKey {{
                color: {t.muted}; background: {css_color(t.chip_fill)};
                border-radius: {r(7)}px; padding: 4px 9px;
            }}
            QPushButton {{ {sans} }}
            QPushButton#guideTry {{
                background: {t.accent}; color: #ffffff; border: none;
                border-radius: {r(18)}px; padding: 0 20px; font-size: 14px; font-weight: 600;
            }}
            QPushButton#guideNav {{
                text-align: left; padding: 0 10px; border: none;
                border-radius: {r(10)}px; background: transparent;
                color: {t.text}; font-size: 13px;
            }}
            QPushButton#guideRow {{
                border: none; border-radius: {r(10)}px; background: transparent;
            }}
            QPushButton#guideNav:hover, QPushButton#guideRow:hover {{
                background: {css_color(t.hover_fill)};
            }}
            QPushButton#guideNav:checked, QPushButton#guideRow:checked {{
                background: {picked};
            }}
            QPushButton#guideNav:checked {{ font-weight: 600; }}
            QLineEdit#guideSearch {{
                background: {t.field}; color: {t.text};
                border: 1px solid {css_color(t.chip_edge)};
                border-radius: {r(10)}px; padding: 0 10px; {sans} font-size: 13px;
                selection-background-color: {t.accent};
            }}
            QToolButton#guideClose {{
                background: transparent; border: none; color: {t.muted};
                font-size: 14px; border-radius: {r(14)}px;
            }}
            QToolButton#guideClose:hover {{ color: {t.text}; background: {css_color(t.hover_fill)}; }}
            QScrollArea {{ border: none; background: transparent; }}
        """)
        self._picture.set_theme(theme)
        if self._practice is not None:
            self._practice.set_theme(theme)
        self._style_rows()
        self.update()
