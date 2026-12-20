"""The connections row under a page title — tags and links as chips.

This used to be a bare editable text line, invisible until it had content, so
the only discoverable way to link two pages was to type ``[[Title]]`` into a
text box somewhere. Now it is always a visible affordance: existing connections
render as chips and a ghost ``+`` chip opens the picker.

Inline ``[[links]]`` and ``#tags`` in text boxes still work and still feed the
graph — this is the structured half, stored on the page by uid rather than by
title, so renaming a page cannot break a link.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsItem, QGraphicsObject

from .accent import accent as accent_color
from .canvas_of import canvas_of

_HEIGHT = 22.0
_RADIUS = 11.0
_GAP = 6.0
_PAD_X = 9.0  # text inset from the chip edge
_GLYPH_W = 11.0  # leading icon column
_GLYPH_GAP = 5.0
_CLOSE_W = 14.0  # always reserved, so revealing the × cannot reflow the row
_CLOSE_HIT = 16.0
_MAX_LABEL = 150.0
_FONT_PT = 10.5
# Chips that do something rather than name a connection; never exported.
_ACTIONS = ("add", "history", "contents")


@dataclass
class _Chip:
    kind: str  # "tag" | "page" | "section" | "add" | "history" | "contents"
    key: str  # tag name, target uid, or "" for the add chip
    label: str
    rect: QRectF = field(default_factory=QRectF)

    @property
    def removable(self) -> bool:
        return self.kind not in _ACTIONS


class PageMetadataItem(QGraphicsObject):
    """A row of tag/link chips with a trailing "add" chip."""

    def __init__(
        self,
        tags: list[str] | None = None,
        links: list[Any] | None = None,
        parent: QGraphicsItem | None = None,
    ):
        super().__init__(parent)
        self._chips: list[_Chip] = []
        self._contents_count = 0
        self._width = 0.0
        self._hover_index = -1
        self._hover_close = False
        self._dark = True
        self._text_color = QColor("#3d3929")

        font = QFont()
        font.setPointSizeF(_FONT_PT)
        self._font = font

        self.setZValue(8_000)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, False)
        self.setAcceptHoverEvents(True)
        self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)
        self.setToolTip(
            "Connections\n"
            "Click ＋ to link a page or section, or add a tag.\n"
            "Click a chip to follow it; click its × to remove it.\n"
            "The clock opens this page's history.\n"
            "The paperclip lists this page's files and links."
        )
        self.set_connections(tags or [], links or [])

    # ── content ──────────────────────────────────────────────────────
    def set_connections(self, tags: list[str], links: list[Any]) -> None:
        chips = [_Chip("tag", name, name) for name in tags if name]
        for link in links:
            title = self._resolve(link.kind, link.uid)
            if title:  # a link to a deleted page has nothing to show or follow
                chips.append(_Chip(link.kind, link.uid, title))
        chips.append(_Chip("add", "", ""))
        chips.append(_Chip("history", "", ""))
        if self._contents_count:
            chips.append(_Chip("contents", "", str(self._contents_count)))
        self.prepareGeometryChange()
        self._chips = chips
        self._layout_chips()
        self._hover_index = -1
        self.update()

    def set_contents_count(self, count: int) -> bool:
        """How many files and links the page has; 0 leaves the paperclip out.
        True when that changed the row."""
        if count == self._contents_count:
            return False
        self._contents_count = count
        return True

    def _resolve(self, kind: str, uid: str) -> str:
        canvas = canvas_of(self)
        return canvas.resolve_connection_title(kind, uid) if canvas is not None else ""

    def _layout_chips(self) -> None:
        metrics = QFontMetricsF(self._font)
        x = 0.0
        for chip in self._chips:
            if chip.kind in ("add", "history"):
                width = _PAD_X * 2 + _GLYPH_W
            elif chip.kind == "contents":
                width = (
                    _PAD_X * 2 + _GLYPH_W + _GLYPH_GAP + metrics.horizontalAdvance(chip.label)
                )
            else:
                label = metrics.elidedText(
                    chip.label, Qt.TextElideMode.ElideRight, int(_MAX_LABEL)
                )
                chip.label = label
                width = (
                    _PAD_X * 2
                    + _GLYPH_W
                    + _GLYPH_GAP
                    + metrics.horizontalAdvance(label)
                    + _CLOSE_W
                )
            chip.rect = QRectF(x, 0.0, width, _HEIGHT)
            x += width + _GAP
        self._width = max(0.0, x - _GAP)

    # ── theming ──────────────────────────────────────────────────────
    def apply_theme_text_color(self, color: str) -> None:
        qcolor = QColor(color)
        if qcolor.isValid():
            self._text_color = qcolor
            self.update()

    def set_theme_mode(self, dark: bool) -> None:
        self._dark = dark
        self.update()

    # ── geometry ─────────────────────────────────────────────────────
    def boundingRect(self) -> QRectF:  # noqa: N802 (Qt override)
        return QRectF(0.0, 0.0, self._width, _HEIGHT)

    # ── painting ─────────────────────────────────────────────────────
    def _palette(self) -> dict[str, QColor]:
        accent = QColor(accent_color("border"))
        muted = QColor(self._text_color)
        muted.setAlpha(140)
        neutral = QColor(self._text_color)
        neutral.setAlpha(20 if self._dark else 16)
        tint = QColor(accent)
        tint.setAlpha(44 if self._dark else 40)
        return {
            "accent": accent,
            "accent_text": QColor(accent_color("text")),
            "tint": tint,
            "neutral": neutral,
            "muted": muted,
            "text": QColor(self._text_color),
        }

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: N802
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setFont(self._font)
        colors = self._palette()

        canvas = canvas_of(self)
        exporting = canvas is not None and canvas._suppress_ui_affordances
        for index, chip in enumerate(self._chips):
            hovered = index == self._hover_index
            if chip.kind in _ACTIONS:
                if not exporting:
                    self._paint_action(painter, chip, colors, hovered)
            else:
                self._paint_chip(painter, chip, colors, hovered)

    def _paint_action(
        self, painter: QPainter, chip: _Chip, colors: dict, hovered: bool
    ) -> None:
        rect = chip.rect.adjusted(0.5, 0.5, -0.5, -0.5)
        pen = QPen(colors["accent"] if hovered else colors["muted"], 1.0)
        pen.setStyle(Qt.PenStyle.DashLine)
        pen.setDashPattern([2.4, 2.4])
        painter.setPen(pen)
        painter.setBrush(colors["tint"] if hovered else Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect, _RADIUS, _RADIUS)

        centre = rect.center()
        pen = QPen(colors["accent"] if hovered else colors["muted"], 1.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if chip.kind == "contents":  # a paperclip and the count
            painter.drawText(
                chip.rect.adjusted(_PAD_X + _GLYPH_W + _GLYPH_GAP, 0.0, 0.0, 0.0),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                chip.label,
            )
            painter.save()
            painter.translate(chip.rect.left() + _PAD_X + _GLYPH_W / 2.0, centre.y())
            painter.rotate(40.0)
            clip = QPainterPath(QPointF(-2.9, -2.4))
            clip.lineTo(-2.9, 2.6)
            clip.arcTo(QRectF(-2.9, -0.3, 5.8, 5.8), 180.0, 180.0)
            clip.lineTo(2.9, -3.4)
            clip.arcTo(QRectF(-1.1, -5.4, 4.0, 4.0), 0.0, 180.0)
            clip.lineTo(-1.1, 2.2)
            painter.drawPath(clip)
            painter.restore()
            return
        if chip.kind == "history":  # a clock
            painter.drawEllipse(centre, 4.6, 4.6)
            painter.drawLine(centre, QPointF(centre.x(), centre.y() - 2.8))
            painter.drawLine(centre, QPointF(centre.x() + 2.2, centre.y() + 1.2))
            return
        painter.drawLine(
            QPointF(centre.x() - 3.5, centre.y()), QPointF(centre.x() + 3.5, centre.y())
        )
        painter.drawLine(
            QPointF(centre.x(), centre.y() - 3.5), QPointF(centre.x(), centre.y() + 3.5)
        )

    def _paint_chip(
        self, painter: QPainter, chip: _Chip, colors: dict, hovered: bool
    ) -> None:
        is_tag = chip.kind == "tag"
        rect = chip.rect.adjusted(0.5, 0.5, -0.5, -0.5)

        # Tags stay neutral and links carry the accent, so the two kinds read
        # apart at a glance without the tag colour fighting a custom colourway.
        if is_tag:
            fill = QColor(colors["neutral"])
            if hovered:
                fill.setAlpha(fill.alpha() + 16)
            painter.setPen(Qt.PenStyle.NoPen)
            label_ink = colors["text"] if hovered else colors["muted"]
            glyph_ink = colors["accent"]
        else:
            fill = QColor(colors["tint"])
            if hovered:
                fill.setAlpha(fill.alpha() + 20)
            edge = QColor(colors["accent"])
            edge.setAlpha(160 if hovered else 110)
            painter.setPen(QPen(edge, 1.0))
            label_ink = colors["accent_text"]
            glyph_ink = colors["accent"]

        painter.setBrush(fill)
        painter.drawRoundedRect(rect, _RADIUS, _RADIUS)

        glyph_rect = QRectF(
            chip.rect.left() + _PAD_X, chip.rect.top(), _GLYPH_W, _HEIGHT
        )
        self._paint_glyph(painter, chip.kind, glyph_rect, glyph_ink)

        painter.setPen(label_ink)
        text_rect = QRectF(
            glyph_rect.right() + _GLYPH_GAP,
            chip.rect.top(),
            chip.rect.width() - _PAD_X * 2 - _GLYPH_W - _GLYPH_GAP - _CLOSE_W,
            _HEIGHT,
        )
        painter.drawText(
            text_rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            chip.label,
        )

        cross = colors["text"] if (hovered and self._hover_close) else colors["muted"]
        cross.setAlpha(255 if (hovered and self._hover_close) else (110 if hovered else 55))
        centre = self._close_rect(chip).center()
        painter.setPen(QPen(cross, 1.2))
        painter.drawLine(
            QPointF(centre.x() - 2.8, centre.y() - 2.8),
            QPointF(centre.x() + 2.8, centre.y() + 2.8),
        )
        painter.drawLine(
            QPointF(centre.x() + 2.8, centre.y() - 2.8),
            QPointF(centre.x() - 2.8, centre.y() + 2.8),
        )

    def _paint_glyph(
        self, painter: QPainter, kind: str, rect: QRectF, ink: QColor
    ) -> None:
        """Icons are drawn, not typed — no font is guaranteed to carry ↗ or ⊞."""
        centre = rect.center()
        painter.setPen(QPen(ink, 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if kind == "tag":
            painter.save()
            font = QFont(self._font)
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(
                rect, int(Qt.AlignmentFlag.AlignCenter), "#"
            )
            painter.restore()
        elif kind == "section":
            box = QRectF(centre.x() - 4.0, centre.y() - 4.0, 8.0, 8.0)
            painter.drawRoundedRect(box, 1.6, 1.6)
            painter.drawLine(
                QPointF(box.left(), box.top() + 3.0),
                QPointF(box.right(), box.top() + 3.0),
            )
        else:  # page — an outward arrow
            path = QPainterPath()
            path.moveTo(centre.x() - 3.6, centre.y() + 3.6)
            path.lineTo(centre.x() + 3.6, centre.y() - 3.6)
            painter.drawPath(path)
            painter.drawLine(
                QPointF(centre.x() - 0.4, centre.y() - 3.6),
                QPointF(centre.x() + 3.6, centre.y() - 3.6),
            )
            painter.drawLine(
                QPointF(centre.x() + 3.6, centre.y() - 3.6),
                QPointF(centre.x() + 3.6, centre.y() + 0.4),
            )

    def _close_rect(self, chip: _Chip) -> QRectF:
        return QRectF(
            chip.rect.right() - _PAD_X - _CLOSE_W,
            chip.rect.top(),
            _CLOSE_W,
            _HEIGHT,
        )

    # ── interaction ──────────────────────────────────────────────────
    def chip_at(self, pos: QPointF, slop: float = 0.0) -> int:
        """Index of the chip at *pos*, or -1. *slop* widens each chip by that
        much for a pen or a finger; the nearest one wins where they overlap."""
        best, best_distance = -1, slop
        for index, chip in enumerate(self._chips):
            rect = chip.rect
            if rect.contains(pos):
                return index
            dx = max(rect.left() - pos.x(), 0.0, pos.x() - rect.right())
            dy = max(rect.top() - pos.y(), 0.0, pos.y() - rect.bottom())
            distance = max(dx, dy)
            if distance < best_distance:
                best, best_distance = index, distance
        return best

    def set_pressed(self, pos: QPointF | None, slop: float = 0.0) -> None:
        """Light the chip a pen or finger is holding down — neither hovers, so
        nothing else would — or put it out again with None."""
        if pos is None:
            if self._hover_index != -1:
                self._hover_index, self._hover_close = -1, False
                self.update()
            return
        self._update_hover(self._onto_chip(pos, slop))

    def _onto_chip(self, pos: QPointF, slop: float) -> QPointF:
        """*pos* moved onto the chip it is within *slop* of."""
        index = self.chip_at(pos, slop)
        if index < 0:
            return pos
        rect = self._chips[index].rect
        return QPointF(
            min(max(pos.x(), rect.left()), rect.right() - 1e-3),
            min(max(pos.y(), rect.top()), rect.bottom() - 1e-3),
        )

    def _update_hover(self, pos: QPointF) -> None:
        index = self.chip_at(pos)
        over_close = False
        if index >= 0:
            chip = self._chips[index]
            if chip.removable:
                hit = self._close_rect(chip).adjusted(
                    -(_CLOSE_HIT - _CLOSE_W) / 2.0, 0.0, 0.0, 0.0
                )
                over_close = hit.contains(pos)
        if index == self._hover_index and over_close == self._hover_close:
            return
        self._hover_index, self._hover_close = index, over_close
        if index >= 0:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.unsetCursor()
        self.update()

    def hoverMoveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self._update_hover(event.pos())
        super().hoverMoveEvent(event)

    def hoverEnterEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self._update_hover(event.pos())
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self.unsetCursor()
        if self._hover_index != -1:
            self._hover_index, self._hover_close = -1, False
            self.update()
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if self.activate_at(event.pos()):
            event.accept()
        else:
            event.ignore()

    def activate_at(self, pos: QPointF, slop: float = 0.0) -> bool:
        """Act on the chip under *pos*; False if there isn't one."""
        pos = self._onto_chip(pos, slop)
        self._update_hover(pos)
        index = self.chip_at(pos)
        if index < 0:
            return False
        chip = self._chips[index]
        canvas = canvas_of(self)
        if canvas is None:
            return True
        if chip.kind == "add":
            anchor = self.mapToScene(QPointF(chip.rect.left(), chip.rect.bottom()))
            canvas.request_connection_picker(anchor)
        elif chip.kind == "history":
            canvas.request_page_history()
        elif chip.kind == "contents":
            canvas.contents_requested.emit()
        elif self._hover_close:
            canvas.remove_page_connection(chip.kind, chip.key)
        else:
            nav = "tag" if chip.kind == "tag" else f"{chip.kind}_uid"
            canvas.request_navigation(nav, chip.key)
        return True
