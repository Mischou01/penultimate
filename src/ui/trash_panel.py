"""Floating glass panel listing recently deleted pages and sections.

An in-window overlay with the same contract as :class:`ShortcutsPanel` — same
``PAD``/card geometry, ``open_animated``/``play_open``/``close_animated``,
``set_backdrop`` and ``contains_global`` — so the host positions and dismisses
it through the machinery that already exists.

The panel only *asks*: restoring and purging are the host's, because they touch
the live notebook.
"""

from __future__ import annotations

import time

from PySide6.QtCore import (
    Qt,
    Signal,
)
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .overlay_panel import OverlayPanel
from ..core.glass_popup import css_color, css_radius
from ..core.emoji_font import font_stack_css
from ..core.sliding_pill import hover_colors
from ..core.smooth_scroll import attach_smooth_scrolling, hide_scrollbars

_DEFAULTS = {
    True: dict(bg="#262624", text="#e8e5dc", muted="#9a978d", accent="#d97757"),
    False: dict(bg="#faf9f5", text="#3d3929", muted="#83827d", accent="#c96442"),
}


def format_age(deleted_at: float, *, now: float | None = None) -> str:
    """A short "how long ago" for a trash entry."""
    seconds = max(0.0, (now if now is not None else time.time()) - deleted_at)
    if seconds < 90:
        return "just now"
    minutes = seconds / 60
    if minutes < 60:
        return f"{round(minutes)} min ago"
    hours = minutes / 60
    if hours < 24:
        count = round(hours)
        return f"{count} hour ago" if count == 1 else f"{count} hours ago"
    days = round(hours / 24)
    return "yesterday" if days == 1 else f"{days} days ago"


