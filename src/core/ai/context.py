"""What the Studio sends: pages, PDFs, selections and snips, as text and screenshots.

Screenshots are the main way ink reaches the model. A PDF page with a
highlighter and margin notes on it is sent as a picture of exactly that, since
the picture holds what matters (what was marked, what was written beside it)
in a form any vision model reads. Text goes along as well: typed boxes with
their equations as LaTeX, the PDF's own text layer, and recognised handwriting
when the index has it. That keeps quotes exact and gives a model that cannot
see images something to work with.

Qt, because a screenshot is a render: the page is loaded into a detached
export scene (core/page_export) so no selection handles or live chrome come
along, and the live canvas is never touched.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from ...io import ink_index
from ...model.media_item import MediaItem
from ...model.page import Page
from ...model.text_box import TextBox
from ...model.text_flatten import flatten
from .client import Message

# Long edge of a screenshot. Past this, providers downscale anyway and charge
# for the pixels first; below it, small handwriting stops being legible.
IMAGE_EDGE = 1568
_MAX_UPSCALE = 2.0
_TOKENS_PER_IMAGE = 1600
_SNIP_PAD = 12.0


@dataclass
class ContextItem:
    kind: str  # "page" | "pdf" | "selection" | "snip" | "section" | "file"
    label: str
    text: str = ""
    images: list[bytes] = field(default_factory=list)
    page_uid: str = ""
    media_uid: str = ""
    detail: str = ""  # the chip's second line: "annotated · screenshot"
    tag: str = ""  # "p1": what the model cites

    @property
    def est_tokens(self) -> int:
        return math.ceil(len(self.text) / 4) + _TOKENS_PER_IMAGE * len(self.images)


# ── Text ─────────────────────────────────────────────────────────────

_EQN_IMG = re.compile(r"""<img\b[^>]*\bsrc=["']eqn:([^"']+)["'][^>]*>""", re.IGNORECASE)


def box_text(box: TextBox) -> str:
    """A box as a reader sees it, equations written as $LaTeX$."""
    html = box.html
    if box.equations:
        from ..math_model import MathNode

        def latex(match: re.Match) -> str:
            data = box.equations.get(match.group(1))
            try:
                source = MathNode.from_dict(data).to_latex() if data else ""
            except Exception:
                source = ""
            # Escaped: the flattener unescapes entities back into the text.
            return f"${_escape(source)}$" if source else ""

        html = _EQN_IMG.sub(latex, html)
    # Empty paragraphs are layout, not words: one blank line is enough.
    return re.sub(r"\n{3,}", "\n\n", flatten(html).text).strip()


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def page_text(page: Page) -> str:
    boxes = sorted(page.text_boxes, key=lambda b: (round(b.y, 1), round(b.x, 1)))
    return "\n\n".join(t for t in (box_text(b) for b in boxes) if t)


def handwriting_text(workspace: str | Path | None, page: Page) -> str:
    """What the handwriting index read off the page, if it has."""
    if not workspace:
        return ""
    lines = ink_index.lines_of(ink_index.read_entry(workspace, page.uid))
    lines.sort(key=lambda line: ((line.get("rect") or [0, 0])[1], (line.get("rect") or [0])[0]))
    return "\n".join(str(line.get("text") or "").strip() for line in lines).strip()


def _pdf_key(m: MediaItem) -> str:
    # The key MediaGraphicsItem uses, so the document is the one already open.
    return m.asset_sha256 or m.pdf_source_uid or m.asset_path or m.source_path or m.uid


def pdf_text(media: MediaItem, page_index: int | None = None) -> str:
    from .. import pdf_render

    return pdf_render.page_text_sync(
        _pdf_key(media),
        media.asset_bytes,
        media.source_path,
        media.page_index if page_index is None else page_index,
    )


def _pdf_name(media: MediaItem) -> str:
    name = Path(media.source_path or media.asset_path or "").stem
    # Assets are stored under their digest; that is no name for a person.
    return "PDF" if not name or re.fullmatch(r"[0-9a-f]{16,}", name) else name


def _card_rect(media: MediaItem) -> QRectF:
    """The card's scene rect, rotation included."""
    rect = QRectF(0, 0, media.width, media.height)
    if media.rotation:
        from PySide6.QtGui import QTransform

        rect = QTransform().rotate(media.rotation).mapRect(rect)
    return rect.translated(media.x, media.y)


