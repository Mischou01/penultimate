"""Shared pdfium access: one document cache, one lock, one render thread.

pdfium is not thread-safe, so every call into it — rendering, text extraction,
even closing a document — happens under :data:`_LOCK`. Rendering runs on a
single daemon worker thread (the ctypes call releases the GIL, so the UI stays
live); results come back to the GUI thread through a queued Qt signal.

Documents are parsed once and kept in a small LRU keyed by the media item's
source identity, so the twenty cards of a twenty-page PDF share one parse
instead of re-opening the file per card and per text overlay.
"""

from __future__ import annotations

import contextlib
import ctypes
import queue
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Callable

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

_PYPDFIUM2_UNSET = object()
_PYPDFIUM2 = _PYPDFIUM2_UNSET

_LOCK = threading.RLock()
_DOCS: OrderedDict[str, object] = OrderedDict()
_MAX_DOCS = 4
# Bounds one render's pixel count (≈ 45 MB ARGB32) so a poster-sized page at
# high zoom can't balloon memory; quality degrades gracefully past it.
_MAX_PIXELS = 12_000_000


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


Box = tuple[float, float, float, float]  # (left, bottom, right, top), PDF points


@dataclass(frozen=True)
class PdfLink:
    """One clickable spot on a page: a web address or a page of the same PDF."""

    rects: tuple[Box, ...]
    url: str = ""
    page_index: int = -1
    dest_y: float | None = None  # where on the target page, PDF points up


@dataclass
class PdfTextData:
    """Everything the selection overlay needs, detached from pdfium objects."""

    char_boxes: list[Box]
    text: str
    page_width: float
    page_height: float
    links: list[PdfLink] = field(default_factory=list)


@dataclass
class RenderResult:
    image: QImage | None
    page_count: int
    page_size: tuple[float, float]
    text_data: PdfTextData | None
    error: str | None = None


@dataclass
class _Job:
    key: str
    source_bytes: bytes | None
    source_path: str | None
    page_index: int
    target_px_width: float
    extract_text: bool
    stale: Callable[[], bool]
    deliver: Callable[[RenderResult], None]


def _document(key: str, source_bytes: bytes | None, source_path: str | None):
    """Open (or fetch from the LRU) the document for *key*. Lock must be held."""
    doc = _DOCS.get(key)
    if doc is not None:
        _DOCS.move_to_end(key)
        return doc
    pypdfium2 = _get_pypdfium2()
    if pypdfium2 is None:
        raise RuntimeError("pypdfium2 is not available")
    if source_bytes is not None:
        doc = pypdfium2.PdfDocument(source_bytes)
    elif source_path:
        doc = pypdfium2.PdfDocument(source_path)
    else:
        raise RuntimeError("no PDF source")
    # Without this pdfium skips form widgets, so filled-in fields render blank.
    doc.init_forms()
    _DOCS[key] = doc
    while len(_DOCS) > _MAX_DOCS:
        _, evicted = _DOCS.popitem(last=False)
        with contextlib.suppress(Exception):
            evicted.close()
    return doc


def drop_document(key: str) -> None:
    """Evict a cached document early (e.g. when its media group is deleted)."""
    with _LOCK:
        doc = _DOCS.pop(key, None)
        if doc is not None:
            with contextlib.suppress(Exception):
                doc.close()


