"""The notebook's page templates in one place: what each looks like, which
sections start their new pages from it, what can be done with it, and, on a
tab of its own, the ones that start by themselves.

The panel only asks. Making pages, editing, removing and saving are the
host's (``window/templates.py``), as are the thumbnails, which it draws one at
a time and hands over through :meth:`TemplatesPanel.set_thumbnail`.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.glass_menu import GlassMenu, popup_below
from ..core.glass_popup import css_radius
from ..core.smooth_scroll import attach_smooth_scrolling, hide_scrollbars
from ..core.theme import Theme, build
from .overlay_panel import OverlayPanel
from .template_rules_view import AutomaticView
from .template_style import card_css


@dataclass(frozen=True)
class SectionChoice:
    uid: str
    title: str
    label: str  # the title, indented by how deep the section is nested
    template: str  # the uid of the template set on this section itself


class TemplateCard(QAbstractButton):
    """One template: the top of a page made from it, and its name."""

    THUMB = QSize(162, 180)
    SIZE = QSize(186, 228)
    INSET = 12
    TEXT_PX = 13

    def __init__(self, uid: str, name: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("tpCard")
        self.uid = uid
        self.pixmap: QPixmap | None = None
        self.theme: Theme | None = None
        self.setText(name)
        self.setToolTip(name)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setFixedSize(self.SIZE)

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        t = self.theme
        if t is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        frame = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = css_radius(12)
        if self.isChecked():
            p.setPen(QPen(QColor(t.accent), 1.0))
            p.setBrush(QColor(t.accent_fill))
            p.drawRoundedRect(frame, radius, radius)
        elif self.underMouse() or self.hasFocus():
            p.setPen(QPen(t.hover_edge, 1.0))
            p.setBrush(t.hover_fill)
            p.drawRoundedRect(frame, radius, radius)

        shot = QRectF((self.width() - self.THUMB.width()) / 2, self.INSET, self.THUMB.width(), self.THUMB.height())
        paper = QPainterPath()
        paper.addRoundedRect(shot, css_radius(6), css_radius(6))
        p.fillPath(paper, QColor(t.control))
        if self.pixmap is not None:
            p.save()
            p.setClipPath(paper)
            p.drawPixmap(shot, self.pixmap, QRectF(self.pixmap.rect()))
            p.restore()
        p.setPen(QPen(QColor(t.border), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(paper)

        font = QFont(self.font())
        font.setPixelSize(self.TEXT_PX)
        font.setWeight(QFont.Weight.DemiBold)
        p.setFont(font)
        p.setPen(QColor(t.accent_text if self.isChecked() else t.text))
        line = QRectF(4, shot.bottom() + 1, self.width() - 8, self.height() - shot.bottom() - 2)
        name = QFontMetricsF(font).elidedText(self.text(), Qt.TextElideMode.ElideRight, line.width())
        p.drawText(line, Qt.AlignmentFlag.AlignCenter, name)
        p.end()


class TemplatesPanel(OverlayPanel):
    new_page_requested = Signal(str)  # template uid
    edit_requested = Signal(str)  # template uid
    duplicate_requested = Signal(str)  # template uid
    new_template_requested = Signal()
    removed_requested = Signal()
    rename_requested = Signal(str)  # template uid
    remove_requested = Signal(str)  # template uid
    save_page_requested = Signal()
    section_toggled = Signal(str, str, bool)  # section uid, template uid, on

    CARD_W = 860
    CARD_H = 570
    _GAP = 10
    _DETAIL_W = 220

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("templatesPanel")
        self._cards: dict[str, TemplateCard] = {}
        self._sections: list[SectionChoice] = []
        self._can_save = False
        self._any_removed = False
        self._theme = build(dark=True)
        self._build_ui()
        self.set_theme(self._theme)

    def _build_ui(self) -> None:
        inset = self.PAD + 18
        root = QVBoxLayout(self)
        root.setContentsMargins(inset, inset - 2, inset, inset)
        root.setSpacing(14)

        header = QHBoxLayout()
        header.setSpacing(10)
        title = QLabel("Templates")
        title.setObjectName("tpTitle")
        header.addWidget(title)
        header.addSpacing(8)
        self._tabs = QButtonGroup(self)
        for index, words in enumerate(("Templates", "Automatic")):
            tab = self._button(words, lambda i=index: self.show_tab(i))
            tab.setObjectName("tpTab")
            tab.setCheckable(True)
            tab.setChecked(index == 0)
            self._tabs.addButton(tab, index)
            header.addWidget(tab)
        header.addStretch()
        self._removed_btn = self._button("Recently Removed", self.removed_requested.emit)
        self._removed_btn.hide()
        header.addWidget(self._removed_btn)
        self._save_btn = self._button("Save Current Page", self.save_page_requested.emit)
        header.addWidget(self._save_btn)
        self._new_btn = self._button("New Template", self.new_template_requested.emit)
        header.addWidget(self._new_btn)
        close_btn = QToolButton(self)
        close_btn.setObjectName("tpClose")
        close_btn.setText("✕")
        close_btn.setAccessibleName("Close")
        close_btn.setFixedSize(26, 26)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.close_animated)
        header.addWidget(close_btn)
        root.addLayout(header)

        gallery = QWidget(self)
        gallery.setObjectName("tpContent")
        body = QHBoxLayout(gallery)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(18)
        self._pages = QStackedWidget(self)
        self._pages.setObjectName("tpContent")
        self._pages.addWidget(gallery)
        self._automatic = AutomaticView()
        self._pages.addWidget(self._automatic)
        root.addWidget(self._pages, 1)

        self._empty = QLabel(
            "No templates yet. New Template starts an empty one, and Save "
            "Current Page makes one of the page you are on."
        )
        self._empty.setObjectName("tpMuted")
        self._empty.setWordWrap(True)
        self._empty.setAlignment(Qt.AlignmentFlag.AlignTop)
        body.addWidget(self._empty, 1)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        hide_scrollbars(self._scroll)
        self._scroll.viewport().setAutoFillBackground(False)
        attach_smooth_scrolling(self._scroll, px_per_notch=55.0, smoothing=0.25)
        content = QWidget()
        content.setObjectName("tpContent")
        self._scroll.setWidget(content)
        self._grid = QGridLayout(content)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(self._GAP)
        self._grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self._group = QButtonGroup(self)
        self._group.buttonClicked.connect(lambda _card: self._show_detail())
        body.addWidget(self._scroll, 1)

        self._detail = QWidget(self)
        self._detail.setObjectName("tpDetail")
        self._detail.setFixedWidth(self._DETAIL_W)
        detail = QVBoxLayout(self._detail)
        detail.setContentsMargins(14, 14, 14, 14)
        detail.setSpacing(8)
        self._name = QLabel("")
        self._name.setObjectName("tpName")
        self._name.setWordWrap(True)
        detail.addWidget(self._name)
        edit_btn = self._button("Edit", lambda: self.edit_requested.emit(self.selected()))
        edit_btn.setObjectName("tpPrimary")
        detail.addWidget(edit_btn)
        detail.addWidget(
            self._button("New Page", lambda: self.new_page_requested.emit(self.selected()))
        )
        detail.addSpacing(10)
        caption = QLabel("New pages start with this in")
        caption.setObjectName("tpCaption")
        detail.addWidget(caption)
        self._used_in = QLabel("")
        self._used_in.setObjectName("tpMuted")
        self._used_in.setWordWrap(True)
        detail.addWidget(self._used_in)
        self._sections_btn = self._button("Choose Sections", self._open_sections_menu)
        detail.addWidget(self._sections_btn)
        detail.addStretch()
        detail.addWidget(
            self._button("Duplicate", lambda: self.duplicate_requested.emit(self.selected()))
        )
        detail.addWidget(self._button("Rename…", lambda: self.rename_requested.emit(self.selected())))
        detail.addWidget(self._button("Remove…", lambda: self.remove_requested.emit(self.selected())))
        body.addWidget(self._detail)

    def _button(self, text: str, on_click) -> QPushButton:
        button = QPushButton(text)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(lambda _checked=False: on_click())
        return button

    # ── Contents ─────────────────────────────────────────────────────
    def show_tab(self, index: int) -> None:
        self._tabs.button(index).setChecked(True)
        self._pages.setCurrentIndex(index)
        self._new_btn.setVisible(index == 0)
        self._removed_btn.setVisible(index == 0 and self._any_removed)
        self._save_btn.setVisible(index == 0 and self._can_save)

    def set_any_removed(self, some: bool) -> None:
        self._any_removed = some
        self._removed_btn.setVisible(some and self._pages.currentIndex() == 0)

    def automatic(self) -> AutomaticView:
        return self._automatic

    def select(self, uid: str) -> None:
        card = self._cards.get(uid)
        if card is not None:
            card.setChecked(True)
            self._show_detail()

    def set_templates(
        self, templates: list[tuple[str, str]], sections: list[SectionChoice], *, can_save: bool
    ) -> None:
        """Show *templates*, (uid, name) each. The one picked stays picked."""
        picked = self.selected()
        kept = {uid: card.pixmap for uid, card in self._cards.items()}
        for card in self._cards.values():
            self._group.removeButton(card)
            self._grid.removeWidget(card)
            card.hide()
            card.deleteLater()
        self._cards = {}
        self._sections = sections
        for uid, name in templates:
            card = TemplateCard(uid, name, self._scroll.widget())
            card.pixmap = kept.get(uid)
            card.theme = self._theme
            self._group.addButton(card)
            self._cards[uid] = card
            card.show()
        if self._cards:
            self._cards.get(picked, next(iter(self._cards.values()))).setChecked(True)
        self._can_save = can_save
        self._save_btn.setVisible(can_save and self._pages.currentIndex() == 0)
        self._empty.setVisible(not self._cards)
        self._scroll.setVisible(bool(self._cards))
        self._detail.setVisible(bool(self._cards))
        self._arrange()
        self._show_detail()

    def set_thumbnail(self, uid: str, pixmap: QPixmap | None) -> None:
        card = self._cards.get(uid)
        if card is not None:
            card.pixmap = pixmap
            card.update()

    @staticmethod
    def thumb_size() -> QSize:
        return TemplateCard.THUMB

    def selected(self) -> str:
        card = self._group.checkedButton()
        return card.uid if card is not None else ""

    def _show_detail(self) -> None:
        card = self._cards.get(self.selected())
        if card is None:
            return
        self._name.setText(card.text())
        used = [s.title for s in self._sections if s.template == card.uid]
        self._used_in.setText(", ".join(used) or "No section yet")
        self._sections_btn.setEnabled(bool(self._sections))

    def sections_menu(self) -> GlassMenu:
        """Every section, ticked where the picked template is the usual one."""
        menu = GlassMenu(self)
        uid = self.selected()
        for section in self._sections:
            action = menu.addAction(section.label)
            action.setCheckable(True)
            action.setChecked(section.template == uid)
            action.triggered.connect(
                lambda on, s=section.uid: self.section_toggled.emit(s, uid, on)
            )
        return menu

    def _open_sections_menu(self) -> None:
        menu = self.sections_menu()
        menu.aboutToHide.connect(menu.deleteLater)
        popup_below(menu, self._sections_btn)

    # ── Layout ───────────────────────────────────────────────────────
    def _arrange(self) -> None:
        # From the panel's own width: the scroll area has not been laid out yet
        # when the first set of cards arrives.
        margins = self.layout().contentsMargins()
        room = self.width() - margins.left() - margins.right() - self._DETAIL_W - 18
        columns = max(1, (room + self._GAP) // (TemplateCard.SIZE.width() + self._GAP))
        for i, card in enumerate(self._cards.values()):
            self._grid.addWidget(card, i // columns, i % columns)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._arrange()

    # ── Theme ────────────────────────────────────────────────────────
    def set_theme(self, theme: Theme) -> None:
        super().set_theme(theme)
        self._theme = t = theme
        for card in self._cards.values():
            card.theme = t
            card.update()
        self.setStyleSheet(card_css(t))
        self._automatic.set_theme(t)