def _ink_on(page: Page, media: MediaItem) -> int:
    rect = _card_rect(media)
    count = 0
    for stroke in page.strokes:
        if stroke.parent_uid == media.uid:
            count += 1
        elif stroke.parent_uid is None and stroke.points:
            x, y, w, h = stroke.bounding_rect()
            if rect.intersects(QRectF(x, y, w, h)):
                count += 1
    return count


def _loose_ink(page: Page, cards: list[MediaItem]) -> bool:
    """Whether any ink sits outside every PDF card."""
    rects = [_card_rect(m) for m in cards]
    owners = {m.uid for m in cards}
    for stroke in page.strokes:
        if stroke.parent_uid in owners or not stroke.points:
            continue
        x, y, w, h = stroke.bounding_rect()
        if not any(r.intersects(QRectF(x, y, w, h)) for r in rects):
            return True
    return False


# ── Screenshots ──────────────────────────────────────────────────────


class Camera:
    """Screenshots of one page, loaded once into a detached export scene."""

    def __init__(self, page: Page, workspace: str | Path | None) -> None:
        from .. import page_export

        self._page = page
        self._scene = page_export.build_export_scene(dark=False, include_header=False)
        self.page_rect = page_export.load_into(self._scene, page, workspace)

    def shoot(self, rect: QRectF | None = None) -> bytes:
        rect = QRectF(rect) if rect is not None else QRectF(self.page_rect)
        if rect.isEmpty():
            return b""
        scale = min(_MAX_UPSCALE, IMAGE_EDGE / max(rect.width(), rect.height()))
        w, h = max(1, round(rect.width() * scale)), max(1, round(rect.height() * scale))
        image = QImage(w, h, QImage.Format.Format_RGB32)
        image.fill(QColor(Qt.GlobalColor.white))
        painter = QPainter(image)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            self._scene.render(painter, QRectF(0, 0, w, h), rect)
        finally:
            painter.end()
        return png_bytes(image)

    def close(self) -> None:
        self._scene.clear_active_page()
        self._scene.deleteLater()

    def __enter__(self) -> Camera:
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def png_bytes(image: QImage) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    buffer.close()
    return bytes(data.data())


