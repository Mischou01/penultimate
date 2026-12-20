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
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Iterator

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QImage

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


# The (paper, ink) colour names a page is redrawn in for a dark theme.
Night = tuple[str, str]


@dataclass
class RenderResult:
    image: QImage | None
    page_count: int
    page_size: tuple[float, float]
    text_data: PdfTextData | None
    error: str | None = None
    # Where the page's photographs are, as an alpha plane the size of *image*
    # (a numpy array). Only looked for when the page is to be redrawn dark.
    pictures: object | None = None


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
    night: Night | None = None


def document_key(media) -> str:
    """What the document a media item shows is cached under."""
    return (
        media.asset_sha256
        or media.pdf_source_uid
        or media.asset_path
        or media.source_path
        or media.uid
    )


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
    find_pictures: bool = False,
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

        text_data = _text_data(doc, page, pt_w, pt_h) if extract_text else None
        pictures = _pictures(page, scale) if find_pictures else None
        if pictures is not None and pictures.shape != (image.height(), image.width()):
            pictures = None
        return RenderResult(image, page_count, (pt_w, pt_h), text_data, pictures=pictures)
    finally:
        page.close()


def _text_data(doc, page, pt_w: float, pt_h: float) -> PdfTextData:
    """Lock must be held."""
    textpage = page.get_textpage()
    try:
        n = textpage.count_chars()
        boxes = [textpage.get_charbox(i, loose=True) for i in range(n)]
        text = textpage.get_text_range(0, n) if n > 0 else ""
        links = _page_links(doc, page, textpage)
    finally:
        textpage.close()
    placed = _as_shown(page, pt_w, pt_h)
    if placed is not None:
        boxes = [placed(box) for box in boxes]
        links = [replace(link, rects=tuple(map(placed, link.rects))) for link in links]
    return PdfTextData(boxes, text or "", pt_w, pt_h, links)


def _as_shown(page, pt_w: float, pt_h: float) -> Callable[[Box], Box] | None:
    """Moves a box from where the file has it to where the page shows it, in
    points up from the bottom left; None when those are the same.

    pdfium gives text boxes as they were before the page was rotated or cropped.
    """
    import pypdfium2.raw as raw

    fine = 1000  # it answers in whole pixels, so ask about a very large page

    def shown(x: float, y: float) -> tuple[float, float]:
        dx, dy = ctypes.c_int(), ctypes.c_int()
        raw.FPDF_PageToDevice(
            page.raw, 0, 0, round(pt_w * fine), round(pt_h * fine), 0, x, y,
            ctypes.byref(dx), ctypes.byref(dy),
        )
        return dx.value / fine, pt_h - dy.value / fine

    ox, oy = shown(0, 0)
    (ax, ay), (bx, by) = shown(fine, 0), shown(0, fine)
    ax, ay, bx, by = ((v - o) / fine for v, o in ((ax, ox), (ay, oy), (bx, ox), (by, oy)))
    if max(abs(v) for v in (ox, oy, ax - 1, ay, bx, by - 1)) < 0.01:
        return None

    def placed(box: Box) -> Box:
        xs = [ox + ax * x + bx * y for x, y in ((box[0], box[1]), (box[2], box[3]))]
        ys = [oy + ay * x + by * y for x, y in ((box[0], box[1]), (box[2], box[3]))]
        return min(xs), min(ys), max(xs), max(ys)

    return placed


# How much of an image has to be as light as paper for it to be a scan or a
# figure, and how much of one with holes in it has to be paper or ink for it to
# be line art. Either is the page's own content and turns dark with it.
_PAPER_SHARE = 0.75
_LINE_ART_SHARE = 0.9
_FORM_DEPTH = 8


