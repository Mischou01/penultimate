"""The Start page: what the canvas shows while no page is open.

A way back in rather than a page: the page you were last writing on, a few
one-tap actions, and the pages edited most recently. It keeps the empty
state's logo animation as its header.

It is a child of the canvas viewport, under the glass panels, not a page of
the centre stack beside the canvas — every panel is a viewport child, and a
sibling of the canvas would have hidden them all.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from ..core.glass_popup import radius_for
from ..core.page_dates import format_when
from ..core.theme import Theme
from .empty_state import EmptyStateView
from .start_today import TodayPanel


@dataclass(frozen=True)
class StartEntry:
    section_uid: str
    page_uid: str
    title: str
    section: str
    edited: float
    file: str


@dataclass(frozen=True)
class StartAction:
    action_id: str
    label: str
    keys: str = ""
    detail: str = ""  # where it will happen: "in Notes"


@dataclass
class _Layout:
    top: float  # where the logo's visible part starts
    name_y: float
    left: float
    main_w: float
    continue_card: QRectF | None = None
    actions: list[QRectF] = field(default_factory=list)
    today: QRectF | None = None
    recent_label: QRectF | None = None
    recent: list[QRectF] = field(default_factory=list)


THUMB = QSize(220, 132)
_GAP = 16.0
_CARD_RADIUS = 12.0
_CAPTION_H = 46.0
_ACTION_H = 40.0
_LOGO_SCALE = 0.5
_MAIN_MAX = 3 * THUMB.width() + 2 * _GAP
_COL_GAP = 24.0
_TODAY_W = 330.0
_TODAY_MIN_H = 440.0
# The part of the logo's 300-unit design box the animation actually uses.
_LOGO_TOP, _LOGO_BOTTOM = 52.0, 214.0


class StartPage(EmptyStateView):
    page_requested = Signal(str, str)
    action_requested = Signal(str)
    notebook_menu_requested = Signal(QPoint)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents, True)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._theme: Theme | None = None
        self._notebook = ""
        self._entries: list[StartEntry] = []
        self._actions: list[StartAction] = []
        self._targets: list[tuple[QRectF, str]] = []
        self._hover = ""
        self._press = ""
        self._thumbs: dict[tuple, QPixmap | None] = {}
        self._thumb_queue: list[StartEntry] = []
        self._render_thumb = None
        self._touch_start: QPointF | None = None
        self._scroll_y = 0.0
        self._max_scroll = 0.0
        self._today = TodayPanel(self)

    # ── Content ──────────────────────────────────────────────────────

    def set_theme(self, theme: Theme) -> None:
        if self._theme is not None and self._theme.dark != theme.dark:
            self._thumbs.clear()
        self._theme = theme
        super().set_theme(theme)
        self._today.set_theme(theme)
        self._queue_thumbs()

    def set_content(
        self,
        notebook: str,
        workspace: str | None,
        entries: list[StartEntry],
        actions: list[StartAction],
        render_thumb,
    ) -> None:
        """*render_thumb(entry, dark)* draws one thumbnail, or None for a blank page."""
        self._today.set_workspace(workspace)
        self._notebook = notebook
        self._entries = entries
        self._actions = actions
        self._render_thumb = render_thumb
        self._queue_thumbs()
        self._place_today()
        self.update()

    def _thumb_key(self, entry: StartEntry) -> tuple:
        dark = self._theme.dark if self._theme is not None else False
        return (entry.file, entry.edited, dark)

    def _queue_thumbs(self) -> None:
        # Rendered one per event-loop turn so the page is up at once and the
        # thumbnails fill in after it.
        self._thumb_queue = [e for e in self._entries if self._thumb_key(e) not in self._thumbs]
        if self._thumb_queue and self.isVisible():
            QTimer.singleShot(0, self._render_next_thumb)

    def _render_next_thumb(self) -> None:
        if not self._thumb_queue or not self.isVisible() or self._render_thumb is None:
            return
        entry = self._thumb_queue.pop(0)
        key = self._thumb_key(entry)
        if key not in self._thumbs:
            try:
                self._thumbs[key] = self._render_thumb(entry, key[2])
            except Exception as exc:  # noqa: BLE001 - a thumbnail is never worth a crash
                print(f"Start page thumbnail failed: {exc}")
                self._thumbs[key] = None
            self.update()
        QTimer.singleShot(0, self._render_next_thumb)

    def showEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().showEvent(a0)
        self._scroll_y = 0.0
        self._queue_thumbs()

    # ── Geometry ─────────────────────────────────────────────────────

    def _scale(self) -> float:
        return _LOGO_SCALE

    def resizeEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(a0)
        self._place_today()

    def _layout(self) -> _Layout:
        """Where everything goes. Wide: the Today card is a column of its own;
        narrow: it comes after the actions and the recent pages give way."""
        W, H = float(self.width()), float(self.height())
        # Beside the Today card the grid keeps three columns if it can, two if not.
        side_room = W - 64.0 - _COL_GAP - _TODAY_W
        wide = side_room >= 2 * THUMB.width() + _GAP
        if wide:
            cols = 3 if side_room >= _MAIN_MAX else 2
            main_w = cols * THUMB.width() + (cols - 1) * _GAP
        else:
            room = max(THUMB.width(), W - 64.0)
            cols = max(1, min(3, int((room + _GAP) // (THUMB.width() + _GAP))))
            main_w = max(cols * THUMB.width() + (cols - 1) * _GAP, min(room, 460.0))
        content_w = main_w + (_COL_GAP + _TODAY_W if wide else 0.0)
        left = (W - content_w) * 0.5

        logo_h = (_LOGO_BOTTOM - _LOGO_TOP) * _LOGO_SCALE
        header_h = logo_h + 8.0 + 48.0 + 28.0
        continue_h = THUMB.height() + 24.0 if self._entries else 0.0
        fixed = (continue_h + _GAP if continue_h else 0.0) + _ACTION_H
        row_h = THUMB.height() + _CAPTION_H + _GAP
        room = H - header_h - 48.0
        recent = len(self._entries) - 1

        recent_h = lambda rows: 32.0 + 30.0 + rows * row_h - _GAP if rows else 0.0  # noqa: E731
        if wide:
            # As many rows as fit; the Today card matches the column's height.
            rows = min(2, max(0, -(-recent // cols)))
            while rows > 1 and fixed + recent_h(rows) > room:
                rows -= 1
            main_h = fixed + recent_h(rows)
            today_h = max(main_h, _TODAY_MIN_H)
            body_h = today_h
        else:
            rows = min(1, max(0, recent))
            today_h = _TODAY_MIN_H
            body_h = fixed + 24.0 + today_h + recent_h(rows)

        # Too tall for the window: it scrolls rather than squeezing the card.
        total = header_h + body_h
        self._max_scroll = max(0.0, total + 48.0 - H)
        self._scroll_y = min(self._scroll_y, self._max_scroll)
        if self._max_scroll:
            top = 24.0 - self._scroll_y
        else:
            top = max(24.0, (H - total) * 0.42)
        name_y = top + logo_h + 8.0
        y = top + header_h
        out = _Layout(top=top, name_y=name_y, left=left, main_w=main_w)
        if continue_h:
            out.continue_card = QRectF(left, y, main_w, continue_h)
            y += continue_h + _GAP
        n = max(1, len(self._actions))
        w = (main_w - (n - 1) * 10.0) / n
        out.actions = [QRectF(left + i * (w + 10.0), y, w, _ACTION_H) for i in range(len(self._actions))]
        y += _ACTION_H
        if wide:
            out.today = QRectF(left + main_w + _COL_GAP, top + header_h, _TODAY_W, today_h)
        else:
            out.today = QRectF(left, y + 24.0, main_w, today_h)
            y += 24.0 + today_h
        if rows:
            grid_w = cols * THUMB.width() + (cols - 1) * _GAP
            gx = left + (main_w - grid_w) * 0.5
            y += 32.0
            out.recent_label = QRectF(gx, y, grid_w, 18.0)
            y += 30.0
            for i in range(min(recent, rows * cols)):
                col, row = i % cols, i // cols
                out.recent.append(QRectF(
                    gx + col * (THUMB.width() + _GAP), y + row * row_h,
                    THUMB.width(), THUMB.height() + _CAPTION_H,
                ))
        return out

    def _logo_rect(self) -> QRectF:
        s = self._scale()
        w, h = self._BOX_W * s, self._BOX_H * s
        return QRectF((self.width() - w) * 0.5, self._layout().top - _LOGO_TOP * s, w, h)

    def _place_today(self) -> None:
        rect = self._layout().today
        if rect is None:
            self._today.hide()
            return
        self._today.setGeometry(rect.toRect())
        self._today.show()

    # ── Painting ─────────────────────────────────────────────────────

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        painter = QPainter(self)
        painter.fillRect(a0.rect() if a0 is not None else self.rect(), self._bg)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_logo(painter)
        if self._theme is not None:
            self._paint_content(painter, self._theme)
        painter.end()

    def _font(self, px: float, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
        font = QFont(self.font())
        font.setPixelSize(round(px))
        font.setWeight(weight)
        return font

    def _paint_content(self, p: QPainter, t: Theme) -> None:
        self._targets = []
        lay = self._layout()
        width = lay.main_w

        # The notebook's name is its switcher, as in the sidebar.
        name_font = self._font(20, QFont.Weight.DemiBold)
        name = f"{self._notebook or 'Notebook'}  ▾"
        name_w = QFontMetricsF(name_font).horizontalAdvance(name) + 20.0
        name_rect = QRectF((self.width() - name_w) * 0.5, lay.name_y, name_w, 30.0)
        if self._hover == "notebook":
            self._fill(p, name_rect, t.hover_fill, 8.0)
        p.setFont(name_font)
        p.setPen(QColor(t.text))
        p.drawText(name_rect, Qt.AlignmentFlag.AlignCenter, name)
        self._targets.append((name_rect, "notebook"))
        p.setFont(self._font(13))
        p.setPen(QColor(t.muted))
        p.drawText(
            QRectF(0, lay.name_y + 30.0, self.width(), 18.0),
            Qt.AlignmentFlag.AlignCenter,
            date.today().strftime("%A %d %B").replace(" 0", " "),
        )

        if lay.continue_card is not None:
            first = self._entries[0]
            card = lay.continue_card
            self._paint_card(p, t, card, f"page:{first.section_uid}|{first.page_uid}")
            thumb = QRectF(card.left() + 12.0, card.top() + 12.0, THUMB.width(), THUMB.height())
            if width < THUMB.width() + 160.0:
                thumb.setWidth(0.0)
            else:
                self._paint_thumb(p, t, thumb, first)
            text = QRectF(thumb.right() + 20.0, thumb.top() + 6.0, card.right() - thumb.right() - 36.0, thumb.height() - 12.0)
            p.setFont(self._font(12, QFont.Weight.DemiBold))
            p.setPen(QColor(t.accent))
            p.drawText(QRectF(text.left(), text.top(), text.width(), 18.0), Qt.AlignmentFlag.AlignLeft, "CONTINUE")
            p.setFont(self._font(19, QFont.Weight.DemiBold))
            p.setPen(QColor(t.text))
            self._elided(p, QRectF(text.left(), text.top() + 26.0, text.width(), 28.0), first.title)
            p.setFont(self._font(13))
            p.setPen(QColor(t.muted))
            self._elided(p, QRectF(text.left(), text.top() + 58.0, text.width(), 20.0), first.section)
            p.setPen(QColor(t.faint))
            self._elided(p, QRectF(text.left(), text.top() + 80.0, text.width(), 20.0), _when(first.edited))

        for action, rect in zip(self._actions, lay.actions):
            self._paint_action(p, t, action, rect)

        if lay.today is not None:
            self._fill(p, lay.today, t.row_fill, _CARD_RADIUS, edge=t.chip_edge)

        if lay.recent_label is not None:
            p.setFont(self._font(12, QFont.Weight.DemiBold))
            p.setPen(QColor(t.muted))
            p.drawText(lay.recent_label, Qt.AlignmentFlag.AlignLeft, "RECENT")
        for entry, card in zip(self._entries[1:], lay.recent):
            x, top = card.left(), card.top()
            self._paint_card(p, t, card, f"page:{entry.section_uid}|{entry.page_uid}")
            self._paint_thumb(p, t, QRectF(x, top, THUMB.width(), THUMB.height()), entry, top_only=True)
            p.setFont(self._font(14, QFont.Weight.Medium))
            p.setPen(QColor(t.text))
            self._elided(p, QRectF(x + 12.0, top + THUMB.height() + 6.0, THUMB.width() - 24.0, 20.0), entry.title)
            p.setFont(self._font(12))
            p.setPen(QColor(t.faint))
            self._elided(
                p, QRectF(x + 12.0, top + THUMB.height() + 24.0, THUMB.width() - 24.0, 18.0),
                f"{entry.section} · {_when(entry.edited)}",
            )

    def _paint_action(self, p: QPainter, t: Theme, action: StartAction, rect: QRectF) -> None:
        """Label, then where it goes in a quieter colour, then its keys if they fit."""
        self._paint_card(p, t, rect, f"action:{action.action_id}", radius=_ACTION_H / 2)
        parts = [(action.label, self._font(14, QFont.Weight.Medium), t.text)]
        if action.detail:
            parts.append((action.detail, self._font(13), t.muted))
        if action.keys:
            parts.append((action.keys, self._font(12), t.faint))
        widths = [QFontMetricsF(font).horizontalAdvance(text) for text, font, _ in parts]
        while len(parts) > 1 and sum(widths) + 8.0 * (len(parts) - 1) > rect.width() - 28.0:
            parts.pop()
            widths.pop()
        x = rect.center().x() - (sum(widths) + 8.0 * (len(parts) - 1)) / 2
        for (text, font, color), w in zip(parts, widths):
            p.setFont(font)
            p.setPen(QColor(color))
            shown = p.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, int(rect.width() - 28.0))
            p.drawText(QRectF(x, rect.top(), w + 2.0, rect.height()), Qt.AlignmentFlag.AlignVCenter, shown)
            x += w + 8.0

    def _paint_card(self, p: QPainter, t: Theme, rect: QRectF, target: str, radius: float = _CARD_RADIUS) -> None:
        fill = t.hover_fill if self._hover == target else t.row_fill
        self._fill(p, rect, fill, radius, edge=t.hover_edge if self._hover == target else t.chip_edge)
        self._targets.append((rect, target))

    @staticmethod
    def _fill(p: QPainter, rect: QRectF, fill: QColor, radius: float, edge: QColor | None = None) -> None:
        p.setPen(QPen(edge, 1.0) if edge is not None else Qt.PenStyle.NoPen)
        p.setBrush(fill)
        radius = radius_for(radius)
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

    def _paint_thumb(self, p: QPainter, t: Theme, rect: QRectF, entry: StartEntry, top_only: bool = False) -> None:
        path = QPainterPath()
        if top_only:
            # Rounded where the card is, square where the caption meets it.
            path.addRoundedRect(rect, radius_for(_CARD_RADIUS), radius_for(_CARD_RADIUS))
            path.addRect(rect.adjusted(0, rect.height() / 2, 0, 0))
            path.setFillRule(Qt.FillRule.WindingFill)
            path = path.simplified()
        else:
            path.addRoundedRect(rect, radius_for(8.0), radius_for(8.0))
        p.save()
        p.setClipPath(path)
        p.fillRect(rect, QColor(t.field))
        pixmap = self._thumbs.get(self._thumb_key(entry))
        if pixmap is not None:
            p.drawPixmap(rect.topLeft(), pixmap)
        p.restore()

    @staticmethod
    def _elided(p: QPainter, rect: QRectF, text: str) -> None:
        shown = p.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, int(rect.width()))
        p.drawText(rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shown)

    # ── Input ────────────────────────────────────────────────────────

    def _target_at(self, pos: QPointF) -> str:
        for rect, target in self._targets:
            if rect.contains(pos):
                return target
        return ""

    def _set_hover(self, target: str) -> None:
        if target == self._hover:
            return
        self._hover = target
        self.setCursor(Qt.CursorShape.PointingHandCursor if target else Qt.CursorShape.ArrowCursor)
        self.update()

    def _activate(self, target: str) -> None:
        kind, _, value = target.partition(":")
        if kind == "page":
            section_uid, _, page_uid = value.partition("|")
            self.page_requested.emit(section_uid, page_uid)
        elif kind == "action":
            self.action_requested.emit(value)
        elif kind == "notebook":
            rect = next(r for r, name in self._targets if name == "notebook")
            self.notebook_menu_requested.emit(self.mapToGlobal(rect.bottomLeft().toPoint() + QPoint(0, 6)))

    # Every event is taken here: anything let through lands on the canvas
    # underneath, which would start a stroke on a page that is not there.
    def mouseMoveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self._set_hover(self._target_at(a0.position()))
        a0.accept()

    def mousePressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        focused = QApplication.focusWidget()
        if focused is not None and self._today.isAncestorOf(focused):
            focused.clearFocus()  # commits the edit, as clicking away from a field does
        self._press = self._target_at(a0.position()) if a0.button() == Qt.MouseButton.LeftButton else ""
        a0.accept()

    def mouseReleaseEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        target = self._target_at(a0.position())
        pressed, self._press = self._press, ""
        a0.accept()
        if target and target == pressed:
            self._activate(target)

    def mouseDoubleClickEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()

    def wheelEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()
        if not self._max_scroll:
            return
        delta = a0.pixelDelta().y() or a0.angleDelta().y() / 120.0 * 60.0
        self._scroll_y = max(0.0, min(self._max_scroll, self._scroll_y - delta))
        self._place_today()
        self.update()

    def leaveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self._set_hover("")
        super().leaveEvent(a0)

    def event(self, e) -> bool:  # noqa: N802 (Qt override)
        etype = e.type()
        if etype in (QEvent.Type.TouchBegin, QEvent.Type.TouchUpdate, QEvent.Type.TouchEnd):
            points = e.points()
            if etype == QEvent.Type.TouchBegin:
                self._touch_start = points[0].position() if len(points) == 1 else None
            elif len(points) != 1:
                self._touch_start = None
            elif etype == QEvent.Type.TouchEnd and self._touch_start is not None:
                pos = points[0].position()
                start, self._touch_start = self._touch_start, None
                # A tap, not the start of a scroll that the page has no use for.
                if (pos - start).manhattanLength() < 12.0:
                    target = self._target_at(pos)
                    if target and target == self._target_at(start):
                        self._activate(target)
            e.accept()
            return True
        return super().event(e)


def _when(stamp: float) -> str:
    return format_when(stamp) if stamp else ""