def fit_image(image: QImage) -> QImage:
    edge = max(image.width(), image.height())
    if edge <= IMAGE_EDGE:
        return image
    return image.scaled(
        round(image.width() * IMAGE_EDGE / edge),
        round(image.height() * IMAGE_EDGE / edge),
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


# ── Gathering ────────────────────────────────────────────────────────


def gather_page(
    page: Page,
    workspace: str | Path | None,
    *,
    ink_images: bool = True,
    pdf_images: bool = True,
) -> list[ContextItem]:
    """The page as items: its own notes, then one per PDF card on it."""
    if not page.is_loaded and workspace:
        page.load_content(workspace)
    if workspace:
        page.resolve_missing_assets(workspace)
    cards = [m for m in page.media_items if m.kind == "pdf"]
    cards.sort(key=lambda m: (round(m.y), round(m.x)))
    items: list[ContextItem] = []
    typed = page_text(page)
    written = handwriting_text(workspace, page)
    loose = _loose_ink(page, cards)
    camera: Camera | None = None

    def shot(rect: QRectF | None = None) -> list[bytes]:
        nonlocal camera
        if camera is None:
            camera = Camera(page, workspace)
        png = camera.shoot(rect)
        return [png] if png else []

    try:
        if typed or written or loose or not cards:
            parts = [f"Page “{page.title}”"]
            if page.tags:
                parts.append("Tags: " + ", ".join(f"#{t}" for t in page.tags))
            if typed:
                parts.append(typed)
            if written:
                parts.append("Handwriting (machine-read, may contain errors):\n" + written)
            images = shot() if loose and ink_images else []
            items.append(
                ContextItem(
                    "page",
                    page.title or "Untitled page",
                    "\n\n".join(parts),
                    images,
                    page_uid=page.uid,
                    detail=_detail(typed, written, images, loose),
                )
            )
        for media in cards:
            text = pdf_text(media)
            ink = _ink_on(page, media)
            # A scanned PDF has no text layer: the picture is all there is.
            wants_image = pdf_images and (ink > 0 or not text)
            images = shot(_card_rect(media).adjusted(-8, -8, 8, 8)) if wants_image else []
            label = f"{_pdf_name(media)} · p.{media.page_index + 1}"
            body = f"PDF “{_pdf_name(media)}”, page {media.page_index + 1} of {media.pdf_page_count}"
            if ink:
                body += " — the screenshot shows the person's highlights and handwritten notes on it"
            if text:
                body += f"\nText layer:\n{text}"
            items.append(
                ContextItem(
                    "pdf",
                    label,
                    body,
                    images,
                    page_uid=page.uid,
                    media_uid=media.uid,
                    detail=("annotated" if ink else "no marks")
                    + (" · screenshot" if images else " · text"),
                )
            )
    finally:
        if camera is not None:
            camera.close()
    return items


def _detail(typed: str, written: str, images: list, loose: bool) -> str:
    bits = []
    if typed:
        bits.append("typed")
    if written:
        bits.append("handwriting read")
    if images:
        bits.append("screenshot")
    elif loose:
        bits.append("ink not sent")
    return " · ".join(bits) or "empty"


def whole_pdf(media: MediaItem, *, limit_pages: int = 60) -> ContextItem:
    """Every page of the card's PDF as text — the untouched ones included."""
    pages = min(media.pdf_page_count, limit_pages)
    chunks = []
    for index in range(pages):
        text = pdf_text(media, index)
        if text:
            chunks.append(f"--- page {index + 1} ---\n{text}")
    more = media.pdf_page_count - pages
    if more > 0:
        chunks.append(f"(… {more} more pages not included)")
    return ContextItem(
        "pdf",
        f"{_pdf_name(media)} · all {media.pdf_page_count} pages",
        f"PDF “{_pdf_name(media)}”, full text:\n" + "\n\n".join(chunks),
        page_uid="",
        media_uid=media.uid,
        detail="text",
    )


def snip(page: Page, workspace: str | Path | None, rect: QRectF, label: str = "") -> ContextItem:
    """A screenshot of *rect* on *page*, with the typed words that fall inside it."""
    rect = QRectF(rect).normalized().adjusted(-_SNIP_PAD, -_SNIP_PAD, _SNIP_PAD, _SNIP_PAD)
    with Camera(page, workspace) as camera:
        png = camera.shoot(rect)
    inside = [
        box_text(b)
        for b in sorted(page.text_boxes, key=lambda b: (b.y, b.x))
        if rect.intersects(QRectF(b.x, b.y, b.width, b.height))
    ]
    text = "\n\n".join(t for t in inside if t)
    return ContextItem(
        "snip",
        label or f"Snip from “{page.title}”",
        f"An area of the page “{page.title}”" + (f", with this typed text:\n{text}" if text else "."),
        [png] if png else [],
        page_uid=page.uid,
        detail="screenshot",
    )


def passage(text: str, page: Page | None, label: str = "Selected passage") -> ContextItem:
    return ContextItem(
        "selection",
        label,
        f"The person selected this passage:\n{text.strip()}",
        page_uid=page.uid if page else "",
        detail=f"{len(text.split())} words",
    )


def section_item(title: str, pages: list[Page], workspace: str | Path | None) -> ContextItem:
    chunks = []
    for page in pages:
        if not page.is_loaded and workspace:
            page.load_content(workspace)
        body = "\n\n".join(t for t in (page_text(page), handwriting_text(workspace, page)) if t)
        if body:
            chunks.append(f"## {page.title}\n{body}")
    return ContextItem(
        "section",
        f"Section “{title}”",
        f"All pages of the section “{title}”:\n\n" + "\n\n".join(chunks),
        detail=f"{len(chunks)} pages · text",
    )


def file_item(path: str | Path) -> ContextItem | None:
    """A file dropped on the panel: a PDF's text, a picture, or plain text."""
    path = Path(path)
    suffix = path.suffix.lower()
    try:
        if suffix == ".pdf":
            from .. import pdf_render

            data = path.read_bytes()
            key = f"studio:{path}"
            count = pdf_render.page_count(key, data, str(path))
            media = MediaItem(kind="pdf", source_path=str(path), pdf_page_count=count)
            media.asset_bytes = data
            media.asset_sha256 = key
            item = whole_pdf(media)
            item.kind, item.label = "file", path.name
            return item
        if suffix in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}:
            image = QImage(str(path))
            if image.isNull():
                return None
            return ContextItem(
                "file", path.name, f"An image: {path.name}", [png_bytes(fit_image(image))], detail="image"
            )
        if suffix in {".txt", ".md", ".tex", ".csv", ".py", ".json"}:
            text = path.read_text(encoding="utf-8", errors="replace")[:200_000]
            return ContextItem("file", path.name, f"File {path.name}:\n{text}", detail="text")
    except OSError:
        return None
    return None


