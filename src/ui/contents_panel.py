"""The Files & links panel: what the current page holds and is linked to.

A glass card at the canvas's right edge. The host fills it with the groups
:func:`core.page_contents.collect` finds and does everything a row asks for:
going there, opening the original, saving a copy.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.emoji_font import font_stack_css
from ..core.glass_popup import css_color, css_radius
from ..core.hidpi import blank_pixmap
from ..core.page_contents import Entry, Group
from ..core.smooth_scroll import attach_smooth_scrolling, hide_scrollbars
from ..core.theme import SANS, Theme, build
from .history_panel import _ElidedLabel
from .overlay_panel import OverlayPanel
from .palette_glyphs import paint_glyph

THUMB = 38
_ICON = 16
_HELD_MS = 1600  # as long as the flash on the page

# What each kind of row offers besides a click on it: (action, glyph, tooltip).
_ACTIONS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "pdf": (
        ("open", "open_outside", "Open original"),
        ("save", "save_copy", "Save a copy"),
    ),
    "web": (
        ("open", "open_outside", "Open in browser"),
        ("copy", "export_copy", "Copy link"),
    ),
    "page": (("beside", "split_view", "Open beside"),),
    "section": (),
}
_ACTIONS["image"] = _ACTIONS["pdf"]


def _glyph(key: str, color: QColor) -> QPixmap:
    pixmap = blank_pixmap(_ICON)
    painter = QPainter(pixmap)
    paint_glyph(painter, QRectF(0, 0, _ICON, _ICON), key, color)
    painter.end()
    return pixmap


class _Row(QFrame):
    """One entry; a click anywhere but on its buttons goes there."""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("coRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)

    def set_held(self, on: bool) -> None:
        self.setProperty("held", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        event.accept()  # or the release goes to whoever took the press

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(
            event.position().toPoint()
        ):
            self.clicked.emit()

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
            return
        super().keyPressEvent(event)


class ContentsPanel(OverlayPanel):
    """The current page's files, web links and page links, grouped."""

    activated = Signal(object)  # Entry
    action_requested = Signal(str, object)  # "open" | "save" | "copy" | "beside", Entry

    CARD_W = 336
    CAPTION_H = 30
    TALL_ROW_H = 52
    ROW_H = 46
    CHROME_H = 62  # the title row and the card's own padding
    EMPTY_H = 70

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("contentsPanel")
        self._groups: list[Group] = []
        self._rows: dict[Entry, _Row] = {}
        self._thumbs: dict[str, QPixmap] = {}  # media uid → picture
        self._thumb_labels: dict[str, QLabel] = {}
        self._ink = QColor("#b7b5a9")
        self._accent = QColor("#d97757")

        inset = self.PAD + 10
        root = QVBoxLayout(self)
        root.setContentsMargins(inset, inset, inset, inset)
        root.setSpacing(6)
        header = QHBoxLayout()
        header.setContentsMargins(8, 0, 0, 0)
        title = QLabel("Files & links")
        title.setObjectName("coTitle")
        header.addWidget(title)
        header.addStretch()
        close = QToolButton(self)
        close.setObjectName("coClose")
        close.setText("✕")
        close.setFixedSize(26, 26)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(self.close_animated)
        header.addWidget(close)
        root.addLayout(header)

        self._scroll = scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        hide_scrollbars(scroll)
        scroll.viewport().setAutoFillBackground(False)
        attach_smooth_scrolling(scroll, px_per_notch=55.0, smoothing=0.25)
        content = QWidget()
        content.setObjectName("coContent")
        scroll.setWidget(content)
        root.addWidget(scroll, stretch=1)
        self._body = QVBoxLayout(content)
        self._body.setContentsMargins(0, 0, 0, 0)
        self._body.setSpacing(0)

        self.set_theme(build(dark=True))

    # ── contents ─────────────────────────────────────────────────────
    def set_groups(self, groups: list[Group]) -> bool:
        """Show *groups*. False when they are already what is on screen."""
        if groups == self._groups and self._body.count():
            return False
        self._groups = groups
        self._rebuild()
        return True

    def files(self) -> list[Entry]:
        return [e for g in self._groups for e in g.entries if e.kind in ("pdf", "image")]

    def _rebuild(self) -> None:
        at = self._scroll.verticalScrollBar().value()
        while self._body.count():
            widget = self._body.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        self._rows.clear()
        self._thumb_labels.clear()
        if not self._groups:
            empty = QLabel("This page has no files or links yet.")
            empty.setObjectName("coEmpty")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setFixedHeight(self.EMPTY_H)
            self._body.addWidget(empty)
        for group in self._groups:
            self._body.addWidget(self._caption(group))
            for entry in group.entries:
                self._body.addWidget(self._row(entry))
        self._body.addStretch()
        QTimer.singleShot(0, self, lambda: self._scroll.verticalScrollBar().setValue(at))

    def _caption(self, group: Group) -> QWidget:
        caption = QWidget()
        caption.setFixedHeight(self.CAPTION_H)
        line = QHBoxLayout(caption)
        line.setContentsMargins(8, 8, 10, 2)
        name = QLabel(group.title)
        name.setObjectName("coCaption")
        total = QLabel(str(len(group.entries)))
        total.setObjectName("coCount")
        line.addWidget(name)
        line.addStretch()
        line.addWidget(total)
        return caption

    def _row(self, entry: Entry) -> _Row:
        row = _Row()
        row.setAccessibleName(entry.name)
        is_file = entry.kind in ("pdf", "image")
        pictured = is_file or entry.kind == "web"
        row.setFixedHeight(self.TALL_ROW_H if pictured else self.ROW_H)
        line = QHBoxLayout(row)
        line.setContentsMargins(8, 0, 4, 0)
        line.setSpacing(2)
        if pictured:
            thumb = QLabel(row)
            thumb.setObjectName("coThumb")
            thumb.setFixedSize(THUMB, THUMB)
            thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
            picture = self._thumbs.get(entry.uid) if is_file else None
            thumb.setPixmap(picture or _glyph("page" if is_file else "web", self._ink))
            line.addWidget(thumb)
            line.addSpacing(8)
            if is_file:
                self._thumb_labels[entry.uid] = thumb

        labels = QVBoxLayout()
        labels.setSpacing(0)
        labels.addStretch()
        name = _ElidedLabel(entry.name, row)
        name.setTextFormat(Qt.TextFormat.PlainText)
        labels.addWidget(name)
        if entry.detail:
            detail = _ElidedLabel(entry.detail, row)
            detail.setTextFormat(Qt.TextFormat.PlainText)
            detail.setObjectName("coDetail")
            labels.addWidget(detail)
        labels.addStretch()
        line.addLayout(labels, 1)

        for action, glyph, tip in _ACTIONS[entry.kind]:
            button = QToolButton(row)
            button.setObjectName("coAction")
            button.setFixedSize(32, 32)
            button.setIconSize(QSize(_ICON, _ICON))
            button.setIcon(QIcon(_glyph(glyph, self._ink)))
            button.setToolTip(tip)
            button.setAccessibleName(f"{tip}: {entry.name}")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(
                lambda _checked=False, a=action, b=button: self._act(a, entry, b)
            )
            line.addWidget(button)

        row.clicked.connect(lambda: self.activated.emit(entry))
        self._rows[entry] = row
        return row

    def _act(self, action: str, entry: Entry, button: QToolButton) -> None:
        if action == "copy":  # nothing else on screen says it worked
            icon = button.icon()
            button.setIcon(QIcon(_glyph("done", self._accent)))
            QTimer.singleShot(_HELD_MS, button, lambda: button.setIcon(icon))
        self.action_requested.emit(action, entry)

    def hold(self, entry: Entry) -> None:
        """Keep *entry*'s row lit while its place on the page flashes."""
        row = self._rows.get(entry)
        if row is None:
            return
        for other in self._rows.values():
            if other.property("held"):
                other.set_held(False)
        row.set_held(True)
        QTimer.singleShot(_HELD_MS, row, lambda: row.set_held(False))

    def has_thumbnail(self, uid: str) -> bool:
        return uid in self._thumbs

    def set_thumbnail(self, uid: str, source: QPixmap) -> None:
        """Fill *uid*'s tile with *source*, cropped to its top and middle."""
        if source.isNull():
            return
        tile = blank_pixmap(THUMB)
        side = THUMB * tile.devicePixelRatio()
        scaled = source.scaled(
            round(side),
            round(side),
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        painter = QPainter(tile)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(0, 0, THUMB, THUMB), 6, 6)
        painter.setClipPath(shape)
        painter.drawPixmap(
            QRectF(0, 0, THUMB, THUMB),
            scaled,
            QRectF((scaled.width() - side) / 2.0, 0, side, side),
        )
        painter.end()
        self._thumbs[uid] = tile
        label = self._thumb_labels.get(uid)
        if label is not None:
            label.setPixmap(tile)

    def forget_thumbnails(self) -> None:
        self._thumbs.clear()

    def preferred_card_height(self) -> int:
        """Height that shows every row. The host clamps it to the window."""
        if not self._groups:
            return self.CHROME_H + self.EMPTY_H
        return self.CHROME_H + sum(
            self.CAPTION_H
            + sum(
                self.ROW_H if e.kind in ("page", "section") else self.TALL_ROW_H
                for e in group.entries
            )
            for group in self._groups
        )

    # ── theming ──────────────────────────────────────────────────────
    def set_theme(self, theme: Theme) -> None:
        super().set_theme(theme)
        t = theme
        r = css_radius
        self._ink = QColor(t.muted)
        self._accent = QColor(t.accent)
        self.setStyleSheet(f"""
            QWidget#contentsPanel, QWidget#coContent {{ background: transparent; }}
            QLabel {{
                color: {t.text};
                font-family: {font_stack_css(SANS)};
                font-size: 13px;
                background: transparent;
            }}
            QLabel#coTitle {{ font-size: 16px; font-weight: bold; }}
            QLabel#coCaption {{ color: {t.muted}; font-size: 12px; font-weight: 600; }}
            QLabel#coCount, QLabel#coDetail {{ color: {t.muted}; font-size: 12px; }}
            QLabel#coEmpty {{ color: {t.muted}; }}
            QLabel#coThumb {{
                background: {css_color(t.chip_fill)}; border-radius: {r(6)}px;
            }}
            QFrame#coRow {{
                background: transparent; border: 1px solid transparent;
                border-radius: {r(10)}px;
            }}
            QFrame#coRow:hover {{ background: {css_color(t.row_fill)}; }}
            QFrame#coRow:focus {{ border-color: {t.accent}; }}
            QFrame#coRow[held="true"] {{ background: {css_color(t.pill_fill)}; }}
            QToolButton {{
                background: transparent; border: none; color: {t.muted};
                border-radius: {r(8)}px;
            }}
            QToolButton#coClose {{ font-size: 13px; border-radius: {r(12)}px; }}
            QToolButton:hover, QToolButton:focus {{
                color: {t.text}; background: {css_color(t.hover_fill)};
            }}
            QScrollArea {{ border: none; background: transparent; }}
        """)
        if self._body.count():
            self._rebuild()  # the icons are drawn in the theme's ink
