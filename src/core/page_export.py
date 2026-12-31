"""Pages as files and paper: PDF, PNG, SVG and the printer.

All of it renders through a detached export scene — the page without editor
chrome — onto whatever paint device the format wants. The shells keep only the
parts that are theirs: the save dialog, the print dialog, the message after.
The phone's share sheet uses :func:`write_page_png` / :func:`write_page_pdf`.

A page's *export rect* is the part of the scene that is the page; its *sheets*
are the pieces of paper that rect is cut into for printing.
"""

from __future__ import annotations

from math import ceil
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QMarginsF, QRectF, QSize, QSizeF, Qt
from PySide6.QtGui import (
    QImage,
    QPageLayout,
    QPageSize,
    QPainter,
    QPdfWriter,
    QPixmap,
)
from PySide6.QtSvg import QSvgGenerator
from PySide6.QtWidgets import QGraphicsItem

from ..model.media_item import MediaItem
from ..model.page import COLUMN_LAYOUTS, MM_TO_PX, PAGE_SIZES_MM, Page, PageLayout
from . import page_deck
from .canvas_scene import CanvasScene
from .media_item_graphics import MediaGraphicsItem
from .preferences import get_pref

# 2x keeps ink crisp when the PNG is zoomed or dropped into a document,
# while staying well clear of any single-image memory cliff.
PNG_SCALE = 2.0

# Layouts with no bottom edge. Printing one means cutting the roll into
# pieces of paper, because nothing else says where a sheet ends.
BANDED_LAYOUTS = COLUMN_LAYOUTS | {PageLayout.SEMI_INFINITE}


def safe_filename(title: str, default: str = "page") -> str:
    cleaned = "".join(
        char if char.isalnum() or char in {" ", "-", "_"} else "_"
        for char in title.strip()
    ).strip()
    return cleaned or default


# ── The page, without the editor ─────────────────────────────────────


def build_export_scene(*, dark: bool, include_header: bool | None = None) -> CanvasScene:
    """A detached scene that paints page content without editor chrome.

    The title and the tag/link row under it are page content, not chrome, so
    they are the user's call — kept by default, dropped when the print
    dialog (or a previous one) says so. The ghost "+" that opens the
    connection picker is chrome and never comes along either way.
    """
    if include_header is None:
        include_header = bool(get_pref("export_page_header"))
    scene = CanvasScene()
    scene.set_theme_mode(dark=dark)
    scene._suppress_interactive_foreground = True
    scene._suppress_media_badges = True
    scene._suppress_ui_affordances = True
    scene._suppress_page_header = not include_header
    return scene


def load_into(scene: CanvasScene, page: Page, workspace: str | Path | None) -> QRectF:
    """Put *page* on the export *scene*; returns its export rect."""
    if not page.is_loaded and workspace:
        page.load_content(workspace)
    scene.load_page(page)
    scene.prepare_media_for_export()
    return export_rect(scene, page)


def _sheet_origin_y(scene: CanvasScene, content: QRectF) -> float:
    """Where the first sheet of a downward-growing page starts.

    Normally the page origin, because that is where the title band sits and
    the sheets are that format's height measured from it. Content on such a
    page is inserted *below* the band (see ``content_safe_top_y``), so with
    the title dropped the top of the first sheet is empty space — and empty
    space at the top pushes the bottom of every sheet onto the next one's
    paper, which turns four pages of notes into five cut across the fold.
    Dropping the title has to drop the space it occupied with it, so the
    sheets start at the topmost content instead.
    """
    top = content.top()
    return top if scene._suppress_page_header else min(0.0, top)


def export_rect(scene: CanvasScene, page: Page) -> QRectF:
    """The part of *scene* that is the page."""
    fixed_size = page.size_px
    if fixed_size is not None:
        return QRectF(0.0, 0.0, float(fixed_size[0]), float(fixed_size[1]))

    fallback_w_mm, fallback_h_mm = PAGE_SIZES_MM[PageLayout.A4]
    fallback = QRectF(0.0, 0.0, fallback_w_mm * MM_TO_PX, fallback_h_mm * MM_TO_PX)
    content = scene.itemsBoundingRect()
    if content.isNull() or content.isEmpty():
        content = fallback

    padding = 48.0
    rect = content.adjusted(-padding, -padding, padding, padding)

    if page.layout == PageLayout.SEMI_INFINITE:
        rect = rect.united(fallback)
        top = _sheet_origin_y(scene, content)
        return QRectF(
            0.0,
            top,
            max(fallback.width(), rect.right()),
            max(fallback.height(), rect.bottom() - top),
        )

    template_size = page.layout_template_size_px
    if template_size is not None and page.layout in COLUMN_LAYOUTS:
        # No padding here: on a page cut into sheets of its own format, the
        # band is the margin, and 48px of it is enough to spill onto a sheet
        # of its own.
        top = _sheet_origin_y(scene, content)
        height = max(float(template_size[1]), content.bottom() - top)
        return QRectF(0.0, top, float(template_size[0]), height)

    if rect.width() < fallback.width() or rect.height() < fallback.height():
        rect = rect.united(fallback)
    return rect