def _render_locked(
    key: str,
    source_bytes: bytes | None,
    source_path: str | None,
    page_index: int,
    target_px_width: float,
    extract_text: bool,
) -> RenderResult:
    import pypdfium2.raw as pypdfium2_raw

    doc = _document(key, source_bytes, source_path)
    page_count = len(doc)
    if page_count <= 0:
        return RenderResult(None, 0, (0.0, 0.0), None, error="empty document")

    index = min(max(page_index, 0), page_count - 1)
    page = doc[index]
    try:
        pt_w, pt_h = page.get_size()
        pt_w = max(1.0, float(pt_w))
        pt_h = max(1.0, float(pt_h))
        scale = max(0.05, target_px_width / pt_w)
        max_scale = (_MAX_PIXELS / (pt_w * pt_h)) ** 0.5
        scale = min(scale, max_scale)

        bitmap = page.render(
            scale=scale, force_bitmap_format=pypdfium2_raw.FPDFBitmap_BGRA
        )
        # .copy() is the one full-size copy; the ctor just wraps the buffer.
        image = QImage(
            bitmap.buffer,
            bitmap.width,
            bitmap.height,
            bitmap.stride,
            QImage.Format.Format_ARGB32,
        ).copy()
        if image.isNull():
            return RenderResult(
                None, page_count, (pt_w, pt_h), None, error="null image"
            )

        text_data = None
        if extract_text:
            textpage = page.get_textpage()
            try:
                n = textpage.count_chars()
                boxes = [textpage.get_charbox(i, loose=True) for i in range(n)]
                text = textpage.get_text_range(0, n) if n > 0 else ""
                links = _page_links(doc, page, textpage)
            finally:
                textpage.close()
            text_data = PdfTextData(boxes, text or "", pt_w, pt_h, links)

        return RenderResult(image, page_count, (pt_w, pt_h), text_data)
    finally:
        page.close()


def _page_links(doc, page, textpage) -> list[PdfLink]:
    """Link annotations, plus web addresses printed as plain text. Lock held.

    Addresses a link annotation already covers are left out, so one printed
    URL under a real link is one link, not two.
    """
    import pypdfium2.raw as raw

    links: list[PdfLink] = []
    pos, annot = ctypes.c_int(0), raw.FPDF_LINK()
    while raw.FPDFLink_Enumerate(page.raw, ctypes.byref(pos), ctypes.byref(annot)):
        rect = raw.FS_RECTF()
        if not raw.FPDFLink_GetAnnotRect(annot, ctypes.byref(rect)):
            continue
        box = (rect.left, rect.bottom, rect.right, rect.top)
        dest = raw.FPDFLink_GetDest(doc.raw, annot)
        action = raw.FPDFLink_GetAction(annot)
        if not dest and action:
            kind = raw.FPDFAction_GetType(action)
            if kind == raw.PDFACTION_URI:
                size = raw.FPDFAction_GetURIPath(doc.raw, action, None, 0)
                buf = ctypes.create_string_buffer(size)
                raw.FPDFAction_GetURIPath(doc.raw, action, buf, size)
                url = buf.value.decode("utf-8", "replace").strip()
                if url:
                    links.append(PdfLink((box,), url=url))
                continue
            if kind == raw.PDFACTION_GOTO:
                dest = raw.FPDFAction_GetDest(doc.raw, action)
        if not dest:
            continue
        index = raw.FPDFDest_GetDestPageIndex(doc.raw, dest)
        if index < 0:
            continue
        has = [ctypes.c_int() for _ in range(3)]
        xyz = [ctypes.c_float() for _ in range(3)]
        dest_y = None
        if raw.FPDFDest_GetLocationInPage(
            dest, *(ctypes.byref(v) for v in has + xyz)
        ) and has[1].value:
            dest_y = xyz[1].value
        links.append(PdfLink((box,), page_index=index, dest_y=dest_y))

    annotated = [link.rects[0] for link in links]
    weblinks = raw.FPDFLink_LoadWebLinks(textpage.raw)
    if not weblinks:
        return links
    try:
        for i in range(raw.FPDFLink_CountWebLinks(weblinks)):
            size = raw.FPDFLink_GetURL(weblinks, i, None, 0)
            if size <= 1:
                continue
            buf = (ctypes.c_ushort * size)()
            raw.FPDFLink_GetURL(weblinks, i, buf, size)
            url = bytes(buf).decode("utf-16-le").rstrip("\x00").strip()
            rects = []
            for j in range(raw.FPDFLink_CountRects(weblinks, i)):
                l, t, r, b = (ctypes.c_double() for _ in range(4))
                if raw.FPDFLink_GetRect(
                    weblinks, i, j, *(ctypes.byref(v) for v in (l, t, r, b))
                ):
                    rects.append((l.value, b.value, r.value, t.value))
            if url and rects and not any(
                _covers(outer, inner) for outer in annotated for inner in rects
            ):
                links.append(PdfLink(tuple(rects), url=url))
    finally:
        raw.FPDFLink_CloseWebLinks(weblinks)
    return links


