"""The picker behind the connections row's ``+`` chip.

A ``Qt.Popup`` window rather than a viewport child on purpose: the canvas eats
tablet events over overlays parented to the viewport, and a real popup also
gets outside-click dismissal for free.
"""

from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtCore import QEvent, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QLineEdit,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from ..core.glass_menu import capture_backdrop
from ..core.glass_popup import css_radius, mean_color, paint_glass, tinted
from ..core.island import paint_shadow
from ..core.sliding_pill import PillListWidget, hover_colors

_ROLE_PAYLOAD = Qt.ItemDataRole.UserRole  # (kind, value)
_ROLE_LABEL = Qt.ItemDataRole.UserRole + 1
_ROLE_NOTE = Qt.ItemDataRole.UserRole + 2

_ROW_H = 34
_ROW_PAD_X = 13.0
_MAX_ROWS = 7
_KIND_ORDER = {"section": 0, "page": 1, "tag": 2}


@dataclass(frozen=True)
class Candidate:
    """Something the current page can connect to."""

    kind: str  # "page" | "section" | "tag"
    value: str  # uid, or the tag name
    label: str
    note: str  # the dim right-hand column ("section", a parent title, …)


class RowDelegate(QStyledItemDelegate):
    """One line: label on the left, a dim note right-aligned.

    Shared with the command palette, which lists the same shape of thing.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._text = QColor("#e8e5dc")
        self._muted = QColor("#9a978d")
        # Room a subclass has taken on the left, for a glyph of its own.
        self.indent = 0.0

    def set_colors(self, text: QColor, muted: QColor) -> None:
        self._text, self._muted = QColor(text), QColor(muted)

    def sizeHint(self, option, index) -> QSize:
        return QSize(0, _ROW_H)

    def paint(self, painter: QPainter, option, index) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        rect = QRectF(option.rect)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)

        note = str(index.data(_ROLE_NOTE) or "")
        note_font = QFont(option.font)
        note_font.setPointSizeF(max(1.0, option.font.pointSizeF() * 0.88))
        note_w = 0.0
        if note:
            note_w = QFontMetricsF(note_font).horizontalAdvance(note) + 12.0
            painter.setFont(note_font)
            painter.setPen(self._muted)
            painter.drawText(
                QRectF(rect.right() - _ROW_PAD_X - note_w + 12.0, rect.top(),
                       note_w - 12.0, rect.height()),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                note,
            )

        label_font = QFont(option.font)
        label_font.setWeight(
            QFont.Weight.DemiBold if selected else QFont.Weight.Normal
        )
        painter.setFont(label_font)
        painter.setPen(self._text)
        label_rect = QRectF(
            rect.left() + _ROW_PAD_X + self.indent,
            rect.top(),
            rect.width() - 2 * _ROW_PAD_X - self.indent - note_w,
            rect.height(),
        )
        metrics = QFontMetricsF(label_font)
        painter.drawText(
            label_rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            metrics.elidedText(
                str(index.data(_ROLE_LABEL) or ""),
                Qt.TextElideMode.ElideRight,
                int(label_rect.width()),
            ),
        )
        painter.restore()


class ConnectionsPopup(QWidget):
    """Filter-as-you-type list of pages, sections and existing tags."""

    chosen = pyqtSignal(str, str)  # kind, value

    PAD = 11  # shadow slack around the glass card
    RADIUS = 14.0
    CARD_W = 300

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("connectionsPopup")
        self.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)

        self._dark = True
        self._tint = QColor(38, 38, 36, 208)
        self._backdrop: QPixmap | None = None
        self._backdrop_mean: QColor | None = None
        self._candidates: list[Candidate] = []
        self._taken: set[tuple[str, str]] = set()
        self._coin_tags = True

        outer = QVBoxLayout(self)
        inset = self.PAD + 5
        outer.setContentsMargins(inset, inset, inset, inset)
        outer.setSpacing(8)

        self._field = QLineEdit(self)
        self._field.setObjectName("connectionsField")
        self._field.setPlaceholderText("Link a page or section, or type a #tag")
        self._field.setFixedHeight(32)
        self._field.textChanged.connect(lambda _t: self._refill())
        self._field.installEventFilter(self)
        outer.addWidget(self._field)

        self._list = PillListWidget(self, radius=8.0)
        self._list.setObjectName("connectionsList")
        self._list.setItemDelegate(RowDelegate(self._list))
        self._list.itemClicked.connect(lambda _i: self._activate())
        outer.addWidget(self._list)

        self.setFixedWidth(self.CARD_W + 2 * self.PAD)
        self.set_theme(True, {})

    # ── public API ───────────────────────────────────────────────────
    def open_at(
        self,
        global_pos,
        candidates: list[Candidate],
        taken: set[tuple[str, str]],
        *,
        placeholder: str = "Link a page or section, or type a #tag",
        coin_tags: bool = True,
    ) -> None:
        """Show the list at *global_pos*.

        Coining a tag from what you typed is the connections row's trick, not
        the list's: a caller picking from what already exists (split view
        asking which page goes in the other half) turns it off.
        """
        self._candidates = list(candidates)
        self._taken = set(taken)
        self._coin_tags = coin_tags
        self._field.setPlaceholderText(placeholder)
        self._field.clear()
        self._refill()

        self.adjustSize()
        screen = self.screen().availableGeometry() if self.screen() else QRect()
        x, y = global_pos.x() - self.PAD, global_pos.y() - self.PAD + 6
        if not screen.isNull():
            x = min(x, screen.right() - self.width())
            x = max(x, screen.left())
            if y + self.height() > screen.bottom():
                y = max(screen.top(), global_pos.y() - self.height() - 20)
        self.move(int(x), int(y))
        self.show()
        # The backdrop is the window behind us, so it can only be grabbed once
        # this popup has a position — and before it paints its own glass.
        self._backdrop = capture_backdrop(self, self._card_rect())
        self._backdrop_mean = mean_color(self._backdrop)
        self._field.setFocus(Qt.FocusReason.PopupFocusReason)
        self.update()

    # ── contents ─────────────────────────────────────────────────────
    def _query(self) -> str:
        return self._field.text().strip()

    def _refill(self) -> None:
        query = self._query()
        needle = query.lstrip("#").lower()
        rows = [
            c
            for c in self._candidates
            if (c.kind, c.value) not in self._taken
            and (not needle or needle in c.label.lower())
        ]
        rows.sort(
            key=lambda c: (
                not c.label.lower().startswith(needle),
                _KIND_ORDER.get(c.kind, 9),
                c.label.lower(),
            )
        )

        # Anything typed that isn't already a tag can become one — that is the
        # only way to coin a tag here, so it is offered, not hidden.
        new_tag = needle.replace(" ", "-") if self._coin_tags else ""
        if new_tag and not any(
            c.kind == "tag" and c.value.lower() == new_tag for c in rows
        ):
            if ("tag", new_tag) not in self._taken:
                rows.insert(0, Candidate("tag", new_tag, f"#{new_tag}", "new tag"))

        self._list.drop_pill()
        self._list.clear()
        for candidate in rows[:40]:
            item = QListWidgetItem()
            item.setData(_ROLE_PAYLOAD, (candidate.kind, candidate.value))
            item.setData(_ROLE_LABEL, candidate.label)
            item.setData(_ROLE_NOTE, candidate.note)
            self._list.addItem(item)

        count = self._list.count()
        self._list.setVisible(count > 0)
        if count:
            self._list.setFixedHeight(min(count, _MAX_ROWS) * _ROW_H + 6)
            self._list.setCurrentRow(0)
            self._list.sync_pill(animate=False)
        self.adjustSize()
        self.setFixedWidth(self.CARD_W + 2 * self.PAD)

    def _activate(self) -> None:
        item = self._list.currentItem()
        if item is None:
            return
        kind, value = item.data(_ROLE_PAYLOAD)
        self.hide()
        self.chosen.emit(kind, value)

    def _move_selection(self, delta: int) -> None:
        count = self._list.count()
        if count:
            row = self._list.currentRow()
            self._list.setCurrentRow((row + delta) % count if row >= 0 else 0)

    def eventFilter(self, obj, event) -> bool:
        if obj is self._field and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key == Qt.Key.Key_Down:
                self._move_selection(1)
                return True
            if key == Qt.Key.Key_Up:
                self._move_selection(-1)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._activate()
                return True
            if key == Qt.Key.Key_Escape:
                self.hide()
                return True
        return super().eventFilter(obj, event)

    # ── glass ────────────────────────────────────────────────────────
    def _card_rect(self) -> QRect:
        return self.rect().adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)

    def set_theme(self, dark: bool, palette: dict) -> None:
        self._dark = dark

        def p(key: str, fallback: str) -> str:
            return (palette.get(key) if palette else None) or fallback

        bg = p("settings_bg", "#262624" if dark else "#faf9f5")
        border = p("group_border", "#3e3e38" if dark else "#dad9d4")
        field = p("combo_popup_bg", "#30302e" if dark else "#fdfcf8")
        text = p("text", "#e8e5dc" if dark else "#3d3929")
        muted = p("muted_text", "#9a978d" if dark else "#8a8678")
        accent = p("checked_border", "#d97757" if dark else "#c96442")

        delegate = self._list.itemDelegate()
        if isinstance(delegate, RowDelegate):
            delegate.set_colors(QColor(text), QColor(muted))

        fill = QColor(p("checked", "#3a302b" if dark else "#f5ddd0"))
        fill.setAlpha(165 if dark else 150)
        hover_fill, hover_edge = hover_colors(dark)
        self._list.set_pill_colors(
            fill, QColor(255, 255, 255, 70 if dark else 130), hover_fill, hover_edge
        )

        self._tint = QColor(bg)
        self._tint.setAlpha(210 if dark else 202)
        r = css_radius
        self.setStyleSheet(f"""
            QWidget#connectionsPopup {{ background: transparent; }}
            QLineEdit#connectionsField {{
                background: {field};
                border: 1px solid {border};
                border-radius: {r(9)}px;
                padding: 0px 11px;
                color: {text};
                font-size: 13px;
                selection-background-color: {accent};
                selection-color: #fffaf6;
            }}
            QLineEdit#connectionsField:focus {{ border: 1px solid {accent}; }}
            QListWidget#connectionsList {{
                background: transparent; border: none; outline: none;
            }}
            QListWidget#connectionsList::item {{
                border: none; background: transparent;
            }}
        """)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = QRectF(self._card_rect()).adjusted(0.5, 0.5, -0.5, -0.5)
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