# From this many strokes a thumbnail builds only those near the top it shows:
# building all of a page's items was 200 ms for a 2 MB page.
_TRIM_STROKES_FROM = 300


def _thumbnail_source(scene: CanvasScene, page: Page, size: QSize) -> QRectF | None:
    """The part of the loaded page a thumbnail of *size* shows, or None if blank."""
    sheet = export_rect(scene, page)
    if page.layout == PageLayout.INFINITE:
        # Wherever the writing is, but never blown up past a readable scale
        # for a page with one line on it.
        content = scene.itemsBoundingRect()
        if content.isEmpty():
            return None
        sheet = content.adjusted(-24, -24, 24, 24)
        sheet.setWidth(max(sheet.width(), 440.0))
    # Cut to the thumbnail's shape from the top: a page is read from the top,
    # and Qt's render pins the source's top-left whatever the aspect mode.
    return QRectF(sheet.left(), sheet.top(), sheet.width(), sheet.width() * size.height() / size.width())


def _load_top_of_page(scene: CanvasScene, page: Page, size: QSize) -> QRectF | None:
    """Load *page* (a throwaway copy) into *scene*; return what the thumbnail shows.

    A busy page loads everything but its ink, plus the strokes that reach
    furthest out on each side — so the page's extent, and with it the crop,
    comes out exactly as with all of it — and then gains only the strokes
    that reach into that crop. Ink on a card (parent_uid) is in the card's
    coordinates: it is placed by its card's position, and comes along
    whole for a card that is turned.
    """
    from .qt_compat import parent_item
    from .undo import STROKE, TEXT

    strokes = page.strokes
    cards = {m.uid: m for m in page.media_items}

    def scene_box(s) -> tuple[float, float, float, float] | None:
        x, y, w, h = s.bounding_rect()
        if s.parent_uid is None:
            return (x, y, w, h)
        card = cards.get(s.parent_uid)
        if card is None or abs(card.rotation) > 1e-6:
            return None
        return (x + card.x, y + card.y, w, h)

    boxes = {id(s): box for s in strokes if s.points and (box := scene_box(s)) is not None}
    if len(boxes) < _TRIM_STROKES_FROM:
        scene.load_page(page)
        return _thumbnail_source(scene, page, size)

    placed = [s for s in strokes if id(s) in boxes]
    keep: set[int] = {id(s) for s in strokes if id(s) not in boxes}
    # A few per side: an item's own bounds pad a little past the model's.
    for key in (
        lambda s: boxes[id(s)][0],
        lambda s: boxes[id(s)][1],
        lambda s: -(boxes[id(s)][0] + boxes[id(s)][2]),
        lambda s: -(boxes[id(s)][1] + boxes[id(s)][3]),
    ):
        keep.update(id(s) for s in sorted(placed, key=key)[:3])
    page.strokes = [s for s in strokes if id(s) in keep]
    scene.load_page(page)
    source = _thumbnail_source(scene, page, size)
    if source is None:
        return None

    reach = source.adjusted(-64, -64, 64, 64)  # wide pens and their caps
    for s in placed:
        x, y, w, h = boxes[id(s)]
        if QRectF(x, y, w, h).intersects(reach):
            keep.add(id(s))
    # Ink and text share a z: the order they were added is the order they
    # stack in, so each late stroke goes under whatever followed it on the page
    # (or on its card).
    above: dict[str | None, Any] = {}
    for box in page.text_boxes:
        item = scene.item_for(TEXT, box)
        if item is None:
            continue
        holder = parent_item(item)
        owner = getattr(holder, "media_item", None)
        uid = None if holder is None else getattr(owner, "uid", None)
        above.setdefault(uid, item)
    loaded: list = []
    # One scan: item_for rescans the scene on every miss, and most are misses.
    built = scene.uid_item_index()
    for s in reversed(strokes):
        if id(s) not in keep:
            continue
        item = built.get(s.uid)
        if item is None:
            item = scene._build_item(STROKE, s)
            over = above.get(s.parent_uid)
            if over is not None:
                item.stackBefore(over)
        above[s.parent_uid] = item
        loaded.append(s)
    # Left trimmed: the scene's model must match its items (canvas_audit).
    page.strokes = loaded[::-1]
    scene.ensure_scene_rect_covers_non_fixed_content()
    return source


