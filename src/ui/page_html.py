"""Rendering one page into the layers a published page is made of.

Three of them, stacked: the ink and page furniture as one ``<svg>``, the
pictures as ``<img>``, and the text boxes over the top as positioned ``<div>``s
carrying their real HTML — which is what makes a published note selectable,
searchable and translatable rather than a picture of one.

The whole reason this can be a preference rather than a fork is that the two
modes differ in one place only: ``TEXT_MODE_SVG`` leaves the text items visible
while the scene is rendered and emits no divs, so the ink layer simply arrives
with the words already painted into it. Everything downstream — assets,
equations, scaffold, publishing — is untouched.

Equations get out for free. They live in the document as an image format named
``eqn:<id>`` (see :mod:`core.math_object`), so ``toHtml`` already writes them as
``<img src="eqn:<id>">``; we point that ``src`` at a real file and render each
one to its own SVG through the same ``math_layout`` code the canvas paints with.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QRectF, QSize
from PySide6.QtGui import QColor, QPainter, QPixmap, QTextDocument
from PySide6.QtSvg import QSvgGenerator

from ..core.math_layout import layout_formula, paint_box
from ..core.math_object import PAD, equation_font, equation_id_of
from ..core.media_item_graphics import MediaGraphicsItem
from ..core.text_box_item import TextBoxItem
from ..io.site import (
    ASSET_DIR,
    EQUATION_DIR,
    ROOT_TOKEN,
    TEXT_MODE_HTML,
    RenderedPage,
    sanitize_fragment,
)

# Qt hands back a whole document; we want what is between the body tags.
_BODY = re.compile(r"<body[^>]*>(.*)</body>", re.IGNORECASE | re.DOTALL)
# Qt writes one block per line, and a text box is laid out with
# ``white-space: pre-wrap`` so that a run of spaces survives the trip —
# which also makes every newline Qt put *between* two tags a rendered blank
# line, and every paragraph in a published note twice as far from the last
# one as it is on the canvas. Dropping them touches no words: text content
# never carries a newline, since a typed one starts a new block and
# Shift+Enter is written as ``<br />``.
_TAG_NEWLINE = re.compile(r"\n+(?=<)")
_EQN_SRC = re.compile(r'src\s*=\s*(["\'])eqn:([^"\']+)\1', re.IGNORECASE)


_PROLOGUE = re.compile(r"^\s*<\?xml[^>]*\?>\s*|<!DOCTYPE[^>]*>\s*", re.IGNORECASE)


def _strip_xml_prologue(svg: str) -> str:
    """An inline ``<svg>`` may not carry a prologue or a doctype."""
    return _PROLOGUE.sub("", svg).strip()


def _svg_bytes(scene, source: QRectF, title: str) -> bytes:
    """Render *source* of *scene* to SVG held in memory rather than a file."""
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.ReadWrite)

    width = max(1, round(source.width()))
    height = max(1, round(source.height()))
    generator = QSvgGenerator()
    generator.setOutputDevice(buffer)
    generator.setSize(QSize(width, height))
    generator.setViewBox(QRectF(0.0, 0.0, float(width), float(height)))
    generator.setTitle(title)
    generator.setDescription("Exported from penultimate")

    painter = QPainter()
    if not painter.begin(generator):
        raise RuntimeError("Could not initialize the SVG painter.")
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        scene.render(
            painter, QRectF(0.0, 0.0, float(width), float(height)), source
        )
    finally:
        painter.end()

    data = bytes(buffer.data())
    buffer.close()
    return data


def _equation_svg(model, font, colour: QColor) -> bytes:
    """One equation, laid out and painted on its own tight canvas.

    Sized off the laid-out box rather than a guess, and painted at the box's own
    baseline, so the SVG's height *is* ascent + descent and CSS can align it on
    the text baseline with a single ``vertical-align``.
    """
    box = layout_formula(model, font)
    width = max(1, round(box.width + 2 * PAD))
    height = max(1, round(box.ascent + box.descent))

    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.ReadWrite)
    generator = QSvgGenerator()
    generator.setOutputDevice(buffer)
    generator.setSize(QSize(width, height))
    generator.setViewBox(QRectF(0.0, 0.0, float(width), float(height)))

    painter = QPainter()
    if not painter.begin(generator):
        raise RuntimeError("Could not initialize the equation painter.")
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        pen = painter.pen()
        pen.setColor(colour)
        painter.setPen(pen)
        paint_box(box, painter, PAD, box.ascent)
    finally:
        painter.end()

    data = bytes(buffer.data())
    buffer.close()
    return data


def _stacked(scene) -> list:
    """Every item, bottom of the stack first.

    ``QGraphicsScene.items()`` hands them back topmost-first, which is the exact
    reverse of what HTML wants: later elements paint over earlier ones. Getting
    this backwards puts the bottom card over the note written on it.
    """
    return list(reversed(scene.items()))


def _media_items(scene) -> list[MediaGraphicsItem]:
    return [item for item in _stacked(scene) if isinstance(item, MediaGraphicsItem)]


# A PDF card is rasterised at 2200 px for export, and PNG is the wrong container
# for a page of scanned text: one measured 8.1 MB where WebP at quality 82 held
# the same 2200 px in 0.81 MB. We re-encode rather than downscale, so a reader
# can still zoom in. Ordered by preference — the WebP plugin ships with Qt but
# is not guaranteed to be installed, and JPEG cannot carry alpha.
_ENCODINGS = (("WEBP", "webp", 82), ("JPEG", "jpg", 85), ("PNG", "png", -1))


def _encode(pixmap: QPixmap, *, allow_lossy: bool = True) -> tuple[bytes, str]:
    """*pixmap* as bytes plus the extension they should be written under."""
    for fmt, suffix, quality in _ENCODINGS:
        if not allow_lossy and fmt != "PNG":
            continue
        if fmt == "JPEG" and pixmap.hasAlphaChannel():
            continue
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.ReadWrite)
        written = pixmap.save(buffer, fmt, quality)
        data = bytes(buffer.data())
        buffer.close()
        if written and data:
            return data, suffix
    raise RuntimeError("No image format available to write this card.")


def _media_source(
    item: MediaGraphicsItem, workspace: Path | None
) -> tuple[str, bytes | Path] | None:
    """Where this card's picture should come from in the site.

    An image is published as the file the notebook already holds: it is
    content-addressed, so two pages using it share one copy and the name is
    stable between publishes. A PDF card has no such file — what the reader
    needs to see is the *rendered* page, not the document — so its already
    rasterised pixmap is written out instead.
    """
    model = item.media_item
    if model.kind == "pdf":
        pixmap = item.export_pixmap()
        if pixmap.isNull():
            return None
        data, suffix = _encode(pixmap)
        name = f"{model.asset_sha256 or model.uid}-p{model.page_index}"
        marks = [h for h in model.highlights if h["page"] == model.page_index]
        if marks:
            # Two cards of one page marked differently are two pictures.
            digest = hashlib.sha256(json.dumps(marks, sort_keys=True).encode())
            name += f"-{digest.hexdigest()[:10]}"
        return f"{ASSET_DIR}/{name}.{suffix}", data

    asset = model.asset_path or ""
    if asset and workspace is not None:
        candidate = Path(workspace) / asset
        if candidate.is_file():
            return f"{ASSET_DIR}/{Path(asset).name}", candidate
    for raw in (model.source_path, model.asset_path):
        if raw and Path(raw).is_file():
            return f"{ASSET_DIR}/{Path(raw).name}", Path(raw)

    # No file to point at, but the card did render — fall back to its pixels so
    # the page is not published with a hole in it.
    pixmap = item.export_pixmap()
    if pixmap.isNull():
        return None
    data, suffix = _encode(pixmap)
    return f"{ASSET_DIR}/{model.uid}.{suffix}", data


def _media_html(
    item: MediaGraphicsItem, origin: QRectF, workspace: Path | None, files: dict
) -> str | None:
    found = _media_source(item, workspace)
    if found is None:
        return None
    rel, payload = found
    files[rel] = payload

    model = item.media_item
    pos = item.scenePos()
    style = [
        f"left:{pos.x() - origin.x():.1f}px",
        f"top:{pos.y() - origin.y():.1f}px",
        f"width:{model.width:.1f}px",
        f"height:{model.height:.1f}px",
    ]
    if abs(item.rotation()) > 0.01:
        style.append(f"transform:rotate({item.rotation():.2f}deg)")
    alt = "PDF page" if model.kind == "pdf" else "Image"
    return (
        f'<img class="mi" loading="lazy" alt="{alt}" '
        f'src="{ROOT_TOKEN}{rel}" style="{";".join(style)}">'
    )


def _text_items(scene) -> list[TextBoxItem]:
    return [item for item in _stacked(scene) if isinstance(item, TextBoxItem)]


def _equations_in(item: TextBoxItem) -> dict[str, tuple]:
    """Every equation the document actually uses, with the font it wears.

    Walked off the document rather than the text box's registry: the registry
    can outlive a deletion, and rendering an equation nothing references would
    put a file in the site that nothing links to.
    """
    found: dict[str, tuple] = {}
    doc: QTextDocument = item.document()
    block = doc.begin()
    while block.isValid():
        iterator = block.begin()
        while not iterator.atEnd():
            fragment = iterator.fragment()
            if fragment.isValid():
                fmt = fragment.charFormat()
                eqid = equation_id_of(fmt)
                if eqid is not None:
                    model = item.resolve_equation(eqid)
                    if model is not None:
                        found[eqid] = (model, equation_font(fmt))
            iterator += 1
        block = block.next()
    return found


def _css_family(family: str) -> str:
    """A font family safe to drop into a ``style="..."`` attribute.

    Single-quoted, and that is not cosmetic: a double quote here closes the
    attribute early, and the browser then discards every declaration after it —
    which silently dropped the text colour and left published notes reading in
    whatever the viewer's theme inherited.

    Quotes and backslashes in the name are stripped rather than escaped. A
    family containing either is not one Qt resolved anyway, so the fallback
    stack behind it is what will actually be used.
    """
    cleaned = family.replace("\\", "").replace('"', "").replace("'", "").strip()
    return f"'{cleaned}'" if cleaned else "ui-sans-serif"


def _body_of(html: str) -> str:
    match = _BODY.search(html)
    body = match.group(1) if match else html
    return _TAG_NEWLINE.sub("", body).strip()


def _text_div(item: TextBoxItem, origin: QRectF) -> str:
    """One text box as an absolutely positioned div over the ink."""
    doc: QTextDocument = item.document()
    font = doc.defaultFont()

    fragment = sanitize_fragment(_body_of(doc.toHtml()))
    # Point the placeholder image at the file we are about to write beside it.
    fragment = _EQN_SRC.sub(
        lambda m: f'src="{ROOT_TOKEN}{EQUATION_DIR}/{m.group(2)}.svg" class="eqn"',
        fragment,
    )

    # Scene coordinates, never ``pos()``: a text box annotating a PDF card is
    # parented to that card, so its own pos is relative to the card and lands
    # thousands of pixels from where the note actually sits.
    pos = item.scenePos()
    left = pos.x() - origin.x()
    top = pos.y() - origin.y()
    width = item.text_bounds().width()

    style = [
        f"left:{left:.1f}px",
        f"top:{top:.1f}px",
        f"width:{width:.1f}px",
        f"font-family:{_css_family(font.family())}, ui-sans-serif, sans-serif",
        f"font-size:{font.pointSizeF():.1f}pt",
        f"color:{item.defaultTextColor().name()}",
    ]
    rotation = item.rotation()
    if abs(rotation) > 0.01:
        style.append(f"transform:rotate({rotation:.2f}deg)")

    return f'<div class="tb" style="{";".join(style)}">{fragment}</div>'


def render_page(
    scene,
    page,
    export_rect: QRectF,
    *,
    text_mode: str = TEXT_MODE_HTML,
    workspace: Path | str | None = None,
) -> RenderedPage:
    """*page*, already loaded into *scene*, as a finished site fragment.

    Three layers, stacked in source order: the ink as one SVG, the pictures as
    ``<img>``, the words as ``<div>``.

    Media is always lifted out, whatever ``text_mode`` says — that flag is about
    text layout and nothing else. Letting a picture render into the SVG means
    Qt base64s it into the markup, which measured 16 MB for a single page
    carrying six PDF cards; as files they are a few hundred KB, cached between
    pages, and the reader can actually save one.

    The caller owns the scene (it is the shared export scene, reused page after
    page), so everything hidden here is made visible again before returning.
    """
    as_html = text_mode == TEXT_MODE_HTML
    text = _text_items(scene)
    media = _media_items(scene)

    files: dict[str, bytes | Path] = {}
    root = Path(workspace) if workspace else None

    pictures: list[str] = []
    for item in media:
        markup = _media_html(item, export_rect, root, files)
        if markup is not None:
            pictures.append(markup)

    divs: list[str] = []
    if as_html:
        for item in text:
            for eqid, (model, font) in _equations_in(item).items():
                files[f"{EQUATION_DIR}/{eqid}.svg"] = _equation_svg(
                    model, font, item.math_ink_color()
                )
            divs.append(_text_div(item, export_rect))

    # A card whose picture we lifted out must not also paint into the ink, or
    # the page carries it twice. Text hides only when it is being lifted out.
    hidden = [item for item in media if _media_source(item, root) is not None]
    if as_html:
        hidden += text
    for item in hidden:
        item.setVisible(False)
    try:
        ink = _svg_bytes(scene, export_rect, page.title)
    finally:
        for item in hidden:
            item.setVisible(True)

    ink_text = _strip_xml_prologue(ink.decode("utf-8", "replace"))
    body = f'<div class="ink">{ink_text}</div>' + "".join(pictures) + "".join(divs)

    return RenderedPage(
        uid=page.uid,
        title=page.title,
        body=body,
        width=max(1.0, export_rect.width()),
        height=max(1.0, export_rect.height()),
        files=files,
    )