def _pictures(page, scale: float):
    """Where the page's photographs show, as an alpha plane; None without any.

    Lock must be held. Turning lightness over suits text and drawings, but a
    photograph comes out as its own negative, so those are found here and left
    alone. The page is drawn once more with everything but its images switched
    off, onto nothing: what that leaves is exactly where they show, cropped and
    see-through as the page has them. The switching is undone before returning.
    """
    import numpy as np
    import pypdfium2.raw as raw

    set_active = getattr(raw, "FPDFPageObj_SetIsActive", None)
    if set_active is None:
        return None  # an older pdfium: every image turns with the page
    images: list[tuple[object, tuple]] = []
    hidden: list[object] = []

    def walk(count, get, holder, forms: tuple) -> None:
        for index in range(count(holder)):
            obj = get(holder, index)
            kind = raw.FPDFPageObj_GetType(obj)
            if kind == raw.FPDF_PAGEOBJ_FORM and len(forms) < _FORM_DEPTH:
                walk(raw.FPDFFormObj_CountObjects, raw.FPDFFormObj_GetObject, obj, (obj, *forms))
            elif kind == raw.FPDF_PAGEOBJ_IMAGE:
                images.append((obj, forms))
            else:
                hidden.append(obj)

    walk(raw.FPDFPage_CountObjects, raw.FPDFPage_GetObject, page.raw, ())
    if not images:
        return None

    def images_alone():
        bitmap = page.render(
            scale=scale,
            fill_color=(0, 0, 0, 0),
            force_bitmap_format=raw.FPDFBitmap_BGRA,
            draw_annots=False,
            may_draw_forms=False,
        )
        rows = np.frombuffer(bitmap.buffer, np.uint8).reshape(bitmap.height, bitmap.stride)
        return rows[:, : bitmap.width * 4].reshape(bitmap.height, bitmap.width, 4)

    def box(obj, forms: tuple) -> tuple[int, int, int, int]:
        """The image's bounds in pixels. Roomy for a cropped one: its crop is not in them."""
        left, bottom, right, top = (ctypes.c_float() for _ in range(4))
        raw.FPDFPageObj_GetBounds(obj, left, bottom, right, top)
        corners = [(x.value, y.value) for x in (left, right) for y in (bottom, top)]
        for form in forms:  # innermost first: its matrix places what it holds
            m = raw.FS_MATRIX()
            raw.FPDFPageObj_GetMatrix(form, m)
            corners = [(m.a * x + m.c * y + m.e, m.b * x + m.d * y + m.f) for x, y in corners]
        xs, ys = [], []
        for x, y in corners:
            px, py = ctypes.c_int(), ctypes.c_int()
            raw.FPDF_PageToDevice(page.raw, 0, 0, width, height, 0, x, y, px, py)
            xs.append(px.value)
            ys.append(py.value)
        return max(0, min(xs)), max(0, min(ys)), min(width, max(xs)), min(height, max(ys))

    def page_content(obj, forms: tuple) -> bool:
        x0, y0, x1, y1 = box(obj, forms)
        step = 1 + max(x1 - x0, y1 - y0) // 512
        part = alone[y0:y1:step, x0:x1:step]
        shown = part[..., 3] >= 250
        colours = part[shown][:, :3]
        if not len(colours):
            return True  # nothing of it shows
        light = float((colours.min(axis=1) >= 200).mean())
        if len(colours) >= 0.95 * shown.size:
            return light >= _PAPER_SHARE
        ink = float((colours.max(axis=1) <= 64).mean())
        return light + ink >= _LINE_ART_SHARE

    for obj in hidden:
        set_active(obj, False)
    try:
        alone = images_alone()
        height, width = alone.shape[:2]
        content = [obj for obj, forms in images if page_content(obj, forms)]
        if len(content) == len(images):
            return None
        if content:
            for obj in content:
                set_active(obj, False)
            hidden += content
            alone = images_alone()
        alpha = alone[..., 3].copy()
    finally:
        for obj in hidden:
            set_active(obj, True)
    return alpha if alpha.any() else None


