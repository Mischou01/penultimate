"""MainWindow's part in links inside text: the page an @ can add, titles that
follow a rename, and the look at a page while the pointer rests on its link."""

from __future__ import annotations

from PySide6.QtCore import QRectF, QTimer
from PySide6.QtGui import QPixmap

from ...core.qt_compat import is_deleted
from ...io.file_io import save_page
from ...model.page import NEW_PAGE_LAYOUT, Page
from ..canvas_panes import CanvasPane

_REST_MS = 500


class LinkPreviewMixin:
    def _make_linked_page(self, title: str) -> str:
        """An empty page beside the open one, for a link to lead to. The open
        page stays open."""
        current = self._scene.current_page
        location = self._workspace.locate_page(current.uid) if current else None
        section = self._notebook.find_section(location[0]) if location else None
        if section is None:
            return ""
        page = self._notebook.add_page(
            self._page_from_section_template(section, title)
            or Page(title=title, layout=NEW_PAGE_LAYOUT),
            section_uid=section.uid,
        )
        if self.current_workspace_path:
            save_page(self.current_workspace_path, section.title, page, section.uid)
        self._sidebar.refresh()
        return page.uid

    def _refresh_text_links(self) -> None:
        for pane in self._panes:
            if not is_deleted(pane.scene):
                pane.scene.refresh_text_links()

    # ── Resting on a link ────────────────────────────────────────────
    def _on_link_hovered(self, pane: CanvasPane, uid: str, chip: QRectF) -> None:
        self._previewed_link = (pane, uid, chip) if uid else None
        if self._link_card is not None and not is_deleted(self._link_card):
            self._link_card.hide()
        if self._link_rest is None:
            self._link_rest = QTimer(self)
            self._link_rest.setSingleShot(True)
            self._link_rest.setInterval(_REST_MS)
            self._link_rest.timeout.connect(self._render_link_preview)
        if uid:
            self._link_rest.start()
        else:
            self._link_rest.stop()

    def _hide_link_preview(self) -> None:
        self._previewed_link = None
        if self._link_rest is not None:
            self._link_rest.stop()
        if self._link_card is not None and not is_deleted(self._link_card):
            self._link_card.hide()

    def _render_link_preview(self) -> None:
        wanted = self._previewed_link
        if wanted is None or self._link_rendering:
            return  # one page at a time; done() looks again
        location = self._workspace.locate_page(wanted[1])
        page = self._notebook.find_page(*location) if location else None
        if page is None or not page.file_path or not self.current_workspace_path:
            return

        from ...core.page_export import build_export_scene, page_thumbnail
        from ..page_preview_card import PagePreviewCard

        def done(pixmap: QPixmap | None) -> None:
            if is_deleted(self):
                return
            self._link_rendering = False
            if self._previewed_link is wanted:
                self._show_link_preview(pixmap)
            elif self._previewed_link is not None and not self._link_rest.isActive():
                self._render_link_preview()

        dark = self._theme.dark
        if self._link_scene is None:
            self._link_scene = build_export_scene(dark=dark, include_header=False)
        self._link_rendering = True
        try:
            page_thumbnail(
                self._link_scene, str(page.file_path), self.current_workspace_path,
                PagePreviewCard.THUMB, dark, self.devicePixelRatioF(), then=done,
            )
        except Exception as exc:  # noqa: BLE001 - a preview is never worth a crash
            print(f"Link preview failed: {exc}")
            done(None)

    def _show_link_preview(self, pixmap: QPixmap | None) -> None:
        from ..graph_view import build_theme
        from ..page_preview_card import PagePreviewCard

        pane, uid, chip = self._previewed_link
        location = self._workspace.locate_page(uid)
        if location is None or is_deleted(pane.view):
            return
        viewport = pane.view.viewport()
        if self._link_card is None or is_deleted(self._link_card):
            self._link_card = PagePreviewCard(viewport)
        card = self._link_card
        if card.parentWidget() is not viewport:
            card.setParent(viewport)
        card.set_page(
            self._navigation.connection_title("page", uid),
            self._notebook.find_section(location[0]).title,
            pixmap,
            build_theme(self._theme),
        )
        at = pane.view.mapFromScene(chip).boundingRect()
        x = max(8, min(at.left(), viewport.width() - card.width() - 8))
        y = at.bottom() + 8
        if y + card.height() > viewport.height() - 8:
            y = max(8, at.top() - card.height() - 8)
        card.move(x, y)
        card.show()
        card.raise_()
