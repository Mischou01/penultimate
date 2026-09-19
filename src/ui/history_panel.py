"""Floating glass panel listing the stored versions of one page.

Same contract as :class:`TrashPanel` and :class:`ShortcutsPanel` — the ``PAD``/
card geometry, ``open_animated``/``play_open``/``close_animated``,
``set_backdrop`` and ``contains_global`` — so the host positions and dismisses
it with the machinery that already exists.

Thumbnails arrive from the host through :meth:`set_thumbnail` rather than being
rendered here: drawing a page means a scene, and the panel has no business
owning one.
"""

from __future__ import annotations

from PySide6.QtCore import (
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .overlay_panel import OverlayPanel
from ..core.glass_popup import css_color, css_radius
from ..core.emoji_font import font_stack_css
from ..core.page_dates import format_when
from ..core.sliding_pill import hover_colors
from ..core.smooth_scroll import attach_smooth_scrolling, hide_scrollbars
from ..io.history import ASSISTANT_LABEL

_DEFAULTS = {
    True: dict(bg="#262624", text="#e8e5dc", muted="#9a978d", accent="#d97757"),
    False: dict(bg="#faf9f5", text="#3d3929", muted="#83827d", accent="#c96442"),
}

THUMB_W = 92
THUMB_H = 64


class _ElidedLabel(QLabel):
    """A one-line label that shortens its text to the width it is given.

    A plain QLabel asks for the width of its whole string, and a row that asks
    for more than the card has pushes its own buttons off the edge — which is
    what a conflict row's "when · where it came from" line did to the Restore
    and discard buttons. This one asks for nothing and fits itself to whatever
    is left over, so the row's thumbnail and buttons always win.

    Eliding has to happen on resize rather than when the text is set: the font
    arrives with the stylesheet, later than the text does, and measuring too
    early cuts against metrics that are not the ones it will be drawn with.
    """

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full = ""
        self.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self.setText(text)  # not QLabel(text, …): that skips the override

    def setText(self, a0: str) -> None:  # noqa: N802 (Qt override)
        self._full = a0
        self.setToolTip(a0)
        super().setText(a0)
        self._fit()

    def resizeEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(a0)
        self._fit()

    def changeEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().changeEvent(a0)
        self._fit()

    def _fit(self) -> None:
        super().setText(
            self.fontMetrics().elidedText(
                self._full, Qt.TextElideMode.ElideRight, self.width()
            )
        )


class HistoryPanel(OverlayPanel):
    """Frosted list of a page's stored versions, newest first."""

    restore_requested = Signal(str)  # version hash, or a conflict-copy key
    discard_requested = Signal(str)  # conflict-copy key

    # Wider than the trash panel's card: a conflict row's line says both when
    # the copy is from and how it got here, and at 430 that sentence had to be
    # cut off mid-word. Rows still elide if a system font runs wider than ours.
    CARD_W = 490
    ROW_H = 84  # thumbnail row plus the layout's spacing
    CAPTION_H = 28  # a group caption plus the layout's spacing
    CHROME_H = 98  # title row, the card's padding, the spacing round the intro

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("historyPanel")
        self._row_count = 0
        self._caption_count = 0
        self._showing_empty = False
        self._thumb_labels: dict[str, QLabel] = {}
        self._build_ui()

        self.set_theme(True, {})

    def _build_ui(self) -> None:
        inset = self.PAD + 14
        root = QVBoxLayout(self)
        root.setContentsMargins(inset, inset, inset, inset)
        root.setSpacing(10)

        header = QHBoxLayout()
        self._title = QLabel("Page History")
        self._title.setObjectName("hiTitle")
        header.addWidget(self._title)
        header.addStretch()
        close_btn = QToolButton(self)
        close_btn.setObjectName("hiClose")
        close_btn.setText("✕")
        close_btn.setFixedSize(26, 26)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.close_animated)
        header.addWidget(close_btn)
        root.addLayout(header)

        self._intro = QLabel("")
        self._intro.setObjectName("hiIntro")
        self._intro.setWordWrap(True)
        root.addWidget(self._intro)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        hide_scrollbars(scroll)
        scroll.viewport().setAutoFillBackground(False)
        attach_smooth_scrolling(scroll, px_per_notch=55.0, smoothing=0.25)
        content = QWidget()
        content.setObjectName("hiContent")
        scroll.setWidget(content)
        root.addWidget(scroll, stretch=1)

        self._body = QVBoxLayout(content)
        self._body.setContentsMargins(0, 0, 6, 0)  # room for the scrollbar
        self._body.setSpacing(6)

        self._empty_label = QLabel(
            "No versions stored yet. Snapshots are taken when you open a "
            "notebook and every so often while you work."
        )
        self._empty_label.setObjectName("hiEmpty")
        self._empty_label.setWordWrap(True)
        self._body.addWidget(self._empty_label)
        self._body.addStretch()

    # ── contents ─────────────────────────────────────────────────────
    def set_versions(
        self,
        page_title: str,
        versions: list[dict],
        *,
        retention_days: int = 7,
        current_label: str = "Current version",
        conflicts: list[dict] | None = None,
    ) -> None:
        """Rebuild the list from :func:`io.history.page_versions` summaries.

        The first row is the live page, unrestorable by definition and there to
        be compared against — without it the newest stored version reads as
        "what the page is", which it is only until the next stroke.

        *conflicts* are copies of this page that arrived from another device
        and could not be merged. They sit directly under the live page because
        that is the comparison being made, and they are the one kind of row
        that can also be thrown away: a stored version expires on its own,
        while a conflict copy sits in the folder until someone decides.

        A copy is emphatically *not* an earlier version of this page, and in a
        list that is otherwise nothing but earlier versions that is the easiest
        thing in the world to misread. So when one is present the list splits
        into two named groups, and the copy's row is tinted with the accent and
        dated "Arrived" rather than with a bare time of day.
        """
        conflicts = conflicts or []
        self._title.setText(page_title or "Page History")
        self._row_count = len(versions) + len(conflicts) + 1
        self._caption_count = 2 if conflicts else 0
        self._thumb_labels.clear()
        while self._body.count():
            item = self._body.takeAt(0)
            widget = item.widget()
            if widget is not None and widget is not self._empty_label:
                widget.deleteLater()

        self._intro.setText(
            "Restore an earlier version of this page."
            + (
                f" Versions are kept for {retention_days} days."
                if retention_days > 0
                else " Versions are kept until you clear them."
            )
            + (
                " A copy of this page also arrived from another device — that"
                " is how the page stands over there, not an earlier version of"
                " yours. Keep whichever one you want."
                if conflicts
                else ""
            )
        )

        self._body.addWidget(self._build_row(None, current_label, ""))
        if conflicts:
            self._body.addWidget(self._build_caption("From another device"))
        for conflict in conflicts:
            self._body.addWidget(
                self._build_row(
                    conflict["key"],
                    # "Arrived", never a bare time: the times in every other row
                    # are this device's own past, and the one thing this row has
                    # to say for itself is that it is not one of those.
                    f"Arrived {format_when(conflict.get('modified_at', 0.0))}",
                    # No file size here, unlike a stored version: how big the
                    # copy is decides nothing, and the row only has one line to
                    # spend — better spent on where it came from.
                    conflict.get("origin", ""),
                    kind="conflict",
                )
            )
        if conflicts:
            self._body.addWidget(self._build_caption("Earlier versions on this device"))
        self._showing_empty = not versions
        if versions:
            self._empty_label.setVisible(False)
            for version in versions:
                # A version an assistant wrote through the MCP server sits in
                # the timeline where it happened — it *is* part of this page's
                # past, unlike a conflict copy — but it says so, and wears the
                # same tint, because nobody at this machine typed it.
                by_assistant = version.get("label") == ASSISTANT_LABEL
                size = _size_label(int(version.get("size", 0)))
                self._body.addWidget(
                    self._build_row(
                        version["hash"],
                        format_when(version.get("created_at", 0.0)),
                        f"❖ MCP · {size}" if by_assistant else size,
                        kind="assistant" if by_assistant else "version",
                    )
                )
        else:
            self._empty_label.setVisible(True)
            self._body.addWidget(self._empty_label)
        self._body.addStretch()

    def _build_caption(self, text: str) -> QWidget:
        caption = QLabel(text, self)
        caption.setObjectName("hiCaption")
        return caption

    def _build_row(
        self,
        digest: str | None,
        when: str,
        detail: str,
        *,
        # "version" (this device's own past), "assistant" (a version written
        # through the MCP server) or "conflict" (a copy from another device).
        # The last two are tinted, because neither is something the person at
        # this machine typed — but only a conflict copy is a *file* sitting in
        # the folder waiting to be kept or thrown away.
        kind: str = "version",
    ) -> QWidget:
        row = QWidget(self)
        row.setObjectName("hiRow" if kind == "version" else "hiRowSynced")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(10)

        thumb = QLabel(row)
        thumb.setObjectName("hiThumb")
        thumb.setFixedSize(THUMB_W, THUMB_H)
        thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(thumb)
        self._thumb_labels[digest or ""] = thumb

        labels = QVBoxLayout()
        labels.setContentsMargins(0, 0, 0, 0)
        labels.setSpacing(1)
        title = _ElidedLabel(when, row)
        title.setObjectName("hiRowTitle")
        labels.addWidget(title)
        subtitle = _ElidedLabel(detail, row)
        subtitle.setObjectName("hiRowSub")
        subtitle.setVisible(bool(detail))
        labels.addWidget(subtitle)
        layout.addLayout(labels, 1)

        if digest is not None:
            restore = QPushButton("Keep this" if kind == "conflict" else "Restore")
            restore.setCursor(Qt.CursorShape.PointingHandCursor)
            restore.clicked.connect(
                lambda _checked, h=digest: self.restore_requested.emit(h)
            )
            layout.addWidget(restore)
            if kind == "conflict":
                discard = QToolButton(row)
                discard.setObjectName("hiDiscard")
                discard.setText("✕")
                discard.setFixedSize(24, 24)
                discard.setToolTip("Throw this copy away")
                discard.setCursor(Qt.CursorShape.PointingHandCursor)
                discard.clicked.connect(
                    lambda _checked, h=digest: self.discard_requested.emit(h)
                )
                layout.addWidget(discard)
        return row

    def set_thumbnail(self, digest: str, pixmap: QPixmap) -> None:
        """Fill in one row's preview. Unknown digests are ignored on purpose:
        thumbnails arrive asynchronously and the list may have moved on."""
        label = self._thumb_labels.get(digest)
        if label is not None:
            label.setPixmap(pixmap)

    def version_hashes(self) -> list[str]:
        """Row order, live page first (as ``""``) — the host's render queue."""
        return list(self._thumb_labels)

    def preferred_card_height(self) -> int:
        """Height that shows the whole list. The host clamps it to the window.

        The two paragraphs are measured rather than assumed. Both of them wrap,
        and both change length with what the list holds — the intro gains a
        sentence when a copy is waiting, and the "nothing stored yet" line only
        exists when there are no versions. A constant that was right for the
        common case quietly clipped the bottom row in the others.

        Rows are still estimated: they are one line each by construction, and
        ``ROW_H`` has the slack to prove it.
        """
        text_w = self.CARD_W - 2 * (self.PAD + 14)
        height = self.CHROME_H + self._intro.heightForWidth(text_w)
        height += self.ROW_H * max(1, self._row_count)
        height += self.CAPTION_H * self._caption_count
        if self._showing_empty:
            # The body keeps a margin clear for the scrollbar.
            height += self._empty_label.heightForWidth(text_w - 6)
            height += self._body.spacing()
        return height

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
        # The one row in the list that is not this device's own past wears the
        # accent, so it is told apart before a word of it has been read.
        synced_fill = QColor(accent)
        synced_fill.setAlpha(34 if dark else 26)
        synced_edge = QColor(accent)
        synced_edge.setAlpha(150 if dark else 130)
        thumb_fill = "rgba(255, 255, 255, 22)" if dark else "rgba(255, 255, 255, 190)"

        self._tint = QColor(p("settings_bg", d["bg"]))
        self._tint.setAlpha(208 if dark else 200)
        r = css_radius
        self.setStyleSheet(f"""
            QWidget#historyPanel, QWidget#hiContent {{ background: transparent; }}
            QLabel {{
                color: {text};
                font-family: {font_stack_css("'Segoe UI', 'Inter', sans-serif")};
                font-size: 13px;
                background: transparent;
            }}
            QLabel#hiTitle {{ font-size: 16px; font-weight: bold; }}
            QLabel#hiIntro, QLabel#hiEmpty {{ color: {muted}; font-size: 12px; }}
            QWidget#hiRow {{
                background: {css_color(row_fill)};
                border: 1px solid {css_color(chip_edge)};
                border-radius: {r(10)}px;
            }}
            QWidget#hiRowSynced {{
                background: {css_color(synced_fill)};
                border: 1px solid {css_color(synced_edge)};
                border-radius: {r(10)}px;
            }}
            QLabel#hiCaption {{
                color: {muted};
                font-size: 11px;
                font-weight: 600;
                margin: 4px 2px 0px 2px;
            }}
            QLabel#hiThumb {{
                background: {thumb_fill};
                border: 1px solid {css_color(chip_edge)};
                border-radius: {r(6)}px;
            }}
            QLabel#hiRowTitle {{ font-size: 13px; font-weight: 600; }}
            QLabel#hiRowSub {{ color: {muted}; font-size: 11px; }}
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
            QToolButton#hiClose, QToolButton#hiDiscard {{
                background: transparent; border: none; color: {muted};
                font-size: 13px; border-radius: {r(12)}px;
            }}
            QToolButton#hiClose:hover, QToolButton#hiDiscard:hover {{
                color: {text}; background: {css_color(hover_fill)};
            }}
            QScrollArea {{ border: none; background: transparent; }}
        """)
        self.update()

def _size_label(size: int) -> str:
    if size <= 0:
        return ""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.0f} KB"
    return f"{size / (1024 * 1024):.1f} MB"
