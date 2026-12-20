"""The selectable text and link layer over a PDF page, driven by the select tool."""

from __future__ import annotations

import typing

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import QGraphicsObject

from . import pdf_highlights
from .accent import accent
from .spell_checker import normalize_url
from .text_search import find_in_pdf

if typing.TYPE_CHECKING:
    from PySide6.QtWidgets import QStyleOptionGraphicsItem, QWidget
    from .media_item_graphics import MediaGraphicsItem
    from .pdf_render import PdfLink, PdfTextData

# A PDF can link anywhere — file://, javascript:, a launch action — and a tap
# should never do more than a browser or mail client would.
_FOLLOWED_SCHEMES = ("http://", "https://", "mailto:")


class PdfTextOverlayItem(QGraphicsObject):
    def __init__(
        self,
        media_item_graphics: MediaGraphicsItem,
        text_data: PdfTextData,
        parent: MediaGraphicsItem | None = None,
    ):
        super().__init__(parent)
        self.media_item_graphics = media_item_graphics
        # Char boxes and text arrive pre-extracted (on the render worker), so
        # no pypdfium2 objects are held here.
        self._char_boxes = list(text_data.char_boxes)
        self.char_count = len(self._char_boxes)
        # (x0, y0, x1, y1) per glyph, ordered, for a lookup per pointer move
        # that a page of thousands of glyphs can afford.
        boxes = np.asarray(self._char_boxes, dtype=float).reshape(-1, 4)
        self._box_x0 = np.minimum(boxes[:, 0], boxes[:, 2])
        self._box_x1 = np.maximum(boxes[:, 0], boxes[:, 2])
        self._box_y0 = np.minimum(boxes[:, 1], boxes[:, 3])
        self._box_y1 = np.maximum(boxes[:, 1], boxes[:, 3])
        self._full_text = text_data.text
        self.pdf_width = text_data.page_width
        self.pdf_height = text_data.page_height
        self._links = list(text_data.links)

        self._selection_start = -1
        self._selection_end = -1
        # The colour a selection is drawn in when it previews a highlight.
        self._selection_tint: str | None = None

        # Paint-only: the select tool's "PDF Text" mode drives it, so every other
        # tool reaches the page underneath.
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def boundingRect(self) -> QRectF:
        """Cover the exact bounding rect of the parent media item."""
        return self.media_item_graphics.boundingRect()

    def _get_scale_factors(self) -> tuple[float, float]:
        rect = self.boundingRect()
        w = max(1.0, rect.width())
        h = max(1.0, rect.height())
        scale_x = w / float(self.pdf_width) if self.pdf_width else 1.0
        scale_y = h / float(self.pdf_height) if self.pdf_height else 1.0
        return scale_x, scale_y

    def _char_index_at_pos(self, pos: QPointF) -> int:
        scale_x, scale_y = self._get_scale_factors()

        # Convert local pos to PDF pos
        pdf_x = pos.x() / scale_x
        pdf_y = self.pdf_height - (pos.y() / scale_y)

        # The glyph whose centre is nearest, among those the point is within
        # a few points of; the first of equals, as a scan in order would find.
        tol = 5.0
        near = (
            (self._box_x0 - tol <= pdf_x) & (pdf_x <= self._box_x1 + tol)
            & (self._box_y0 - tol <= pdf_y) & (pdf_y <= self._box_y1 + tol)
        )
        if not near.any():
            return -1
        dist = ((self._box_x0 + self._box_x1) / 2 - pdf_x) ** 2 + ((self._box_y0 + self._box_y1) / 2 - pdf_y) ** 2
        return int(np.argmin(np.where(near, dist, np.inf)))

    def char_rect(self, index: int) -> QRectF:
        """Where character *index* sits, in item coordinates (empty if unknown)."""
        if not 0 <= index < len(self._char_boxes):
            return QRectF()
        left, bottom, right, top = self._char_boxes[index]
        sx, sy = self._get_scale_factors()
        x0, x1 = min(left, right), max(left, right)
        y0, y1 = min(bottom, top), max(bottom, top)
        return QRectF(x0 * sx, (self.pdf_height - y1) * sy, (x1 - x0) * sx, (y1 - y0) * sy)

    def link_at(self, pos: QPointF) -> PdfLink | None:
        """The link under an item-local point, if a PDF link sits there."""
        if not self._links:
            return None
        scale_x, scale_y = self._get_scale_factors()
        pdf_x = pos.x() / scale_x
        pdf_y = self.pdf_height - pos.y() / scale_y
        for link in self._links:
            for left, bottom, right, top in link.rects:
                if (
                    min(left, right) <= pdf_x <= max(left, right)
                    and min(bottom, top) <= pdf_y <= max(bottom, top)
                ):
                    return link
        return None

    def follow_link(self, link: PdfLink) -> bool:
        """Open a web link in the browser, or bring the linked PDF page into view."""
        scene = self.scene()
        if scene is None:
            return False
        if link.url:
            url = normalize_url(link.url)
            if not url.lower().startswith(_FOLLOWED_SCHEMES):
                return False
            navigate = getattr(scene, "request_navigation", None)
            if callable(navigate):
                navigate("url", url)
            return callable(navigate)
        if link.page_index < 0:
            return False
        # Measured against this page: a PDF's pages are nearly always one size.
        y_fraction = None
        if link.dest_y is not None and self.pdf_height:
            y_fraction = 1.0 - link.dest_y / self.pdf_height
        jump = getattr(scene, "select_pdf_group_page_item", None)
        return callable(jump) and jump(
            self.media_item_graphics.media_item,
            link.page_index + 1,
            y_fraction=y_fraction,
            select=False,
        )

    def _line_boxes(self, start: int, end: int) -> list[list[float]]:
        """One (left, bottom, right, top) box per line the selection crosses.

        Lines are runs of glyphs sharing a baseline band; a glyph whose centre
        falls outside the current band, or that jumps back leftwards, starts
        the next one. Zero-size boxes (pdfium's generated line breaks) are
        skipped so they can't stretch a line.
        """
        lines: list[list[float]] = []
        for left, bottom, right, top in self._char_boxes[start : end + 1]:
            x0, x1 = min(left, right), max(left, right)
            y0, y1 = min(bottom, top), max(bottom, top)
            if x1 - x0 <= 0 or y1 - y0 <= 0:
                continue
            line = lines[-1] if lines else None
            mid = (y0 + y1) / 2
            if (
                line is not None
                and line[1] <= mid <= line[3]
                and x0 >= line[2] - (line[3] - line[1])
            ):
                line[0] = min(line[0], x0)
                line[1] = min(line[1], y0)
                line[2] = max(line[2], x1)
                line[3] = max(line[3], y1)
            else:
                lines.append([x0, y0, x1, y1])
        return lines

    def paint(
        self,
        painter: QPainter | None,
        option: QStyleOptionGraphicsItem | None,
        widget: QWidget | None = None,
    ) -> None:
        if painter is None or not self._band_rects():
            return
        # United so neighbouring lines that touch don't double the tint.
        band = QPainterPath()
        for rect in self._band_rects():
            band.addRect(rect)
        colour = QColor(self._selection_tint or accent("border"))
        colour.setAlpha(90)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(colour)
        painter.drawPath(band.simplified())

    def match_rect(self, query: str) -> QRectF | None:
        """Where *query* first is, in item coordinates; its first line if it
        runs over several."""
        span = find_in_pdf(self._full_text, query)
        if span is None:
            return None
        # pdfium counts in UTF-16, where some characters (an 𝑥 in a formula)
        # take two places.
        start, end = (len(self._full_text[:at].encode("utf-16-le")) // 2 for at in span)
        lines = self._rects_between(start, end - 1)
        return lines[0] if lines else None

    def _band_rects(self) -> list[QRectF]:
        """The selection's lines, in item coordinates."""
        start = min(self._selection_start, self._selection_end)
        end = max(self._selection_start, self._selection_end)
        return self._rects_between(start, end)

    def _rects_between(self, start: int, end: int) -> list[QRectF]:
        """One rect per line of the characters from *start* to *end*."""
        if start < 0 or end >= self.char_count:
            return []
        scale_x, scale_y = self._get_scale_factors()
        return [
            QRectF(
                left * scale_x,
                (self.pdf_height - top) * scale_y,
                (right - left) * scale_x,
                (top - bottom) * scale_y,
            )
            for left, bottom, right, top in self._line_boxes(start, end)
        ]

    def select_from(self, index: int, tint: str | None = None) -> None:
        self._selection_start = self._selection_end = index
        self._selection_tint = tint
        self.update()

    def extend_selection_to(self, scene_pos: QPointF) -> None:
        idx = self._char_index_at_pos(self.mapFromScene(scene_pos))
        if idx != -1 and idx != self._selection_end:
            before = self._band_rects()
            self._selection_end = idx
            # Only the lines whose band changed: the item spans the whole page,
            # and repainting all of it per pointer move lags the drag. Through
            # the scene, because Qt reports an item's update(rect) to the
            # render buffer as the whole item.
            after = self._band_rects()
            scene = self.scene()
            for rect in set(map(_rect_key, before)) ^ set(map(_rect_key, after)):
                changed = QRectF(*rect).adjusted(-1.0, -1.0, 1.0, 1.0)
                if scene is None:
                    self.update(changed)
                else:
                    scene.update(self.mapRectToScene(changed))

    def select_word_at(self, index: int) -> None:
        text = self._full_text
        last = min(len(text), self.char_count) - 1
        if not 0 <= index <= last:
            return
        start = end = index
        while start > 0 and text[start - 1].isalnum():
            start -= 1
        while end < last and text[end + 1].isalnum():
            end += 1
        self._selection_start, self._selection_end = start, end
        self.update()

    def get_selected_text(self) -> str:
        if self._selection_start == -1 or self._selection_end == -1:
            return ""
        start = min(self._selection_start, self._selection_end)
        end = max(self._selection_start, self._selection_end)

        if start < 0 or end >= self.char_count or start > end:
            return ""

        return self._full_text[start : end + 1]

    def clear_selection(self):
        self._selection_start = -1
        self._selection_end = -1
        self._selection_tint = None
        self.update()

    # ── Highlights ───────────────────────────────────────────────────

    def _highlight_rects(self, start: int, end: int) -> list[list[float]]:
        """The lines of [start, end] as fractions of the page, from its top left."""
        w, h = float(self.pdf_width or 1.0), float(self.pdf_height or 1.0)
        return [
            [
                round(left / w, 5),
                round((h - top) / h, 5),
                round((right - left) / w, 5),
                round((top - bottom) / h, 5),
            ]
            for left, bottom, right, top in self._line_boxes(start, end)
        ]

    def highlight_selection(self, color: str) -> bool:
        """Mark the selected text in *color* — or unmark it, if it all wears it."""
        scene = self.scene()
        start = min(self._selection_start, self._selection_end)
        end = max(self._selection_start, self._selection_end)
        if scene is None or start < 0 or end >= self.char_count:
            return False
        card = self.media_item_graphics
        media = card.media_item
        marks = pdf_highlights.toggled(
            media.highlights, media.page_index, start, end, color, self._highlight_rects
        )
        self.clear_selection()
        return pdf_highlights.apply(scene, card, marks, "Highlight PDF text")


def _rect_key(rect: QRectF) -> tuple[float, float, float, float]:
    return rect.x(), rect.y(), rect.width(), rect.height()


def describe_link(link: PdfLink) -> str:
    if link.url:
        url = normalize_url(link.url)
        return url if len(url) <= 72 else url[:48] + "…" + url[-20:]
    return f"Go to page {link.page_index + 1}"


def pdf_link_at(scene, scene_pos: QPointF) -> tuple[PdfTextOverlayItem, PdfLink] | None:
    """The PDF link under a point, looking past ink drawn over it."""
    for item in scene.items(scene_pos):
        if isinstance(item, PdfTextOverlayItem):
            link = item.link_at(item.mapFromScene(scene_pos))
            if link is not None:
                return item, link
    return None


def pdf_text_at(scene, scene_pos: QPointF) -> tuple[PdfTextOverlayItem, int] | None:
    """The PDF character under a point, looking past ink drawn over it."""
    for item in scene.items(scene_pos):
        if isinstance(item, PdfTextOverlayItem):
            idx = item._char_index_at_pos(item.mapFromScene(scene_pos))
            if idx != -1:
                return item, idx
    return None
