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
    QEvent,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QPainter, QPixmap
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
from ..core.smooth_scroll import attach_smooth_scrolling, hide_scrollbars
from ..core.theme import SANS, Theme, build
from ..core.hidpi import blank_pixmap
from ..io.history import ASSISTANT_LABEL, OVERRULED_LABEL, SYNC_LABEL
from .palette_glyphs import paint_glyph

DEVICE_KINDS = ("phone", "tablet", "laptop", "desktop")
_DEVICE_ICON = 14


def device_of(version: dict) -> tuple[str, str]:
    """(kind, name) of the device a version was last edited on; kind is ""
    when the page didn't say (written before pages recorded it)."""
    device = version.get("edited_on")
    if not isinstance(device, dict):
        return "", ""
    kind = device.get("kind") if device.get("kind") in DEVICE_KINDS else ""
    name = device.get("name") if isinstance(device.get("name"), str) else ""
    return kind, name.strip()


def device_pixmap(kind: str, color: QColor) -> QPixmap:
    pixmap = blank_pixmap(_DEVICE_ICON)
    painter = QPainter(pixmap)
    scale = _DEVICE_ICON / 16.0
    painter.scale(scale, scale)
    paint_glyph(painter, QRectF(0, 0, 16, 16), f"device-{kind}", color)
    painter.end()
    return pixmap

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


class _Row(QWidget):
    """One version in the list; a click picks it for the preview."""

    clicked = Signal(str)

    def __init__(self, digest: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.digest = digest
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.digest)
            event.accept()
            return
        super().mousePressEvent(event)