def _covers(outer: Box, inner: Box) -> bool:
    cx, cy = (inner[0] + inner[2]) / 2, (inner[1] + inner[3]) / 2
    return (
        min(outer[0], outer[2]) <= cx <= max(outer[0], outer[2])
        and min(outer[1], outer[3]) <= cy <= max(outer[1], outer[3])
    )


def render_page_sync(
    key: str,
    source_bytes: bytes | None,
    source_path: str | None,
    page_index: int,
    target_px_width: float,
    *,
    extract_text: bool = False,
) -> RenderResult:
    """Blocking render for export and other must-have-it-now paths."""
    try:
        with _LOCK:
            return _render_locked(
                key, source_bytes, source_path, page_index,
                target_px_width, extract_text,
            )
    except Exception as exc:
        return RenderResult(None, 0, (0.0, 0.0), None, error=str(exc))


def page_text_sync(
    key: str,
    source_bytes: bytes | None,
    source_path: str | None,
    page_index: int,
) -> str:
    try:
        with _LOCK:
            doc = _document(key, source_bytes, source_path)
            page_count = len(doc)
            if page_count <= 0:
                return ""
            page = doc[min(max(page_index, 0), page_count - 1)]
            try:
                textpage = page.get_textpage()
                try:
                    return (textpage.get_text_bounded() or "").strip()
                finally:
                    textpage.close()
            finally:
                page.close()
    except Exception:
        return ""


class _Dispatcher(QObject):
    """Hops render results from the worker thread onto the GUI thread."""

    done = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.done.connect(self._deliver)

    @staticmethod
    def _deliver(payload) -> None:
        deliver, result = payload
        deliver(result)


_dispatcher: _Dispatcher | None = None
_jobs: queue.Queue[_Job] = queue.Queue()
_worker_started = False


def _worker_loop() -> None:
    while True:
        job = _jobs.get()
        try:
            if job.stale():
                continue
            try:
                with _LOCK:
                    result = _render_locked(
                        job.key,
                        job.source_bytes,
                        job.source_path,
                        job.page_index,
                        job.target_px_width,
                        job.extract_text,
                    )
            except Exception as exc:
                result = RenderResult(None, 0, (0.0, 0.0), None, error=str(exc))
            dispatcher = _dispatcher
            if dispatcher is not None:
                dispatcher.done.emit((job.deliver, result))
        except Exception:
            pass
        finally:
            _jobs.task_done()


def submit(job: _Job) -> None:
    """Queue an async render. Must be called from the GUI thread."""
    global _dispatcher, _worker_started
    if _dispatcher is None:
        _dispatcher = _Dispatcher()
    if not _worker_started:
        _worker_started = True
        threading.Thread(
            target=_worker_loop, name="pdf-render", daemon=True
        ).start()
    _jobs.put(job)


def page_count(key: str, source_bytes: bytes | None, source_path: str | None) -> int:
    """How many pages a PDF holds, or 0 if it cannot be read.

    Public so an importer can size a card stack without standing up a render
    job. Takes ``_LOCK`` like every other pdfium call in here: the library is
    not thread-safe, and one lock is the whole of what keeps that true.
    """
    with _LOCK:
        try:
            return max(0, len(_document(key, source_bytes, source_path)))
        except Exception:
            return 0



def page_sizes(
    key: str, source_bytes: bytes | None, source_path: str | None
) -> list[tuple[float, float]]:
    """(width, height) in points of every page, or [] if it cannot be read."""
    with _LOCK:
        try:
            doc = _document(key, source_bytes, source_path)
            sizes = []
            for index in range(len(doc)):
                page = doc[index]
                try:
                    width, height = page.get_size()
                finally:
                    page.close()
                sizes.append((max(1.0, float(width)), max(1.0, float(height))))
            return sizes
        except Exception:
            return []
def request_render(
    key: str,
    source_bytes: bytes | None,
    source_path: str | None,
    page_index: int,
    target_px_width: float,
    *,
    extract_text: bool,
    stale: Callable[[], bool],
    deliver: Callable[[RenderResult], None],
) -> None:
    submit(
        _Job(
            key=key,
            source_bytes=source_bytes,
            source_path=source_path,
            page_index=page_index,
            target_px_width=target_px_width,
            extract_text=extract_text,
            stale=stale,
            deliver=deliver,
        )
    )
