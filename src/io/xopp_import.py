"""Importer for Xournal++ ``.xopp`` documents.

Xournal++ is the app most people arriving here are arriving *from*, and its
format is XML — plain, or gzipped, which is what it writes by default.
Everything below maps onto something the page model already has: a stroke's
per-segment widths become point pressures, ``tool="highlighter"`` becomes the
highlighter, the paper style becomes a ``BackgroundStyle``, a page's size
becomes a ``PageLayout``, and a PDF background becomes a full-page media item.

Pages are pulled one at a time off ``iterparse`` and converted as they end,
rather than parsed into one tree. A notebook of dense handwriting is mostly
coordinates: real ones here reach 53 MB of XML, which as an ElementTree is an
order of magnitude more resident memory than as ``Stroke`` objects.
"""

from __future__ import annotations

import base64
import gzip
import html
import unicodedata
import uuid
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Iterator

from ..model.media_item import MediaItem
from ..model.notebook import Notebook
from ..model.page import SHEET_GAP_PX, BackgroundStyle, Page
from ..model.section import Section
from ..model.stroke import Point, Stroke
from ..model.text_box import TextBox

PT_TO_PX = 96.0 / 72.0

# A ceiling on the XML we will read, not on the file: a .xopp is gzip, so a
# small one can decompress to anything at all. Streaming means this is never
# held at once — it is only here so a bomb stops instead of running forever.
MAX_XML_BYTES = 256 * 1024 * 1024

NAMED_COLORS = {
    "black": "#000000",
    "blue": "#0000ff",
    "red": "#ff0000",
    "green": "#008000",
    "gray": "#808080",
    "lightblue": "#add8e6",
    "lightgreen": "#90ee90",
    "pink": "#ffc0cb",
    "orange": "#ffa500",
    "yellow": "#ffff00",
    "white": "#ffffff",
}

# Xournal++'s paper styles. Its "graph" is a ruled grid, not our SQUARES.
_BACKGROUND_STYLES = {
    "plain": BackgroundStyle.BLANK,
    "none": BackgroundStyle.BLANK,
    "lined": BackgroundStyle.LINED,
    "ruled": BackgroundStyle.LINED,
    "graph": BackgroundStyle.GRID,
    "grid": BackgroundStyle.GRID,
    "isograph": BackgroundStyle.GRID,
    "dotted": BackgroundStyle.DOT_GRID,
    "isodotted": BackgroundStyle.DOT_GRID,
    "staves": BackgroundStyle.MUSIC_LINES,
}


@dataclass
class _PdfRun:
    """What a run of pages sharing one PDF background needs to agree on.

    Only the first page of such a run names the file; the rest give a page
    number alone. And every card cut from one document has to carry the same
    source uid and the same total, or the reader is told it is on "page 2 of 1"
    and the group cannot be navigated or deleted as a whole.
    """

    filename: str = ""
    documents: dict[str, tuple[str, int, bytes]] = field(default_factory=dict)

    def open(self, path: Path) -> tuple[str, int, bytes] | None:
        """(source uid, page count, bytes) for *path*, read at most once.

        The count is 0 for a PDF pdfium will not open — a broken file, or one
        the document names that is no longer really a PDF. Callers size the
        card off the page numbers in that case rather than trusting a guess.
        """
        key = str(path)
        known = self.documents.get(key)
        if known is not None:
            return known
        from ..core.pdf_render import page_count

        try:
            data = path.read_bytes()
        except OSError:
            return None
        entry = (uuid.uuid4().hex[:12], page_count(key, data, key), data)
        self.documents[key] = entry
        return entry


class _LimitedReader:
    """A read-only stream that raises once it has handed over *limit* bytes.

    Wrapped around the *decompressed* side of the gzip reader, which is the
    only place the size of a .xopp can run away from its size on disk.
    """

    def __init__(self, handle: BinaryIO, limit: int) -> None:
        self._handle = handle
        self._limit = limit
        self._seen = 0

    def read(self, size: int = -1) -> bytes:
        chunk = self._handle.read(size)
        self._seen += len(chunk)
        if self._seen > self._limit:
            raise ValueError(
                f"XOPP document exceeds {self._limit // (1024 * 1024)} MB of XML"
            )
        return chunk


def load_xopp_notebook(path: str | Path, *, media_root: str | Path | None = None) -> Notebook:
    """Read one ``.xopp`` file into a single-section notebook."""
    xopp_path = Path(path).expanduser().resolve()
    notebook = Notebook(title=xopp_path.stem)
    section = notebook.add_section(Section(title="Imported"))
    for page in read_xopp_pages(xopp_path, media_root=media_root):
        section.add_page(page)
    return notebook