class TrashPanel(OverlayPanel):
    """Frosted list of trashed pages and sections, newest first."""

    restore_requested = Signal(str)  # entry uid
    purge_requested = Signal(str)  # entry uid
    empty_requested = Signal()

    CARD_W = 430
    # The list lives in a scroll area, whose size hint is a fixed minimum — so
    # the card is sized from the row count instead. Measured, not guessed: a row
    # is 45px plus the layout's 6px spacing.
    ROW_H = 51
    CHROME_H = 132  # title, intro, footer and the card's own padding

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("trashPanel")
        self._retention_days = 30
        self._row_count = 0
        self._build_ui()

        self.set_theme(True, {})

    def _build_ui(self) -> None:
        inset = self.PAD + 14
        root = QVBoxLayout(self)
        root.setContentsMargins(inset, inset, inset, inset)
        root.setSpacing(10)

        header = QHBoxLayout()
        title = QLabel("Recently Deleted")
        title.setObjectName("trTitle")
        header.addWidget(title)
        header.addStretch()
        close_btn = QToolButton(self)
        close_btn.setObjectName("trClose")
        close_btn.setText("✕")
        close_btn.setFixedSize(26, 26)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.close_animated)
        header.addWidget(close_btn)
        root.addLayout(header)

        self._intro = QLabel("")
        self._intro.setObjectName("trIntro")
        self._intro.setWordWrap(True)
        root.addWidget(self._intro)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        hide_scrollbars(scroll)
        scroll.viewport().setAutoFillBackground(False)
        attach_smooth_scrolling(scroll, px_per_notch=55.0, smoothing=0.25)
        content = QWidget()
        content.setObjectName("trContent")
        scroll.setWidget(content)
        root.addWidget(scroll, stretch=1)

        self._body = QVBoxLayout(content)
        self._body.setContentsMargins(0, 0, 6, 0)  # room for the scrollbar
        self._body.setSpacing(6)

        self._empty_label = QLabel("Nothing here. Deleted pages land in this list.")
        self._empty_label.setObjectName("trEmpty")
        self._empty_label.setWordWrap(True)
        self._body.addWidget(self._empty_label)
        self._body.addStretch()

        footer = QHBoxLayout()
        self._empty_btn = QPushButton("Empty trash")
        self._empty_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._empty_btn.clicked.connect(self.empty_requested.emit)
        footer.addWidget(self._empty_btn)
        footer.addStretch()
        root.addLayout(footer)

    # ── contents ─────────────────────────────────────────────────────
    def set_entries(self, entries: list[dict], *, retention_days: int = 30) -> None:
        """Rebuild the list from :func:`io.trash.list_entries` summaries."""
        self._retention_days = retention_days
        self._row_count = len(entries)
        while self._body.count():
            item = self._body.takeAt(0)
            widget = item.widget()
            if widget is not None and widget is not self._empty_label:
                widget.deleteLater()

        self._intro.setText(
            "Restore a deleted page or section."
            + (
                f" Entries are removed after {retention_days} days."
                if retention_days > 0
                else " Entries are kept until you remove them."
            )
        )
        self._empty_btn.setVisible(bool(entries))

        if not entries:
            self._empty_label.setVisible(True)
            self._body.addWidget(self._empty_label)
            self._body.addStretch()
            return

        self._empty_label.setVisible(False)
        for entry in entries:
            self._body.addWidget(self._build_row(entry))
        self._body.addStretch()

    def _build_row(self, entry: dict) -> QWidget:
        row = QWidget(self)
        row.setObjectName("trRow")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(10, 7, 8, 7)
        layout.setSpacing(8)

        labels = QVBoxLayout()
        labels.setContentsMargins(0, 0, 0, 0)
        labels.setSpacing(1)
        title = QLabel(entry.get("title") or "Untitled")
        title.setObjectName("trRowTitle")
        labels.addWidget(title)
        subtitle = QLabel(self._describe(entry))
        subtitle.setObjectName("trRowSub")
        labels.addWidget(subtitle)
        layout.addLayout(labels, 1)

        uid = entry["uid"]
        restore = QPushButton("Restore")
        restore.setCursor(Qt.CursorShape.PointingHandCursor)
        restore.clicked.connect(lambda _checked, u=uid: self.restore_requested.emit(u))
        layout.addWidget(restore)

        purge = QToolButton(row)
        purge.setObjectName("trPurge")
        purge.setText("✕")
        purge.setFixedSize(24, 24)
        purge.setToolTip("Delete permanently")
        purge.setCursor(Qt.CursorShape.PointingHandCursor)
        purge.clicked.connect(lambda _checked, u=uid: self.purge_requested.emit(u))
        layout.addWidget(purge)
        return row

    @staticmethod
    def _describe(entry: dict) -> str:
        age = format_age(entry.get("deleted_at", 0.0))
        if entry.get("kind") == "section":
            count = entry.get("page_count")
            if count is None:
                return f"Section · {age}"
            pages = "1 page" if count == 1 else f"{count} pages"
            return f"Section · {pages} · {age}"
        origin = entry.get("section_title")
        where = f" from {origin}" if origin else ""
        return f"Page{where} · {age}"

    def preferred_card_height(self) -> int:
        """Height that shows the whole list. The host clamps it to the window."""
        return self.CHROME_H + self.ROW_H * max(1, self._row_count)

    # ── theming / painting ───────────────────────────────────────────
    def set_theme(self, dark: bool, palette: dict) -> None:
        self._dark = dark
        d = _DEFAULTS[dark]

        def p(key, fallback):
            value = palette.get(key) if palette else None
            return value or fallback

        text = p("text", d["text"])
        muted = p("muted_text", d["muted"])
        accent = p("checked_border", d["accent"])

        hover_fill, hover_edge = hover_colors(dark)
        chip_fill = QColor(hover_fill)
        chip_fill.setAlpha(round(hover_fill.alpha() * 0.55))
        chip_edge = QColor(hover_edge)
        chip_edge.setAlpha(round(hover_edge.alpha() * 0.6))
        row_fill = QColor(hover_fill)
        row_fill.setAlpha(round(hover_fill.alpha() * 0.35))

        self._tint = QColor(p("settings_bg", d["bg"]))
        self._tint.setAlpha(208 if dark else 200)
        r = css_radius
        self.setStyleSheet(f"""
            QWidget#trashPanel, QWidget#trContent {{ background: transparent; }}
            QLabel {{
                color: {text};
                font-family: {font_stack_css("'Segoe UI', 'Inter', sans-serif")};
                font-size: 13px;
                background: transparent;
            }}
            QLabel#trTitle {{ font-size: 16px; font-weight: bold; }}
            QLabel#trIntro, QLabel#trEmpty {{ color: {muted}; font-size: 12px; }}
            QWidget#trRow {{
                background: {css_color(row_fill)};
                border: 1px solid {css_color(chip_edge)};
                border-radius: {r(10)}px;
            }}
            QLabel#trRowTitle {{ font-size: 13px; font-weight: 600; }}
            QLabel#trRowSub {{ color: {muted}; font-size: 11px; }}
            QPushButton {{
                background: {css_color(chip_fill)};
                border: 1px solid {css_color(chip_edge)};
                border-radius: {r(8)}px;
                color: {text};
                padding: 5px 11px;
                font-size: 12px;
            }}
            QPushButton:hover {{
                background: {css_color(hover_fill)};
                border-color: {accent};
            }}
            QToolButton#trClose, QToolButton#trPurge {{
                background: transparent; border: none; color: {muted};
                font-size: 13px; border-radius: {r(12)}px;
            }}
            QToolButton#trClose:hover, QToolButton#trPurge:hover {{
                color: {text}; background: {css_color(hover_fill)};
            }}
            QScrollArea {{ border: none; background: transparent; }}
        """)
        self.update()