class HistoryPanel(OverlayPanel):
    """A page's stored versions, newest first, beside a large preview of the
    one picked.

    The list on the left is for finding a version, the preview on the right is
    for judging it: a 92 px thumbnail can tell two versions apart, but not
    whether the one you want is the one under the pointer. The actions for the
    picked version (Restore, or Keep/Discard for a copy) sit under the preview.
    """

    restore_requested = Signal(str)  # version hash, or a conflict-copy key
    discard_requested = Signal(str)  # conflict-copy key
    # The host renders the picked version at preview_size() and hands it back
    # through set_preview: drawing a page means a scene, which the panel
    # has no business owning.
    preview_requested = Signal(str)

    MAX_W = 1120
    MIN_W = 720
    LIST_W = 330

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("historyPanel")
        self._thumb_labels: dict[str, QLabel] = {}
        self._rows: dict[str, _Row] = {}
        self._info: dict[str, dict] = {}
        self._device_icons: list[QLabel] = []
        self._muted = QColor("#888888")
        self._selected: str | None = None
        self._preview_digest: str | None = None
        self._showing_empty = False
        # A resize asks for a sharper preview, once it has stopped.
        self._rerender = QTimer(self)
        self._rerender.setSingleShot(True)
        self._rerender.setInterval(120)
        self._rerender.timeout.connect(self._request_preview)
        self._build_ui()

        self.set_theme(build(dark=True))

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

        split = QHBoxLayout()
        split.setSpacing(16)
        root.addLayout(split, stretch=1)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setFixedWidth(self.LIST_W)
        hide_scrollbars(scroll)
        scroll.viewport().setAutoFillBackground(False)
        attach_smooth_scrolling(scroll, px_per_notch=55.0, smoothing=0.25)
        content = QWidget()
        content.setObjectName("hiContent")
        scroll.setWidget(content)
        split.addWidget(scroll)
        self._scroll = scroll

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

        pane = QVBoxLayout()
        pane.setSpacing(10)
        split.addLayout(pane, stretch=1)
        self._preview = QLabel(self)
        self._preview.setObjectName("hiPreview")
        self._preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self._preview.setMinimumSize(200, 160)
        self._preview.installEventFilter(self)
        pane.addWidget(self._preview, stretch=1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self._preview_device = QLabel(self)
        self._preview_device.setObjectName("hiPreviewDevice")
        self._preview_device.setFixedSize(_DEVICE_ICON, _DEVICE_ICON)
        self._preview_device.hide()
        footer.addWidget(self._preview_device)
        self._caption = _ElidedLabel("", self)
        self._caption.setObjectName("hiPreviewCaption")
        footer.addWidget(self._caption, 1)
        self._discard_btn = QPushButton("Discard copy", self)
        self._discard_btn.setObjectName("hiDiscard")
        self._discard_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._discard_btn.setToolTip("Throw this copy away; the page stays as it is")
        self._discard_btn.clicked.connect(self._discard_selected)
        footer.addWidget(self._discard_btn)
        self._restore_btn = QPushButton("Restore", self)
        self._restore_btn.setObjectName("hiRestore")
        self._restore_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._restore_btn.clicked.connect(self._restore_selected)
        footer.addWidget(self._restore_btn)
        pane.addLayout(footer)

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
        that can also be thrown away. A copy is *not* an earlier version of
        this page, so when one is present the list splits into two named
        groups, and the copy's row is tinted and dated "Arrived".

        The picked row survives a rebuild when it is still there; otherwise a
        waiting copy is picked, else the newest stored version, else the page.
        """
        conflicts = conflicts or []
        previous = self._selected
        self._title.setText(page_title or "Page History")
        self._thumb_labels.clear()
        self._rows.clear()
        self._info.clear()
        self._device_icons.clear()
        while self._body.count():
            item = self._body.takeAt(0)
            widget = item.widget()
            if widget is not None and widget is not self._empty_label:
                widget.deleteLater()

        self._intro.setText(
            "Pick a version to see it large."
            + (
                f" Versions are kept for {retention_days} days."
                if retention_days > 0
                else " Versions are kept until you clear them."
            )
            + (
                " A copy of this page also arrived from another device and"
                " couldn't be merged — that is how the page stands over there,"
                " not an earlier version of yours. Keep whichever one you want."
                if conflicts
                else ""
            )
        )

        self._add_row("", current_label, "", kind="current",
                      caption=f"{current_label} — what the page holds now")
        if conflicts:
            self._body.addWidget(self._build_caption("From another device"))
        for conflict in conflicts:
            device, device_name = device_of(conflict)
            when = f"Arrived {format_when(conflict.get('modified_at', 0.0))}"
            origin = conflict.get("origin", "")
            self._add_row(
                conflict["key"],
                # "Arrived", never a bare time: the times in every other row
                # are this device's own past, and this one is not.
                when,
                origin,
                kind="conflict",
                device=device,
                device_name=device_name,
                caption=" · ".join(p for p in (when, device_name, origin) if p),
            )
        if conflicts:
            self._body.addWidget(self._build_caption("Earlier versions on this device"))
        self._showing_empty = not versions
        if versions:
            self._empty_label.setVisible(False)
            for version in versions:
                # A version an assistant wrote through the MCP server sits in
                # the timeline where it happened, but says so.
                by_assistant = version.get("label") == ASSISTANT_LABEL
                size = _size_label(int(version.get("size", 0)))
                device, device_name = device_of(version)
                label = (
                    "❖ MCP"
                    if by_assistant
                    else "⇄ Before sync"
                    if version.get("label") == SYNC_LABEL
                    else "⇄ Replaced by sync"
                    if version.get("label") == OVERRULED_LABEL
                    else ""
                )
                when = format_when(version.get("created_at", 0.0))
                # One short line in the list: the icon says which device, and
                # what happened says more than the size, so it takes its place.
                self._add_row(
                    version["hash"],
                    when,
                    label or size,
                    kind="assistant" if by_assistant else "version",
                    device=device,
                    device_name=device_name,
                    caption=" · ".join(p for p in (when, device_name, label, size) if p),
                )
        else:
            self._empty_label.setVisible(True)
            self._body.addWidget(self._empty_label)
        self._body.addStretch()

        order = list(self._rows)
        if previous in self._rows:
            pick = previous
        elif conflicts:
            pick = conflicts[0]["key"]
        else:
            pick = order[1] if len(order) > 1 else ""
        self._selected = None
        self._preview_digest = None
        self.select(pick)

    def _build_caption(self, text: str) -> QWidget:
        caption = QLabel(text, self)
        caption.setObjectName("hiCaption")
        return caption

    def _add_row(
        self,
        digest: str,
        when: str,
        detail: str,
        *,
        # "current" (the live page), "version" (this device's own past),
        # "assistant" (written through the MCP server) or "conflict" (a copy
        # from another device). The last two are tinted: nobody at this
        # machine typed them.
        kind: str = "version",
        device: str = "",
        device_name: str = "",
        caption: str = "",
    ) -> None:
        row = _Row(digest, self)
        row.setObjectName("hiRowSynced" if kind in ("conflict", "assistant") else "hiRow")
        row.clicked.connect(self.select)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(10)

        thumb = QLabel(row)
        thumb.setObjectName("hiThumb")
        thumb.setFixedSize(THUMB_W, THUMB_H)
        thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(thumb)
        self._thumb_labels[digest] = thumb

        labels = QVBoxLayout()
        labels.setContentsMargins(0, 0, 0, 0)
        labels.setSpacing(1)
        title = _ElidedLabel(when, row)
        title.setObjectName("hiRowTitle")
        labels.addWidget(title)
        subtitle = _ElidedLabel(detail, row)
        subtitle.setObjectName("hiRowSub")
        subtitle.setVisible(bool(detail))
        if device:
            line = QHBoxLayout()
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(4)
            icon = QLabel(row)
            icon.setObjectName("hiDevice")
            icon.setFixedSize(_DEVICE_ICON, _DEVICE_ICON)
            icon.setToolTip(f"Last edited on {device_name or 'a ' + device}")
            icon.setProperty("device", device)
            icon.setPixmap(device_pixmap(device, self._muted))
            self._device_icons.append(icon)
            line.addWidget(icon)
            line.addWidget(subtitle, 1)
            labels.addLayout(line)
        else:
            labels.addWidget(subtitle)
        layout.addLayout(labels, 1)

        self._rows[digest] = row
        self._info[digest] = {"kind": kind, "device": device, "caption": caption}
        self._body.addWidget(row)

    # ── picking ──────────────────────────────────────────────────────
    def selected(self) -> str | None:
        return self._selected

    def select(self, digest: str) -> None:
        """Pick *digest*'s row: light it, fill the preview, offer its actions."""
        if digest not in self._rows or digest == self._selected:
            return
        old = self._rows.get(self._selected) if self._selected is not None else None
        self._selected = digest
        for row, on in ((old, False), (self._rows[digest], True)):
            if row is not None:
                row.setProperty("picked", on)
                row.style().unpolish(row)
                row.style().polish(row)
        self._scroll.ensureWidgetVisible(self._rows[digest], 0, 12)

        info = self._info[digest]
        self._caption.setText(info["caption"])
        device = info["device"]
        self._preview_device.setVisible(bool(device))
        self._preview_device.setProperty("device", device)
        if device:
            self._preview_device.setPixmap(device_pixmap(device, self._muted))
        kind = info["kind"]
        self._restore_btn.setVisible(kind != "current")
        self._restore_btn.setText("Keep this" if kind == "conflict" else "Restore")
        self._discard_btn.setVisible(kind == "conflict")

        # The small picture, stretched, until the sharp one arrives.
        thumb = self._thumb_labels[digest].pixmap()
        self._preview_digest = None
        if thumb is not None and not thumb.isNull():
            self._show_preview(thumb)
        else:
            self._preview.clear()
        self._request_preview()

    def _request_preview(self) -> None:
        if self._selected is not None and self._preview.width() > 0:
            self.preview_requested.emit(self._selected)

    def _restore_selected(self) -> None:
        if self._selected:
            self.restore_requested.emit(self._selected)

    def _discard_selected(self) -> None:
        if self._selected and self._info[self._selected]["kind"] == "conflict":
            self.discard_requested.emit(self._selected)

    def keyPressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if a0 is not None and a0.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down) and self._rows:
            order = list(self._rows)
            index = order.index(self._selected) if self._selected in order else 0
            step = -1 if a0.key() == Qt.Key.Key_Up else 1
            self.select(order[max(0, min(len(order) - 1, index + step))])
            return
        super().keyPressEvent(a0)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 (Qt override)
        if watched is self._preview and event.type() == QEvent.Type.Resize:
            pixmap = self._preview.pixmap()
            if pixmap is not None and not pixmap.isNull():
                self._show_preview(self._preview_source or pixmap)
            self._rerender.start()
        return super().eventFilter(watched, event)

    # ── pictures from the host ───────────────────────────────────────
    def set_thumbnail(self, digest: str, pixmap: QPixmap) -> None:
        """Fill in one row's picture. Unknown digests are ignored on purpose:
        thumbnails arrive asynchronously and the list may have moved on."""
        label = self._thumb_labels.get(digest)
        if label is None:
            return
        label.setPixmap(pixmap)
        if digest == self._selected and self._preview_digest is None:
            self._show_preview(pixmap)

    def preview_size(self) -> QSize:
        return self._preview.size()

    def set_preview(self, digest: str, pixmap: QPixmap) -> None:
        """The picked version, drawn at :meth:`preview_size`; ignored when the
        pick has moved on since it was asked for."""
        if digest != self._selected:
            return
        self._preview_digest = digest
        self._show_preview(pixmap)

    _preview_source: QPixmap | None = None

    def _show_preview(self, pixmap: QPixmap) -> None:
        self._preview_source = pixmap
        dpr = pixmap.devicePixelRatio() or 1.0
        logical = pixmap.size() / dpr
        box = self._preview.size()
        if logical.width() > box.width() or logical.height() > box.height() or (
            logical.width() < box.width() * 0.9 and logical.height() < box.height() * 0.9
        ):
            pixmap = pixmap.scaled(
                box * dpr,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            pixmap.setDevicePixelRatio(dpr)
        self._preview.setPixmap(pixmap)

    def version_hashes(self) -> list[str]:
        """Row order, live page first (as ``""``) — the host's render queue."""
        return list(self._thumb_labels)

    # ── theming / painting ───────────────────────────────────────────
    def set_theme(self, theme: Theme) -> None:
        super().set_theme(theme)
        t = theme
        self._muted = QColor(t.muted)
        for icon in [*self._device_icons, self._preview_device]:
            if icon.property("device"):
                icon.setPixmap(device_pixmap(icon.property("device"), self._muted))
        # The one row in the list that is not this device's own past wears the
        # accent, so it is told apart before a word of it has been read.
        synced_fill = QColor(t.accent)
        synced_fill.setAlpha(34 if t.dark else 26)
        synced_edge = QColor(t.accent)
        synced_edge.setAlpha(150 if t.dark else 130)
        thumb_fill = "rgba(255, 255, 255, 22)" if t.dark else "rgba(255, 255, 255, 190)"
        picked_edge = QColor(t.accent)
        picked_edge.setAlpha(120)
        accent_text = "#ffffff" if QColor(t.accent).lightnessF() < 0.6 else "#1f1e1d"
        r = css_radius
        self.setStyleSheet(f"""
            QWidget#historyPanel, QWidget#hiContent {{ background: transparent; }}
            QLabel {{
                color: {t.text};
                font-family: {font_stack_css(SANS)};
                font-size: 13px;
                background: transparent;
            }}
            QLabel#hiTitle {{ font-size: 16px; font-weight: bold; }}
            QLabel#hiIntro, QLabel#hiEmpty {{ color: {t.muted}; font-size: 12px; }}
            QWidget#hiRow {{
                background: {css_color(t.row_fill)};
                border: 1px solid {css_color(t.chip_edge)};
                border-radius: {r(10)}px;
            }}
            QWidget#hiRowSynced {{
                background: {css_color(synced_fill)};
                border: 1px solid {css_color(synced_edge)};
                border-radius: {r(10)}px;
            }}
            QWidget#hiRow:hover, QWidget#hiRowSynced:hover {{
                border-color: {css_color(picked_edge)};
            }}
            QWidget#hiRow[picked="true"], QWidget#hiRowSynced[picked="true"] {{
                border: 2px solid {t.accent};
            }}
            QLabel#hiPreview {{
                background: {thumb_fill};
                border: 1px solid {css_color(t.chip_edge)};
                border-radius: {r(12)}px;
            }}
            QLabel#hiPreviewCaption {{ color: {t.muted}; font-size: 12px; }}
            QPushButton#hiRestore {{
                background: {t.accent};
                border-color: {t.accent};
                color: {accent_text};
                font-weight: 600;
                padding: 6px 16px;
            }}
            QLabel#hiCaption {{
                color: {t.muted};
                font-size: 11px;
                font-weight: 600;
                margin: 4px 2px 0px 2px;
            }}
            QLabel#hiThumb {{
                background: {thumb_fill};
                border: 1px solid {css_color(t.chip_edge)};
                border-radius: {r(6)}px;
            }}
            QLabel#hiRowTitle {{ font-size: 13px; font-weight: 600; }}
            QLabel#hiRowSub {{ color: {t.muted}; font-size: 11px; }}
            QPushButton {{
                background: {css_color(t.chip_fill)};
                border: 1px solid {css_color(t.chip_edge)};
                border-radius: {r(8)}px;
                color: {t.text};
                padding: 5px 11px;
                font-size: 12px;
            }}
            QPushButton:hover {{
                background: {css_color(t.hover_fill)};
                border-color: {t.accent};
            }}
            QToolButton#hiClose {{
                background: transparent; border: none; color: {t.muted};
                font-size: 13px; border-radius: {r(12)}px;
            }}
            QToolButton#hiClose:hover {{
                color: {t.text}; background: {css_color(t.hover_fill)};
            }}
            QScrollArea {{ border: none; background: transparent; }}
        """)


def _size_label(size: int) -> str:
    if size <= 0:
        return ""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.0f} KB"
    return f"{size / (1024 * 1024):.1f} MB"