def read_xopp_pages(
    path: str | Path, *, media_root: str | Path | None = None
) -> Iterator[Page]:
    """Yield one :class:`Page` per page in the document, in order.

    *media_root* is the folder the user pointed the import at, and bounds which
    files a document may pull bytes from — a ``.xopp`` names its PDF background
    by path, and those paths are not always inside the document's own folder.
    Anything outside is still linked by path, just not ingested.
    """
    for page, _height in _iter_pages(path, media_root, _PdfRun()):
        _shift_content(page, page.content_top_y())
        yield page


def read_xopp_note(
    path: str | Path,
    *,
    media_root: str | Path | None = None,
    pdfs_used: set[Path] | None = None,
) -> Page:
    """Read a whole document into ONE page, its pages stacked top to bottom.

    A ``.xopp`` is one note to the person who wrote it — a lecture, a sheet of
    exercises — however many pages it ran to. They are laid down the infinite
    canvas in order, each where the one before it ended, so nothing moves
    relative to its own page and nothing is cropped (see ``_shift_content``
    for why a bounded sheet would crop).

    The page takes the paper most of the document's pages used: a page has one
    background, a document can have one per page. *pdfs_used* collects every
    PDF a background was read from, so a folder import can tell the PDFs that
    are already inside a note from the ones that stand on their own.
    """
    pdfs = _PdfRun()
    note = Page(title=Path(path).stem)
    styles: Counter[BackgroundStyle] = Counter()
    y = note.content_top_y()
    for page, height in _iter_pages(path, media_root, pdfs):
        _shift_content(page, y)
        note.strokes.extend(page.strokes)
        note.text_boxes.extend(page.text_boxes)
        note.media_items.extend(page.media_items)
        styles[page.background] += 1
        y += height + SHEET_GAP_PX
    note.background = styles.most_common(1)[0][0] if styles else BackgroundStyle.BLANK
    if pdfs_used is not None:
        pdfs_used.update(Path(key) for key in pdfs.documents)
    return note


def _iter_pages(
    path: str | Path, media_root: str | Path | None, pdfs: _PdfRun
) -> Iterator[tuple[Page, float]]:
    """(page, its height in px) per page, content still at Xournal++'s y."""
    xopp_path = Path(path).expanduser().resolve()
    root = Path(media_root).expanduser().resolve() if media_root else xopp_path.parent

    with _open_xml(xopp_path) as stream:
        events = ET.iterparse(stream, events=("start", "end"))
        _, document = next(events)
        for event, element in events:
            if event != "end" or _local_name(element.tag) != "page":
                continue
            height = _safe_float(element.get("height"), 841.89) * PT_TO_PX
            yield _parse_page(element, xopp_path, root, pdfs), height
            # Both: the page we just converted, and the document's <preview>,
            # which is a full base64 PNG sitting in the tree beside it.
            element.clear()
            document.clear()


def _open_xml(path: Path):
    with path.open("rb") as probe:
        gzipped = probe.read(2) == b"\x1f\x8b"
    handle = gzip.open(path, "rb") if gzipped else path.open("rb")
    return _ReaderContext(handle, MAX_XML_BYTES)


class _ReaderContext:
    """Own the underlying handle so a partially-read document still closes."""

    def __init__(self, handle, limit: int) -> None:
        self._handle = handle
        self._reader = _LimitedReader(handle, limit)

    def __enter__(self) -> _LimitedReader:
        return self._reader

    def __exit__(self, *exc) -> None:
        self._handle.close()


def _parse_page(
    page_node: ET.Element, xopp_path: Path, media_root: Path, pdfs: _PdfRun
) -> Page:
    page = Page()

    width_pt = _safe_float(page_node.get("width"), 595.276)
    height_pt = _safe_float(page_node.get("height"), 841.89)
    page.background = BackgroundStyle.BLANK

    for background_node in _iter_children(page_node, "background"):
        kind = (background_node.get("type") or "").strip().lower()
        if kind == "pdf":
            _parse_pdf_background(
                background_node,
                page,
                xopp_path,
                media_root,
                pdfs,
                width_pt * PT_TO_PX,
                height_pt * PT_TO_PX,
            )
        else:
            # Xournal++ 1.x writes type="solid" style="graph"; files old enough
            # to predate that put the same word in type=.
            word = (background_node.get("style") or kind).strip().lower()
            page.background = _BACKGROUND_STYLES.get(word, BackgroundStyle.BLANK)

    for layer_node in _iter_children(page_node, "layer"):
        for child in list(layer_node):
            name = _local_name(child.tag)
            if name == "stroke":
                stroke = _parse_stroke(child)
                if stroke is not None:
                    page.strokes.append(stroke)
            elif name == "text":
                text_box = _parse_text_box(child)
                if text_box is not None:
                    page.text_boxes.append(text_box)
            elif name in ("image", "teximage"):
                # A teximage is a rendered formula: a PNG with the same corner
                # attributes as any other image, so it lands the same way.
                media = _parse_image_media(child)
                if media is not None:
                    page.media_items.append(media)

    return page


