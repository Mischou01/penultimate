"""The AI Studio: a panel docked beside the canvas.

Beside rather than over: studying is reading the page and asking about it at
the same time, so the page stays in view. The panel sits on the side the
sidebar does not, painted as the same floating island, and is as wide as it
was last dragged.

What it holds, top to bottom: Ask and Cards; one line of the material that
will be sent (this page unless pinned, plus whatever was added); the
conversation; and the box to type in, with the model under it. The study
actions are a list on an empty conversation and a ✦ menu in the box after
that, so they take no room from an answer. Nothing leaves the machine until
something is sent, and the material chips say exactly what will go.

The panel knows nothing about scenes or pages. The window hands it
*sources*, which build their context items when a request is sent, and
listens for what it asks for: insert this, open that page, snip an area.
"""

from __future__ import annotations

import contextlib
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ...core.ai import client, providers, secrets, study
from ...core.ai.context import ContextItem, compose, fit, tag_items
from ...core.ai.providers import ModelInfo, Provider
from ...core.ai.task import ModelLister, StudioRequest
from ...core.glass_dialog import glass_confirm
from ...core.glass_menu import SHADOW_PAD, GlassMenu, add_glass_submenu, popup_below
from ...core.island import MARGIN, paint_island
from ...core.preferences import get_pref, set_pref
from ...core.sliding_pill import SlidingPill
from ...core.smooth_scroll import attach_smooth_scrolling
from ...core.theme import Theme
from ...io import study_decks as sd
from ..widgets import FlowLayout
from . import cards as cards_ui
from .markdown_view import AnswerView, plain_math
from .style import studio_sheet

MIN_W, MAX_W = 320, 640
# Filling the window, the conversation keeps to a column a reader can follow.
READ_W = 860
_QWIDGETSIZE_MAX = (1 << 24) - 1  # not exported by PySide6
_FRAME_MS = 33
_HISTORY_TURNS = 10


@dataclass
class Source:
    """One chip of material: what it is, and how to build it when sent."""

    kind: str
    label: str
    detail: str
    build: Callable[[], list[ContextItem]]
    auto: bool = False  # follows the open page
    uid: str = field(default_factory=lambda: f"{time.time_ns()}")


def _label(text: str, name: str, wrap: bool = True) -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(wrap)
    return label


def _button(text: str, name: str, tip: str = "") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if tip:
        button.setToolTip(tip)
    return button


def _popup_above(menu: GlassMenu, anchor: QWidget, gap: int = 7) -> None:
    """``popup_below``'s mirror, for anchors at the bottom of the panel."""
    corner = anchor.mapToGlobal(QPoint(0, -gap))
    menu.popup(corner + QPoint(-SHADOW_PAD, SHADOW_PAD - menu.sizeHint().height()))


class _Elided(QLabel):
    """One line that ends in an ellipsis rather than being cut off."""

    def __init__(self, text: str, name: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName(name)
        self._full = text

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt override)
        return QSize(self.fontMetrics().horizontalAdvance(self._full) + 2, super().sizeHint().height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt override)
        return QSize(min(48, self.sizeHint().width()), super().minimumSizeHint().height())

    def resizeEvent(self, e) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(e)
        self.setText(self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, self.width()))


def _drop(widget: QWidget | None) -> None:
    # Hidden now: out of a layout but not yet deleted, it would still paint.
    if widget is not None:
        widget.hide()
        widget.deleteLater()


def _clear(layout) -> None:
    while layout.count():
        _drop(layout.takeAt(0).widget())


def _price(model: ModelInfo) -> str:
    if model.price_in is None:
        return ""
    if model.price_in == 0 and model.price_out == 0:
        return "free"
    return f"${model.price_in:.2f} / ${model.price_out:.2f}"


class _Grip(QWidget):
    """The edge facing the canvas: drag it to make the panel wider."""

    dragged = Signal(int)
    released = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        self.setFixedWidth(12)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self._origin: QPoint | None = None
        self._rest = QColor(128, 128, 128, 90)
        self._lit = QColor(201, 100, 66)

    def set_colors(self, rest: QColor, lit: QColor) -> None:
        self._rest, self._lit = QColor(rest), QColor(lit)
        self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        # The same handle the split view's divider wears: the pane beside the
        # page is a second pane, and it says so.
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._lit if (self.underMouse() or self._origin is not None) else self._rest)
        handle = QRectF((self.width() - 4) / 2, (self.height() - 44) / 2, 4, 44)
        p.drawRoundedRect(handle, 2, 2)
        p.end()

    def enterEvent(self, e) -> None:  # noqa: N802 (Qt override)
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:  # noqa: N802 (Qt override)
        self.update()
        super().leaveEvent(e)

    def mousePressEvent(self, e) -> None:  # noqa: N802 (Qt override)
        self._origin = e.globalPosition().toPoint()
        self.update()

    def mouseMoveEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if self._origin is not None:
            self.dragged.emit(e.globalPosition().toPoint().x() - self._origin.x())

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802 (Qt override)
        self._origin = None
        self.update()
        self.released.emit()


