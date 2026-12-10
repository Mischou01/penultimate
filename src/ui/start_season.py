"""The Start page's card for Year in ink, from 1 December to the end of January.

Its own widget, not painted by the Start page: the snow repaints it every
frame, and the page's paint pass is too much to run 30 times a second for a
few flakes. It paints its corners in the page's colour so it can be opaque.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from ..core.glass_popup import radius_for
from ..core.theme import Theme
from .snow import Snowfall

CARD_H = 64.0
_RADIUS = 14.0


class SeasonCard(QWidget):
    clicked = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.year = 0
        self._theme: Theme | None = None
        self._page_bg = QColor("#ece9df")
        self._hover = False
        self._pressed = False
        self.snow = Snowfall(self, per_10k=6.0, max_r=2.6, pace=0.4, seed=2026)
        self.snow.frame.connect(self.update)

    def set_theme(self, theme: Theme, page_bg: QColor) -> None:
        self._theme = theme
        self._page_bg = QColor(page_bg)
        self.update()

    def set_year(self, year: int) -> None:
        self.year = year
        self.setAccessibleName(f"Your {year} in ink")
        self.update()

    def resizeEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(a0)
        self.snow.resize(self.width(), self.height())

    # ── input ────────────────────────────────────────────────────────
    def enterEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self._hover = True
        self.update()

    def leaveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self._hover = self._pressed = False
        self.update()

    def mousePressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if a0.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
        a0.accept()

    def mouseReleaseEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        fire = self._pressed and self.rect().contains(a0.position().toPoint())
        self._pressed = False
        a0.accept()
        if fire:
            self.clicked.emit()

    # ── painting ─────────────────────────────────────────────────────
    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        t = self._theme
        p = QPainter(self)
        p.fillRect(self.rect(), self._page_bg)
        if t is None:
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = radius_for(_RADIUS)
        p.setPen(QPen(t.hover_edge if self._hover else t.chip_edge, 1.0))
        p.setBrush(t.hover_fill if self._hover else t.row_fill)
        p.drawRoundedRect(rect, radius, radius)

        text_x = rect.left() + 50.0
        width = rect.right() - 14.0 - text_x
        title = QFont(self.font())
        title.setPixelSize(14)
        title.setWeight(QFont.Weight.DemiBold)
        small = QFont(self.font())
        small.setPixelSize(12)
        heading = f"Your {self.year} in ink"
        detail = "A look back at your year"
        text_end = text_x + max(
            QFontMetricsF(title).horizontalAdvance(heading), QFontMetricsF(small).horizontalAdvance(detail)
        )

        # The snow falls beside the words, never across them: drawn on a layer
        # that fades in past the end of the text.
        dpr = self.devicePixelRatioF()
        layer = QPixmap(round(self.width() * dpr), round(self.height() * dpr))
        layer.setDevicePixelRatio(dpr)
        layer.fill(Qt.GlobalColor.transparent)
        lp = QPainter(layer)
        rim = None if t.dark else QColor(120, 100, 80, 70)
        self.snow.paint(lp, QColor(255, 255, 255, 200 if t.dark else 255), rim=rim)
        lp.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        fade = QLinearGradient(text_end - 24.0, 0, text_end + 40.0, 0)
        fade.setColorAt(0, QColor(0, 0, 0, 0))
        fade.setColorAt(1, QColor(0, 0, 0, 255))
        lp.fillRect(layer.rect(), fade)
        lp.end()
        p.save()
        card = QPainterPath()
        card.addRoundedRect(rect.adjusted(1, 1, -1, -1), radius, radius)
        p.setClipPath(card)
        p.drawPixmap(0, 0, layer)
        p.restore()

        accent = QColor(t.accent)
        mark = QPointF(rect.left() + 26.0, rect.center().y())
        pen = QPen(accent, 2.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        for k in range(3):
            a = math.radians(90 + 60 * k)
            d = QPointF(9.0 * math.cos(a), 9.0 * math.sin(a))
            p.drawLine(mark - d, mark + d)
            # A little fork near each tip, so it reads as a crystal, not an asterisk.
            for sign in (1, -1):
                tip = mark + d * sign * 0.62
                for side in (-1, 1):
                    b = a + (math.pi if sign < 0 else 0) + side * math.radians(40)
                    p.drawLine(tip, tip + QPointF(3.4 * math.cos(b), 3.4 * math.sin(b)))

        p.setFont(title)
        p.setPen(QColor(t.text))
        shown = QFontMetricsF(title).elidedText(heading, Qt.TextElideMode.ElideRight, width)
        p.drawText(QRectF(text_x, rect.top() + 12.0, width, 20.0), Qt.AlignmentFlag.AlignVCenter, shown)
        p.setFont(small)
        p.setPen(QColor(t.faint))
        shown = QFontMetricsF(small).elidedText(detail, Qt.TextElideMode.ElideRight, width)
        p.drawText(QRectF(text_x, rect.top() + 32.0, width, 18.0), Qt.AlignmentFlag.AlignVCenter, shown)