def _shift_content(page: Page, dy: float) -> None:
    """Drop everything on the page clear of the title block above it.

    Pages here reserve a band at the top for the title and the connections
    row; Xournal++ pages do not, and start at y=0. Measured over 558 real
    imported pages, 98% put ink under that band if left where they were.

    Which is also why an imported page stays on the infinite canvas rather
    than becoming the A4 sheet it measures: shifted down by the band, 67% of
    those same pages would push content off the bottom of a fixed sheet, and
    every one of them was in the 98% — so no offset saves a bounded page.
    Unbounded, nothing collides and nothing is cropped.
    """
    for stroke in page.strokes:
        for point in stroke.points:
            point.y += dy
    for text_box in page.text_boxes:
        text_box.y += dy
    for media in page.media_items:
        media.y += dy


def _parse_stroke(stroke_node: ET.Element) -> Stroke | None:
    coordinates = _floats(stroke_node.text or "")
    if len(coordinates) < 2:
        return None

    # Xournal++ writes a nominal width, then one width per segment when the pen
    # recorded pressure. That spread is most of what makes handwriting look
    # handwritten, so it is carried across as pressure against the widest point
    # rather than flattened to a single width.
    widths = _floats(stroke_node.get("width") or "")
    nominal = widths[0] if widths else 2.5
    per_segment = widths[1:]
    base = max([nominal, *per_segment]) if per_segment else nominal

    tool = (stroke_node.get("tool") or "").strip().lower()
    stroke = Stroke(
        color=_parse_color(stroke_node.get("color")),
        base_width=max(0.1, base * PT_TO_PX),
        tool="highlighter" if tool == "highlighter" else "pen",
    )

    for index in range(0, len(coordinates) - 1, 2):
        pressure = 1.0
        if per_segment and base > 0:
            segment = per_segment[min(index // 2, len(per_segment) - 1)]
            pressure = min(1.0, max(0.05, segment / base))
        stroke.points.append(
            Point(
                x=coordinates[index] * PT_TO_PX,
                y=coordinates[index + 1] * PT_TO_PX,
                pressure=pressure,
                timestamp=0.0,
            )
        )

    # One point is a dot, and a dot is a mark somebody made.
    return stroke if stroke.points else None


def _parse_text_box(text_node: ET.Element) -> TextBox | None:
    raw_text = text_node.text
    if not raw_text:
        return None

    body = html.escape(raw_text).replace("\n", "<br/>")
    size = _safe_float(text_node.get("size"), 12.0)
    style = f"font-size:{size:.0f}pt;color:{_parse_color(text_node.get('color'))}"
    family = (text_node.get("font") or "").strip()
    if family:
        style += f";font-family:'{family}'"

    return TextBox(
        x=_safe_float(text_node.get("x"), 0.0) * PT_TO_PX,
        y=_safe_float(text_node.get("y"), 0.0) * PT_TO_PX,
        html=f'<span style="{style}">{body}</span>',
    )


def _parse_pdf_background(
    background_node: ET.Element,
    page: Page,
    xopp_path: Path,
    media_root: Path,
    pdfs: _PdfRun,
    page_width: float,
    page_height: float,
) -> None:
    filename = (background_node.get("filename") or "").strip() or pdfs.filename
    if not filename:
        return
    pdfs.filename = filename

    media = MediaItem(
        kind="pdf",
        x=0.0,
        y=0.0,
        width=max(1.0, page_width),
        height=max(1.0, page_height),
        source_path=filename,
    )
    # Xournal++ counts its PDF pages from one; MediaItem.page_index from zero.
    media.page_index = max(0, _safe_int(background_node.get("pageno"), 1) - 1)

    resolved = _resolve_asset(filename, xopp_path.parent, media_root, ".pdf")
    if resolved is not None:
        opened = pdfs.open(resolved)
        if opened is not None:
            source_uid, total, data = opened
            media.source_path = str(resolved)
            media.pdf_source_uid = source_uid
            media.asset_bytes = data
            if total > 0:
                media.page_index = min(media.page_index, total - 1)
            # Never below the page it points at: a card that says "2 of 1"
            # cannot be navigated, and the badge shows the reader the lie.
            media.pdf_page_count = max(total, media.page_index + 1)

    page.media_items.append(media)


def _resolve_asset(
    filename: str, base_dir: Path, media_root: Path, suffix: str
) -> Path | None:
    """The file *filename* names, if reading it is something we should do.

    A document names its background by path and nothing stops that path leading
    anywhere on the disk. Ingesting turns whatever is there into a blob inside
    the workspace — which may later be published — so it is bounded to the
    folder the user pointed the import at, and to the one kind of file the
    attribute is supposed to name.
    """
    if Path(filename).suffix.lower() != suffix:
        return None
    # Xournal++ can write a name decomposed (u + combining diaeresis) while the
    # disk holds it composed, or the other way round; they look identical and
    # are different paths.
    spellings = dict.fromkeys(
        unicodedata.normalize(form, filename) for form in ("NFC", "NFD")
    )
    candidates = [base_dir / name for name in spellings] + [Path(name) for name in spellings]
    # A note moved into a subfolder after it was written still names its PDF
    # relative to where it used to be: look up the folders above it too.
    for folder in base_dir.resolve().parents:
        if folder != media_root and media_root not in folder.parents:
            break
        candidates += [folder / Path(name).name for name in spellings]
    for candidate in candidates:
        try:
            resolved = candidate.expanduser().resolve()
            resolved.relative_to(media_root)
        except (ValueError, OSError, RuntimeError):
            continue
        if resolved.is_file():
            return resolved
    return None


def _parse_image_media(image_node: ET.Element) -> MediaItem | None:
    payload_b64 = (image_node.text or "").strip()
    if not payload_b64:
        return None

    try:
        payload = base64.b64decode(payload_b64, validate=False)
    except (ValueError, TypeError):
        return None
    if not payload:
        return None

    left = image_node.get("left")
    top = image_node.get("top")
    right = image_node.get("right")
    bottom = image_node.get("bottom")

    if None not in (left, top, right, bottom):
        x = _safe_float(left, 0.0) * PT_TO_PX
        y = _safe_float(top, 0.0) * PT_TO_PX
        width = max(1.0, (_safe_float(right, 0.0) - _safe_float(left, 0.0)) * PT_TO_PX)
        height = max(1.0, (_safe_float(bottom, 0.0) - _safe_float(top, 0.0)) * PT_TO_PX)
    else:
        x = _safe_float(image_node.get("x"), 0.0) * PT_TO_PX
        y = _safe_float(image_node.get("y"), 0.0) * PT_TO_PX
        width = max(1.0, _safe_float(image_node.get("width"), 320.0) * PT_TO_PX)
        height = max(1.0, _safe_float(image_node.get("height"), 220.0) * PT_TO_PX)

    media = MediaItem(
        kind="image", x=x, y=y, width=width, height=height, asset_bytes=payload
    )
    filename = (image_node.get("filename") or "").strip()
    if filename:
        media.source_path = filename
        media.note_source_name()
    return media


def _parse_color(value: str | None) -> str:
    """A ``#rrggbb`` for the model.

    Xournal++ writes ``#rrggbbaa``. The alpha is dropped rather than kept:
    Qt reads a 9-character hex string as ``#aarrggbb``, so carrying it through
    would silently rotate the channels — and the one thing it encodes that we
    care about, a highlighter's translucency, is already said by ``tool=``.
    """
    if not value:
        return "#000000"

    text = value.strip().lower()
    if text in NAMED_COLORS:
        return NAMED_COLORS[text]

    if text.startswith("0x"):
        text = "#" + text[2:]
    if text.startswith("#"):
        hex_value = text[1:]
        if len(hex_value) == 3:
            return "#" + "".join(c * 2 for c in hex_value)
        if len(hex_value) >= 6:
            return "#" + hex_value[:6]

    return "#000000"


def _floats(text: str) -> list[float]:
    values: list[float] = []
    for part in text.split():
        try:
            values.append(float(part))
        except ValueError:
            continue
    return values


def _iter_children(node: ET.Element, local_name: str) -> Iterator[ET.Element]:
    for child in list(node):
        if _local_name(child.tag) == local_name:
            yield child


def _local_name(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _safe_float(value: object, default: float) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def _safe_int(value: object, default: int) -> int:
    try:
        return int(float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