# ── Composing the request ────────────────────────────────────────────


def tag_items(items: list[ContextItem]) -> None:
    for index, item in enumerate(items, 1):
        item.tag = f"p{index}"


def fit(items: list[ContextItem], budget: int) -> tuple[list[ContextItem], str]:
    """Trim *items* to about *budget* tokens: screenshots go first, then text."""
    total = sum(i.est_tokens for i in items)
    if budget <= 0 or total <= budget:
        return items, ""
    out = [ContextItem(**{**i.__dict__, "images": list(i.images)}) for i in items]
    dropped = 0
    for item in sorted(out, key=lambda i: len(i.images), reverse=True):
        while item.images and total > budget:
            item.images.pop()
            total -= _TOKENS_PER_IMAGE
            dropped += 1
    cut = False
    for item in sorted(out, key=lambda i: len(i.text), reverse=True):
        if total <= budget:
            break
        over = (total - budget) * 4
        keep = max(400, len(item.text) - over)
        if keep < len(item.text):
            total -= (len(item.text) - keep) // 4
            item.text = item.text[:keep] + "\n[… cut to fit the model]"
            cut = True
    notes = []
    if dropped:
        notes.append(f"{dropped} screenshot{'s' if dropped > 1 else ''} left out")
    if cut:
        notes.append("long text shortened")
    return out, " and ".join(notes) + " to fit the model."


def compose(
    items: list[ContextItem],
    instruction: str,
    *,
    system: str,
    history: list[Message] | None = None,
    vision: bool = True,
) -> list[Message]:
    """System prompt, earlier turns as text, then the material with this request."""
    material = []
    images: list[bytes] = []
    for item in items:
        shots = item.images if vision else []
        note = f" (screenshot {len(images) + 1}" + (
            f"–{len(images) + len(shots)})" if len(shots) > 1 else ")"
        ) if shots else ""
        material.append(f"[{item.tag}] {item.label}{note}\n{item.text}".rstrip())
        images.extend(shots)
    user = instruction
    if material:
        user = "<material>\n" + "\n\n".join(material) + "\n</material>\n\n" + instruction
    return [Message("system", system), *(history or []), Message("user", user, images)]