def page_thumbnail(
    scene: CanvasScene,
    file: str,
    workspace: str,
    size: QSize,
    dark: bool,
    dpr: float,
    *,
    then: Callable[[QPixmap | None], None] | None = None,
) -> QPixmap | None:
    """:func:`thumbnail_of` the page saved in *file*.

    Read from the file rather than a notebook's Page, because the open page is
    on the canvas and one Page never goes on two scenes.
    """
    import json

    page = Page.from_dict(json.loads(Path(file).read_bytes()))
    page.file_path = file
    page.resolve_assets(workspace)
    return thumbnail_of(scene, page, size, dark, dpr, then=then)


def thumbnail_of(
    scene: CanvasScene,
    page: Page,
    size: QSize,
    dark: bool,
    dpr: float,
    *,
    blank_paper: bool = False,
    then: Callable[[QPixmap | None], None] | None = None,
) -> QPixmap | None:
    """The top-left of *page*, a copy nothing else uses, at *size*.

    *scene* is an export scene without the header: whoever shows a thumbnail
    shows the title beside it. An infinite page with nothing on it has no
    picture, unless *blank_paper* asks for its bare paper.

    With *then*, PDF pages are rendered on the PDF thread and the picture goes
    to ``then`` (returning None); *scene* must not be given another page until
    it has.
    """
    from .qt_compat import is_deleted

    scene.set_theme_mode(dark=dark)
    scene._is_offscreen_render_target = True
    # Not load_into: that renders every PDF card at print resolution, and a
    # thumbnail shows the top of the page a few hundred pixels wide.
    source = _load_top_of_page(scene, page, size)
    if source is None and blank_paper:
        source = QRectF(0.0, 0.0, 440.0, 440.0 * size.height() / size.width())
    if source is None:
        scene.clear_active_page()
        if then is not None:
            then(None)
        return None
    px_per_unit = size.width() * dpr / max(source.width(), 1.0)
    cards: list[tuple[MediaGraphicsItem, float]] = []
    for item in scene.items(source):
        item.setCacheMode(QGraphicsItem.CacheMode.NoCache)
        if isinstance(item, MediaGraphicsItem):
            px_width = item.sceneBoundingRect().width() * px_per_unit
            item.decode_small(px_width)
            cards.append((item, px_width))

    def finish() -> QPixmap | None:
        if is_deleted(scene):
            return None
        pixmap = QPixmap(round(size.width() * dpr), round(size.height() * dpr))
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        scene.render(painter, QRectF(0, 0, size.width(), size.height()), source, Qt.AspectRatioMode.KeepAspectRatio)
        painter.end()
        scene.clear_active_page()
        return pixmap

    if then is None:
        for item, px_width in cards:
            item.ensure_preview_render(px_width)
        return finish()

    left = 0

    def landed() -> None:
        nonlocal left
        left -= 1
        if left == 0:
            then(finish())

    # Results come back through the event loop, never inside this call.
    left = sum(1 for item, px_width in cards if item.preview_render_later(px_width, landed))
    if left == 0:
        then(finish())
    return None


# ── Cutting a page into sheets ───────────────────────────────────────


def one_sheet_fit(fit: bool, sheets: int) -> bool:
    """Whether a page printed on one piece of paper is shrunk to fit it.

    "Together" promises the whole page on a single sheet however tall it
    is, and "actual size" promises it at the size it was drawn — for a page
    that is several sheets tall those cannot both be kept, and cropping it
    to the paper keeps neither: a column of inserted PDF pages came out as
    the middle of page two with the rest of the PDF nowhere. The page that
    was asked for wins; a page that does fit is still printed 1:1.
    """
    return fit or sheets > 1


def page_splits(page: Page) -> bool:
    """Whether *page* could need more than one sheet — no content load.

    A column of inserted PDF cards is several pieces of paper on any
    layout, including the plain infinite canvas that is most notes' format
    — without this the choice is never offered there and a whole PDF is
    squeezed onto one sheet. A page still waiting on ``load_content()`` has
    no media to look at and answers from its stub alone.
    """
    if page.sheet_count > 1 or page.layout in BANDED_LAYOUTS:
        return True
    return page_deck.pdf_card_column(page) is not None


