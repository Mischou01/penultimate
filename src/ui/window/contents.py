"""MainWindow's part in Files & links: the paperclip's count, the panel it
opens, and what its rows do.

What belongs in the list is decided in core/page_contents.py.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QImageReader, QPixmap
from PySide6.QtWidgets import QApplication, QFileDialog

from ...core import feature_use, page_contents
from ...core.glass_dialog import glass_warn
from ...core.page_contents import Entry
from ...core.qt_compat import is_deleted
from ...core.undo import MEDIA, TEXT
from ...model.media_item import MediaItem
from ..canvas_panes import CanvasPane


class ContentsMixin:
    # ── The count on the chip row ────────────────────────────────────
    def _on_contents_page_loaded(self, pane: CanvasPane) -> None:
        self._count_contents(pane)
        panel = self._contents_panel
        if pane is self._pane and panel is not None and panel.is_open():
            panel.forget_thumbnails()
            self._refresh_contents_panel()
            panel.setFocus()  # the arriving page took it, and Esc with it

    def _count_contents(self, pane: CanvasPane) -> None:
        page = pane.scene.current_page
        if page is not None:
            groups = page_contents.collect(page, self._workspace.pages())
            pane.scene.set_contents_count(page_contents.count(groups))

    def _refresh_contents(self) -> None:
        """Something on a page changed, or more of the notebook was read."""
        for pane in self._panes:
            if not is_deleted(pane.scene):
                self._count_contents(pane)
        self._refresh_contents_panel()

    # ── The panel ────────────────────────────────────────────────────
    def _open_contents_panel(self) -> None:
        if self._scene.current_page is None:
            return
        feature_use.mark("files_links")
        self._dismiss_settings()
        self._show_canvas()
        if self._contents_panel is None:
            from ..contents_panel import ContentsPanel

            panel = self._contents_panel = ContentsPanel(self._view.viewport())
            panel.hide()
            panel.closed.connect(self._on_contents_closed)
            panel.activated.connect(self._on_contents_activated)
            panel.action_requested.connect(self._on_contents_action)
        panel = self._contents_panel
        panel.set_theme(self._theme)
        panel.forget_thumbnails()
        self._scene.sync_text_items_to_model()
        self._present_overlay(panel, self._refresh_contents_panel)
        # A [[link]] typed on a page nobody has opened yet is only in its file.
        panel.when_settled(self._contents_loader.start)

    def _on_contents_closed(self) -> None:
        self._contents_loader.stop()
        self._release_overlay_filter()
        self._return_focus_to_canvas()

    def _load_contents_slice(self) -> None:
        if self._search.load_some():
            return
        self._contents_loader.stop()
        self._refresh_contents()

    def _refresh_contents_panel(self) -> None:
        panel = self._contents_panel
        if panel is None or not panel.is_open():
            return
        page = self._scene.current_page
        if page is None:
            panel.close_animated()
            return
        panel.set_groups(page_contents.collect(page, self._workspace.pages()))
        self._position_contents_panel()
        panel.when_settled(self._draw_contents_thumbs)

    def _position_contents_panel(self) -> None:
        panel = self._contents_panel
        if panel is None or not panel.isVisible():
            return
        viewport = panel.parentWidget()
        height = min(panel.preferred_card_height(), max(160, viewport.height() - 28))
        width = min(panel.CARD_W, viewport.width() - 24)
        panel.set_card_size(width, height)
        panel.move_card(max(12, viewport.width() - width - 14), 14)
        self._refresh_overlay_backdrop(panel)

    def _contents_media(self, entry: Entry) -> MediaItem | None:
        page = self._scene.current_page
        if page is None:
            return None
        return next((m for m in page.media_items if m.uid == entry.uid), None)

    def _draw_contents_thumbs(self) -> None:
        panel = self._contents_panel
        if panel is None or is_deleted(panel) or not panel.is_open():
            return
        for entry in panel.files():
            media = self._contents_media(entry)
            if media is None or panel.has_thumbnail(entry.uid):
                continue
            if media.kind == "pdf":
                self._draw_pdf_thumb(media)
            else:
                data = page_contents.file_bytes(media, self.current_workspace_path)
                if data:
                    panel.set_thumbnail(entry.uid, _small_picture(data, 160))

    def _draw_pdf_thumb(self, media: MediaItem) -> None:
        item = self._scene.item_for(MEDIA, media)
        if item is None:
            return

        def show() -> None:
            panel = self._contents_panel
            if panel is None or is_deleted(panel) or is_deleted(item):
                return
            panel.set_thumbnail(media.uid, item.export_pixmap())

        if not item.preview_render_later(160, show):
            show()

    # ── What the rows do ─────────────────────────────────────────────
    def _on_contents_activated(self, entry: Entry) -> None:
        if entry.kind in ("page", "section"):
            self._on_navigation_requested(f"{entry.kind}_uid", entry.uid)
            return
        if entry.kind == "web":
            found = self._show_web_link(entry)
        else:
            found = self._show_file(entry)
        if found:
            self._contents_panel.hold(entry)

    def _show_file(self, entry: Entry) -> bool:
        media = self._contents_media(entry)
        item = self._scene.item_for(MEDIA, media) if media is not None else None
        if item is None:
            return False
        rect = item.sceneBoundingRect()
        self._bring_into_view(rect)
        self._scene.flash_region(rect)
        return True

    def _show_web_link(self, entry: Entry) -> bool:
        page = self._scene.current_page
        box = next((b for b in page.text_boxes if b.uid == entry.uid), None) if page else None
        item = self._scene.item_for(TEXT, box) if box is not None else None
        if item is None:
            return False
        span = self._search.match_span(item.toPlainText(), entry.url)
        rect = item.search_match_rect(*span) if span is not None else None
        if rect is None:
            self._bring_into_view(item.sceneBoundingRect())
            return True
        self._bring_into_view(item.mapRectToScene(rect))
        item.flash_search_match(*span)
        return True

    def _bring_into_view(self, rect: QRectF) -> None:
        """Scroll to *rect* and out from under the panel.

        Something bigger than the window is shown by its top-left corner; what
        the page's edge keeps under the panel closes the panel instead.
        """
        view, panel = self._view, self._contents_panel
        seen = view.mapToScene(view.viewport().rect()).boundingRect()
        target = QRectF(rect)
        target.setWidth(min(rect.width(), seen.width() * 0.5))
        target.setHeight(min(rect.height(), seen.height() * 0.5))
        view.ensureVisible(target, 60, 60)

        card = panel.card_geometry()
        shown = view.mapFromScene(target).boundingRect()
        if not shown.intersects(card):
            return
        bar = view.horizontalScrollBar()
        bar.setValue(bar.value() + shown.right() - card.left() + 16)
        shown = view.mapFromScene(target).boundingRect()
        if card.contains(shown.center()):
            panel.close_animated()

    def _on_contents_action(self, action: str, entry: Entry) -> None:
        if entry.kind == "web":
            if action == "open":
                self._on_navigation_requested("url", page_contents.normalize_url(entry.url))
            else:
                QApplication.clipboard().setText(page_contents.normalize_url(entry.url))
        elif action == "beside":
            location = self._workspace.locate_page(entry.uid)
            if location is not None:
                self._contents_panel.close_animated()
                self._open_page_beside(*location)
        else:
            self._hand_out_file(entry, save=action == "save")

    def _hand_out_file(self, entry: Entry, *, save: bool) -> None:
        title = "Save a Copy" if save else "Open Original"
        media = self._contents_media(entry)
        data = media and page_contents.file_bytes(media, self.current_workspace_path)
        if not data:
            glass_warn(self, title, f"“{entry.name}” is not on this device.")
            return
        name = page_contents.file_name(media)
        try:
            if save:
                folder = Path(self._notebook_dialog_dir(ensure_notebooks_dir=False))
                path, _ = QFileDialog.getSaveFileName(self, title, str(folder / name))
                if path:
                    Path(path).write_bytes(data)
                return
            # A copy, because the notebook finds its own by what is in it: an
            # edit saved over that one would lose it. Read-only, so an app asks
            # where to save rather than writing to a file that goes at quit.
            folder = Path(tempfile.mkdtemp(prefix="penultimate-original-"))
            self._preview_dirs.append(folder)
            path = folder / name
            path.write_bytes(data)
            os.chmod(path, 0o400)
        except OSError as exc:
            glass_warn(self, title, f"Could not write the file:\n{exc}")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            glass_warn(self, title, f"No app could open “{name}”.")


def _small_picture(data: bytes, side: int) -> QPixmap:
    """*data* decoded no larger than a thumbnail needs."""
    buffer = QBuffer()
    buffer.setData(QByteArray(data))
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer)
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid() and min(size.width(), size.height()) > side:
        reader.setScaledSize(
            size.scaled(QSize(side, side), Qt.AspectRatioMode.KeepAspectRatioByExpanding)
        )
    return QPixmap.fromImage(reader.read())
