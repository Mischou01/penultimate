"""The ``m`` overlay: every frame at once, to answer a question out of order.

Someone asks about the thing three slides back. The number keys only reach the
first nine and only if you remember which one it was; this shows you the deck
and lets you point at it.

Thumbnails render straight from the live scene with the presentation chrome
hidden, rather than from a throwaway scene as the PDF export does. The export
needs isolation because it re-renders pages that aren't loaded and must force
media to full resolution; neither applies here. The page is already in front of
us at screen resolution, and a mid-talk reload of a dense page would be a
visible stall at exactly the wrong moment. Everything the presenter must not
see in a thumbnail — frame outlines, the spotlight, the laser trail — sits at
``z >= FRAME_Z`` above the content, so one threshold hides the lot.
"""

from __future__ import annotations

import math

from PyQt6.QtCore import (
    QEasingCurve,
    QParallelAnimationGroup,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    pyqtSignal,
)
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPixmap
from PyQt6.QtWidgets import QGraphicsOpacityEffect, QWidget

from ..core.frame_item import FRAME_Z
from ..core.glass_popup import mean_color, paint_glass, tinted
from ..core.island import paint_shadow
from ..core.sliding_pill import hover_colors, paint_pill, spring_curve
from ..model.frame import Frame

_THUMB_W = 208.0
_GAP = 12.0
_LABEL_H = 18.0
_MAX_COLS = 4
_FADE_MS = 160
_RISE = 8

_DEFAULTS = {
    True: dict(bg="#262624", border="#3e3e38", text="#e8e5dc", muted="#9a978d",
               accent="#d97757"),
    False: dict(bg="#fdfcf8", border="#dad9d4", text="#3d3929", muted="#8a8678",
                accent="#c96442"),
}