class _Composer(QPlainTextEdit):
    """Enter sends, Shift+Enter breaks the line; grows to six lines."""

    submitted = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("studioInput")
        self.setTabChangesFocus(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().contentsChanged.connect(self._fit)
        self._fit()

    def _fit(self) -> None:
        lines = max(1, min(6, round(self.document().size().height())))
        self.setFixedHeight(lines * self.fontMetrics().lineSpacing() + 18)

    def keyPressEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            e.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self.submitted.emit()
            return
        super().keyPressEvent(e)


class _Chip(QFrame):
    removed = Signal(str)

    def __init__(self, source: Source, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("studioChip")
        self.setProperty("auto", source.auto)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(9, 4, 4, 4)
        layout.setSpacing(4)
        text = _Elided(f"{_GLYPHS.get(source.kind, '•')}  {source.label}", "studioChipText", self)
        layout.addWidget(text, 1)
        self.setToolTip(f"{source.label}\n{source.detail}" if source.detail else source.label)
        close = QToolButton(self)
        close.setObjectName("studioChipX")
        close.setText("✕")
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.setToolTip("Don't send this")
        close.clicked.connect(lambda: self.removed.emit(source.uid))
        layout.addWidget(close)


class _PastRow(QFrame):
    """A conversation in the list of earlier ones: click to carry on with it."""

    opened = Signal(object)
    starred = Signal(str, bool)
    deleted = Signal(str)

    def __init__(self, conversation: sd.Conversation, parent: QWidget, here: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName("studioPast")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._conversation = conversation
        line = QHBoxLayout(self)
        line.setContentsMargins(12, 8, 6, 8)
        line.setSpacing(4)
        text = QVBoxLayout()
        text.setSpacing(2)
        text.addWidget(_Elided(conversation.subject or "(no question)", "studioDeckTitle", self))
        facts = [_ago(conversation.updated), f"{conversation.turns} asked"]
        if not conversation.id:
            facts.insert(0, "open")
        if not here:
            facts.insert(0, conversation.title or "Another page")
        caption = _Elided("  ·  ".join(facts), "studioCaption", self)
        text.addWidget(caption)
        line.addLayout(text, 1)
        if conversation.id:
            star = _button("★" if conversation.starred else "☆", "studioIcon", "Keep it")
            star.setCheckable(True)
            star.setChecked(conversation.starred)

            def on_star(on: bool) -> None:
                star.setText("★" if on else "☆")
                self.starred.emit(conversation.id, on)

            star.toggled.connect(on_star)
            drop = _button("✕", "studioIcon", "Delete it")
            drop.clicked.connect(lambda: self.deleted.emit(conversation.id))
            for button in (star, drop):
                button.setFixedSize(28, 28)
                line.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.opened.emit(self._conversation)
        super().mouseReleaseEvent(e)


class _NavRow(QFrame):
    """A deck or a conversation in the full Studio's left column."""

    clicked = Signal()

    def __init__(self, title: str, caption: str, badge: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("studioNavRow")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        line = QHBoxLayout(self)
        line.setContentsMargins(10, 8, 10, 8)
        line.setSpacing(8)
        text = QVBoxLayout()
        text.setSpacing(1)
        text.addWidget(_Elided(title, "studioNavRowTitle", self))
        if caption:
            text.addWidget(_Elided(caption, "studioCaption", self))
        line.addLayout(text, 1)
        if badge:
            line.addWidget(_label(badge, "studioBadge", wrap=False), 0, Qt.AlignmentFlag.AlignVCenter)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)


class _MaterialCard(QFrame):
    """One thing that will be sent, in the full Studio's right column."""

    removed = Signal(str)

    def __init__(self, source: Source, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("studioMaterial")
        self.setProperty("auto", source.auto)
        line = QHBoxLayout(self)
        line.setContentsMargins(10, 10, 6, 10)
        line.setSpacing(10)
        tile = _label(_GLYPHS.get(source.kind, "•"), "studioTileGlyph", wrap=False)
        tile.setFixedSize(34, 34)
        tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        line.addWidget(tile, 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(1)
        text.addWidget(_Elided(source.label, "studioNavRowTitle", self))
        kind = {"page": "page", "pdf": "PDF", "selection": "selection", "snip": "snip",
                "section": "section", "file": "file"}.get(source.kind, source.kind)
        text.addWidget(_Elided(kind + (" · follows the page" if source.auto else ""), "studioCaption", self))
        line.addLayout(text, 1)
        close = QToolButton(self)
        close.setObjectName("studioChipX")
        close.setText("✕")
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.setToolTip("Don't send this")
        close.clicked.connect(lambda: self.removed.emit(source.uid))
        line.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
        self.setToolTip(f"{source.label}\n{source.detail}" if source.detail else source.label)


_GLYPHS = {"page": "▤", "pdf": "▣", "selection": "❝", "snip": "⬚", "section": "☰", "file": "⎘"}


def _ago(stamp: float) -> str:
    days = int((time.time() - stamp) // 86_400) if stamp else -1
    if days < 0:
        return ""
    return "today" if days == 0 else "yesterday" if days == 1 else f"{days} days ago"


class _Bubble(QFrame):
    """One turn of the conversation."""

    def __init__(self, role: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("studioUser" if role == "user" else "studioTurn")
        self.column = QVBoxLayout(self)
        margins = (14, 10, 14, 10) if role == "user" else (2, 2, 2, 2)
        self.column.setContentsMargins(*margins)
        self.column.setSpacing(10)


class StudioPanel(QWidget):
    closed = Signal()
    settings_requested = Signal()
    insert_requested = Signal(str)  # markdown to put on the page
    cite_requested = Signal(str, str, str)  # page uid, media uid, the words quoted
    open_page_requested = Signal(str)  # page uid
    add_requested = Signal(str)  # "selection" | "snip" | "section" | "pdf" | "file"
    tags_requested = Signal(list)  # key terms to tag the page with
    export_deck_requested = Signal(str, str)  # deck uid, "anki" | "page"
    width_changed = Signal(int)
    expand_requested = Signal(bool)  # fill the window / dock again

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("studioRoot")
        self._theme: Theme | None = None
        self._tint = QColor(245, 244, 238)
        self._dark = False
        self._on_right = True
        self._workspace = ""
        self._page_uid = ""
        self._page_title = ""
        self._pending_page: tuple[str, str] | None = None
        self._pending_source: Source | None = None
        self._connecting: Provider | None = None
        self._pinned = False
        self._expanded = False
        self._focused = False  # a review has the whole Studio to itself
        self._docked_before_review = False
        self._sources: list[Source] = []
        self._thread: list[dict] = []
        self._request: StudioRequest | None = None
        self._stream_text = ""
        self._stream_view: AnswerView | None = None
        self._stream_bubble: _Bubble | None = None
        self._stream_meta: dict = {}
        self._repairing = False
        self._width_at_press = 0
        self._lister = ModelLister(self)
        self._lister.listed.connect(self._on_models)
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(_FRAME_MS)
        self._render_timer.timeout.connect(self._paint_stream)
        self._load_provider()
        self._build()
        self.setFixedWidth(max(MIN_W, min(MAX_W, int(get_pref("studio_width")))))

    # ── Building ─────────────────────────────────────────────────────

    def _build(self) -> None:
        outer = QHBoxLayout(self)
        outer.setContentsMargins(MARGIN, MARGIN, MARGIN, MARGIN)
        outer.setSpacing(0)
        self._grip = _Grip(self)
        self._grip.dragged.connect(self._on_grip)
        self._grip.released.connect(self._on_grip_released)
        body = QWidget(self)
        body.setObjectName("studioBody")
        # Expanding, so that centred in a full window it still takes READ_W.
        body.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._body = body
        self._outer = outer
        self._nav = self._build_nav()
        self._aside = self._build_aside()
        outer.addWidget(self._grip)
        outer.addWidget(self._nav)
        outer.addWidget(body, 1)
        outer.addWidget(self._aside)
        self._apply_margins()
        column = QVBoxLayout(body)
        column.setContentsMargins(14, 12, 14, 14)
        column.setSpacing(12)
        self._header = QWidget(body)
        head = QVBoxLayout(self._header)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(12)
        head.addLayout(self._build_header())
        rule = QFrame(self._header)
        rule.setObjectName("studioDivider")
        rule.setFixedHeight(1)
        head.addWidget(rule)
        column.addWidget(self._header)
        self._stack = QStackedWidget(body)
        self._ask = self._build_ask()
        self._cards = cards_ui.CardsPage(self)
        self._cards.open_source.connect(self.open_page_requested)
        self._cards.counts_changed.connect(self._on_due)
        self._cards.export_requested.connect(self.export_deck_requested)
        self._cards.reviewing.connect(self._on_reviewing)
        self._picker = self._build_picker()
        self._setup = self._build_setup()
        self._past = self._build_past()
        for page in (self._ask, self._cards, self._picker, self._setup, self._past):
            self._stack.addWidget(page)
        column.addWidget(self._stack, 1)
        self._update_model_button()
        self._show_home()

    def _build_nav(self) -> QFrame:
        """The full Studio's left column: a fresh start, decks, past talks."""
        nav = QFrame(self)
        nav.setObjectName("studioNav")
        nav.setFixedWidth(256)
        column = QVBoxLayout(nav)
        column.setContentsMargins(14, 20, 14, 14)
        column.setSpacing(4)
        column.addWidget(_label("✦  Studio", "studioNavTitle", wrap=False))
        column.addSpacing(12)
        self._new_btn = _button("New conversation", "studioPrimary")
        self._new_btn.setMinimumHeight(40)
        self._new_btn.clicked.connect(self._new_conversation)
        column.addWidget(self._new_btn)
        column.addSpacing(14)
        column.addWidget(_label("Decks", "studioNavCaption", wrap=False))
        self._nav_decks = QVBoxLayout()
        self._nav_decks.setSpacing(2)
        column.addLayout(self._nav_decks)
        column.addSpacing(12)
        column.addWidget(_label("Conversations", "studioNavCaption", wrap=False))
        self._nav_talks = QVBoxLayout()
        self._nav_talks.setSpacing(2)
        column.addLayout(self._nav_talks)
        column.addStretch(1)
        nav.hide()
        return nav

    def _build_aside(self) -> QFrame:
        """The full Studio's right column: what goes with the next question."""
        aside = QFrame(self)
        aside.setObjectName("studioAside")
        aside.setFixedWidth(264)
        column = QVBoxLayout(aside)
        column.setContentsMargins(16, 24, 16, 14)
        column.setSpacing(8)
        column.addWidget(_label("Material", "studioNavCaption", wrap=False))
        self._aside_list = QVBoxLayout()
        self._aside_list.setSpacing(8)
        column.addLayout(self._aside_list)
        add = _button("＋  Add a page, a PDF or a snip", "studioAdd")
        add.setMinimumHeight(36)
        add.clicked.connect(lambda: self._add_menu(add))
        column.addWidget(add)
        column.addSpacing(4)
        column.addWidget(_label("Only this is sent, and only when you ask.", "studioHint"))
        column.addStretch(1)
        aside.hide()
        return aside

    def _new_conversation(self) -> None:
        if self._request is None and self._thread:
            self._clear_thread()
        self.show_tab("ask")
        self._input.setFocus()

    def _refresh_nav(self) -> None:
        if not self._expanded:
            return
        _clear(self._nav_decks)
        _clear(self._nav_talks)
        decks = sd.list_decks(self._workspace) if self._workspace else []
        now = time.time()
        for deck in decks[:6]:
            due = sd.due_count(deck, now)
            count = len(deck.cards)
            row = _NavRow(
                deck.title,
                f"{count} card" + ("" if count == 1 else "s"),
                f"{due} due" if due else "",
                self._nav,
            )
            row.clicked.connect(lambda d=deck.uid, n=due: self._open_deck(d, n))
            self._nav_decks.addWidget(row)
        if not decks:
            self._nav_decks.addWidget(_label("Flashcards you keep land here.", "studioHint"))
        talks = sd.list_conversations(self._workspace) if self._workspace else []
        for talk in talks[:8]:
            row = _NavRow(talk.subject or "(no question)", talk.title or "", "", self._nav)
            row.clicked.connect(lambda t=talk: self._open_past(t))
            self._nav_talks.addWidget(row)
        if not talks:
            self._nav_talks.addWidget(_label("Nothing asked yet.", "studioHint"))
        self._new_btn.setEnabled(bool(self._thread) and self._request is None)

    def _on_reviewing(self, active: bool) -> None:
        """A review has the Studio to itself — the window, if it was docked —
        and gives it back as it was found."""
        if active == self._focused:
            return
        self._focused = active
        self._header.setVisible(not active)
        if active:
            self._docked_before_review = not self._expanded
            if self._docked_before_review:
                self.expand_requested.emit(True)
        elif self._docked_before_review and self._expanded:
            self.expand_requested.emit(False)
        self._fit_columns()
        if not active:
            self._refresh_nav()

    def _open_deck(self, deck_uid: str, due: int) -> None:
        self.show_tab("cards")
        if due:
            self._cards.start_review(deck_uid)

    def _build_header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(6)
        self._title = _label("✦  Studio", "studioTitle", wrap=False)
        row.addWidget(self._title)
        row.addSpacing(4)
        row.addWidget(self._build_tabs())
        row.addStretch(1)
        self._expand_btn = _button("⤢", "studioIcon", "Fill the window (Ctrl+Shift+J)")
        self._expand_btn.clicked.connect(lambda: self.expand_requested.emit(not self._expanded))
        more = _button("⋯", "studioIcon", "More")
        more.clicked.connect(lambda: self._more_menu(more))
        close = _button("✕", "studioIcon", "Close the Studio (Ctrl+J)")
        close.clicked.connect(self.closed)
        for button in (self._expand_btn, more, close):
            button.setFixedSize(32, 32)
            row.addWidget(button)
        return row

    def _build_tabs(self) -> QWidget:
        segment = QFrame(self)
        segment.setObjectName("studioSegment")
        row = QHBoxLayout(segment)
        row.setContentsMargins(3, 3, 3, 3)
        row.setSpacing(0)
        self._tabs = QButtonGroup(self)
        self._tab_ask = _button("Ask", "studioTab")
        self._tab_cards = _button("Cards", "studioTab")
        for index, button in enumerate((self._tab_ask, self._tab_cards)):
            button.setCheckable(True)
            button.setMinimumWidth(62)
            self._tabs.addButton(button, index)
            row.addWidget(button)
        self._tab_ask.setChecked(True)
        self._tab_pill = SlidingPill(segment, self._checked_tab_rect, radius=10)
        self._tabs.idClicked.connect(self._on_tab)
        return segment

    def _checked_tab_rect(self) -> QRect | None:
        button = self._tabs.checkedButton()
        return button.geometry() if button is not None else None

    def _build_ask(self) -> QWidget:
        page = QWidget(self)
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)

        self._scroll = QScrollArea(page)
        self._scroll.setObjectName("studioScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        attach_smooth_scrolling(self._scroll)
        body = QWidget(self._scroll)
        body.setObjectName("studioScrollBody")
        # Never wider than the view: one wide turn would otherwise widen them
        # all, clipping cards and pushing the right-aligned questions off it.
        body.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._transcript = QVBoxLayout(body)
        self._transcript.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self._transcript.setContentsMargins(0, 2, 6, 2)
        self._transcript.setSpacing(12)
        self._transcript.addStretch(1)
        self._scroll.setWidget(body)
        self._scroll.verticalScrollBar().rangeChanged.connect(self._stick_to_bottom)
        column.addWidget(self._scroll, 1)

        self._status = _label("", "studioStatus")
        self._status.hide()
        column.addWidget(self._status)

        # What will be sent, on one line: the first source, the rest behind +N.
        material = QHBoxLayout()
        material.setSpacing(5)
        self._chip_slot = QHBoxLayout()
        self._chip_slot.setSpacing(0)
        material.addLayout(self._chip_slot, 1)
        self._more_sources = _button("", "studioMini", "The rest of what will be sent")
        self._more_sources.clicked.connect(lambda: self._sources_menu(self._more_sources))
        add = _button("＋", "studioAdd", "Add a selection, an area, a whole PDF, a section or a file")
        add.clicked.connect(lambda: self._add_menu(add))
        self._pin_btn = _button("Pin", "studioMini", "Keep this material when you change page")
        self._pin_btn.setCheckable(True)
        self._pin_btn.toggled.connect(self._on_pin)
        for w in (self._more_sources, add, self._pin_btn):
            material.addWidget(w)

        self._material_row = QWidget(page)
        self._material_row.setLayout(material)
        material.setContentsMargins(0, 0, 0, 0)
        column.addWidget(self._material_row)

        composer = QFrame(page)
        composer.setObjectName("studioComposer")
        stack = QVBoxLayout(composer)
        stack.setContentsMargins(6, 6, 7, 6)
        stack.setSpacing(0)
        row = QHBoxLayout()
        row.setSpacing(4)
        self._actions_btn = _button("✦", "studioIcon", "Summarize, explain, flashcards, quiz…")
        self._actions_btn.clicked.connect(lambda: self._actions_menu(self._actions_btn))
        self._input = _Composer(composer)
        self._input.setPlaceholderText("Ask about the material…")
        self._input.submitted.connect(self._on_submit)
        self._send_btn = _button("↑", "studioSend", "Send (Enter)")
        self._send_btn.setFixedSize(32, 32)
        self._send_btn.clicked.connect(self._on_send_clicked)
        row.addWidget(self._actions_btn, 0, Qt.AlignmentFlag.AlignBottom)
        row.addWidget(self._input, 1)
        row.addWidget(self._send_btn, 0, Qt.AlignmentFlag.AlignBottom)
        stack.addLayout(row)
        column.addWidget(composer)
        foot = QHBoxLayout()
        foot.setContentsMargins(4, 0, 0, 0)
        foot.setSpacing(0)
        self._model_btn = _button("Choose a model", "studioModelLink", "The model answering — click to change")
        self._model_btn.clicked.connect(self._open_picker)
        foot.addWidget(self._model_btn)
        foot.addWidget(_label("  ·  only sent when you ask", "studioStatus", wrap=False))
        foot.addStretch(1)
        column.addLayout(foot)
        return page

    def _actions_menu(self, anchor: QWidget) -> None:
        menu = GlassMenu(self)
        for action in study.ACTIONS:
            if action.options:
                self._fill_options(add_glass_submenu(menu, action.label), action)
            else:
                item = menu.addAction(action.label)
                item.triggered.connect(lambda _=False, a=action.id: self.run_action(a))
        _popup_above(menu, anchor)

    def _action_row(self, action: study.Action) -> QWidget:
        row = QFrame(self)
        row.setObjectName("studioActionRow")
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(0)
        main = _button(action.label, "studioActionMain")
        main.clicked.connect(lambda: self.run_action(action.id))
        line.addWidget(main, 1)
        if action.options:
            options = _button("", "studioActionOpt", "Options")

            # Only the first option shows; the rest are one click away.
            key, values = next(iter(action.options.items()))

            def show_choice() -> None:
                text = dict(values).get(self._options(action.id).get(key), "")
                options.setText(options.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, 110) + "  ▾")

            def open_menu() -> None:
                menu = GlassMenu(self)
                self._fill_options(menu, action, run=False)
                # A tick later: QMenu.triggered can fire before the item saves the choice.
                menu.triggered.connect(lambda _a: QTimer.singleShot(0, show_choice))
                popup_below(menu, options)

            show_choice()
            options.clicked.connect(open_menu)
            line.addWidget(options)
        return row

    def _fill_options(self, menu: GlassMenu, action: study.Action, run: bool = True) -> None:
        """With *run*, picking an option runs the action with it."""
        chosen = self._options(action.id)
        for index, (key, values) in enumerate(action.options.items()):
            if len(action.options) > 1:
                if index:
                    menu.addSeparator()
                header = menu.addAction(key.upper())
                header.setEnabled(False)
            for value, label in values:
                item = menu.addAction(label)
                item.setCheckable(True)
                item.setChecked(chosen.get(key) == value)
                item.triggered.connect(
                    lambda _=False, k=key, v=value, a=action.id: self._set_option(a, k, v, run)
                )

    # Options are remembered per action: "summarize:style=cornell;flashcards:count=10,kind=cloze"
    def _all_options(self) -> dict[str, dict[str, str]]:
        out: dict[str, dict[str, str]] = {}
        for chunk in str(get_pref("studio_action_options")).split(";"):
            name, _, rest = chunk.partition(":")
            if name in study.ACTIONS_BY_ID:
                out[name] = dict(p.split("=", 1) for p in rest.split(",") if "=" in p)
        return out

    def _options(self, action_id: str) -> dict[str, str]:
        return {**study.defaults(action_id), **self._all_options().get(action_id, {})}

    def _set_option(self, action_id: str, key: str, value: str, run: bool = False) -> None:
        every = self._all_options()
        every.setdefault(action_id, {})[key] = value
        set_pref(
            "studio_action_options",
            ";".join(f"{a}:" + ",".join(f"{k}={v}" for k, v in o.items()) for a, o in every.items()),
        )
        if run:
            self.run_action(action_id)

    def _build_picker(self) -> QWidget:
        page = QWidget(self)
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        top = QHBoxLayout()
        back = _button("‹ Back", "studioGhost")
        back.clicked.connect(self._show_home)
        top.addWidget(back)
        top.addStretch(1)
        refresh = _button("Refresh", "studioGhost", "Ask the provider for its models again")
        refresh.clicked.connect(lambda: self._fetch_models(force=True))
        top.addWidget(refresh)
        column.addLayout(top)
        self._provider_row = QWidget(page)
        self._provider_row.setObjectName("studioFlow")
        self._provider_flow = FlowLayout(self._provider_row, spacing=5)
        column.addWidget(self._provider_row)
        self._search = QLineEdit(page)
        self._search.setObjectName("studioSearch")
        self._search.setPlaceholderText("Search models…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._filter_models)
        self._search.returnPressed.connect(self._pick_current)
        column.addWidget(self._search)
        self._model_list = QListWidget(page)
        self._model_list.setObjectName("studioList")
        self._model_list.itemActivated.connect(self._pick_model)
        self._model_list.itemClicked.connect(self._pick_model)
        column.addWidget(self._model_list, 1)
        self._picker_status = _label("", "studioCaption")
        column.addWidget(self._picker_status)
        return page

    def _build_past(self) -> QWidget:
        page = QWidget(self)
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        top = QHBoxLayout()
        back = _button("‹ Back", "studioGhost")
        back.clicked.connect(self._show_home)
        top.addWidget(back)
        top.addStretch(1)
        column.addLayout(top)
        column.addWidget(
            _label(
                "Conversations you started over are kept for 30 days — star one to keep it.",
                "studioHint",
            )
        )
        area = QScrollArea(page)
        area.setObjectName("studioScroll")
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        attach_smooth_scrolling(area)
        body = QWidget(area)
        body.setObjectName("studioScrollBody")
        body.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._past_column = QVBoxLayout(body)
        self._past_column.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self._past_column.setContentsMargins(0, 0, 4, 0)
        self._past_column.setSpacing(6)
        area.setWidget(body)
        column.addWidget(area, 1)
        return page

    def _show_past(self) -> None:
        self._save_thread()
        _clear(self._past_column)
        found = sd.list_conversations(self._workspace) if self._workspace else []
        here = [c for c in found if c.page == self._page_uid and c.id]
        elsewhere = [c for c in found if c.page != self._page_uid]
        for heading, group in (("THIS PAGE", here), ("OTHER PAGES", elsewhere)):
            if group:
                self._past_column.addWidget(_label(heading, "studioCaption"))
            for conversation in group:
                row = _PastRow(conversation, self, here=group is here)
                row.opened.connect(self._open_past)
                row.starred.connect(lambda id_, on: sd.star_conversation(self._workspace, id_, on))
                row.deleted.connect(self._delete_past)
                self._past_column.addWidget(row)
        if not (here or elsewhere):
            self._past_column.addWidget(_label("Nothing here yet.", "studioHint"))
        self._past_column.addStretch(1)
        self._stack.setCurrentWidget(self._past)

    def _open_past(self, conversation: sd.Conversation) -> None:
        if self._request is not None:
            return
        page = conversation.page
        if conversation.id:
            self._save_thread()
            page = sd.restore_conversation(self._workspace, conversation.id)
            if page == self._page_uid:
                self._thread = sd.load_thread(self._workspace, page)
                self._render_thread()
        if page and page != self._page_uid:
            self.open_page_requested.emit(page)
        self.show_tab("ask")

    def _delete_past(self, id_: str) -> None:
        sd.delete_conversation(self._workspace, id_)
        self._show_past()

    def _build_setup(self) -> QWidget:
        area = QScrollArea(self)
        area.setObjectName("studioScroll")
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget(area)
        page.setObjectName("studioScrollBody")
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 4, 0)
        column.setSpacing(10)
        column.addWidget(_label("Connect a model", "studioHeading"))
        column.addWidget(
            _label(
                "The Studio works with any provider that has an API. Your notes are "
                "only sent when you ask something, to the provider you pick here.",
                "studioHint",
            )
        )
        tiles = QWidget(page)
        tiles.setObjectName("studioFlow")
        self._tiles = FlowLayout(tiles, spacing=6)
        column.addWidget(tiles)
        self._key_form = QFrame(page)
        self._key_form.setObjectName("studioCard")
        form = QVBoxLayout(self._key_form)
        form.setContentsMargins(12, 10, 12, 12)
        form.setSpacing(8)
        self._key_title = _label("", "studioDeckTitle")
        self._key_hint = _label("", "studioHint")
        self._key_hint.setOpenExternalLinks(True)
        self._key_hint.setTextFormat(Qt.TextFormat.RichText)
        self._key_field = QLineEdit(self._key_form)
        self._key_field.setObjectName("studioSearch")
        self._key_field.setEchoMode(QLineEdit.EchoMode.Password)
        self._url_field = QLineEdit(self._key_form)
        self._url_field.setObjectName("studioSearch")
        self._url_field.setPlaceholderText("https://…/v1")
        self._connect_btn = _button("Connect", "studioPrimary")
        self._connect_btn.clicked.connect(self._connect_provider)
        self._key_status = _label("", "studioCaption")
        self._key_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        for w in (self._key_title, self._key_hint, self._url_field, self._key_field, self._connect_btn, self._key_status):
            form.addWidget(w)
        self._key_form.hide()
        column.addWidget(self._key_form)
        column.addStretch(1)
        area.setWidget(page)
        self._setup_provider: Provider | None = None
        return area

    # ── Appearance ───────────────────────────────────────────────────

    def set_theme(self, theme: Theme) -> None:
        if self._theme == theme:
            return
        self._theme = theme
        self._tint = QColor(theme.toolbar)
        self._dark = theme.dark
        self.setStyleSheet(studio_sheet(theme))
        self._tab_pill.set_colors(QColor(theme.accent_fill), QColor(theme.accent))
        self._grip.set_colors(QColor(theme.control_border), QColor(theme.accent))
        cards_ui.set_ink(QColor(theme.text), QColor(theme.accent))
        for view in self.findChildren(AnswerView):
            view.set_ink(QColor(theme.text), QColor(theme.accent))
        self.update()

    def set_side(self, on_right: bool) -> None:
        """The grip goes on the edge facing the canvas."""
        self._on_right = on_right
        self._outer.removeWidget(self._grip)
        self._outer.insertWidget(0 if on_right else self._outer.count(), self._grip)
        self._apply_margins()

    def _apply_margins(self) -> None:
        """The handle stands in the gap between the page and the card, so the
        card's margin on that side is the handle."""
        left = right = MARGIN
        if not self._grip.isHidden():
            if self._on_right:
                left = 0
            else:
                right = 0
        self._outer.setContentsMargins(left, MARGIN, right, MARGIN)

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        rect = QRectF(self.rect()).adjusted(MARGIN + 0.5, MARGIN + 0.5, -MARGIN - 0.5, -MARGIN - 0.5)
        if not self._grip.isHidden():
            grip = self._grip.geometry()
            if self._on_right:
                rect.setLeft(grip.right() + 1.5)
            else:
                rect.setRight(grip.left() - 1.5)
        paint_island(p, rect, self._tint, self._dark)
        p.end()

    def set_expanded(self, expanded: bool) -> None:
        """Fill the window (the host hides the canvas) or dock at the dragged width."""
        if not expanded and self._focused:
            # Leaving the full window ends the review it was holding.
            self._docked_before_review = False
            self._cards.end_review()
        self._expanded = expanded
        self._grip.setVisible(not expanded)
        self._apply_margins()
        self._body.setMaximumWidth(READ_W if expanded else _QWIDGETSIZE_MAX)
        self._outer.setAlignment(
            self._body, Qt.AlignmentFlag.AlignHCenter if expanded else Qt.AlignmentFlag(0)
        )
        if expanded:
            self.setMinimumWidth(MIN_W)
            self.setMaximumWidth(_QWIDGETSIZE_MAX)
        else:
            self.setFixedWidth(max(MIN_W, min(MAX_W, int(get_pref("studio_width")))))
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding if expanded else QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Preferred,
        )
        self._fit_columns()
        self._title.setVisible(not expanded)
        self._refresh_nav()
        if not self._thread:
            self._render_thread()
        self._expand_btn.setText("⤡" if expanded else "⤢")
        self._expand_btn.setToolTip(
            "Back beside the page (Esc)" if expanded else "Fill the window (Ctrl+Shift+J)"
        )
        self._render_chips()
        if self._stack.currentWidget() is self._ask:
            self._input.setFocus()

    def is_expanded(self) -> bool:
        return self._expanded

    def resizeEvent(self, e) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(e)
        # At the narrowest the tabs need the room more than the name does.
        self._title.setText("✦  Studio" if self.width() >= 360 else "✦")
        self._fit_columns()

    def _fit_columns(self) -> None:
        """The side columns come in as the window has room for them, the
        material first to go — the composer's chips still show it."""
        expanded = self._expanded and not self._focused
        self._nav.setVisible(expanded and self.width() >= 900)
        self._aside.setVisible(expanded and self.width() >= 1260)
        self._material_row.setVisible(self._aside.isHidden())
        self._render_chips()

    def keyPressEvent(self, e) -> None:  # noqa: N802 (Qt override)
        if e.key() == Qt.Key.Key_Escape and self._expanded:
            self.expand_requested.emit(False)
            return
        super().keyPressEvent(e)

    def _on_grip(self, dx: int) -> None:
        if not self._width_at_press:
            self._width_at_press = self.width()
        width = self._width_at_press + (-dx if self._on_right else dx)
        self.setFixedWidth(max(MIN_W, min(MAX_W, width)))

    def _on_grip_released(self) -> None:
        self._width_at_press = 0
        set_pref("studio_width", self.width())
        self.width_changed.emit(self.width())

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt override)
        return QSize(self.width(), 600)

    # ── Host API ─────────────────────────────────────────────────────

    def set_workspace(self, workspace: str) -> None:
        if workspace == self._workspace:
            return
        self._save_thread()
        self._workspace = workspace or ""
        self._page_uid = ""
        self._cards.set_workspace(self._workspace)
        self._thread = []
        self._render_thread()

    def set_page(self, page_uid: str, title: str, source: Source | None) -> None:
        """The open page changed. Its conversation comes back with it."""
        if self._request is not None:
            self._pending_page = (page_uid, title)
            self._pending_source = source
            return
        if page_uid != self._page_uid:
            self._save_thread()
            self._page_uid, self._page_title = page_uid, title
            self._thread = sd.load_thread(self._workspace, page_uid) if self._workspace else []
            self._render_thread()
        self._page_title = title
        if not self._pinned:
            self._sources = [s for s in self._sources if not s.auto]
            if source is not None:
                source.auto = True
                self._sources.insert(0, source)
            self._render_chips()

    def add_source(self, source: Source) -> None:
        # A selection is what the question is about; it leads the chips.
        if source.kind == "selection":
            self._sources.insert(0, source)
        else:
            self._sources.append(source)
        self._render_chips()
        self.show_tab("ask")

    def focus_input(self, placeholder: str = "") -> None:
        self.show_tab("ask")
        self._input.setPlaceholderText(placeholder or "Ask about the material…")
        self._input.setFocus()

    def clear_selection_sources(self) -> None:
        """Drop earlier selections, so a new Ask is about this one only."""
        self._sources = [s for s in self._sources if s.kind != "selection"]
        self._render_chips()

    def show_tab(self, which: str) -> None:
        if not self._provider_ready() and which == "ask":
            self._show_setup()
            return
        button = self._tab_cards if which == "cards" else self._tab_ask
        button.setChecked(True)
        self._on_tab(1 if which == "cards" else 0)

    def review_due(self) -> None:
        self.show_tab("cards")
        self._cards.review_first_due()

    def refresh_decks(self) -> None:
        self._cards.refresh()

    def is_busy(self) -> bool:
        return self._request is not None

    def shutdown(self) -> None:
        if self._request is not None:
            self._request.cancel()
        self._save_thread()

    # ── Tabs and pages ───────────────────────────────────────────────

    def _on_tab(self, index: int) -> None:
        self._stack.setCurrentWidget(self._cards if index == 1 else self._ask)
        if index == 1:
            self._cards.refresh()
        self._tab_pill.sync()

    def _show_home(self) -> None:
        if not self._provider_ready():
            self._show_setup()
            return
        self._stack.setCurrentWidget(self._cards if self._tab_cards.isChecked() else self._ask)

    def _on_due(self, count: int) -> None:
        self._tab_cards.setText(f"Cards  ·  {count}" if count else "Cards")
        self._tab_pill.sync(animate=False)

    def _on_pin(self, pinned: bool) -> None:
        self._pinned = pinned
        self._pin_btn.setText("Pinned" if pinned else "Pin")

    def _more_menu(self, anchor: QWidget) -> None:
        menu = GlassMenu(self)
        new = menu.addAction("New conversation")
        new.setEnabled(bool(self._thread) and self._request is None)
        new.triggered.connect(self._clear_thread)
        copy = menu.addAction("Copy conversation")
        copy.setEnabled(bool(self._thread))
        copy.triggered.connect(self._copy_thread)
        page = menu.addAction("Write conversation to a page")
        page.setEnabled(bool(self._thread))
        page.triggered.connect(lambda: self.insert_requested.emit(self._thread_markdown()))
        past = menu.addAction("Earlier conversations…")
        past.setEnabled(bool(self._workspace))
        past.triggered.connect(self._show_past)
        menu.addSeparator()
        settings = menu.addAction("AI settings…")
        settings.triggered.connect(self.settings_requested)
        popup_below(menu, anchor)

    # ── Material ─────────────────────────────────────────────────────

    def _render_chips(self) -> None:
        _clear(self._aside_list)
        if not self._aside.isHidden():
            for source in self._sources:
                card = _MaterialCard(source, self._aside)
                card.removed.connect(self._remove_source)
                self._aside_list.addWidget(card)
            if not self._sources:
                self._aside_list.addWidget(_label("Nothing attached yet.", "studioHint"))
        _clear(self._chip_slot)
        # Docked, one chip and the rest behind +N; filling the window, a few.
        shown = self._sources[: 4 if self._expanded else 1]
        for source in shown:
            chip = _Chip(source, self)
            chip.removed.connect(self._remove_source)
            self._chip_slot.addWidget(chip)
            self._chip_slot.addSpacing(5)
        if not shown:
            self._chip_slot.addWidget(_label("Nothing attached", "studioHint", wrap=False))
        self._chip_slot.addStretch(1)
        extra = len(self._sources) - len(shown)
        self._more_sources.setVisible(extra > 0)
        self._more_sources.setText(f"+{extra}")

    def _sources_menu(self, anchor: QWidget) -> None:
        menu = GlassMenu(self)
        head = menu.addAction("SENT WITH YOUR QUESTION — CLICK ONE TO REMOVE IT")
        head.setEnabled(False)
        for source in self._sources:
            label = source.label if len(source.label) <= 48 else source.label[:47] + "…"
            item = menu.addAction(f"✕   {label}")
            item.triggered.connect(lambda _=False, u=source.uid: self._remove_source(u))
        popup_below(menu, anchor)

    def _remove_source(self, uid: str) -> None:
        self._sources = [s for s in self._sources if s.uid != uid]
        self._render_chips()

    def _add_menu(self, anchor: QWidget) -> None:
        menu = GlassMenu(self)
        for kind, label in (
            ("page", "This page"),
            ("selection", "What's selected on the canvas"),
            ("snip", "Snip an area…"),
            ("pdf", "Every page of this PDF"),
            ("section", "Every page in this section"),
            ("file", "A file…"),
        ):
            action = menu.addAction(label)
            action.triggered.connect(lambda _=False, k=kind: self.add_requested.emit(k))
        popup_below(menu, anchor)

    def _gather(self) -> list[ContextItem]:
        items: list[ContextItem] = []
        for source in self._sources:
            try:
                items.extend(source.build())
            except Exception as exc:  # a broken source must not block the rest
                items.append(ContextItem("page", source.label, f"(could not be read: {exc})"))
        items = [i for i in items if i.text.strip() or i.images]
        tag_items(items)
        return items

    # ── Sending ──────────────────────────────────────────────────────

    def run_action(
        self, action_id: str, extra: list[ContextItem] | None = None, *, only: bool = False
    ) -> None:
        """Run a study action. With *only*, *extra* is the whole material."""
        action = study.ACTIONS_BY_ID[action_id]
        options = self._options(action_id)
        detail = [label for key, values in action.options.items() for value, label in values if options.get(key) == value]
        display = action.label + (f"  ·  {', '.join(detail)}" if detail else "")
        self._send(
            study.instruction(action_id, options), display, action_id=action_id, extra=extra, only=only
        )

    def _on_send_clicked(self) -> None:
        if self._request is not None:
            self._stop()
        else:
            self._on_submit()

    def _on_submit(self) -> None:
        text = self._input.toPlainText().strip()
        if not text or self._request is not None:
            return
        self._input.clear()
        self._send(text, text)

    def _send(
        self,
        prompt: str,
        display: str,
        *,
        action_id: str = "",
        extra: list[ContextItem] | None = None,
        only: bool = False,
    ) -> None:
        if self._request is not None:
            return
        if not self._provider_ready():
            self._show_setup()
            return
        self.show_tab("ask")
        items = list(extra or []) if only and extra else self._gather() + list(extra or [])
        messages, sources, note, labels = self.prepare(items, prompt, self._history())
        self._thread.append(
            {
                "role": "user",
                "text": display,
                "prompt": prompt,
                "material": labels,
                "action": action_id,
                "at": time.time(),
            }
        )
        self._add_bubble(self._thread[-1])
        self._begin_stream(messages, action_id, sources, note)

    def prepare(
        self, items: list[ContextItem], prompt: str, history: list[client.Message]
    ) -> tuple[list, dict, str, list[str]]:
        """The messages for *prompt* over *items*, fitted to the model:
        (messages, {tag: [page, media, label]}, a note on what was cut, labels).
        Shared with the quick ask beside a selection."""
        items = list(items)
        tag_items(items)
        info = self._lister.info(self._provider.id, self._model)
        vision = info.vision if info is not None and info.vision is not None else providers.model_vision_guess(self._model)
        budget = int(info.context * 0.7) if info and info.context else (6000 if self._provider.local else 100_000)
        items, note = fit(items, budget)
        if not vision and any(i.images for i in items):
            note = (note + " " if note else "") + "This model can't see images — screenshots were left out."
        messages = compose(
            items,
            prompt,
            system=study.system_prompt(str(get_pref("ai_answer_language"))),
            history=history,
            vision=vision,
        )
        sources = {i.tag: [i.page_uid, i.media_uid, i.label] for i in items}
        return messages, sources, note, [i.label for i in items]

    def ready(self) -> bool:
        """A model is connected and chosen."""
        return self._provider_ready()

    def new_request(self, messages: list, parent: QWidget) -> StudioRequest:
        return StudioRequest(self._provider, self._model, messages, max_tokens=4096, parent=parent)

    def model_name(self) -> str:
        return self._model

    def adopt(self, entries: list[dict]) -> None:
        """Take turns asked elsewhere (beside a selection) into this page's
        conversation, so the Studio carries on from them."""
        if self._request is not None:
            return
        self._thread.extend(entries)
        self._render_thread()
        self._save_thread()
        QTimer.singleShot(0, self._refresh_nav)

    def _history(self) -> list[client.Message]:
        turns = [m for m in self._thread if m.get("role") in ("user", "assistant") and not m.get("error")]
        out = []
        for m in turns[-_HISTORY_TURNS:]:
            text = m.get("prompt") or m.get("text") or ""
            if m.get("role") == "assistant" and m.get("kind") in ("cards", "quiz"):
                text = "(structured study material was produced)"
            out.append(client.Message(m["role"], text))
        return out

    def _begin_stream(self, messages, action_id: str, sources: dict, note: str) -> None:
        self._stream_text = ""
        self._stream_meta = {"action": action_id, "sources": sources, "messages": messages}
        bubble = _Bubble("assistant", self)
        view = self._answer_view(sources)
        bubble.column.addWidget(view)
        self._insert_widget(bubble)
        self._stream_bubble, self._stream_view = bubble, view
        self._set_status(("Sending…  " + note).strip() if note else "Sending…")
        max_tokens = 8192 if action_id in ("flashcards", "quiz") else 4096
        request = StudioRequest(self._provider, self._model, messages, max_tokens=max_tokens, parent=self)
        request.delta.connect(self._on_delta)
        request.thinking.connect(lambda: self._set_status("Thinking…"))
        request.usage.connect(self._on_usage)
        request.done.connect(self._on_done)
        request.failed.connect(self._on_failed)
        self._request = request
        self._usage = (0, 0)
        self._note = note
        self._send_btn.setText("■")
        self._send_btn.setToolTip("Stop")
        request.start()

    def _on_delta(self, text: str) -> None:
        if self._request is None:
            return
        if not self._stream_text:
            self._set_status("Writing…")
        self._stream_text += text
        if not self._render_timer.isActive():
            self._render_timer.start()

    def _paint_stream(self) -> None:
        if self._stream_view is None:
            return
        structured = self._stream_meta.get("action") in ("flashcards", "quiz")
        if structured:
            count = self._stream_text.count('"front"') or self._stream_text.count('"question"')
            self._stream_view.set_markdown(f"_Writing… {count} so far_")
        else:
            self._stream_view.set_markdown(self._stream_text)

    def _on_usage(self, tokens_in: int, tokens_out: int) -> None:
        self._usage = (tokens_in, tokens_out)

    def _stop(self) -> None:
        if self._request is None:
            return
        self._request.cancel()
        self._finish(stopped=True)

    def _on_failed(self, message: str) -> None:
        self._request = None
        self._reset_send()
        if self._stream_bubble is not None:
            _drop(self._stream_bubble)
        self._stream_bubble = self._stream_view = None
        entry = {"role": "assistant", "text": message, "error": True, "at": time.time()}
        self._thread.append(entry)
        self._add_bubble(entry)
        self._set_status("")
        self._save_thread()
        self._apply_pending_page()

    def _on_done(self) -> None:
        self._finish(stopped=False)

    def _finish(self, *, stopped: bool) -> None:
        QTimer.singleShot(0, self._refresh_nav)
        self._render_timer.stop()
        request, self._request = self._request, None
        if request is not None:
            request.deleteLater()
        self._reset_send()
        text = self._stream_text
        meta = self._stream_meta
        action = meta.get("action", "")
        if not stopped and action in ("flashcards", "quiz") and self._structured(action, text, meta):
            return
        entry = {
            "role": "assistant",
            "text": text + ("\n\n_(stopped)_" if stopped else ""),
            "sources": meta.get("sources", {}),
            "action": action,
            "model": self._model,
            "at": time.time(),
        }
        self._thread.append(entry)
        if self._stream_bubble is not None:
            self._stream_view.set_markdown(entry["text"] or "_(no answer)_")
            self._add_answer_actions(self._stream_bubble, entry)
        self._stream_bubble = self._stream_view = None
        self._set_status(self._usage_line())
        self._save_thread()
        self._apply_pending_page()

    def _structured(self, action: str, text: str, meta: dict) -> bool:
        """Show cards or a quiz. False when the reply cannot be read."""
        parsed = study.parse_cards(text) if action == "flashcards" else study.parse_quiz(text)
        if not parsed:
            if not self._repairing:
                # One repair request, with the unreadable reply in front of it.
                self._repairing = True
                messages = [*meta["messages"], client.Message("assistant", text), client.Message("user", study.REPAIR)]
                if self._stream_bubble is not None:
                    _drop(self._stream_bubble)
                self._begin_stream(messages, action, meta["sources"], "Tidying the answer…")
                return True
            self._repairing = False
            return False
        self._repairing = False
        kind = "cards" if action == "flashcards" else "quiz"
        entry = {
            "role": "assistant",
            "text": "",
            "kind": kind,
            "data": parsed,
            "card_kind": self._options("flashcards").get("kind", "basic"),
            "sources": meta.get("sources", {}),
            "at": time.time(),
        }
        self._thread.append(entry)
        if self._stream_bubble is not None:
            _drop(self._stream_bubble)
        self._stream_bubble = self._stream_view = None
        self._add_bubble(entry)
        self._set_status(self._usage_line())
        self._save_thread()
        self._apply_pending_page()
        return True

    def _usage_line(self) -> str:
        tokens_in, tokens_out = self._usage
        if not tokens_in and not tokens_out:
            return self._note
        line = f"{_k(tokens_in)} in · {_k(tokens_out)} out"
        cost = client.cost(self._lister.info(self._provider.id, self._model), client.Usage(*self._usage))
        if cost is not None:
            line += f" · ${cost:.4f}" if cost < 0.1 else f" · ${cost:.2f}"
        return f"{line}   {self._note}".strip()

    def _reset_send(self) -> None:
        self._send_btn.setText("↑")
        self._send_btn.setToolTip("Send (Enter)")

    def _apply_pending_page(self) -> None:
        if self._pending_page is not None:
            (uid, title), source = self._pending_page, self._pending_source
            self._pending_page = None
            self.set_page(uid, title, source)

    def _set_status(self, text: str) -> None:
        self._status.setText(text)
        self._status.setVisible(bool(text))

    # ── The conversation ─────────────────────────────────────────────

    def _render_thread(self) -> None:
        # Everything but the stretch that keeps turns at the bottom.
        while self._transcript.count() > 1:
            _drop(self._transcript.takeAt(0).widget())
        if not self._thread:
            self._insert_widget(self._welcome())
        for entry in self._thread:
            self._add_bubble(entry)

    def _welcome(self) -> QWidget:
        name = self._provider.label if self._provider is not None else "the provider you pick"
        box = QFrame(self)
        box.setObjectName("studioWelcome")
        column = QVBoxLayout(box)
        column.setContentsMargins(6, 6, 6, 6)
        column.setSpacing(6)
        if self._expanded:
            column.setContentsMargins(6, 40, 6, 6)
            column.setSpacing(8)
            column.addWidget(_label("What are we working on?", "studioHero"))
            where = f"Starting from {self._page_title}. " if self._page_title else ""
            column.addWidget(
                _label(
                    f"{where}Pick one, or ask anything below. Only the material is "
                    f"sent, to {name}, and only when you send.",
                    "studioHint",
                )
            )
            column.addSpacing(14)
            grid = QGridLayout()
            grid.setSpacing(10)
            for index, action in enumerate(study.ACTIONS):
                grid.addWidget(self._action_row(action), index // 2, index % 2)
            column.addLayout(grid)
            return box
        column.addWidget(_label("Study this page", "studioHeading"))
        column.addWidget(
            _label(
                f"Pick one, or ask anything below. Only the material above is sent, "
                f"to {name}, and only when you send.",
                "studioHint",
            )
        )
        column.addSpacing(4)
        for action in study.ACTIONS:
            column.addWidget(self._action_row(action))
        return box

    def _insert_widget(self, widget: QWidget) -> None:
        if widget.objectName() != "studioWelcome":
            for welcome in self._scroll.widget().findChildren(QFrame, "studioWelcome"):
                _drop(welcome)
        self._transcript.insertWidget(self._transcript.count() - 1, widget)

    def _stick_to_bottom(self, _low: int, high: int) -> None:
        self._scroll.verticalScrollBar().setValue(high)

    def _answer_view(self, sources: dict) -> AnswerView:
        view = AnswerView(self)
        view.set_labels(_source_labels(sources))
        if self._theme is not None:
            view.set_ink(QColor(self._theme.text), QColor(self._theme.accent))
        view.cite_clicked.connect(lambda tag, quote, s=sources: self._cite(s, tag, quote))
        return view

    def _cite(self, sources: dict, tag: str, quote: str = "") -> None:
        page_uid, media_uid, _label_text = (list(sources.get(tag) or []) + ["", "", ""])[:3]
        if page_uid:
            self.cite_requested.emit(page_uid, media_uid, quote)

    def _add_bubble(self, entry: dict) -> None:
        role = entry.get("role")
        bubble = _Bubble(role, self)
        if role == "user":
            text = _label(entry.get("text", ""), "studioUserText")
            text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            bubble.column.addWidget(text)
            material = entry.get("material") or []
            if material:
                shown = ", ".join(material[:3]) + (f" +{len(material) - 3}" if len(material) > 3 else "")
                bubble.column.addWidget(_label(f"with {shown}", "studioUserMeta"))
            row = QHBoxLayout()
            row.addStretch(1)
            row.addWidget(bubble, 0)
            holder = QWidget(self)
            holder.setLayout(row)
            row.setContentsMargins(40, 0, 0, 0)
            self._insert_widget(holder)
            return
        if entry.get("error"):
            bubble.setObjectName("studioError")
            bubble.column.setContentsMargins(12, 8, 12, 8)
            bubble.column.addWidget(_label(entry.get("text", ""), "studioErrorText"))
            buttons = QHBoxLayout()
            retry = _button("Try again", "studioMini")
            retry.clicked.connect(self._retry)
            settings = _button("AI settings", "studioMini")
            settings.clicked.connect(self.settings_requested)
            buttons.addWidget(retry)
            buttons.addWidget(settings)
            buttons.addStretch(1)
            bubble.column.addLayout(buttons)
        elif entry.get("kind") == "cards":
            self._add_cards(bubble, entry)
        elif entry.get("kind") == "quiz":
            sources = entry.get("sources") or {}
            quiz = cards_ui.QuizView(entry.get("data") or [], bubble, labels=_source_labels(sources))
            quiz.missed.connect(lambda missed, e=entry: self._cards_from(missed, e))
            quiz.cited.connect(lambda tag, quote, s=sources: self._cite(s, tag, quote))
            bubble.column.addWidget(quiz)
        else:
            view = self._answer_view(entry.get("sources") or {})
            view.set_markdown(entry.get("text") or "_(no answer)_")
            bubble.column.addWidget(view)
            self._add_answer_actions(bubble, entry)
        self._insert_widget(bubble)

    def _add_cards(self, bubble: _Bubble, entry: dict) -> None:
        if entry.get("saved"):
            bubble.column.addWidget(_label(entry["saved"], "studioCaption"))
            return
        sources = entry.get("sources") or {}

        def source_for(tag: str) -> tuple[str, str]:
            page_uid, _media, label = (list(sources.get(tag) or []) + ["", "", ""])[:3]
            return page_uid or self._page_uid, label or self._page_title

        staging = cards_ui.CardsStaging(
            entry.get("data") or [],
            kind=entry.get("card_kind", "basic"),
            workspace=self._workspace,
            default_title=self._page_title or "Flashcards",
            source_for=source_for,
            parent=bubble,
        )

        def kept(_deck: str, added: int, e=entry) -> None:
            e["saved"] = f"{added} flashcards added to a deck — review them on the Cards tab."
            self._save_thread()
            self._cards.refresh()

        staging.saved.connect(kept)
        bubble.column.addWidget(staging)

    def _cards_from(self, cards: list[dict], origin: dict) -> None:
        entry = {"role": "assistant", "text": "", "kind": "cards", "data": cards, "card_kind": "basic", "sources": origin.get("sources", {})}
        self._thread.append(entry)
        self._add_bubble(entry)
        self._save_thread()

    def _add_answer_actions(self, bubble: _Bubble, entry: dict) -> None:
        text = entry.get("text") or ""
        row = QHBoxLayout()
        row.setSpacing(6)
        insert = _button("Put on the page", "studioAct", "Put this answer on the page as a text box")
        insert.clicked.connect(lambda: self.insert_requested.emit(plain_math(text)))
        copy = _button("Copy", "studioAct", "Copy the answer")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(plain_math(text)))
        row.addWidget(insert)
        row.addWidget(copy)
        # Three at most, so the row fits the narrowest panel. Key terms swap
        # Flashcards for tagging, the one thing a list of terms is for.
        terms = study.parse_terms(text) if entry.get("action") == "terms" else []
        if terms:
            tag = _button("Tag page", "studioAct", "Tag this page with: " + ", ".join(terms[:8]))
            tag.clicked.connect(lambda: self.tags_requested.emit(terms[:8]))
            row.addWidget(tag)
        else:
            cards = _button("Make cards", "studioAct", "Flashcards from this answer")
            cards.clicked.connect(
                lambda: self.run_action("flashcards", [ContextItem("page", "The answer above", text)], only=True)
            )
            row.addWidget(cards)
        row.addStretch(1)
        if entry is self._last_assistant():
            retry = _button("↻", "studioAct", "Ask again")
            retry.clicked.connect(self._retry)
            row.addWidget(retry)
        bubble.column.addLayout(row)

    def _last_assistant(self) -> dict | None:
        return next((m for m in reversed(self._thread) if m.get("role") == "assistant"), None)

    def _retry(self) -> None:
        if self._request is not None:
            return
        last_user = next((m for m in reversed(self._thread) if m.get("role") == "user"), None)
        if last_user is None:
            return
        # Drop that turn and what answered it; sending it again redraws both.
        self._thread = self._thread[: self._thread.index(last_user)]
        self._render_thread()
        self._send(
            last_user.get("prompt") or last_user["text"],
            last_user["text"],
            action_id=last_user.get("action", ""),
        )

    def _clear_thread(self) -> None:
        if self._workspace:
            with contextlib.suppress(OSError):
                sd.archive_thread(self._workspace, self._page_uid, self._thread, self._page_title)
        self._thread = []
        self._save_thread()
        self._render_thread()
        self._set_status("")

    def _thread_markdown(self) -> str:
        lines = []
        for m in self._thread:
            if m.get("role") == "user":
                lines.append(f"**Q: {m.get('text', '')}**")
            elif m.get("kind") == "cards":
                lines += [f"- {c['front']} — {c['back']}" for c in m.get("data") or []]
            elif m.get("kind") == "quiz":
                lines += [f"- {q['question']} → {q['choices'][q['answer']]}" for q in m.get("data") or []]
            elif not m.get("error"):
                lines.append(plain_math(m.get("text", "")))
            lines.append("")
        return "\n".join(lines).strip()

    def _copy_thread(self) -> None:
        QGuiApplication.clipboard().setText(self._thread_markdown())

    def _save_thread(self) -> None:
        if self._workspace and self._page_uid:
            try:
                sd.save_thread(self._workspace, self._page_uid, self._thread, self._page_title)
            except OSError:
                pass

    # ── Providers and models ─────────────────────────────────────────

    def _load_provider(self) -> None:
        self._providers = providers.load(str(get_pref("ai_providers")))
        chosen = str(get_pref("ai_model"))
        pid, _, model = chosen.partition("/")
        self._provider = next((p for p in self._providers if p.id == pid), None)
        self._model = model if self._provider is not None else ""
        if self._provider is None and self._providers:
            self._provider = self._providers[0]

    def reload_providers(self) -> None:
        """Settings changed the provider list or a key."""
        self._load_provider()
        self._update_model_button()
        self._show_home()

    def _provider_ready(self) -> bool:
        p = self._provider
        return p is not None and bool(self._model) and secrets.key_source(p) is not None

    def _update_model_button(self) -> None:
        if self._provider is None or not self._model:
            self._model_btn.setText("Choose a model")
            return
        name = self._model.rsplit("/", 1)[-1]
        info = self._lister.info(self._provider.id, self._model)
        if info is not None and info.name:
            name = info.name.split(": ", 1)[-1]
        metrics = self._model_btn.fontMetrics()
        self._model_btn.setText(metrics.elidedText(name, Qt.TextElideMode.ElideMiddle, 200) + "  ▾")
        self._model_btn.setToolTip(f"{self._provider.label} · {self._model}\nClick to change")

    def _open_picker(self) -> None:
        if not self._providers:
            self._show_setup()
            return
        _clear(self._provider_flow)
        group = QButtonGroup(self._provider_row)
        for p in self._providers:
            chip = _button(p.label, "studioProviderChip")
            chip.setCheckable(True)
            chip.setChecked(self._provider is not None and p.id == self._provider.id)
            chip.clicked.connect(lambda _=False, p=p: self._switch_provider(p))
            group.addButton(chip)
            self._provider_flow.addWidget(chip)
        add = _button("＋", "studioProviderChip", "Connect another provider")
        add.clicked.connect(self._show_setup)
        self._provider_flow.addWidget(add)
        self._stack.setCurrentWidget(self._picker)
        self._search.clear()
        self._search.setFocus()
        self._fetch_models()

    def _switch_provider(self, provider: Provider) -> None:
        self._provider = provider
        self._fetch_models()

    def _fetch_models(self, force: bool = False) -> None:
        if self._provider is None:
            return
        self._model_list.clear()
        self._picker_status.setText(f"Asking {self._provider.label} for its models…")
        self._lister.fetch(self._provider, force=force)

    def _on_models(self, provider_id: str, result: object) -> None:
        if self._connecting is not None and provider_id == self._connecting.id:
            self._connected(result)
            return
        if self._provider is None or provider_id != self._provider.id:
            return
        self._update_model_button()
        if self._stack.currentWidget() is not self._picker:
            return
        self._model_list.clear()
        if isinstance(result, str):
            self._picker_status.setText(result)
            return
        for model in result:
            badges = "   ".join(b for b in ("👁" if model.vision else "", _price(model)) if b)
            item = QListWidgetItem(f"{model.label}\n{badges or model.id}")
            item.setData(Qt.ItemDataRole.UserRole, model.id)
            item.setToolTip(
                f"{model.id}"
                + (f"\nReads up to {model.context:,} tokens" if model.context else "")
                + ("\nCan read screenshots" if model.vision else "\nText only — screenshots are left out")
                + (f"\nUSD per million tokens in / out: {_price(model)}" if _price(model) else "")
            )
            self._model_list.addItem(item)
            if model.id == self._model:
                self._model_list.setCurrentItem(item)
        self._picker_status.setText(
            f"{len(result)} models.  👁 reads screenshots.  Prices are per million tokens, in / out."
            if result
            else "No models listed."
        )
        self._filter_models(self._search.text())

    def _filter_models(self, text: str) -> None:
        needle = text.lower().strip()
        first = None
        for i in range(self._model_list.count()):
            item = self._model_list.item(i)
            hidden = bool(needle) and needle not in item.text().lower() and needle not in str(item.data(Qt.ItemDataRole.UserRole)).lower()
            item.setHidden(hidden)
            if not hidden and first is None:
                first = item
        if needle and first is not None:
            self._model_list.setCurrentItem(first)

    def _pick_current(self) -> None:
        item = self._model_list.currentItem()
        if item is not None and not item.isHidden():
            self._pick_model(item)

    def _pick_model(self, item: QListWidgetItem) -> None:
        if self._provider is None:
            return
        self._model = str(item.data(Qt.ItemDataRole.UserRole))
        set_pref("ai_model", f"{self._provider.id}/{self._model}")
        self._update_model_button()
        if not self._thread:
            self._render_thread()  # the welcome names the provider
        self._show_home()
        self._input.setFocus()

    # ── Setup ────────────────────────────────────────────────────────

    def show_setup(self) -> None:
        self._show_setup()

    def _show_setup(self) -> None:
        _clear(self._tiles)
        for preset in providers.PRESETS:
            tile = _button(preset.label, "studioTile")
            if preset.id == "openrouter":
                tile.setText("OpenRouter  ·  one key, every model")
            if preset.local:
                count = client.probe_local(preset)
                tile.setText(f"{preset.label}  ·  {count} models found" if count else preset.label)
                tile.setProperty("found", bool(count))
            source = secrets.key_source(preset)
            if source in ("keyring", "file", "env") or any(p.id == preset.id for p in self._providers):
                tile.setProperty("connected", True)
            tile.clicked.connect(lambda _=False, p=preset: self._choose_setup(p))
            self._tiles.addWidget(tile)
        custom = _button("Other (OpenAI-compatible)…", "studioTile")
        custom.clicked.connect(lambda: self._choose_setup(None))
        self._tiles.addWidget(custom)
        self._key_form.hide()
        self._stack.setCurrentWidget(self._setup)

    def _choose_setup(self, preset: Provider | None) -> None:
        self._setup_provider = preset
        self._key_form.show()
        self._key_status.setText("")
        self._key_field.clear()
        self._url_field.setVisible(preset is None)
        if preset is None:
            self._key_title.setText("Any OpenAI-compatible server")
            self._key_hint.setText("The base URL ends before /chat/completions — often in /v1. Leave the key empty if the server needs none.")
            self._key_field.setPlaceholderText("API key (optional)")
            self._key_field.show()
        elif not preset.needs_key:
            self._key_title.setText(preset.label)
            self._key_hint.setText(f"Runs on this computer — nothing leaves it. Start it, then connect. Expects {preset.base_url}.")
            self._key_field.hide()
        else:
            self._key_title.setText(preset.label)
            where = f' Get one at <a href="{preset.key_url}">{preset.key_url.split("//")[-1]}</a>.' if preset.key_url else ""
            env = f" Or set <code>{preset.key_env}</code> before starting the app." if preset.key_env else ""
            self._key_hint.setText(f"Paste an API key.{where}{env} It is kept in your system keyring, never in the app's settings.")
            source = secrets.key_source(preset)
            self._key_field.setPlaceholderText(
                "Key found in the keyring — paste to replace" if source == "keyring"
                else "Key saved in a file — paste to replace" if source == "file"
                else f"Using ${preset.key_env}" if source == "env"
                else "API key"
            )
            self._key_field.show()
        self._connect_btn.setText("Connect")
        self._key_field.setFocus()

    def _connect_provider(self) -> None:
        preset = self._setup_provider
        if preset is None:
            url = self._url_field.text().strip()
            if not url.startswith(("http://", "https://")):
                self._key_status.setText("That needs to be an http:// or https:// address.")
                return
            preset = providers.custom(url.split("//")[-1].split("/")[0], url, needs_key=bool(self._key_field.text().strip()))
        key = self._key_field.text().strip()
        if key and not secrets.set_key(preset, key):
            if not self._consent_to_key_file(preset):
                return
            if not secrets.set_key(preset, key, allow_file=True):
                self._key_status.setText(f"Couldn't write {secrets.key_file()}.")
                return
        if secrets.key_source(preset) is None:
            self._key_status.setText("Paste a key first.")
            return
        self._connect_btn.setText("Checking…")
        self._connect_btn.setEnabled(False)
        self._connecting = preset
        self._lister.fetch(preset, force=True)

    def _consent_to_key_file(self, preset: Provider) -> bool:
        env = f" Or cancel, and set {preset.key_env} before starting the app." if preset.key_env else ""
        linux = (
            " Installing secret-tool (libsecret) would let it use your keyring instead."
            if sys.platform.startswith("linux") else ""
        )
        return glass_confirm(
            self,
            "Save the key unencrypted?",
            "There's no system keyring to keep it in, so it would go in a file only "
            "your user account can read. The file isn't encrypted, so anyone who "
            "gets a copy of it — from a backup, a synced or shared home folder, or "
            f"an unencrypted disk — can read the key.{linux}{env}",
            detail=str(secrets.key_file()),
            confirm="Save to file",
        )

    def _connected(self, result: object) -> None:
        preset, self._connecting = self._connecting, None
        self._connect_btn.setText("Connect")
        self._connect_btn.setEnabled(True)
        if isinstance(result, str):
            self._key_status.setText(result)
            return
        if all(p.id != preset.id for p in self._providers):
            self._providers.append(preset)
            set_pref("ai_providers", providers.dump(self._providers))
        self._provider = preset
        self._model = ""
        self._open_picker()
        self._picker_status.setText(f"Connected to {preset.label}. Pick a model — 👁 means it can read your handwriting.")


def _source_labels(sources: dict) -> dict[str, str]:
    """{tag: label} from a turn's {tag: [page uid, media uid, label]}."""
    return {tag: (list(v) + ["", "", ""])[2] for tag, v in sources.items()}


def _k(n: int) -> str:
    return f"{n / 1000:.1f}k" if n >= 1000 else str(n)


