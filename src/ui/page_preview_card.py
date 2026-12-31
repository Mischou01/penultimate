"""A page's first few lines in small, for the page graph and for links in text."""

from __future__ import annotations

from typing import Protocol

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget


class CardColors(Protocol):
    @property
    def bg(self) -> QColor: ...
    @property
    def ink(self) -> QColor: ...
    @property
    def muted(self) -> QColor: ...
    @property
    def dark(self) -> bool: ...


class PagePreviewCard(QWidget):
    """The top of a page, its title, and a dim line. Never takes the mouse."""

    THUMB = QSize(224, 150)
    PAD = 8

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._colors: CardColors | None = None
        self._pixmap: QPixmap | None = None
        self._title = self._note = ""
        self.resize(self.THUMB.width() + 2 * self.PAD, self.THUMB.height() + 2 * self.PAD + 40)
        self.hide()

    def set_page(
        self, title: str, note: str, pixmap: QPixmap | None, colors: CardColors
    ) -> None:
        self._title, self._note = title, note
        self._pixmap, self._colors = pixmap, colors
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        t = self._colors
        if t is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        frame = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        edge = QColor(t.ink)
        edge.setAlpha(40)
        p.setPen(QPen(edge, 1.0))
        p.setBrush(t.bg.lighter(112) if t.dark else t.bg.darker(103))
        p.drawRoundedRect(frame, 12, 12)

        shot = QRectF(self.PAD, self.PAD, self.THUMB.width(), self.THUMB.height())
        clip = QPainterPath()
        clip.addRoundedRect(shot, 7, 7)
        p.save()
        p.setClipPath(clip)
        p.fillRect(shot, t.bg)
        if self._pixmap is not None:
            p.drawPixmap(shot.topLeft(), self._pixmap)
        else:
            p.setPen(t.muted)
            p.drawText(shot, Qt.AlignmentFlag.AlignCenter, "No preview")
        p.restore()

        line = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        text = QRectF(self.PAD + 2, shot.bottom() + 6, self.THUMB.width() - 4, 18)
        font = QFont(self.font())
        for words, size, weight, ink, down in (
            (self._title or "Untitled", 13, QFont.Weight.DemiBold, t.ink, 0),
            (self._note, 11, QFont.Weight.Normal, t.muted, 16),
        ):
            font.setPixelSize(size)
            font.setWeight(weight)
            p.setFont(font)
            p.setPen(ink)
            shown = QFontMetricsF(font).elidedText(
                words, Qt.TextElideMode.ElideRight, text.width()
            )
            p.drawText(text.translated(0, down), line, shown)
        p.end()
