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

import queue
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QImage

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


@dataclass
class PdfTextData:
    """Everything the selection overlay needs, detached from pdfium objects."""

    char_boxes: list[tuple[float, float, float, float]]
    text: str
    page_width: float
    page_height: float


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
    _DOCS[key] = doc
    while len(_DOCS) > _MAX_DOCS:
        _, evicted = _DOCS.popitem(last=False)
        try:
            evicted.close()
        except Exception:
            pass
    return doc


def drop_document(key: str) -> None:
    """Evict a cached document early (e.g. when its media group is deleted)."""
    with _LOCK:
        doc = _DOCS.pop(key, None)
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass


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
                boxes = [textpage.get_charbox(i) for i in range(n)]
                text = textpage.get_text_range(0, n) if n > 0 else ""
            finally:
                textpage.close()
            text_data = PdfTextData(boxes, text or "", pt_w, pt_h)

        return RenderResult(image, page_count, (pt_w, pt_h), text_data)
    finally:
        page.close()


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

    done = pyqtSignal(object)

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