def print_sheet_rects(page: Page, export_rect: QRectF) -> list[QRectF]:
    """The regions of *page* that each get their own piece of paper.

    A stacked page hands back its sheets — an A5 under an A4 really is
    smaller, and each goes on paper at its own size. A page holding an
    inserted PDF is cut between its cards. Anything else that only grows
    downward is cut into bands the height of its own format, all of them
    full height so every sheet comes out at the same scale.
    """
    rects = page.sheet_rects()
    if rects:
        return [QRectF(x, y, w, h) for x, y, w, h in rects]

    # Before the format's own bands, because a column of inserted PDF cards
    # is paper already — and it is paper on the plain infinite canvas too,
    # which has no bands of its own to fall back on.
    cards = pdf_card_sheet_rects(page, export_rect)
    if cards is not None:
        return cards

    if page.layout not in BANDED_LAYOUTS:
        return [QRectF(export_rect)]

    band = _band_height(page)
    # A stroke a few pixels past the fold is not worth a second sheet —
    # the same 2% of slack whether it is the first fold or the fourth.
    if band <= 0.0 or export_rect.height() <= band * 1.02:
        return [QRectF(export_rect)]
    return _bands(export_rect, export_rect.top(), export_rect.bottom(), band)


def _band_height(page: Page) -> float:
    """How tall one piece of paper is on *page*'s format; A4 where it has none."""
    template = page.layout_template_size_px
    if template is not None:
        return float(template[1])
    return PAGE_SIZES_MM[PageLayout.A4][1] * MM_TO_PX


def _bands(
    export_rect: QRectF, top: float, bottom: float, band: float, *, clip: bool = False
) -> list[QRectF]:
    """*top*..*bottom* cut into full-height bands; with *clip*, the last one
    stops at *bottom* rather than reaching into whatever comes after."""
    count = max(1, ceil((bottom - top) / band - 0.02))
    rects = [
        QRectF(export_rect.x(), top + index * band, export_rect.width(), band)
        for index in range(count)
    ]
    if clip:
        rects[-1].setBottom(bottom)
    return rects


def pdf_card_sheet_rects(page: Page, export_rect: QRectF) -> list[QRectF] | None:
    """The sheets of a page that is an inserted PDF, or ``None`` if it isn't.

    Inserting a PDF's pages lays them out as a column of linked cards with a
    gap between each. Those cards are already pages of paper, and they are
    not the note format's height, so cutting the column at fixed intervals
    puts a fold through every one of them — a four-page PDF comes back as
    three or five sheets of halves. Cut it between the cards instead.

    The cuts run down the middle of each gap and tile the whole export rect,
    so ink written beside or between the cards goes with the card it is
    nearest rather than being dropped. Cards dragged into each other have no
    gap to cut down the middle of, so their sheets reach far enough to hold
    their whole card and overlap by as much as the cards do: the seam prints
    on both sheets rather than off the end of either.
    """
    cards: list[MediaItem] | None = page_deck.pdf_card_column(page)
    if cards is None:
        return None

    folds = [
        (above.y + above.height + below.y) / 2.0
        for above, below in zip(cards, cards[1:])
    ]
    # Overlapping cards can put a fold at or above the one before it, and
    # sheets have to come off the page in order.
    if any(later <= earlier for earlier, later in zip(folds, folds[1:])):
        return None

    # Notes written above the first card or below the last are not part of
    # the PDF: given to the end card's sheet, pages of them were squeezed
    # onto one piece of paper, or cropped off it at actual size. They are
    # cut into the format's own bands instead, unless they still fit on the
    # card's paper with it (a title above the PDF, a line under it).
    first, last = cards[0], cards[-1]
    half_gap = max(0.0, cards[1].y - first.y - first.height) / 2.0
    band = _band_height(page)
    fits = band * 1.02
    head_cut = first.y - half_gap
    tail_cut = last.y + last.height + half_gap
    head = (
        _bands(export_rect, export_rect.top(), head_cut, band, clip=True)
        if first.height + 2 * half_gap + head_cut - export_rect.top() > fits
        else []
    )
    tail = (
        _bands(export_rect, tail_cut, export_rect.bottom(), band)
        if last.height + 2 * half_gap + export_rect.bottom() - tail_cut > fits
        else []
    )

    top = head_cut if head else min(export_rect.top(), first.y)
    bottom = tail_cut if tail else max(export_rect.bottom(), last.y + last.height)
    edges = [top, *folds, bottom]
    sheets = []
    for index, card in enumerate(cards):
        sheet_top = min(edges[index], card.y)
        sheet_bottom = max(edges[index + 1], card.y + card.height)
        sheets.append(
            QRectF(export_rect.x(), sheet_top, export_rect.width(), sheet_bottom - sheet_top)
        )
    return head + sheets + tail


