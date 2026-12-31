"""Two small cards over the foot of the canvas: the templates offered on a new
page, and what was just saved as one.

Neither takes the keyboard or holds the canvas still. Writing on the page is
the answer "none of these", and the host closes them on it.
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core import feature_use
from ..core.theme import Theme, build
from ..core.tick_box import TickBox
from ..io.templates import NO_TEMPLATE
from .overlay_panel import OverlayPanel
from .template_style import card_css
from .templates_panel import TemplateCard
from .widgets import Switch

_NOTE_MS = 7_000
_SAVED_MS = 12_000


class _MiniCard(TemplateCard):
    THUMB = QSize(72, 80)
    SIZE = QSize(98, 112)
    INSET = 8
    TEXT_PX = 12


class _FootCard(OverlayPanel):
    """An overlay that is only ever a guest: no focus, and nearly solid, so the
    page can scroll under it without its glass being redrawn."""

    FOCUS_ON_OPEN = False
    TINT_ALPHA = (252, 252)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = build(dark=True)

    def _button(self, text: str, on_click, name: str = "") -> QPushButton:
        button = QPushButton(text)
        button.setObjectName(name)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.clicked.connect(lambda _checked=False: on_click())
        return button

    def set_theme(self, theme: Theme) -> None:
        super().set_theme(theme)
        self._theme = theme
        self.setStyleSheet(card_css(theme))


class TemplateStrip(_FootCard):
    picked = Signal(str)  # a template's uid, or NO_TEMPLATE
    always_requested = Signal(str)  # the same, for every new page here
    offer_changed = Signal(bool)
    gallery_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._cards: dict[str, _MiniCard] = {}
        inset = self.PAD + 12
        root = QVBoxLayout(self)
        root.setContentsMargins(inset, inset, inset, inset)
        self._stack = QStackedWidget(self)
        self._stack.setObjectName("tpContent")
        root.addWidget(self._stack)

        offer = QWidget()
        offer.setObjectName("tpContent")
        column = QVBoxLayout(offer)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        # Said until a template has been used once; the cards explain themselves after.
        self._intro = QWidget()
        self._intro.setObjectName("tpContent")
        intro = QVBoxLayout(self._intro)
        intro.setContentsMargins(8, 2, 8, 6)
        intro.setSpacing(4)
        title = QLabel("Start from a template?")
        title.setObjectName("tpName")
        intro.addWidget(title)
        self._why = QLabel(
            "A template fills a new page with headings, lines or a table to write in. "
            "Pick one to see it on this page. To keep the page plain, just start writing."
        )
        self._why.setObjectName("tpMuted")
        self._why.setWordWrap(True)
        intro.addWidget(self._why)
        column.addWidget(self._intro)
        self._row = QHBoxLayout()
        self._row.setSpacing(6)
        column.addLayout(self._row)
        self._foot = foot = QHBoxLayout()
        foot.setSpacing(8)
        self._always = self._button("", lambda: self.always_requested.emit(self.selected()))
        foot.addWidget(self._always)
        foot.addWidget(self._button("All Templates", self.gallery_requested.emit))
        foot.addStretch()
        words = QLabel("Offer on new pages")
        words.setObjectName("tpMuted")
        foot.addWidget(words)
        self._switch = Switch()
        self._switch.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._switch.setAccessibleName("Offer templates on new pages")
        self._switch.setChecked(True)
        self._switch.clicked.connect(lambda _on=False: self._set_offer(False))
        foot.addWidget(self._switch)
        close = self._button("✕", self.close_animated, "tpLink")
        close.setAccessibleName("Close")
        foot.addWidget(close)
        column.addLayout(foot)
        self._stack.addWidget(offer)

        off = QWidget()
        off.setObjectName("tpContent")
        line = QHBoxLayout(off)
        line.setContentsMargins(0, 0, 0, 0)
        said = QLabel("New pages open plain. Change it in Settings ▸ Features.")
        line.addWidget(said, 1)
        line.addWidget(self._button("Undo", lambda: self._set_offer(True)))
        self._stack.addWidget(off)

        self._group = QButtonGroup(self)
        self._group.buttonClicked.connect(lambda card: self.picked.emit(card.uid))
        self._note = QTimer(self)
        self._note.setSingleShot(True)
        self._note.setInterval(_NOTE_MS)
        self._note.timeout.connect(self.close_animated)
        self.set_theme(self._theme)

    def set_templates(self, templates: list[tuple[str, str]], section: str, room: int) -> None:
        """Offer Plain and as many of *templates* as *room* has space for."""
        for card in self._cards.values():
            self._group.removeButton(card)
            self._row.removeWidget(card)
            card.hide()
            card.deleteLater()
        self._cards = {}
        fits = max(2, (room - 2 * 12) // (_MiniCard.SIZE.width() + 6))
        for uid, name in [(NO_TEMPLATE, "Plain"), *templates][:fits]:
            card = _MiniCard(uid, name, self)
            card.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            card.theme = self._theme
            self._group.addButton(card)
            self._row.addWidget(card)
            self._cards[uid] = card
        self._cards[NO_TEMPLATE].setChecked(True)
        shown = section if len(section) <= 24 else f"{section[:23]}…"
        self._always.setText(f"Use for new pages in {shown}".replace("&", "&&"))
        self._always.setToolTip(f"Start every new page in {section} like this")
        self._intro.setVisible(not feature_use.is_used("templates"))
        cards = len(self._cards) * (_MiniCard.SIZE.width() + 6) - 6
        width = min(room, max(cards, self._foot.sizeHint().width())) - 16
        # A wrapped label's own hint is for a width of its choosing, not the row's.
        self._why.ensurePolished()
        self._why.setFixedSize(width, self._why.heightForWidth(width))
        self._note.stop()
        self._switch.setChecked(True)
        self._stack.setCurrentIndex(0)

    def set_thumbnail(self, uid: str, pixmap: QPixmap | None) -> None:
        card = self._cards.get(uid)
        if card is not None:
            card.pixmap = pixmap
            card.update()

    def selected(self) -> str:
        card = self._group.checkedButton()
        return card.uid if card is not None else NO_TEMPLATE

    def card_size(self) -> QSize:
        margins = self.layout().contentsMargins()
        hint = self._stack.currentWidget().sizeHint()
        pad = margins.left() + margins.right() - 2 * self.PAD
        return QSize(hint.width() + pad, hint.height() + pad)

    def _set_offer(self, on: bool) -> None:
        self._switch.setChecked(on)
        self._stack.setCurrentIndex(0 if on else 1)
        self.offer_changed.emit(on)
        if on:
            self._note.stop()
        else:
            self._note.start()

    def set_theme(self, theme: Theme) -> None:
        super().set_theme(theme)
        for card in self._cards.values():
            card.theme = theme
            card.update()
        off = QColor(theme.muted)
        off.setAlpha(110)
        self._switch.set_colors(off, QColor(theme.accent), QColor("white"))


class SavedTemplateCard(_FootCard):
    """Shown once a page has been saved as a template, with what may still
    need changing about it. It goes by itself unless it is being used."""

    renamed = Signal(str)
    ink_toggled = Signal(bool)
    undo_requested = Signal()
    edit_requested = Signal()

    CARD_W = 400

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        inset = self.PAD + 14
        row = QHBoxLayout(self)
        row.setContentsMargins(inset, inset, inset, inset)
        row.setSpacing(14)
        self._thumb = _MiniCard("", "", self)
        self._thumb.setFixedSize(QSize(88, 96))
        self._thumb.setEnabled(False)
        row.addWidget(self._thumb, 0, Qt.AlignmentFlag.AlignTop)
        column = QVBoxLayout()
        column.setSpacing(8)
        said = QLabel("Saved as a template")
        said.setObjectName("tpName")
        column.addWidget(said)
        self._name = QLineEdit()
        self._name.setMaxLength(80)
        self._name.setAccessibleName("Name")
        self._name.textEdited.connect(lambda text: self.renamed.emit(text.strip()))
        self._name.returnPressed.connect(self.close_animated)
        column.addWidget(self._name)
        self._ink_row = QWidget()
        ink = QHBoxLayout(self._ink_row)
        ink.setContentsMargins(0, 0, 0, 0)
        ink.setSpacing(8)
        self._ink = TickBox(self._ink_row)
        self._ink.setAccessibleName("Keep handwriting")
        self._ink.toggled.connect(self.ink_toggled.emit)
        ink.addWidget(self._ink)
        words = QLabel("Keep handwriting")
        words.mousePressEvent = lambda _e: self._ink.toggle()  # type: ignore[method-assign]
        ink.addWidget(words, 1)
        column.addWidget(self._ink_row)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch()
        buttons.addWidget(self._button("Undo", self.undo_requested.emit))
        buttons.addWidget(self._button("Edit", self.edit_requested.emit, "tpPrimary"))
        column.addLayout(buttons)
        row.addLayout(column, 1)
        self._linger = QTimer(self)
        self._linger.setSingleShot(True)
        self._linger.setInterval(_SAVED_MS)
        self._linger.timeout.connect(self._leave)
        self.set_theme(self._theme)

    def show_template(self, uid: str, name: str, *, has_ink: bool) -> None:
        self._thumb.uid, self._thumb.pixmap = uid, None
        self._name.setText(name)
        self._ink.blockSignals(True)
        self._ink.setChecked(False)
        self._ink.blockSignals(False)
        self._ink_row.setVisible(has_ink)
        self._linger.start()

    def set_thumbnail(self, uid: str, pixmap: QPixmap | None) -> None:
        if uid == self._thumb.uid:
            self._thumb.pixmap = pixmap
            self._thumb.update()

    def card_size(self) -> QSize:
        return QSize(self.CARD_W, self.layout().sizeHint().height() - 2 * self.PAD)

    def _leave(self) -> None:
        if self.underMouse() or self._name.hasFocus():
            self._linger.start()
        else:
            self.close_animated()

    def set_theme(self, theme: Theme) -> None:
        super().set_theme(theme)
        self._thumb.theme = theme
        self._thumb.update()
