"""Graphics item that renders image/PDF media on the canvas."""

from __future__ import annotations

import math
import time
import weakref
from pathlib import Path
from typing import TYPE_CHECKING

from .qt_compat import is_deleted
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter, QPainterPath, QPen
from PySide6.QtGui import QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPixmapItem, QStyle
from PySide6.QtWidgets import QStyleOptionGraphicsItem, QWidget

from .glass_dialog import glass_number
from ..model.media_item import MediaItem
from . import pdf_highlights, pdf_render, tikz_render
from .glass_menu import GlassMenu
from .spell_checker import normalize_url

if TYPE_CHECKING:
    from .canvas_scene import CanvasScene


# Stacked below strokes and text boxes (z 0), above the paper.
MEDIA_Z = -1.0

# PDF pages are rasterised to about this headroom above their on-screen pixel
# size, so zooming up to ~2x stays crisp without a re-render. (The paint LOD
# excludes devicePixelRatio; the headroom also absorbs fractional scaling.)
_RENDER_QUALITY = 2.0
_UPGRADE_RATIO = 1.25  # re-render when the target outgrows the request by 25%
_DOWNGRADE_RATIO = 2.5  # re-render smaller once >2.5x oversized (reclaims RAM)
_MIN_TARGET_PX_W = 240.0
_MAX_TARGET_PX_W = 2800.0
_EXPORT_TARGET_PX_W = 2200.0
_RERENDER_DEBOUNCE_MS = 220

# Media cards are NoCache, so paint() runs on every frame they are visible for.
# Pre-invert the flag rather than negating a Python enum per call — the same
# trick StrokeItem uses (see stroke_item._STATE_NOT_SELECTED).
_STATE_NOT_SELECTED = ~QStyle.StateFlag.State_Selected

# Whether PDF pages follow a dark theme. One switch for every scene there is
# (panes, thumbnails, previews), so it lives here and not on any one of them.
_dark_pdfs = True


def set_dark_pdfs(on: bool) -> None:
    global _dark_pdfs
    _dark_pdfs = bool(on)