# ── Placing a sheet on a device ──────────────────────────────────────


def page_target_rect(
    available: QSizeF, export_rect: QRectF, device_px_per_note_px: float, *, fit: bool
) -> QRectF:
    """Where a page lands in *available*, centred and never distorted.

    Fitted, it takes as much of the area as its aspect allows. Unfitted, it
    is drawn at the size it was made — a note page is 96 px to the inch —
    and whatever falls outside is the caller's to clip.
    """
    avail_w = max(1.0, available.width())
    avail_h = max(1.0, available.height())
    if export_rect.width() <= 0.0 or export_rect.height() <= 0.0:
        return QRectF(0.0, 0.0, avail_w, avail_h)
    scale = (
        min(avail_w / export_rect.width(), avail_h / export_rect.height())
        if fit
        else device_px_per_note_px
    )
    width = export_rect.width() * scale
    height = export_rect.height() * scale
    return QRectF((avail_w - width) * 0.5, (avail_h - height) * 0.5, width, height)


def fitted_target(device: Any, export_rect: QRectF, *, fit: bool = True) -> QRectF:
    """Place *export_rect* inside the device's paintable area, aspect kept."""
    paint_rect = device.pageLayout().paintRectPixels(device.resolution())
    return page_target_rect(
        QSizeF(paint_rect.size()), export_rect, device.resolution() / 96.0, fit=fit
    )


def apply_pdf_page_layout(writer: QPdfWriter, export_rect: QRectF) -> None:
    px_to_pt = 72.0 / 96.0
    size_pt = QSizeF(
        max(1.0, export_rect.width() * px_to_pt),
        max(1.0, export_rect.height() * px_to_pt),
    )
    writer.setPageLayout(
        QPageLayout(
            QPageSize(size_pt, QPageSize.Unit.Point, "penultimate-export"),
            QPageLayout.Orientation.Portrait,
            QMarginsF(0.0, 0.0, 0.0, 0.0),
            QPageLayout.Unit.Point,
        )
    )


def paint_pages_to_device(
    device: Any,
    pages: list[Page],
    *,
    workspace: str | Path | None,
    dark: bool,
    fit_to_device: bool,
    include_header: bool | None = None,
    fit: bool = True,
    split: bool = False,
) -> None:
    """Render *pages* onto any paged paint device — PDF writer or printer.

    A printer owns its paper size, so there each page is laid out inside the
    paintable area; a PDF instead takes its page size *from* the note page,
    which is what keeps an A5 sheet exporting as A5. *fit* only reaches the
    first case: fitted to the paper, or printed at the size it was drawn.
    With *split*, a page that is several sheets tall gets that many pieces
    of paper rather than being shrunk onto one.
    """
    scene = build_export_scene(dark=dark, include_header=include_header)
    painter = QPainter()
    started = False
    printed = 0
    try:
        for page in pages:
            rect = load_into(scene, page, workspace)
            sheets = print_sheet_rects(page, rect)
            sources = sheets if split else [rect]
            page_fit = fit if split else one_sheet_fit(fit, len(sheets))
            for source in sources:
                if not fit_to_device:
                    apply_pdf_page_layout(device, source)

                if not started:
                    if not painter.begin(device):
                        raise RuntimeError("Could not initialize the page painter.")
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                    started = True
                elif not device.newPage():
                    raise RuntimeError(f"Could not create page {printed + 1}.")
                printed += 1

                if fit_to_device:
                    target = fitted_target(device, source, fit=page_fit)
                else:
                    target = QRectF(0.0, 0.0, source.width(), source.height())
                scene.render(painter, target, source)
    finally:
        if started:
            painter.end()
        scene.clear_active_page()