def night_image(image: QImage, paper: QColor, ink: QColor, pictures=None) -> QImage:
    """*image* as it reads on a dark page: white becomes *paper*, black *ink*.

    Lightness is turned over and hue kept, so a red curve in a figure is still
    red; a plain inversion would make it cyan. Adding ``255 - max - min`` to
    every channel is exactly that flip in HSL. *pictures* is the alpha plane
    from :func:`_pictures`: where it is set the page keeps the colours it has.
    """
    import numpy as np

    src = image.convertToFormat(QImage.Format.Format_RGB32)
    width, height = src.width(), src.height()
    pixels = np.frombuffer(src.constBits(), np.uint8).reshape(
        height, src.bytesPerLine()
    )[:, : width * 4].reshape(height, width, 4)
    # Channel by channel: numpy reduces along a length-3 axis very slowly.
    blue, green, red = (pixels[..., channel] for channel in range(3))
    shift = np.maximum(np.maximum(blue, green), red).astype(np.int16)
    shift += np.minimum(np.minimum(blue, green), red)
    np.subtract(255, shift, out=shift)
    out = np.empty((height, width, 4), np.uint8)
    out[..., 3] = 255
    ends = zip(
        (paper.blue(), paper.green(), paper.red()),
        (ink.blue(), ink.green(), ink.red()),
    )
    for channel, (low, high) in enumerate(ends):
        ramp = np.linspace(low, high, 256).round().astype(np.uint8)
        np.take(ramp, pixels[..., channel] + shift, out=out[..., channel])
    if pictures is not None:
        # Only the rows and columns a picture reaches: most of a page has none.
        rows, cols = np.flatnonzero(pictures.any(axis=1)), np.flatnonzero(pictures.any(axis=0))
        area = np.s_[rows[0] : rows[-1] + 1, cols[0] : cols[-1] + 1]
        alpha = pictures[area][..., None].astype(np.uint16)
        mixed = pixels[area][..., :3] * alpha + out[area][..., :3] * (255 - alpha)
        out[area][..., :3] = (mixed + 127) // 255
    return QImage(
        out.data, width, height, width * 4, QImage.Format.Format_RGB32
    ).copy()


def _in_theme(result: RenderResult, night: Night | None) -> RenderResult:
    if night is not None and result.image is not None:
        result.image = night_image(
            result.image, QColor(night[0]), QColor(night[1]), result.pictures
        )
    result.pictures = None
    return result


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
    night: Night | None = None,
) -> RenderResult:
    """Blocking render for export and other must-have-it-now paths."""
    try:
        with _LOCK:
            result = _render_locked(
                key, source_bytes, source_path, page_index,
                target_px_width, extract_text, night is not None,
            )
        return _in_theme(result, night)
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


def page_text_data(
    key: str,
    source_bytes: bytes | None,
    source_path: str | None,
    page_index: int,
) -> PdfTextData | None:
    """A page's text layer without drawing the page, or None if it has none."""
    try:
        with _LOCK:
            doc = _document(key, source_bytes, source_path)
            page = doc[min(max(page_index, 0), len(doc) - 1)]
            try:
                width, height = page.get_size()
                return _text_data(doc, page, max(1.0, width), max(1.0, height))
            finally:
                page.close()
    except Exception:
        return None


def read_texts(
    source_bytes: bytes | None, source_path: str | None, indexes: list[int]
) -> Iterator[tuple[int, str]]:
    """Each of those pages' text as pdfium gives it, for a thread going through
    many files; nothing at all while the file is not on this device.

    The document is its own and not :func:`_document`'s: a pass over the whole
    notebook would push the ones on screen out of that cache. The lock is let go
    between pages, so a page waiting to be drawn gets its turn.
    """
    pdfium = _get_pypdfium2()
    if pdfium is None or not (
        source_bytes or (source_path and Path(source_path).is_file())
    ):
        return
    doc = None
    try:
        for index in indexes:
            text = ""
            with contextlib.suppress(Exception), _LOCK:
                if doc is None:
                    doc = pdfium.PdfDocument(source_bytes or source_path)
                page = doc[min(max(index, 0), len(doc) - 1)]
                try:
                    textpage = page.get_textpage()
                    try:
                        text = textpage.get_text_range()
                    finally:
                        textpage.close()
                finally:
                    page.close()
            yield index, text
    finally:
        if doc is not None:
            with _LOCK:
                doc.close()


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
                        job.night is not None,
                    )
                # Here and not where it lands: a full page is tens of
                # milliseconds the GUI thread would spend mid-scroll.
                result = _in_theme(result, job.night)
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
    night: Night | None = None,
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
            night=night,
        )
    )
