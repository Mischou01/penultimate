"""Importer for Xournal++ .xopp files."""

from __future__ import annotations

import base64
import gzip
import html
import xml.etree.ElementTree as ET
from pathlib import Path

from ..model.media_item import MediaItem
from ..model.notebook import Notebook
from ..model.page import BackgroundStyle, Page
from ..model.section import Section
from ..model.stroke import Point, Stroke
from ..model.text_box import TextBox

PT_TO_PX = 96.0 / 72.0
MAX_XML_INPUT_BYTES = 16 * 1024 * 1024
MAX_GZIP_XML_BYTES = 32 * 1024 * 1024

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


def load_xopp_notebook(path: str | Path) -> Notebook:
    xopp_path = Path(path).expanduser().resolve()
    root = _load_xml_root(xopp_path)

    notebook = Notebook(title=xopp_path.stem)
    section = notebook.add_section(Section(title="Imported"))

    for page_node in _iter_children(root, "page"):
        page = _parse_page(page_node, xopp_path)
        section.add_page(page)

    return notebook


def _load_xml_root(path: Path) -> ET.Element:
    with path.open("rb") as handle:
        header = handle.read(2)

    if header == b"\x1f\x8b":
        xml_data = _read_gzip_limited(path, MAX_GZIP_XML_BYTES)
    else:
        xml_data = _read_file_limited(path, MAX_XML_INPUT_BYTES)

    return ET.fromstring(xml_data)


def _read_file_limited(path: Path, max_bytes: int) -> bytes:
    with path.open("rb") as handle:
        data = handle.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("XOPP input exceeds maximum size")
    return data


def _read_gzip_limited(path: Path, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    with gzip.open(path, "rb") as handle:
        while True:
            chunk = handle.read(8192)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError("Decompressed XOPP XML exceeds maximum size")
            chunks.append(chunk)
    return b"".join(chunks)


def _parse_page(page_node: ET.Element, xopp_path: Path) -> Page:
    page = Page()
    page.background = _parse_background_style(page_node)

    page_width = _safe_float(page_node.get("width"), 600.0) * PT_TO_PX
    page_height = _safe_float(page_node.get("height"), 800.0) * PT_TO_PX

    for background_node in _iter_children(page_node, "background"):
        _parse_background_media(
            background_node, page, xopp_path, page_width, page_height
        )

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
            elif name == "image":
                media = _parse_image_media(child)
                if media is not None:
                    page.media_items.append(media)

    return page


def _parse_background_style(page_node: ET.Element) -> BackgroundStyle:
    for background_node in _iter_children(page_node, "background"):
        bg_type = (background_node.get("type") or "").strip().lower()
        if bg_type in {"graph", "grid"}:
            return BackgroundStyle.GRID
        if bg_type == "ruled":
            return BackgroundStyle.LINED
    return BackgroundStyle.BLANK


def _parse_stroke(stroke_node: ET.Element) -> Stroke | None:
    payload = (stroke_node.text or "").strip()
    if not payload:
        return None

    raw_values: list[float] = []
    for part in payload.split():
        try:
            raw_values.append(float(part))
        except ValueError:
            continue

    if len(raw_values) < 4:
        return None

    width_attr = (stroke_node.get("width") or "").strip()
    width_value = _safe_float(width_attr.split()[0], 2.5) if width_attr else 2.5

    stroke = Stroke(
        color=_parse_color(stroke_node.get("color")),
        base_width=max(0.1, width_value * PT_TO_PX),
    )

    for index in range(0, len(raw_values) - 1, 2):
        stroke.points.append(
            Point(
                x=raw_values[index] * PT_TO_PX,
                y=raw_values[index + 1] * PT_TO_PX,
                pressure=1.0,
                timestamp=0.0,
            )
        )

    return stroke if len(stroke.points) >= 2 else None


def _parse_text_box(text_node: ET.Element) -> TextBox | None:
    raw_text = text_node.text
    if not raw_text:
        return None

    escaped = html.escape(raw_text).replace("\n", "<br/>")
    return TextBox(
        x=_safe_float(text_node.get("x"), 0.0) * PT_TO_PX,
        y=_safe_float(text_node.get("y"), 0.0) * PT_TO_PX,
        html=escaped,
    )


def _parse_background_media(
    background_node: ET.Element,
    page: Page,
    xopp_path: Path,
    page_width: float,
    page_height: float,
) -> None:
    if (background_node.get("type") or "").strip().lower() != "pdf":
        return

    filename = (background_node.get("filename") or "").strip()
    if not filename:
        return

    media = MediaItem(
        kind="pdf",
        x=0.0,
        y=0.0,
        width=max(1.0, page_width),
        height=max(1.0, page_height),
        source_path=filename,
    )

    try:
        media.page_index = max(0, int(background_node.get("pageno", "0")))
    except ValueError:
        media.page_index = 0

    base_dir = xopp_path.parent.resolve()
    source_file = (base_dir / filename).resolve()
    try:
        source_file.relative_to(base_dir)
    except ValueError:
        page.media_items.append(media)
        return

    if source_file.is_file():
        media.source_path = str(source_file)
        try:
            media.asset_bytes = source_file.read_bytes()
        except OSError:
            media.asset_bytes = None

    page.media_items.append(media)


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

    if (
        left is not None
        and top is not None
        and right is not None
        and bottom is not None
    ):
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

    return media


def _parse_color(value: str | None) -> str:
    if not value:
        return "#000000"

    text = value.strip().lower()
    if text in NAMED_COLORS:
        return NAMED_COLORS[text]

    if text.startswith("#"):
        hex_value = text[1:]
        if len(hex_value) == 3:
            return "#" + "".join(c * 2 for c in hex_value)
        if len(hex_value) >= 6:
            return "#" + hex_value[:6]

    if text.startswith("0x"):
        hex_value = text[2:]
        if len(hex_value) >= 6:
            return "#" + hex_value[:6]

    return "#000000"


def _iter_children(node: ET.Element, local_name: str):
    for child in list(node):
        if _local_name(child.tag) == local_name:
            yield child


def _local_name(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _safe_float(value: object, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default
