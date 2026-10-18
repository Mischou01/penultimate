"""The see-through copy that rides under the pointer while a paste is placed."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QLineF, QPointF, QRectF, QSizeF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QGraphicsItem, QStyleOptionGraphicsItem

# Enough to recognise the copy by; the ghost is translucent and short-lived.
_MAX_SIDE = 640.0
# A file has no picture to show until it is inserted: a card stands in for it.
_FILE_CARD = QSizeF(220.0, 150.0)


def fit_image_size(width: float, height: float) -> tuple[float, float]:
    """A new image card's size: its own, shrunk to fit a comfortable box."""
    scale = min(520.0 / width, 380.0 / height, 1.0)
    return max(64.0, width * scale), max(64.0, height * scale)


@dataclass
class PasteGhost:
    size: QSizeF  # scene units
    pixmap: QPixmap | None = None
    label: str = ""

    @classmethod
    def for_image(cls, image: QImage) -> PasteGhost:
        width, height = fit_image_size(float(image.width()), float(image.height()))
        thumb = image.scaled(
            int(min(width, _MAX_SIDE)),
            int(min(height, _MAX_SIDE)),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        return cls(QSizeF(width, height), QPixmap.fromImage(thumb))

    @classmethod
    def for_files(cls, paths: list[str]) -> PasteGhost:
        from pathlib import Path

        name = Path(paths[0]).name
        label = name if len(paths) == 1 else f"{name} + {len(paths) - 1} more"
        return cls(QSizeF(_FILE_CARD), label=label)

    def view_rect(self, centre: QPointF, zoom: float) -> QRectF:
        w, h = self.size.width() * zoom, self.size.height() * zoom
        return QRectF(centre.x() - w / 2, centre.y() - h / 2, w, h)

    def paint(
        self,
        painter: QPainter,
        rect: QRectF,
        accent: QColor,
        guides: list[QLineF] | None = None,
    ) -> None:
        """Draw in viewport pixels — the caller has reset the transform."""
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        fill = QColor(accent)
        fill.setAlpha(28)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 6.0, 6.0)
        if self.pixmap is not None and not self.pixmap.isNull():
            painter.setOpacity(0.6)
            painter.drawPixmap(rect, self.pixmap, QRectF(self.pixmap.rect()))
            painter.setOpacity(1.0)
        if self.label:
            painter.setPen(accent)
            font = QFont(painter.font())
            font.setPixelSize(13)
            painter.setFont(font)
            painter.drawText(
                rect.adjusted(10, 10, -10, -10),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                self.label,
            )
        outline = QPen(accent, 1.4, Qt.PenStyle.DashLine)
        outline.setCosmetic(True)
        painter.setPen(outline)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect, 6.0, 6.0)
        if guides:
            guide = QPen(accent, 1.2)
            guide.setCosmetic(True)
            painter.setPen(guide)
            painter.drawLines(guides)
        painter.restore()


def render_items(items: list[QGraphicsItem], bounds: QRectF) -> QPixmap | None:
    """*items* alone on a transparent pixmap of *bounds* — no paper behind them.

    A ``scene.render`` of the same rect would bring the page pattern and
    whatever else overlaps the selection along with it.
    """
    if bounds.isEmpty():
        return None
    scale = min(2.0, _MAX_SIDE / max(bounds.width(), bounds.height()))
    width = max(1, round(bounds.width() * scale))
    height = max(1, round(bounds.height() * scale))
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.scale(scale, scale)
    painter.translate(-bounds.topLeft())
    option = QStyleOptionGraphicsItem()
    try:
        for item in sorted(items, key=lambda i: i.zValue()):
            painter.save()
            painter.setTransform(item.sceneTransform(), True)
            option.exposedRect = item.boundingRect()
            item.paint(painter, option, None)
            painter.restore()
    finally:
        painter.end()
    return QPixmap.fromImage(image)
