"""MainWindow's way in for pictures and PDFs.

The insert dialogs, files dropped onto a canvas, images pasted from the
clipboard, where each lands and at what size, and picking text out of a PDF
page.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF
from PySide6.QtGui import QImage, QImageReader
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QTextEdit,
    QVBoxLayout,
)

from ...core.canvas_view import CanvasView
from ...core.glass_dialog import glass_choose, glass_info, glass_warn
from ...core.glass_popup import css_radius
from ...core.paste_ghost import fit_image_size
from ...core.preferences import get_pref, set_pref
from ...model.media_item import MediaItem
from ..canvas_panes import CanvasPane

# QtPdf is optional in some builds; looked up once, on the first PDF.
_QPDF_DOCUMENT_CLASS_UNSET = object()
_QPDF_DOCUMENT_CLASS = _QPDF_DOCUMENT_CLASS_UNSET


def _get_qpdf_document_class():
    global _QPDF_DOCUMENT_CLASS
    if _QPDF_DOCUMENT_CLASS is _QPDF_DOCUMENT_CLASS_UNSET:
        try:
            from PySide6.QtPdf import QPdfDocument
        except Exception:  # pragma: no cover - platform/packaging dependent
            _QPDF_DOCUMENT_CLASS = None
        else:
            _QPDF_DOCUMENT_CLASS = QPdfDocument
    return _QPDF_DOCUMENT_CLASS


class MediaMixin:
    def _pick_media_file(self, title: str, name_filter: str) -> str:
        """Ask for a file, starting in the folder the last one came from."""
        path, _ = QFileDialog.getOpenFileName(
            self, title, get_pref("media_dialog_dir"), name_filter
        )
        if path:
            set_pref("media_dialog_dir", str(Path(path).parent))
        return path

    def _on_insert_image_requested(self) -> None:
        if self._scene.current_page is None:
            glass_info(self, "Insert Image", "Select a page first.")
            return
        path = self._pick_media_file(
            "Insert Image", "Images (*.png *.jpg *.jpeg *.bmp *.gif *.webp *.svg)"
        )
        if not path:
            return
        self._insert_media_file("image", path, page_index=0)

    def _on_insert_pdf_requested(self) -> None:
        if self._scene.current_page is None:
            glass_info(self, "Insert PDF", "Select a page first.")
            return
        path = self._pick_media_file("Insert PDF", "PDF Files (*.pdf)")
        if not path:
            return
        # How much to bring in is only worth asking once the page count is
        # known — and only when there is more than one page to choose between.
        self._insert_pdf_file(path)

    # Extensions the canvas knows how to place. Kept next to the file-dialog
    # filters they mirror: a format droppable but not insertable (or the other
    # way round) is the kind of gap nobody notices until a user hits it.
    _DROP_IMAGE_SUFFIXES = frozenset(
        {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".svg"}
    )
    _DROP_PDF_SUFFIXES = frozenset({".pdf"})

    def _on_files_dropped(
        self, pane: CanvasPane, paths: list[str], scene_pos: QPointF
    ) -> None:
        """Files let go on a canvas land there, at the point they were dropped.

        The drop chooses the half as well as the spot: letting go over the
        other pane is a perfectly clear way of saying which page you meant, and
        insertion goes through "the current page" like every other path.
        """
        index = self._panes.index(pane) if pane in self._panes else -1
        if index >= 0:
            self._set_active_pane(index)
        if self._scene.current_page is None:
            glass_info(
                self, "Insert", "Open a page first — files need somewhere to land."
            )
            return

        images: list[str] = []
        pdfs: list[str] = []
        unsupported: list[str] = []
        for path in paths:
            suffix = Path(path).suffix.lower()
            if suffix in self._DROP_IMAGE_SUFFIXES:
                images.append(path)
            elif suffix in self._DROP_PDF_SUFFIXES:
                pdfs.append(path)
            else:
                unsupported.append(Path(path).name)

        # Everything lands where it was dropped; a second file would sit exactly
        # on the first, so step each one down and right by a card's corner.
        cascade = 0.0
        for path in images:
            self._insert_media_file(
                "image", path, page_index=0, at=scene_pos + QPointF(cascade, cascade)
            )
            cascade += 28.0
        for path in pdfs:
            # One PDF gets the usual "all pages?" question. Several would mean
            # a dialog per file, so a multi-file drop takes the first page of
            # each — the whole document is still one insert away.
            self._insert_pdf_file(
                path,
                insert_all_pages=False if len(pdfs) > 1 else None,
                at=scene_pos + QPointF(cascade, cascade),
            )
            cascade += 28.0

        if unsupported:
            listed = ", ".join(unsupported[:4])
            if len(unsupported) > 4:
                listed += f" and {len(unsupported) - 4} more"
            glass_warn(
                self,
                "Insert",
                f"Nothing to place from {listed}.",
                detail="Images (PNG, JPEG, GIF, BMP, WebP, SVG) and PDFs can be "
                "dropped or pasted onto a page.",
            )

    def _insert_media_file(
        self,
        kind: str,
        path: str,
        *,
        page_index: int = 0,
        at: QPointF | None = None,
    ) -> None:
        """Bring *path* onto the page, centred on *at* or on the viewport."""
        page = self._scene.current_page
        if page is None:
            return

        source = Path(path)
        try:
            data = source.read_bytes()
        except OSError as exc:
            glass_warn(self, "Insert Media", f"Failed to read file:\n{exc}")
            return

        width, height = self._default_media_size(kind, path, page_index=page_index)
        suffix = source.suffix.lower() or (".pdf" if kind == "pdf" else ".bin")
        self._place_media(
            kind,
            data,
            suffix,
            (width, height),
            source_path=path,
            page_index=page_index,
            at=at,
        )

    def _sync_paste_pill(self) -> None:
        self._toolbar.set_paste_available(CanvasView.clipboard_paste_kind())

    def _on_paste_pill(self) -> None:
        """The toolbar's Paste: hang the copy under the pointer, or stop."""
        view = self._view
        if view.is_placing_paste():
            view.cancel_paste_placement()
            return
        for pane in self._panes:
            pane.view.cancel_paste_placement()
        if not view.start_paste_placement():
            # The clipboard moved on since the pill last looked.
            self._toolbar.set_paste_placing(False)
            self._sync_paste_pill()

    def _on_image_pasted(self, pane: CanvasPane, image: QImage, at: QPointF) -> None:
        """A screenshot or copied picture, kept as a PNG inside the notebook."""
        if pane in self._panes:
            self._set_active_pane(self._panes.index(pane))
        if self._scene.current_page is None:
            return
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        buffer.close()
        size = fit_image_size(float(image.width()), float(image.height()))
        self._place_media("image", data.data(), ".png", size, at=at)

    def _place_media(
        self,
        kind: str,
        data: bytes,
        suffix: str,
        size: tuple[float, float],
        *,
        source_path: str | None = None,
        page_index: int = 0,
        at: QPointF | None = None,
    ) -> None:
        page = self._scene.current_page
        if page is None:
            return
        width, height = size
        center = (
            at
            if at is not None
            else self._view.mapToScene(self._view.viewport().rect().center())
        )
        center = self._scene.clamp_point_to_page_bounds(center)

        media_item = MediaItem(
            kind=kind,
            x=center.x() - (width / 2.0),
            y=center.y() - (height / 2.0),
            width=width,
            height=height,
            source_path=source_path,
            page_index=max(0, page_index),
            asset_bytes=data,
        )
        media_item.asset_path = f"assets/{media_item.uid}{suffix}"

        self._scene.add_media_item(media_item)
        self._notebook.touch()

    def _insert_pdf_file(
        self,
        path: str,
        *,
        insert_all_pages: bool | None = None,
        at: QPointF | None = None,
    ) -> None:
        """Bring *path* onto the page. ``None`` asks, but only if it matters."""
        page = self._scene.current_page
        if page is None:
            return

        source = Path(path)
        try:
            data = source.read_bytes()
        except OSError as exc:
            glass_warn(self, "Insert PDF", f"Failed to read file:\n{exc}")
            return

        page_count = 1
        page_size_pt: tuple[float, float] | None = None
        qpdf_document = _get_qpdf_document_class()
        if qpdf_document is not None:
            doc = qpdf_document(None)
            doc.load(path)
            if doc.status() == qpdf_document.Status.Ready and doc.pageCount() > 0:
                page_count = doc.pageCount()
                size_pt = doc.pagePointSize(0)
                page_size_pt = (float(size_pt.width()), float(size_pt.height()))

        if insert_all_pages is None:
            insert_all_pages = False
            if page_count > 1:
                answer = glass_choose(
                    self,
                    "Insert PDF",
                    f"This PDF has {page_count} pages. "
                    "Insert all pages as linked cards?",
                    [("Only first page", False), ("Insert all pages", True)],
                    detail=(
                        "Linked cards can be navigated quickly and deleted "
                        "individually or as a whole group."
                    ),
                    default=1,
                )
                if answer is None:
                    return
                insert_all_pages = answer

        if not insert_all_pages:
            self._insert_media_file("pdf", path, page_index=0, at=at)
            return

        viewport_center = (
            at
            if at is not None
            else self._view.mapToScene(self._view.viewport().rect().center())
        )
        viewport_center = self._scene.clamp_point_to_page_bounds(viewport_center)

        if page_size_pt is not None:
            width = max(220.0, page_size_pt[0] * 1.8)
            height = max(280.0, page_size_pt[1] * 1.8)
            scale = min(560.0 / width, 760.0 / height, 1.0)
            width = max(120.0, width * scale)
            height = max(120.0, height * scale)
        else:
            width, height = (420.0, 560.0)

        spacing = 38.0
        start_y = viewport_center.y() - (height / 2.0)
        # On infinite canvases the title/tag band lives at the very top; keep the
        # first card from landing on it when inserting near the top of the page.
        if page.size_px is None:
            start_y = max(start_y, self._scene.content_safe_top_y())

        source_uid = uuid.uuid4().hex[:12]
        suffix = source.suffix.lower() or ".pdf"
        shared_asset_path = f"assets/{source_uid}{suffix}"

        for index in range(page_count):
            y = start_y + index * (height + spacing)
            x = viewport_center.x() - (width / 2.0)
            media_item = MediaItem(
                kind="pdf",
                x=x,
                y=y,
                width=width,
                height=height,
                source_path=path,
                asset_path=shared_asset_path,
                pdf_source_uid=source_uid,
                pdf_page_count=max(1, page_count),
                page_index=index,
                asset_bytes=data,
            )
            self._scene.add_media_item(media_item)

        # Make sure the whole stack is reachable by scrolling on infinite layouts.
        self._scene.ensure_scene_rect_covers_non_fixed_content()
        self._notebook.touch()

    def _open_pdf_text_selector(self, media_item: MediaItem, text: str) -> None:
        if not text:
            glass_info(
                self, "PDF Text", "No selectable text found on this page."
            )
            return

        dialog = QDialog(self)
        dialog.setWindowTitle(
            f"PDF Text — Page {media_item.page_index + 1}/{max(1, media_item.pdf_page_count)}"
        )
        dialog.resize(780, 520)

        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        editor = QTextEdit(dialog)
        editor.setReadOnly(True)
        editor.setPlainText(text)
        t = self._theme
        editor.setStyleSheet(
            f"""
            QTextEdit {{
                border: 1px solid {t.border};
                border-radius: {css_radius(10)}px;
                background: {t.control};
                color: {t.text};
                padding: 10px;
                selection-background-color: {t.selection};
                selection-color: {t.text};
            }}
            """
        )
        layout.addWidget(editor)

        wrap_toggle = QCheckBox("Wrap lines", dialog)
        wrap_toggle.setChecked(True)
        wrap_toggle.toggled.connect(
            lambda checked: editor.setLineWrapMode(
                QTextEdit.LineWrapMode.WidgetWidth
                if checked
                else QTextEdit.LineWrapMode.NoWrap
            )
        )
        layout.addWidget(wrap_toggle)

        buttons = QDialogButtonBox(dialog)
        copy_all_btn = buttons.addButton(
            "Copy All", QDialogButtonBox.ButtonRole.ActionRole
        )
        close_btn = buttons.addButton(QDialogButtonBox.StandardButton.Close)
        copy_all_btn.clicked.connect(lambda: self._scene.copy_text_to_clipboard(text))
        close_btn.clicked.connect(dialog.accept)
        layout.addWidget(buttons)

        dialog.exec()

    def _default_media_size(
        self, kind: str, path: str, *, page_index: int = 0
    ) -> tuple[float, float]:
        if kind == "image":
            if path.lower().endswith(".svg"):
                from PySide6.QtSvg import QSvgRenderer

                renderer = QSvgRenderer(path)
                if renderer.isValid():
                    svg_size = renderer.defaultSize()
                    if svg_size.isValid() and svg_size.width() > 0 and svg_size.height() > 0:
                        return fit_image_size(
                            float(svg_size.width()), float(svg_size.height())
                        )
                return (320.0, 220.0)
            reader = QImageReader(path)
            size = reader.size()
            if size.isValid() and size.width() > 0 and size.height() > 0:
                return fit_image_size(float(size.width()), float(size.height()))
            return (320.0, 220.0)

        qpdf_document = _get_qpdf_document_class()
        if qpdf_document is not None:
            doc = qpdf_document(None)
            doc.load(path)
            if doc.status() == qpdf_document.Status.Ready and doc.pageCount() > 0:
                index = min(max(page_index, 0), doc.pageCount() - 1)
                size_pt = doc.pagePointSize(index)
                width = max(220.0, float(size_pt.width()) * 1.8)
                height = max(280.0, float(size_pt.height()) * 1.8)
                scale = min(560.0 / width, 760.0 / height, 1.0)
                return max(120.0, width * scale), max(120.0, height * scale)
        return (420.0, 560.0)