class PresentationMinimap(QWidget):
    """A grid of frame thumbnails; click one to fly there.

    Thumbnails are cached against a signature of the page's contents, so
    reopening is instant but ink added since the last look still shows up.
    """

    closed = pyqtSignal()
    frame_chosen = pyqtSignal(int)

    PAD = 12
    RADIUS = 16.0

    def __init__(self, view, scene, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("presentationMinimap")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)

        self._view = view
        self._scene = scene
        self._frames: list[Frame] = []
        self._thumbs: dict[str, QPixmap] = {}
        self._signature: tuple | None = None
        self._current = 0
        self._hover = -1
        self._cols = 1
        self._rows = 1
        self._thumb_h = _THUMB_W * 9 / 16
        self._closing = False

        self._backdrop: QPixmap | None = None
        self._backdrop_mean: QColor | None = None
        self._tint = QColor(38, 38, 36, 205)
        self._dark = True
        self._c = _DEFAULTS[True]

        self._fade_effect = QGraphicsOpacityEffect(self)
        self._fade_effect.setOpacity(1.0)
        self._fade_effect.setEnabled(False)
        self.setGraphicsEffect(self._fade_effect)
        self._fade = QPropertyAnimation(self._fade_effect, b"opacity", self)
        self._fade.setDuration(_FADE_MS)
        self._slide = QPropertyAnimation(self, b"pos", self)
        self._slide.setDuration(_FADE_MS)
        self._transition = QParallelAnimationGroup(self)
        self._transition.addAnimation(self._fade)
        self._transition.addAnimation(self._slide)
        self._transition.finished.connect(self._on_transition_done)
        self.hide()

    # ── overlay contract ─────────────────────────────────────────────
    def card_rect(self) -> QRect:
        return self.rect().adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)

    def card_geometry(self) -> QRect:
        return self.card_rect().translated(self.pos())

    def move_card(self, x: int, y: int) -> None:
        self.move(QPoint(x - self.PAD, y - self.PAD))

    def is_open(self) -> bool:
        return self.isVisible() and not self._closing

    def contains_global(self, pos: QPoint) -> bool:
        return self.card_rect().contains(self.mapFromGlobal(pos))

    def set_backdrop(self, pixmap: QPixmap | None) -> None:
        self._backdrop = pixmap
        self._backdrop_mean = mean_color(pixmap)
        self.update()

    def set_theme(self, dark: bool, palette: dict) -> None:
        self._dark = dark
        d = _DEFAULTS[dark]

        def p(key, fallback):
            value = palette.get(key) if palette else None
            return value or fallback

        self._c = dict(
            bg=p("settings_bg", d["bg"]),
            border=p("group_border", d["border"]),
            text=p("text", d["text"]),
            muted=d["muted"],
            accent=p("checked_border", d["accent"]),
        )
        self._tint = QColor(self._c["bg"])
        self._tint.setAlpha(214 if dark else 206)
        self.update()

    # ── open / close ─────────────────────────────────────────────────
    def open_for(self, frames: list[Frame], current: int) -> None:
        self._frames = list(frames)
        self._current = current
        self._hover = -1
        self._rebuild()
        self._closing = False
        self._transition.stop()
        self._fade_effect.setEnabled(True)
        self._fade_effect.setOpacity(0.0)
        self.show()
        self.raise_()
        self.setFocus()

    def play_open(self) -> None:
        end = self.pos()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide.setStartValue(end + QPoint(0, _RISE))
        self._slide.setEndValue(end)
        self._slide.setEasingCurve(spring_curve())
        self._transition.start()

    def close_animated(self) -> None:
        if not self.isVisible() or self._closing:
            return
        self._closing = True
        self._transition.stop()
        self._fade_effect.setEnabled(True)
        start = self.pos()
        self._fade.setStartValue(self._fade_effect.opacity())
        self._fade.setEndValue(0.0)
        self._fade.setEasingCurve(QEasingCurve.Type.InCubic)
        self._slide.setStartValue(start)
        self._slide.setEndValue(start + QPoint(0, _RISE))
        self._slide.setEasingCurve(QEasingCurve.Type.InCubic)
        self._transition.start()

    def _on_transition_done(self) -> None:
        self._fade_effect.setEnabled(False)
        self._fade_effect.setOpacity(1.0)
        if self._closing:
            self._closing = False
            self.hide()
            self.closed.emit()

    def set_current(self, index: int) -> None:
        if index != self._current:
            self._current = index
            self.update()

    # ── thumbnails ───────────────────────────────────────────────────
    def _page_signature(self) -> tuple:
        """Cheap stand-in for 'has anything I would draw changed?'."""
        page = self._scene.current_page
        if page is None:
            return ()
        return (
            len(page.strokes),
            len(page.text_boxes),
            len(page.media_items),
            tuple(f.rect for f in page.frames),
        )

    def _rebuild(self) -> None:
        if not self._frames:
            return
        first = self._frames[0]
        aspect = (first.width / first.height) if first.height > 0 else 16 / 9
        self._thumb_h = _THUMB_W / max(0.2, aspect)

        signature = self._page_signature()
        if signature != self._signature:
            self._thumbs.clear()
            self._signature = signature
        self._render_thumbs()

        count = len(self._frames)
        self._cols = max(1, min(_MAX_COLS, math.ceil(math.sqrt(count))))
        self._rows = math.ceil(count / self._cols)
        inner_w = self._cols * _THUMB_W + (self._cols - 1) * _GAP
        inner_h = self._rows * (self._thumb_h + _LABEL_H) + (self._rows - 1) * _GAP
        inset = self.PAD + 16
        self.setFixedSize(
            round(inner_w + 2 * inset), round(inner_h + 2 * inset)
        )

    def _render_thumbs(self) -> None:
        missing = [f for f in self._frames if f.uid not in self._thumbs]
        if not missing:
            return
        dpr = self.devicePixelRatioF()
        # Hide everything the presentation put on top of the page. Content
        # lives below FRAME_Z; frame outlines, spotlight and laser sit above.
        hidden = [
            item
            for item in self._scene.items()
            if item.zValue() >= FRAME_Z and item.isVisible()
        ]
        for item in hidden:
            item.setVisible(False)
        suppressed = self._scene._suppress_interactive_foreground
        offscreen = self._scene._is_offscreen_render_target
        self._scene._suppress_interactive_foreground = True
        # This is the *live* scene rendered at thumbnail scale. Without the
        # offscreen flag a PDF card would size its raster to the thumbnail and
        # queue a downgrade, going blurry on the canvas until the next paint
        # queued it back up — two full page rasterisations for nothing.
        self._scene._is_offscreen_render_target = True
        try:
            for frame in missing:
                self._thumbs[frame.uid] = self._render_one(frame, dpr)
        finally:
            self._scene._suppress_interactive_foreground = suppressed
            self._scene._is_offscreen_render_target = offscreen
            for item in hidden:
                item.setVisible(True)

    def _render_one(self, frame: Frame, dpr: float) -> QPixmap:
        pix = QPixmap(round(_THUMB_W * dpr), round(self._thumb_h * dpr))
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.GlobalColor.transparent)
        source = QRectF(frame.x, frame.y, frame.width, frame.height)
        if source.width() <= 0 or source.height() <= 0:
            return pix
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self._scene.render(
            painter,
            QRectF(0, 0, _THUMB_W, self._thumb_h),
            source,
            Qt.AspectRatioMode.IgnoreAspectRatio,
        )
        painter.end()
        return pix

    # ── geometry ─────────────────────────────────────────────────────
    def _cell_rect(self, index: int) -> QRectF:
        inset = self.PAD + 16
        col = index % self._cols
        row = index // self._cols
        return QRectF(
            inset + col * (_THUMB_W + _GAP),
            inset + row * (self._thumb_h + _LABEL_H + _GAP),
            _THUMB_W,
            self._thumb_h,
        )

    def _index_at(self, pos: QPointF) -> int:
        for i in range(len(self._frames)):
            if self._cell_rect(i).adjusted(0, 0, 0, _LABEL_H).contains(pos):
                return i
        return -1

    # ── input ────────────────────────────────────────────────────────
    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        index = self._index_at(event.position())
        if index != self._hover:
            self._hover = index
            self.setCursor(
                Qt.CursorShape.PointingHandCursor if index >= 0
                else Qt.CursorShape.ArrowCursor
            )
            self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if self._hover != -1:
            self._hover = -1
            self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt override)
        index = self._index_at(event.position())
        if index >= 0:
            self.frame_chosen.emit(index)
        else:
            self.close_animated()

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        key = event.key()
        if key in (Qt.Key.Key_Escape, Qt.Key.Key_M):
            self.close_animated()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            target = self._hover if self._hover >= 0 else self._current
            self.frame_chosen.emit(target)
        elif key == Qt.Key.Key_Right:
            self._move_hover(1)
        elif key == Qt.Key.Key_Left:
            self._move_hover(-1)
        elif key == Qt.Key.Key_Down:
            self._move_hover(self._cols)
        elif key == Qt.Key.Key_Up:
            self._move_hover(-self._cols)
        else:
            super().keyPressEvent(event)

    def _move_hover(self, delta: int) -> None:
        start = self._hover if self._hover >= 0 else self._current
        self._hover = max(0, min(len(self._frames) - 1, start + delta))
        self.update()

    # ── paint ────────────────────────────────────────────────────────
    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        card = QRectF(self.card_rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        paint_shadow(p, card, self.RADIUS, self._dark)
        paint_glass(
            p, card, self.RADIUS, self._backdrop,
            tinted(self._tint, self._backdrop_mean), self._dark,
        )

        label_font = QFont(self.font())
        label_font.setPointSizeF(max(1.0, label_font.pointSizeF() * 0.8))
        metrics = QFontMetricsF(label_font)

        for i, frame in enumerate(self._frames):
            cell = self._cell_rect(i)
            if i == self._hover:
                # The shared lozenge, not a hand-mixed one: a white tint reads
                # as nothing at all on the light theme's pale glass.
                fill, edge = hover_colors(self._dark)
                paint_pill(
                    p, cell.adjusted(-5, -5, 5, _LABEL_H + 1), 10.0, fill, edge
                )

            thumb = self._thumbs.get(frame.uid)
            if thumb is not None and not thumb.isNull():
                p.drawPixmap(cell.topLeft(), thumb)

            # The frame you are standing on wears the accent; the rest a hairline
            # that has to darken on the light theme, where white is invisible.
            is_current = i == self._current
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(
                QColor(self._c["accent"]) if is_current
                else QColor(255, 255, 255, 40) if self._dark
                else QColor(0, 0, 0, 38)
            )
            p.drawRoundedRect(cell.adjusted(0.5, 0.5, -0.5, -0.5), 5.0, 5.0)

            p.setFont(label_font)
            p.setPen(QColor(self._c["text"] if is_current else self._c["muted"]))
            title = (frame.title or "").strip() or f"Frame {i + 1}"
            label = f"{i + 1}  {title}"
            p.drawText(
                QRectF(cell.left(), cell.bottom() + 1, cell.width(), _LABEL_H),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                metrics.elidedText(label, Qt.TextElideMode.ElideRight, cell.width()),
            )
        p.end()