def render_print_preview(
    scene: CanvasScene,
    export_rect: QRectF,
    printer: Any,
    size: QSize,
    *,
    fit: bool,
    dpr: float,
) -> QPixmap | None:
    """Draw one sheet of the loaded page as the printer's layout will place it.

    The whole paper is drawn, not just the printable area — the margin is
    the point of the preview, and a sheet with none looks different from a
    sheet with a centimetre of it.
    """
    layout = printer.pageLayout()
    paper = layout.fullRect(QPageLayout.Unit.Point)
    printable = layout.paintRect(QPageLayout.Unit.Point)
    if paper.width() <= 0.0 or paper.height() <= 0.0 or size.isEmpty():
        return None

    scale = min(size.width() / paper.width(), size.height() / paper.height())
    width = max(1, round(paper.width() * scale))
    height = max(1, round(paper.height() * scale))

    pixmap = QPixmap(round(width * dpr), round(height * dpr))
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.GlobalColor.white)

    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        area = QRectF(
            (printable.x() - paper.x()) * scale,
            (printable.y() - paper.y()) * scale,
            printable.width() * scale,
            printable.height() * scale,
        )
        painter.setClipRect(area)
        # Points, not the printer's device pixels: the sheet is drawn at
        # `scale` px per point, and a note page is 96 px to the inch.
        target = page_target_rect(area.size(), export_rect, scale * 72.0 / 96.0, fit=fit)
        scene.render(painter, target.translated(area.topLeft()), export_rect)
    finally:
        painter.end()
    return pixmap


# ── Files ────────────────────────────────────────────────────────────


def write_pages_pdf(
    output_path: Path,
    pages: list[Page],
    *,
    title: str,
    workspace: str | Path | None,
    dark: bool,
) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    writer = QPdfWriter(str(output_path))
    writer.setCreator("penultimate")
    writer.setTitle(title)
    writer.setResolution(96)
    paint_pages_to_device(
        writer, pages, workspace=workspace, dark=dark, fit_to_device=False
    )
    return output_path


def render_png(scene: CanvasScene, rect: QRectF, target_path: Path) -> None:
    width = max(1, round(rect.width() * PNG_SCALE))
    height = max(1, round(rect.height() * PNG_SCALE))
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)

    painter = QPainter()
    if not painter.begin(image):
        raise RuntimeError("Could not initialize the image painter.")
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        scene.render(painter, QRectF(0.0, 0.0, float(width), float(height)), rect)
    finally:
        painter.end()

    if not image.save(str(target_path), "PNG"):
        raise RuntimeError(f"Could not write {target_path}.")


def render_svg(scene: CanvasScene, rect: QRectF, target_path: Path, *, title: str) -> None:
    generator = QSvgGenerator()
    generator.setFileName(str(target_path))
    width = max(1, round(rect.width()))
    height = max(1, round(rect.height()))
    generator.setSize(QSize(width, height))
    generator.setViewBox(QRectF(0.0, 0.0, float(width), float(height)))
    generator.setTitle(title)
    generator.setDescription("Exported from penultimate")

    painter = QPainter()
    if not painter.begin(generator):
        raise RuntimeError("Could not initialize the SVG painter.")
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        scene.render(painter, QRectF(0.0, 0.0, float(width), float(height)), rect)
    finally:
        painter.end()


def write_pages_images(
    output_path: Path,
    pages: list[Page],
    suffix: str,
    *,
    title: str,
    workspace: str | Path | None,
    dark: bool,
) -> list[Path]:
    """One image per page — PNG raster or SVG vector.

    Neither format has a concept of multiple pages, so a multi-page export
    gets numbered files next to the name the user picked.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    scene = build_export_scene(dark=dark)
    written: list[Path] = []
    try:
        for index, page in enumerate(pages, start=1):
            rect = load_into(scene, page, workspace)
            if len(pages) == 1:
                target_path = output_path
            else:
                target_path = output_path.with_name(
                    f"{output_path.stem}-{index:02d}{suffix}"
                )
            if suffix == ".svg":
                render_svg(scene, rect, target_path, title=title)
            else:
                render_png(scene, rect, target_path)
            written.append(target_path)
    finally:
        scene.clear_active_page()
    return written


def write_page_png(
    page: Page, target: Path, *, workspace: str | Path | None, dark: bool
) -> Path:
    """One page as a PNG, for a share sheet."""
    return write_pages_images(
        target, [page], ".png", title=page.title, workspace=workspace, dark=dark
    )[0]


def write_page_pdf(
    page: Page, target: Path, *, workspace: str | Path | None, dark: bool, title: str
) -> Path:
    """One page as a PDF on its own paper size, for a share sheet."""
    return write_pages_pdf(target, [page], title=title, workspace=workspace, dark=dark)