class MediaGraphicsItem(QGraphicsPixmapItem):
    def __init__(self, media_item: MediaItem, parent: QGraphicsItem | None = None):
        super().__init__(parent)
        initial_x = media_item.x
        initial_y = media_item.y
        initial_rotation = media_item.rotation
        self.media_item = media_item
        self._sync_in_progress = False
        self._text_overlay = None
        # (page, width, height) the painted highlight paths were built for.
        self._highlight_paths: tuple[tuple, list] | None = None

        # PDF pages render lazily off the GUI thread: the first paint (i.e.
        # first time the card is actually visible) queues a render sized to
        # the card, and the result is swapped in when ready.
        self._render_gen = 0
        self._requested_px_width = 0.0
        self._requested_night: pdf_render.Night | None = None
        self._rendered_px_width = 0.0
        self._deferred_px_width = 0.0
        self._render_failed = False
        self._placeholder_cache: tuple[tuple, QPixmap] | None = None
        self._rerender_timer = QTimer()
        self._rerender_timer.setSingleShot(True)
        self._rerender_timer.setInterval(_RERENDER_DEBOUNCE_MS)
        self._rerender_timer.timeout.connect(self._on_rerender_timeout)
        # An SVG is re-rastered to fit what is shown, as a PDF page is, but
        # synchronously: (px width, ink) of the raster up now, None until the
        # first paint has sized it.
        self._svg_data: bytes | None = None
        self._svg_key: tuple[float, str | None] | None = None

        # What the raster up now was drawn for; see _night.
        self._raster_night: pdf_render.Night | None = None
        # An image is decoded when first painted, not here: a page builds all
        # its cards, and a thumbnail paints only those at the top.
        self._base_pixmap = QPixmap()
        self._image_pending = media_item.kind != "pdf"

        self.setShapeMode(QGraphicsPixmapItem.ShapeMode.BoundingRectShape)
        self.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges, True)
        # Under the ink, always. A page load builds media first, so without
        # this a card pasted onto existing writing covered it until the next
        # reload put it back underneath.
        self.setZValue(MEDIA_Z)
        self.setAcceptHoverEvents(True)
        # No device cache. It was here so a pan blitted the cached device-size
        # raster instead of smooth-scaling the base pixmap every frame — a job
        # the viewport render buffer took over, since a buffered pan repaints
        # the card 2-4 times per 80 frames whatever its cache mode. What the
        # cache still did was allocate one device-resolution pixmap per card
        # (23 MB each at 3x zoom, 138 MB across six cards, evicting the stroke
        # caches that do earn their keep) and re-fill it on every zoom settle.
        # Measured with the buffer engaged: NoCache holds a full render flat at
        # ~5 ms where the cache climbed 5.8 -> 10.5 ms from 1x to 3x zoom, and
        # caps the worst pan frame at 3.2 ms against 10.2 ms. On the live path
        # the buffer bypasses for (inking, selection drags) it is worth 0.1
        # ms/frame at 1x with two cards up, and loses from ~1.4x zoom on, where
        # Qt stops caching a card whole and re-fills the exposed part instead.
        self.setCacheMode(QGraphicsItem.CacheMode.NoCache)

        # Placing the item fires itemChange, which writes straight back to the
        # model — and the values came *from* the model, so the only thing that
        # would really change there is the timestamp. Building a card is not
        # editing it, so the write is held off with the flag sync_to_model
        # already honours.
        self._sync_in_progress = True
        try:
            self.setPos(initial_x, initial_y)
            self.setRotation(initial_rotation)
        finally:
            self._sync_in_progress = False

        self._show_badge = True
        QTimer.singleShot(30000, self._hide_badge)

    def _hide_badge(self) -> None:
        # A static singleShot has no receiver to die with — QGraphicsItem is not
        # a QObject — so nothing cancels this when the card goes, and thirty
        # seconds is a long time to hold a bound method to an item that a page
        # switch, an undo or a format change can delete. Firing on the freed
        # C++ object raised straight out of the timer's slot, which is a crash.
        if is_deleted(self):
            return
        self._show_badge = False
        if self.scene() is not None:
            self.update()

    def _scene_typed(self) -> CanvasScene | None:
        scene_obj = self.scene()
        if scene_obj is None:
            return None
        return scene_obj  # type: ignore[return-value]

    def _ensure_image(self) -> None:
        if self._image_pending:
            self._image_pending = False
            self._base_pixmap = self._load_base_pixmap()

    def _load_base_pixmap(self) -> QPixmap:
        self._image_pending = False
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

    # ── SVG helpers ──────────────────────────────────────────────

    @staticmethod
    def _is_svg_data(data: bytes) -> bool:
        head = data[:64].lstrip()
        return head.startswith(b"<?xml") or head.startswith(b"<svg")

    @staticmethod
    def _render_svg_to_pixmap(data: bytes, *, target_width: float = 0.0) -> QPixmap:
        renderer = QSvgRenderer(data)
        if not renderer.isValid():
            return QPixmap()
        svg_size = renderer.defaultSize()
        if not svg_size.isValid() or svg_size.width() <= 0 or svg_size.height() <= 0:
            return QPixmap()
        if target_width > 0.0:
            scale = target_width / svg_size.width()
        else:
            scale = _RENDER_QUALITY
        w = int(svg_size.width() * scale)
        h = int(svg_size.height() * scale)
        img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(0)
        painter = QPainter(img)
        renderer.render(painter)
        painter.end()
        return QPixmap.fromImage(img)

    def _pdf_cache_key(self) -> str:
        return pdf_render.document_key(self.media_item)

    def _svg_ink(self) -> str | None:
        """What a diagram's plain black is drawn in: the theme's text ink on a
        dark page. Other pictures keep the colours they came with."""
        scene_obj = self._scene_typed()
        if not self.media_item.tikz_source or scene_obj is None:
            return None
        if not getattr(scene_obj, "theme_is_dark", False):
            return None
        return getattr(scene_obj, "text_ink", None)

    def _render_svg(self, px_width: float) -> None:
        if self._svg_data is None:
            return
        ink = self._svg_ink()
        data = tikz_render.recolor_black(self._svg_data, ink) if ink else self._svg_data
        pix = self._render_svg_to_pixmap(data, target_width=px_width)
        if not pix.isNull():
            self._base_pixmap = pix
        # Recorded even when it failed, so paint does not retry every frame.
        self._svg_key = (px_width, ink)

    def _consider_svg_render(
        self, painter: QPainter, option: QStyleOptionGraphicsItem | None, rect: QRectF
    ) -> None:
        """Called from paint: keep the raster sized to what is shown."""
        ink = self._svg_ink()
        if self._svg_key is not None and getattr(
            self._scene_typed(), "_is_offscreen_render_target", False
        ):
            # A thumbnail's scale says nothing about the canvas's; only the
            # theme is worth matching.
            if self._svg_key[1] != ink:
                self._render_svg(self._svg_key[0])
            return
        lod = 1.0
        if option is not None:
            lod = option.levelOfDetailFromTransform(painter.worldTransform())
        target = rect.width() * lod * _RENDER_QUALITY
        target = min(max(target, _MIN_TARGET_PX_W), _MAX_TARGET_PX_W)
        if self._svg_key is None or self._svg_key[1] != ink:
            # First sight, or the theme changed: now, not after a blurry beat.
            self._render_svg(target)
        elif (
            target > self._svg_key[0] * _UPGRADE_RATIO
            or target * _DOWNGRADE_RATIO < self._svg_key[0]
        ):
            self._deferred_px_width = target
            self._rerender_timer.start()

    def _load_image_preview(self) -> QPixmap | None:
        self._svg_data = None
        self._svg_key = None
        data = self._resolve_source_bytes()
        if data:
            if self._is_svg_data(data):
                self._svg_data = data
                pix = self._render_svg_to_pixmap(data)
                if not pix.isNull():
                    return pix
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

    # ── Async PDF rendering ─────────────────────────────────────────

    def _night(self) -> pdf_render.Night | None:
        """The paper and ink a PDF page takes on a dark page, else None.

        A page left white there glares, and ink written over it in the theme's
        own colour is white on white.
        """
        scene_obj = self._scene_typed()
        if not _dark_pdfs or not getattr(scene_obj, "theme_is_dark", False):
            return None
        return scene_obj.pdf_night

    def _take_raster(self, image: QImage, night: pdf_render.Night | None) -> None:
        self._base_pixmap = QPixmap.fromImage(image)
        self._rendered_px_width = float(self._base_pixmap.width())
        self._raster_night = night

    def _consider_pdf_render(
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem | None,
        widget: QWidget | None,
        rect: QRectF,
    ) -> None:
        """Called from paint: request/upgrade the raster to fit what's shown."""
        if self._render_failed:
            return
        scene_obj = self._scene_typed()
        # Only true offscreen targets skip the queue. Testing the *foreground*
        # flag here used to look equivalent, but the pan render buffer sets it
        # too — and the buffer paints the first frame a card is ever visible in,
        # so the request that first paint exists to make was never sent. The
        # device cache then held that placeholder frame and paint() was not
        # called again, which is why a card would sit on "Loading PDF…" until
        # something forced a live redraw.
        if getattr(scene_obj, "_is_offscreen_render_target", False):
            return  # rendered once into a pixmap: sync path only
        if self._requested_px_width > 0.0 and self._requested_night != self._night():
            # The theme changed under it; the old picture stays up meanwhile.
            self._request_pdf_render(self._requested_px_width)
            return
        lod = 1.0
        if option is not None:
            lod = option.levelOfDetailFromTransform(painter.worldTransform())
        target = rect.width() * lod * _RENDER_QUALITY
        target = min(max(target, _MIN_TARGET_PX_W), _MAX_TARGET_PX_W)
        if self._requested_px_width <= 0.0:
            self._request_pdf_render(target)
        elif (
            target > self._requested_px_width * _UPGRADE_RATIO
            or target * _DOWNGRADE_RATIO < self._requested_px_width
        ):
            # Restarted every paint while the zoom is still moving, so the
            # re-render fires once the view settles.
            self._deferred_px_width = target
            self._rerender_timer.start()

    def _on_rerender_timeout(self) -> None:
        if self._deferred_px_width <= 0.0 or is_deleted(self):
            return
        if self._svg_data is not None:
            self._render_svg(self._deferred_px_width)
            self._deferred_px_width = 0.0
            self.update()
        else:
            self._request_pdf_render(self._deferred_px_width)

    def _request_pdf_render(self, target_px_width: float) -> None:
        self._render_gen += 1
        gen = self._render_gen
        self._requested_px_width = target_px_width
        self._requested_night = night = self._night()
        self._deferred_px_width = 0.0

        ref = weakref.ref(self)

        def stale() -> bool:
            item = ref()
            return item is None or item._render_gen != gen

        def deliver(result: pdf_render.RenderResult) -> None:
            item = ref()
            if item is None or is_deleted(item):
                return
            item._apply_pdf_render(gen, result, night)

        pdf_render.request_render(
            self._pdf_cache_key(),
            self._resolve_source_bytes(),
            self.media_item.source_path,
            self.media_item.page_index,
            target_px_width,
            extract_text=self._text_overlay is None,
            stale=stale,
            deliver=deliver,
            night=night,
        )

    def _apply_pdf_render(
        self,
        gen: int,
        result: pdf_render.RenderResult,
        night: pdf_render.Night | None = None,
    ) -> None:
        if gen != self._render_gen:
            return  # superseded by a newer request
        if result.error or result.image is None:
            if self._base_pixmap.isNull():
                self._render_failed = True
                self.update()
            return
        self._render_failed = False
        self._take_raster(result.image, night)
        if result.page_count > 0:
            self.media_item.pdf_page_count = max(1, result.page_count)
        if result.text_data is not None and self._text_overlay is None:
            self._add_text_overlay(result.text_data)
        self.update()

    def _add_text_overlay(self, text_data: pdf_render.PdfTextData) -> None:
        from .pdf_text_overlay import PdfTextOverlayItem

        overlay = PdfTextOverlayItem(self, text_data, parent=self)
        overlay.setPos(0, 0)
        self._text_overlay = overlay

    def pdf_match_rect(self, query: str) -> QRectF | None:
        """Where *query* first is on this PDF page, in item coordinates.

        The text layer normally comes with the first render; a card just opened
        from a search result has not had one, so it is read here.
        """
        if self.media_item.kind != "pdf":
            return None
        if self._text_overlay is None:
            text_data = pdf_render.page_text_data(
                self._pdf_cache_key(),
                self._resolve_source_bytes(),
                self.media_item.source_path,
                self.media_item.page_index,
            )
            if text_data is None:
                return None
            self._add_text_overlay(text_data)
        return self._text_overlay.match_rect(query)

    def _drop_text_overlay(self) -> None:
        if self._text_overlay is None:
            return
        if self.scene() is not None:
            self.scene().removeItem(self._text_overlay)
        else:
            self._text_overlay.setParentItem(None)
        self._text_overlay = None

    def ensure_export_render(self) -> None:
        """Blocking high-quality render so exports never embed placeholders.

        Pins NoCache as well: scene.render must hand the PDF writer the
        full-resolution pixmap, never a screen-resolution cached raster.
        """
        self.setCacheMode(QGraphicsItem.CacheMode.NoCache)
        if self.media_item.kind == "pdf":
            night = self._night()
            if (
                not self._base_pixmap.isNull()
                and self._rendered_px_width >= _EXPORT_TARGET_PX_W
                and self._raster_night == night
            ):
                return
            result = pdf_render.render_page_sync(
                self._pdf_cache_key(),
                self._resolve_source_bytes(),
                self.media_item.source_path,
                self.media_item.page_index,
                _EXPORT_TARGET_PX_W,
                night=night,
            )
            if result.image is not None and not result.error:
                self._take_raster(result.image, night)
                if result.page_count > 0:
                    self.media_item.pdf_page_count = max(1, result.page_count)
        elif self._svg_data is not None:
            self._render_svg(_EXPORT_TARGET_PX_W)

    def ensure_preview_render(self, target_px_width: float) -> None:
        """Raster a card that has never been painted, for a thumbnail of it.

        The lazy path only queues a render from ``paint``, and skips even that
        for an offscreen target — so a card no one has scrolled to yet has
        nothing but its "Loading PDF…" placeholder to give a previewer, which
        will then cache the placeholder. A page at thumbnail size costs about
        2 ms. Cards already rendered, and anything that is not a PDF, cost
        nothing.

        Having no picture is the whole test, in-flight requests included: a
        render that has not landed yet is exactly a card that would hand over
        the placeholder, and when it does land it replaces this raster with
        its own. The request width is left alone, so a card first seen here
        still sizes itself properly the first time it is really shown.
        """
        if self.media_item.kind != "pdf" or self._render_failed:
            return
        if not self._base_pixmap.isNull():
            return
        night = self._night()
        result = pdf_render.render_page_sync(
            self._pdf_cache_key(),
            self._resolve_source_bytes(),
            self.media_item.source_path,
            self.media_item.page_index,
            max(target_px_width, _MIN_TARGET_PX_W),
            night=night,
        )
        if result.error or result.image is None:
            return
        self._take_raster(result.image, night)
        if result.page_count > 0:
            self.media_item.pdf_page_count = max(1, result.page_count)

    def preview_render_later(self, target_px_width: float, done) -> bool:
        """:meth:`ensure_preview_render` on the PDF thread; *done()* runs once
        the raster is in. False, and no call, when there is nothing to render.
        """
        if self.media_item.kind != "pdf" or self._render_failed:
            return False
        if not self._base_pixmap.isNull():
            return False
        night = self._night()
        ref = weakref.ref(self)

        def deliver(result: pdf_render.RenderResult) -> None:
            item = ref()
            if item is not None and not is_deleted(item) and result.image is not None:
                item._take_raster(result.image, night)
            done()

        pdf_render.request_render(
            self._pdf_cache_key(),
            self._resolve_source_bytes(),
            self.media_item.source_path,
            self.media_item.page_index,
            max(target_px_width, _MIN_TARGET_PX_W),
            extract_text=False,
            stale=lambda: False,  # done() has to run
            deliver=deliver,
            night=night,
        )
        return True

    def decode_small(self, target_px_width: float) -> None:
        """Decode a not-yet-painted image only *target_px_width* wide.

        For a throwaway thumbnail scene: a camera photo decoded whole for a
        card a couple of hundred pixels wide was 160 ms.
        """
        if not self._image_pending:
            return
        data = self._resolve_source_bytes()
        if not data or self._is_svg_data(data):
            return
        buffer = QBuffer()
        buffer.setData(QByteArray(data))
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        reader = QImageReader(buffer)
        size = reader.size()
        width = max(1, math.ceil(target_px_width))
        if size.isValid() and size.width() > width:
            reader.setScaledSize(QSize(width, max(1, round(size.height() * width / size.width()))))
        image = reader.read()
        if not image.isNull():
            self._image_pending = False
            self._base_pixmap = QPixmap.fromImage(image)

    def export_pixmap(self) -> QPixmap:
        """The picture this card would paint, for an exporter that wants it.

        Not ``pixmap()``: the base class's pixmap is never set, because ``paint``
        draws ``_base_pixmap`` itself. Call ``ensure_export_render`` first or a
        PDF card hands back a null one.
        """
        self._ensure_image()
        pix = self._base_pixmap
        page = self.media_item.page_index
        marks = [h for h in self.media_item.highlights if h["page"] == page]
        if pix.isNull() or not marks:
            return pix
        pix = pix.copy()
        dpr = pix.devicePixelRatio()
        painter = QPainter(pix)
        painter.setPen(Qt.PenStyle.NoPen)
        rect = QRectF(0.0, 0.0, pix.width() / dpr, pix.height() / dpr)
        for tint, path in pdf_highlights.paths(marks, page, rect):
            painter.fillPath(path, tint)
        painter.end()
        return pix

    def _placeholder_pixmap(self) -> QPixmap:
        """The "Loading PDF…" card, memoised on everything it draws from.

        ``paint`` reaches for this on every repaint while ``_base_pixmap`` is
        null — precisely the window in which a PDF card repaints most — and
        re-allocating and re-painting it cost 0.24 ms each time at 800x1000.
        """
        width = max(160, int(round(self.media_item.width)))
        height = max(120, int(round(self.media_item.height)))
        if self.media_item.kind == "pdf":
            label = "Missing PDF" if self._render_failed else "Loading PDF…"
        else:
            label = "Missing Image"

        key = (width, height, label)
        if self._placeholder_cache is not None and self._placeholder_cache[0] == key:
            return self._placeholder_cache[1]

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
        painter.drawText(
            QRectF(0, 0, width, height), Qt.AlignmentFlag.AlignCenter, label
        )
        painter.end()
        self._placeholder_cache = (key, pix)
        return pix

    def _refresh_scaled_pixmap(self) -> None:
        # The text overlay maps PDF points to the current rect on every paint,
        # so a resize needs no overlay rebuild — just a geometry refresh.
        self.prepareGeometryChange()
        self.update()

    def reload_content(self) -> None:
        if self.media_item.kind == "pdf":
            # Page (or source) changed: the old raster and text boxes are for
            # the previous page. Keep the stale pixmap up while the swap
            # renders — it beats flashing a placeholder.
            self._drop_text_overlay()
            target = max(self._requested_px_width, _MIN_TARGET_PX_W)
            self._render_failed = False
            self._request_pdf_render(target)
        else:
            self._base_pixmap = self._load_base_pixmap()
        self._refresh_scaled_pixmap()
        self.sync_to_model()

    def take_arrived_asset(self) -> None:
        """Draw the file that has just arrived in place of the empty card.

        Unlike :meth:`reload_content` this leaves the model alone: nothing about
        the page changed, so there is nothing to save.
        """
        if self.media_item.kind == "pdf":
            self._render_failed = False
            self._request_pdf_render(max(self._requested_px_width, _MIN_TARGET_PX_W))
        else:
            self._base_pixmap = self._load_base_pixmap()
            self._refresh_scaled_pixmap()

    def reload_from_model(self) -> None:
        """Show what the model now says after it was rewritten from outside.

        The caller announces the geometry change before rewriting the size.
        Leaves the model alone, like :meth:`take_arrived_asset`.
        """
        self._sync_in_progress = True
        try:
            self.setPos(self.media_item.x, self.media_item.y)
            self.setRotation(self.media_item.rotation)
        finally:
            self._sync_in_progress = False
        self.take_arrived_asset()

    def set_display_size(self, width: float, height: float) -> None:
        m = self.media_item
        size = (max(1.0, float(width)), max(1.0, float(height)))
        # Stamped here: sync_to_model compares against the size written below
        # and would see nothing change.
        if size != (m.width, m.height):
            m.modified_at = time.time()
        m.width, m.height = size
        self._refresh_scaled_pixmap()
        self.sync_to_model()

    def sync_to_model(self) -> None:
        if self._sync_in_progress:
            return
        self._sync_in_progress = True
        try:
            m = self.media_item
            rect = self.boundingRect()
            state = (
                self.pos().x(),
                self.pos().y(),
                self.rotation(),
                max(1.0, float(rect.width())),
                max(1.0, float(rect.height())),
            )
            # Stamped only when something moved: a sync that changed nothing
            # would make an untouched card look edited to the sync merge.
            if state != (m.x, m.y, m.rotation, m.width, m.height):
                m.x, m.y, m.rotation, m.width, m.height = state
                m.modified_at = time.time()
        finally:
            self._sync_in_progress = False

    def highlights_changed(self) -> None:
        self._highlight_paths = None
        self.update()

    def highlight_at(self, pos) -> dict | None:
        """The highlight under an item-local point."""
        rect = self.boundingRect()
        return pdf_highlights.at(
            self.media_item.highlights,
            self.media_item.page_index,
            pos.x() / rect.width(),
            pos.y() / rect.height(),
        )

    def select_all_pdf_text(self) -> str:
        if self.media_item.kind != "pdf":
            return ""
        text = pdf_render.page_text_sync(
            self._pdf_cache_key(),
            self._resolve_source_bytes(),
            self.media_item.source_path,
            self.media_item.page_index,
        )
        return text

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
            option.state &= _STATE_NOT_SELECTED

        if painter is None:
            return

        rect = self.boundingRect()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        self._ensure_image()
        if self.media_item.kind == "pdf":
            self._consider_pdf_render(painter, option, widget, rect)
        elif self._svg_data is not None:
            self._consider_svg_render(painter, option, rect)
        if not self._base_pixmap.isNull():
            # The real card is up; the stand-in is a full-size pixmap nobody
            # will ask for again.
            self._placeholder_cache = None
            painter.drawPixmap(rect.toRect(), self._base_pixmap)
        else:
            painter.drawPixmap(rect.toRect(), self._placeholder_pixmap())

        if self.media_item.highlights:
            key = (self.media_item.page_index, rect.width(), rect.height())
            if self._highlight_paths is None or self._highlight_paths[0] != key:
                self._highlight_paths = (
                    key,
                    pdf_highlights.paths(self.media_item.highlights, key[0], rect),
                )
            painter.setPen(Qt.PenStyle.NoPen)
            for tint, path in self._highlight_paths[1]:
                painter.fillPath(path, tint)

        # Keyed off its own flag, not _suppress_interactive_foreground: the
        # render buffer suppresses the foreground but must keep the badge, or
        # it would blink out during every pan.
        scene_obj = self._scene_typed()
        suppress_badge = bool(getattr(scene_obj, "_suppress_media_badges", False))
        if self.media_item.kind == "pdf" and self._show_badge and not suppress_badge:
            badge = QRectF(8.0, 8.0, 84.0, 24.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(15, 23, 42, 165))
            painter.drawRoundedRect(badge, 8.0, 8.0)
            painter.setPen(QPen(QColor("#f8fafc"), 1.0))
            label = f"PDF {self.media_item.page_index + 1}/{max(1, self.media_item.pdf_page_count)}"
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, label)

    def contextMenuEvent(self, event) -> None:  # noqa: C901
        if event is None:
            return

        if self.media_item.kind == "pdf":
            menu = GlassMenu()
            page_label = f"Page {self.media_item.page_index + 1}/{max(1, self.media_item.pdf_page_count)}"
            header = menu.addAction(page_label)
            header.setEnabled(False)
            menu.addSeparator()
            overlay = self._text_overlay
            link = overlay.link_at(event.pos()) if overlay is not None else None
            open_link_action = copy_link_action = None
            if link is not None and link.url:
                open_link_action = menu.addAction("Open Link")
                copy_link_action = menu.addAction("Copy Link Address")
                menu.addSeparator()
            elif link is not None:
                open_link_action = menu.addAction(
                    f"Go to Linked Page ({link.page_index + 1})"
                )
                menu.addSeparator()
            selected_text = overlay.get_selected_text() if overlay else ""
            highlight = self.highlight_at(event.pos())
            highlight_action = (
                menu.addAction("Highlight Selected Text") if selected_text else None
            )
            unhighlight_action = (
                menu.addAction("Remove Highlight") if highlight is not None else None
            )
            copy_selected_action = (
                menu.addAction("Copy Selected Text") if selected_text else None
            )
            copy_action = menu.addAction("Copy Page Text")
            menu.addSeparator()
            jump_action = menu.addAction("Go to PDF Page…")
            menu.addSeparator()
            # Entries a feature of the window adds (the AI Studio), when it is on.
            extras_for = getattr(self._scene_typed(), "context_extras", None)
            extras = {
                menu.addAction(label): callback
                for label, callback in (extras_for(self, selected_text) if callable(extras_for) else ())
            }
            if extras:
                menu.addSeparator()
            delete_this_action = menu.addAction("Delete This PDF Page")
            delete_all_action = menu.addAction("Delete Entire PDF")

            chosen = menu.exec(event.screenPos())
            # Nothing owns a parentless menu (see TextBoxItem._exec_menu).
            menu.deleteLater()
            if chosen is None:
                return

            scene_obj = self._scene_typed()
            if chosen == highlight_action and scene_obj is not None:
                scene_obj.pdf_highlight_requested.emit(overlay)
                return
            if chosen == unhighlight_action and scene_obj is not None:
                pdf_highlights.apply(
                    scene_obj,
                    self,
                    [h for h in self.media_item.highlights if h is not highlight],
                    "Remove highlight",
                )
                return
            if chosen in extras:
                extras[chosen]()
                return
            if chosen == open_link_action and overlay is not None:
                overlay.follow_link(link)
                return
            if chosen == copy_link_action and scene_obj is not None:
                scene_obj.copy_text_to_clipboard(normalize_url(link.url))
                return
            if chosen == jump_action and scene_obj is not None:
                total = max(1, self.media_item.pdf_page_count)
                current = self.media_item.page_index + 1
                views = self.scene().views() if self.scene() is not None else []
                target = glass_number(
                    views[0] if views else None,
                    "Go to PDF Page",
                    f"Page number (1–{total}):",
                    value=current,
                    minimum=1,
                    maximum=total,
                )
                if target is not None:
                    select_page = getattr(scene_obj, "select_pdf_group_page_item", None)
                    if callable(select_page) and select_page(self.media_item, target):
                        return
                    if self.set_pdf_page(target):
                        update = getattr(scene_obj, "notify_media_changed", None)
                        if callable(update):
                            update()
                return
            if chosen == copy_selected_action and scene_obj is not None:
                scene_obj.copy_text_to_clipboard(selected_text)
                return
            if chosen == copy_action:
                text = self.select_all_pdf_text()
                if text and scene_obj is not None:
                    copy = getattr(scene_obj, "copy_text_to_clipboard", None)
                    if callable(copy):
                        copy(text)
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
