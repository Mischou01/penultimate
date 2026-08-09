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

from PyQt6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    pyqtSignal,
)
from PyQt6.QtGui import QColor, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.glass_popup import css_color, css_radius, mean_color, paint_glass, tinted
from ..core.emoji_font import font_stack_css
from ..core.island import paint_shadow
from ..core.sliding_pill import hover_colors, spring_curve
from ..core.smooth_scroll import attach_smooth_scrolling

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


class TrashPanel(QWidget):
    """Frosted list of trashed pages and sections, newest first."""

    closed = pyqtSignal()
    restore_requested = pyqtSignal(str)  # entry uid
    purge_requested = pyqtSignal(str)  # entry uid
    empty_requested = pyqtSignal()

    CARD_W = 430
    PAD = 12  # shadow slack around the card
    RADIUS = 16.0
    FADE_MS = 170
    RISE = 10
    # The list lives in a scroll area, whose size hint is a fixed minimum — so
    # the card is sized from the row count instead. Measured, not guessed: a row
    # is 45px plus the layout's 6px spacing.
    ROW_H = 51
    CHROME_H = 132  # title, intro, footer and the card's own padding

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("trashPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self._retention_days = 30
        self._row_count = 0
        self._build_ui()

        self._backdrop: QPixmap | None = None
        self._backdrop_mean: QColor | None = None
        self._tint = QColor(38, 38, 36, 208)

        self._fade_effect = QGraphicsOpacityEffect(self)
        self._fade_effect.setOpacity(1.0)
        self._fade_effect.setEnabled(False)
        self.setGraphicsEffect(self._fade_effect)

        self._fade = QPropertyAnimation(self._fade_effect, b"opacity", self)
        self._fade.setDuration(self.FADE_MS)
        self._slide = QPropertyAnimation(self, b"pos", self)
        self._slide.setDuration(self.FADE_MS)
        self._transition = QParallelAnimationGroup(self)
        self._transition.addAnimation(self._fade)
        self._transition.addAnimation(self._slide)
        self._transition.finished.connect(self._on_transition_done)
        self._closing = False

        self._dark = True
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
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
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
            count = int(entry.get("page_count", 0))
            pages = "1 page" if count == 1 else f"{count} pages"
            return f"Section · {pages} · {age}"
        origin = entry.get("section_title")
        where = f" from {origin}" if origin else ""
        return f"Page{where} · {age}"

    def preferred_card_height(self) -> int:
        """Height that shows the whole list. The host clamps it to the window."""
        return self.CHROME_H + self.ROW_H * max(1, self._row_count)

    # ── public API (mirrors the shortcuts panel's) ───────────────────
    def is_open(self) -> bool:
        return self.isVisible() and not self._closing

    def card_rect(self) -> QRect:
        return self.rect().adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)

    def card_geometry(self) -> QRect:
        return self.card_rect().translated(self.pos())

    def set_card_size(self, width: int, height: int) -> None:
        self.setFixedSize(width + 2 * self.PAD, height + 2 * self.PAD)

    def move_card(self, x: int, y: int) -> None:
        target = QPoint(x - self.PAD, y - self.PAD)
        if self._slide.state() == QAbstractAnimation.State.Running:
            self._slide.setEndValue(target)
            return
        self.move(target)

    def contains_global(self, pos: QPoint) -> bool:
        return self.card_rect().contains(self.mapFromGlobal(pos))

    def open_animated(self) -> None:
        self._transition.stop()
        self._closing = False
        self._fade_effect.setEnabled(True)
        self._fade_effect.setOpacity(0.0)
        self.show()
        self.raise_()

    def play_open(self) -> None:
        end = self.pos()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide.setStartValue(end - QPoint(0, self.RISE))
        self._slide.setEndValue(end)
        self._slide.setEasingCurve(spring_curve())
        self._transition.start()

    def close_animated(self) -> None:
        if not self.isVisible() or self._closing:
            return
        self._closing = True
        self._transition.stop()
        self._fade_effect.setEnabled(True)
        start = self.pos()
        self._fade.setStartValue(self._fade_effect.opacity())
        self._fade.setEndValue(0.0)
        self._fade.setEasingCurve(QEasingCurve.Type.InCubic)
        self._slide.setStartValue(start)
        self._slide.setEndValue(start - QPoint(0, self.RISE))
        self._slide.setEasingCurve(QEasingCurve.Type.InCubic)
        self._transition.start()

    def set_backdrop(self, pixmap: QPixmap | None) -> None:
        self._backdrop = pixmap
        self._backdrop_mean = mean_color(pixmap)
        self.update()

    def _on_transition_done(self) -> None:
        self._fade_effect.setEnabled(False)
        self._fade_effect.setOpacity(1.0)
        if self._closing:
            self._closing = False
            self.hide()
            self.closed.emit()

    def keyPressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if a0 is not None and a0.key() == Qt.Key.Key_Escape:
            self.close_animated()
            return
        super().keyPressEvent(a0)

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
        scroll_handle = "rgba(255, 255, 255, 60)" if dark else "rgba(61, 57, 41, 60)"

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
            QScrollBar:vertical {{
                border: none;
                background: {"rgba(0, 0, 0, 45)" if dark else "rgba(61, 57, 41, 28)"};
                border-radius: {r(4)}px;
                width: 8px;
                margin: 0px;
            }}
            QScrollBar::handle:vertical {{
                background: {scroll_handle}; min-height: 20px; border-radius: {r(4)}px;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0px;
            }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
                background: transparent;
            }}
        """)
        self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = QRectF(self.card_rect()).adjusted(0.5, 0.5, -0.5, -0.5)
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
