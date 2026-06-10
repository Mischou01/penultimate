"""Graphics item that renders image/PDF media on the canvas."""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING

from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QGraphicsItem, QGraphicsPixmapItem, QInputDialog, QMenu
from PyQt6.QtWidgets import QStyleOptionGraphicsItem, QWidget

from ..model.media_item import MediaItem

if TYPE_CHECKING:
    from .canvas_scene import CanvasScene


_PYPDFIUM2_UNSET = object()
_PYPDFIUM2 = _PYPDFIUM2_UNSET


def _get_pypdfium2():
    global _PYPDFIUM2
    if _PYPDFIUM2 is _PYPDFIUM2_UNSET:
        try:
            import pypdfium2
        except Exception:  # pragma: no cover
            _PYPDFIUM2 = None
        else:
            _PYPDFIUM2 = pypdfium2
    return _PYPDFIUM2


class MediaGraphicsItem(QGraphicsPixmapItem):
    def __init__(self, media_item: MediaItem, parent: QGraphicsItem | None = None):
        super().__init__(parent)
        initial_x = media_item.x
        initial_y = media_item.y
        initial_rotation = media_item.rotation
        self.media_item = media_item
        self._sync_in_progress = False
        self._base_pixmap = self._load_base_pixmap()
        self._last_selection_text = ""

        self.setShapeMode(QGraphicsPixmapItem.ShapeMode.BoundingRectShape)
        self.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges, True)
        self.setAcceptHoverEvents(True)

        self._refresh_scaled_pixmap()
        self.setPos(initial_x, initial_y)
        self.setRotation(initial_rotation)

        self._show_badge = True
        from PyQt6.QtCore import QTimer

        QTimer.singleShot(30000, self._hide_badge)

    def _hide_badge(self) -> None:
        self._show_badge = False
        if self.scene() is not None:
            self.update()

    def _scene_typed(self) -> CanvasScene | None:
        scene_obj = self.scene()
        if scene_obj is None:
            return None
        return scene_obj  # type: ignore[return-value]

    def _load_base_pixmap(self) -> QPixmap:
        if self.media_item.kind == "pdf":
            pix = self._load_pdf_preview()
        else:
            pix = self._load_image_preview()
        if pix is not None and not pix.isNull():
            return pix
        return self._placeholder_pixmap()

    def _resolve_source_bytes(self) -> bytes | None:
        if self.media_item.asset_bytes:
            return self.media_item.asset_bytes

        scene_obj = self._scene_typed()
        if scene_obj is not None:
            resolver = getattr(scene_obj, "resolve_media_asset_bytes", None)
            if callable(resolver):
                resolved = resolver(self.media_item)
                if resolved:
                    self.media_item.asset_bytes = resolved
                    return resolved

        for candidate in (self.media_item.source_path, self.media_item.asset_path):
            if not candidate:
                continue
            try:
                path = Path(candidate)
                if path.is_file():
                    return path.read_bytes()
            except OSError:
                continue
        return None

    def _load_pdf_document(self):
        pypdfium2 = _get_pypdfium2()
        if pypdfium2 is None:
            print("FAILED: pypdfium2 is None")
            return None

        source_bytes = self._resolve_source_bytes()
        if source_bytes is not None:
            try:
                return pypdfium2.PdfDocument(source_bytes)
            except Exception as e:
                print(f"FAILED: pypdfium2.PdfDocument(source_bytes): {e}")

        source = self.media_item.source_path or self.media_item.asset_path
        if source:
            try:
                return pypdfium2.PdfDocument(source)
            except Exception as e:
                print(f"FAILED: pypdfium2.PdfDocument({source}): {e}")

        print("FAILED: No source bytes or source path found for PDF")
        return None

    def _load_image_preview(self) -> QPixmap | None:
        data = self._resolve_source_bytes()
        if data:
            img = QImage.fromData(data)
            if not img.isNull():
                return QPixmap.fromImage(img)

        for candidate in (self.media_item.source_path, self.media_item.asset_path):
            if not candidate:
                continue
            pix = QPixmap(candidate)
            if not pix.isNull():
                return pix
        return None

    def _load_pdf_preview(self) -> QPixmap | None:
        doc = self._load_pdf_document()
        if doc is None:
            return None

        try:
            page_count = len(doc)
            if page_count <= 0:
                return None

            page_index = min(max(self.media_item.page_index, 0), page_count - 1)
            self.media_item.pdf_page_count = max(1, page_count)

            page = doc[page_index]

            import pypdfium2.raw as pypdfium2_raw

            bitmap = page.render(
                scale=4.0, force_bitmap_format=pypdfium2_raw.FPDFBitmap_BGRA
            )

            # Extract raw BGRA bytes (little-endian ARGB32)
            width = bitmap.width
            height = bitmap.height
            stride = bitmap.stride
            data = bytes(bitmap.buffer)

            qimage = QImage(
                data, width, height, stride, QImage.Format.Format_ARGB32
            ).copy()

            if qimage.isNull():
                return None
            return QPixmap.fromImage(qimage)
        except Exception as e:
            print("PDF rendering failed:", e)
            return None
        finally:
            if hasattr(doc, "close"):
                doc.close()

    def _placeholder_pixmap(self) -> QPixmap:
        width = max(160, int(round(self.media_item.width)))
        height = max(120, int(round(self.media_item.height)))
        pix = QPixmap(width, height)
        pix.fill(QColor("#f8fafc"))

        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor("#94a3b8"), 2.0))
        painter.drawRect(1, 1, width - 2, height - 2)

        painter.setPen(QPen(QColor("#cbd5e1"), 1.8))
        painter.drawLine(10, 10, width - 10, height - 10)
        painter.drawLine(width - 10, 10, 10, height - 10)

        painter.setPen(QPen(QColor("#475569"), 1.0))
        label = "Missing PDF" if self.media_item.kind == "pdf" else "Missing Image"
        painter.drawText(
            QRectF(0, 0, width, height), Qt.AlignmentFlag.AlignCenter, label
        )
        painter.end()
        return pix

    def _refresh_scaled_pixmap(self) -> None:
        self.prepareGeometryChange()

        # Update or create PDF text overlay
        if self.media_item.kind == "pdf":
            self._update_text_overlay()
        elif hasattr(self, "_text_overlay"):
            self.scene().removeItem(self._text_overlay)
            del self._text_overlay
        self.update()

    def _update_text_overlay(self) -> None:
        doc = self._load_pdf_document()
        if doc is None:
            return

        try:
            page_count = len(doc)
            if page_count <= 0:
                return

            page_index = min(max(self.media_item.page_index, 0), page_count - 1)
            page = doc[page_index]

            # Remove old overlay if it exists
            if hasattr(self, "_text_overlay") and self._text_overlay:
                if self.scene():
                    self.scene().removeItem(self._text_overlay)
                else:
                    self._text_overlay.setParentItem(None)
                self._text_overlay = None

            from .pdf_text_overlay import PdfTextOverlayItem

            self._text_overlay = PdfTextOverlayItem(self, page, parent=self)

            # Make sure it's sized correctly (boundingRect is based on media_item_graphics)
            self._text_overlay.setPos(0, 0)

        except Exception:
            pass
        finally:
            if hasattr(doc, "close"):
                doc.close()

    def reload_content(self) -> None:
        self._base_pixmap = self._load_base_pixmap()
        self._refresh_scaled_pixmap()
        self.sync_to_model()

    def set_display_size(self, width: float, height: float) -> None:
        self.media_item.width = max(1.0, float(width))
        self.media_item.height = max(1.0, float(height))
        self._refresh_scaled_pixmap()
        self.sync_to_model()

    def sync_to_model(self) -> None:
        if self._sync_in_progress:
            return
        self._sync_in_progress = True
        try:
            self.media_item.x = self.pos().x()
            self.media_item.y = self.pos().y()
            self.media_item.rotation = self.rotation()
            rect = self.boundingRect()
            self.media_item.width = max(1.0, float(rect.width()))
            self.media_item.height = max(1.0, float(rect.height()))
            self.media_item.modified_at = time.time()
        finally:
            self._sync_in_progress = False

    def select_all_pdf_text(self) -> str:
        if self.media_item.kind != "pdf":
            return ""
        doc = self._load_pdf_document()
        if doc is None:
            return ""
        try:
            page_count = len(doc)
            if page_count <= 0:
                return ""
            page_index = min(max(self.media_item.page_index, 0), page_count - 1)
            page = doc[page_index]
            textpage = page.get_textpage()
            text = textpage.get_text_bounded()
            if text:
                text = text.strip()
            self._last_selection_text = text or ""
            return self._last_selection_text
        except Exception:
            return ""
        finally:
            if hasattr(doc, "close"):
                doc.close()

    def set_pdf_page(self, page_number_one_based: int) -> bool:
        if self.media_item.kind != "pdf":
            return False
        total = max(1, self.media_item.pdf_page_count)
        page_index = max(0, min(page_number_one_based - 1, total - 1))
        if page_index == self.media_item.page_index:
            return False
        self.media_item.page_index = page_index
        self.reload_content()
        return True

    def itemChange(self, change: QGraphicsItem.GraphicsItemChange, value):
        out = super().itemChange(change, value)
        if change in {
            QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged,
            QGraphicsItem.GraphicsItemChange.ItemRotationHasChanged,
            QGraphicsItem.GraphicsItemChange.ItemTransformHasChanged,
        }:
            self.sync_to_model()
        return out

    def boundingRect(self) -> QRectF:
        width = max(1.0, float(self.media_item.width))
        height = max(1.0, float(self.media_item.height))
        return QRectF(0, 0, width, height)

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        path.addRect(self.boundingRect())
        return path

    def paint(
        self,
        painter: QPainter | None,
        option: QStyleOptionGraphicsItem | None,
        widget: QWidget | None = None,
    ) -> None:
        # Suppress Qt's default selection indicator so we only draw our own
        if option is not None:
            from PyQt6.QtWidgets import QStyle

            option.state &= ~QStyle.StateFlag.State_Selected

        if painter is None:
            return

        rect = self.boundingRect()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        if not self._base_pixmap.isNull():
            painter.drawPixmap(rect.toRect(), self._base_pixmap)
        else:
            painter.drawPixmap(rect.toRect(), self._placeholder_pixmap())

        scene_obj = self._scene_typed()
        suppress_badge = bool(
            getattr(scene_obj, "_suppress_interactive_foreground", False)
        )
        if self.media_item.kind == "pdf" and self._show_badge and not suppress_badge:
            badge = QRectF(8.0, 8.0, 84.0, 24.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(15, 23, 42, 165))
            painter.drawRoundedRect(badge, 8.0, 8.0)
            painter.setPen(QPen(QColor("#f8fafc"), 1.0))
            label = f"PDF {self.media_item.page_index + 1}/{max(1, self.media_item.pdf_page_count)}"
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, label)

    def contextMenuEvent(self, event) -> None:
        if event is None:
            return

        menu = QMenu()
        if self.media_item.kind == "pdf":
            page_label = f"Page {self.media_item.page_index + 1}/{max(1, self.media_item.pdf_page_count)}"
            header = menu.addAction(page_label)
            header.setEnabled(False)
            menu.addSeparator()
            jump_action = menu.addAction("Go to PDF Page...")
            menu.addSeparator()
            copy_action = menu.addAction("Copy Page Text")
            selector_action = menu.addAction("Open Text Selector")
            menu.addSeparator()
            delete_this_action = menu.addAction("Delete This PDF Page")
            delete_all_action = menu.addAction("Delete Entire PDF")

            chosen = menu.exec(event.screenPos())
            if chosen is None:
                return

            scene_obj = self._scene_typed()
            if chosen == jump_action and scene_obj is not None:
                total = max(1, self.media_item.pdf_page_count)
                current = self.media_item.page_index + 1
                target, accepted = QInputDialog.getInt(
                    None,
                    "Go to PDF Page",
                    f"Enter page number (1-{total}):",
                    value=current,
                    min=1,
                    max=total,
                    step=1,
                )
                if accepted:
                    select_page = getattr(scene_obj, "select_pdf_group_page_item", None)
                    if callable(select_page) and select_page(self.media_item, target):
                        return
                    if self.set_pdf_page(target):
                        update = getattr(scene_obj, "notify_media_changed", None)
                        if callable(update):
                            update()
                return
            if chosen == copy_action:
                text = self.select_all_pdf_text()
                if text and scene_obj is not None:
                    copy = getattr(scene_obj, "copy_text_to_clipboard", None)
                    if callable(copy):
                        copy(text)
                return
            if chosen == selector_action and scene_obj is not None:
                text = self.select_all_pdf_text()
                if text:
                    request_selector = getattr(
                        scene_obj, "request_pdf_text_selector", None
                    )
                    if callable(request_selector):
                        request_selector(self.media_item, text)
                return
            if chosen == delete_this_action and scene_obj is not None:
                delete_selected = getattr(scene_obj, "delete_selected_items", None)
                if callable(delete_selected):
                    delete_selected([self])
                return
            if chosen == delete_all_action and scene_obj is not None:
                delete_group = getattr(scene_obj, "delete_pdf_group_items", None)
                if callable(delete_group):
                    delete_group(self.media_item)
                return
            return

        super().contextMenuEvent(event)
