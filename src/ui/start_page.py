"""The Start page: what the canvas shows while no page is open.

A way back in rather than a page, in three columns on a wide window: the
recent pages as a stack of sheets on the left (the newest open on top, the
rest tucked under it with their names showing; hover one to pull it out),
the calendar in the middle, and on the right New page and Search, the to-do
list, this week's writing and how sync stands. Narrower windows fold the
columns into two, then one, and the page scrolls when it is taller than
the window.

It is a child of the canvas viewport, under the glass panels, not a page of
the centre stack beside the canvas — every panel is a viewport child, and a
sibling of the canvas would have hidden them all.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, QSizeF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QTransform,
)
from PySide6.QtWidgets import QApplication, QWidget

from ..core import motion
from ..core.glass_popup import radius_for
from ..core.page_dates import format_when
from ..core.theme import Theme
from ..core.week_stats import WeekStats
from .empty_state import EmptyStateView
from .start_ready import ReadyCard, ReadyItem
from .start_season import CARD_H as _SEASON_H
from .start_season import SeasonCard
from .start_today import TodayPanel, ink_on
from .start_touch import TOUCH_EVENTS, StartTouch


@dataclass(frozen=True)
class StartEntry:
    section_uid: str
    page_uid: str
    title: str
    section: str
    edited: float
    file: str
    stamp: tuple[int, int] | None = None  # the file's: the preview is of this version of it


@dataclass(frozen=True)
class StartAction:
    action_id: str
    label: str
    keys: str = ""
    detail: str = ""  # where it will happen: "in Notes"


@dataclass
class _Layout:
    notebook: QRectF
    schedule: QRectF
    todo: QRectF
    actions: list[QRectF] = field(default_factory=list)
    stack_label: QRectF | None = None
    stack: QRectF | None = None
    stats: QRectF | None = None
    sync: QRectF | None = None
    season: QRectF | None = None
    ready: QRectF | None = None


# Thumbnails are drawn this size, then scaled to the sheet's width.
THUMB = QSize(320, 168)
_MARGIN = 28.0
_GAP = 20.0
_CARD_RADIUS = 14.0
_MAX_W = 1440.0
_LEFT_W = 300.0
_SIDE_W = 330.0
# Window widths from which the page has three columns, and two.
_THREE_FROM = 1180.0
_TWO_FROM = 820.0
_TILE_H = 84.0
_SYNC_H = 28.0
_NAME_H = 34.0
# A sheet's name strip, which is also how much of a tucked-in sheet shows.
_STRIP = 60.0
# A hovered card rises this far, over a soft shadow.
_LIFT_PX = 2.0
_SHEET_LIFT_PX = 9.0
# A sheet sliding out of the stack opens a gap this much taller than its page,
# so it floats clear of the sheet above.
_GAP_EXTRA = _SHEET_LIFT_PX + 6.0
# Near the stack's top and bottom edges the sheets tilt away and fade.
_EDGE_FALLOFF = 80.0
_INPUT = (QEvent.Type.Wheel, QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress,
          QEvent.Type.TouchBegin, QEvent.Type.TouchUpdate)
_THUMB_IDLE_MS = 700  # how long the page must be left alone before more thumbnails
_THUMB_HOVER_MS = 120
_SHEET_MARGIN = 12.0  # room round a cached sheet for its shadow


def _over(base: QColor, top: QColor) -> QColor:
    """*top* laid over *base*: the opaque colour a translucent fill shows as."""
    a = top.alphaF()
    return QColor.fromRgbF(
        top.redF() * a + base.redF() * (1 - a),
        top.greenF() * a + base.greenF() * (1 - a),
        top.blueF() * a + base.blueF() * (1 - a),
    )


class StartPage(EmptyStateView):
    page_requested = Signal(str, str)
    action_requested = Signal(str)
    notebook_menu_requested = Signal(QPoint)
    ready_started = Signal(str)  # a template rule, from the Ready to start card
    ready_skipped = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents, True)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._theme: Theme | None = None
        self._notebook = ""
        self._entries: list[StartEntry] = []
        self._actions: list[StartAction] = []
        self._stats: WeekStats | None = None
        self._sync: str | None = None
        self._targets: list[tuple[QRectF, str]] = []
        self._sheet_rects: dict[str, QRectF] = {}
        self._hover = ""
        self._press = ""
        self._press_at = QPointF()
        self._thumbs: dict[tuple, QPixmap | None] = {}
        self._sheet_cache: dict[tuple, QPixmap] = {}
        self._body_cache: dict[tuple, QPixmap] = {}
        self._thumb_queue: list[StartEntry] = []
        self._thumb_timer = QTimer(self)
        self._thumb_timer.setSingleShot(True)
        self._thumb_timer.timeout.connect(self._render_next_thumb)
        self._render_thumb = None
        self._touch = StartTouch(self)
        self._scroll_y = 0.0
        self._scroll_goal = 0.0
        self._max_scroll = 0.0
        self._stack_y = 0.0
        self._stack_goal = 0.0
        self._max_stack = 0.0
        # How far each card is lifted (springing past 1 and back), and how fast it moves.
        self._lift: dict[str, float] = {}
        self._lift_v: dict[str, float] = {}
        self._glide = QTimer(self)
        self._glide.setTimerType(Qt.TimerType.PreciseTimer)
        self._glide.setInterval(16)
        # While the stack scrolls the hovered sheet stays the one that was:
        # re-hovering on every step would open and close sheets as they pass.
        self._rehover = QTimer(self)
        self._rehover.setSingleShot(True)
        self._rehover.setInterval(160)
        self._rehover.timeout.connect(self._hover_at_cursor)
        self._stack_rect: QRectF | None = None
        # Where the pointer was when it last scrolled the stack; see wheelEvent.
        self._scrolled_at: QPointF | None = None
        self._glide.timeout.connect(self._step_glide)
        self._today = TodayPanel(self, split=True)
        self._today.wanted_height_changed.connect(self._on_today_height)
        self._season: SeasonCard | None = None
        self._ready: ReadyCard | None = None

    # ── Content ──────────────────────────────────────────────────────

    def set_theme(self, theme: Theme) -> None:
        if self._theme is not None and self._theme.dark != theme.dark:
            self._thumbs.clear()
        self._theme = theme
        super().set_theme(theme)
        self._today.set_theme(theme)
        if self._season is not None:
            self._season.set_theme(theme, self._bg)
        if self._ready is not None:
            self._ready.set_theme(theme)
        self._queue_thumbs()

    def today_panel(self) -> TodayPanel:
        return self._today

    def refresh_agenda(self) -> None:
        self._today.refresh()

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
        # Until a new version's preview is drawn there is none; older ones go.
        current = {self._thumb_key(entry) for entry in entries}
        self._thumbs = {key: thumb for key, thumb in self._thumbs.items() if key in current}
        self._actions = actions
        self._render_thumb = render_thumb
        self._queue_thumbs()
        self._place_today()
        self.update()

    def set_season(self, year: int | None) -> None:
        """Offer Year in ink for *year* under the tiles, or take the card away."""
        if year is None:
            if self._season is not None:
                self._season.deleteLater()
                self._season = None
                self._place_today()
                self.update()
            return
        if self._season is None:
            self._season = SeasonCard(self)
            self._season.clicked.connect(lambda: self.action_requested.emit("year_in_ink"))
            if self._theme is not None:
                self._season.set_theme(self._theme, self._bg)
        if self._season.year != year:
            self._season.set_year(year)
            self._place_today()
            self.update()

    def set_ready(self, items: list[ReadyItem]) -> None:
        """Templates that have come due, waiting over the to-do list."""
        if items == (self._ready.items if self._ready is not None else []):
            return
        if self._ready is None:
            self._ready = ReadyCard(self)
            self._ready.start_requested.connect(self.ready_started)
            self._ready.skip_requested.connect(self.ready_skipped)
            if self._theme is not None:
                self._ready.set_theme(self._theme)
        self._ready.set_items(items)
        self._ready.setVisible(bool(items))
        self._place_today()
        self.update()

    def _ready_height(self) -> float:
        return self._ready.wanted_height() if self._ready is not None and self._ready.items else 0.0

    def set_stats(self, stats: WeekStats | None) -> None:
        self._stats = stats
        self.update()

    def set_sync(self, status: str | None) -> None:
        """The sync line's words, or None for a notebook that does not sync."""
        if status != self._sync:
            self._sync = status
            self._place_today()
            self.update()

    def _thumb_key(self, entry: StartEntry) -> tuple:
        dark = self._theme.dark if self._theme is not None else False
        return (entry.file, entry.stamp or entry.edited, dark)

    def forget_thumbs(self) -> None:
        """Draw every preview again: what a page shows came after the page."""
        self._thumbs.clear()
        self._queue_thumbs()

    def _queue_thumbs(self) -> None:
        # One page at a time (a big one takes a fifth of a second), so the page
        # is up at once and the thumbnails fill in after it. Only the top
        # sheet's shows at rest; the rest wait until the page is left alone,
        # since input waits behind each one.
        self._thumb_queue = [e for e in self._entries if self._thumb_key(e) not in self._thumbs]
        if self._thumb_queue and self.isVisible():
            top = self._entries[:1] == self._thumb_queue[:1]
            self._thumb_timer.start(0 if top else _THUMB_IDLE_MS)

    def _defer_thumbs(self) -> None:
        if self._thumb_queue:
            self._thumb_timer.start(_THUMB_IDLE_MS)

    def _thumb_first(self, target: str) -> None:
        """Render the hovered sheet's thumbnail next: it is sliding out. Once
        the pointer rests on it, so a sweep down the stack renders none."""
        entry = next((e for e in self._thumb_queue if self._sheet_target(e) == target), None)
        if entry is not None:
            self._thumb_queue.remove(entry)
            self._thumb_queue.insert(0, entry)
            self._thumb_timer.start(_THUMB_HOVER_MS)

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
        if self._thumb_queue:
            # Straight on while the page is left alone; after one that was
            # wanted at once, the page is likely in use.
            wanted = entry is self._entries[0] or self._sheet_target(entry) == self._hover
            self._thumb_timer.start(_THUMB_IDLE_MS if wanted else 0)

    def showEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().showEvent(a0)
        self._timer.stop()  # the logo is not on this page
        self._scroll_y = self._scroll_goal = 0.0
        self._stack_y = self._stack_goal = 0.0
        self._lift.clear()
        self._lift_v.clear()
        self._queue_thumbs()

    # ── Geometry ─────────────────────────────────────────────────────

    def resizeEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(a0)
        self._place_today()

    def _side_heights(self, width: float) -> tuple[float, float]:
        """The to-do card's height and the week card's at *width*."""
        return float(max(150, self._today.wanted_height())), self._stats_height(width)

    def _layout(self) -> _Layout:
        """Three columns (recent | calendar | the rest), two (calendar | the
        rest, the recent sheets at the foot of the rest), or one."""
        W, H = float(self.width()), float(self.height())
        top = 24.0 - self._scroll_y
        has_stack = bool(self._entries)
        if W >= _THREE_FROM:
            inner = min(W - 2 * _MARGIN, _MAX_W)
            left = (W - inner) / 2
            side_x = left + inner - _SIDE_W
            mid_x = left + _LEFT_W + _GAP
            todo_h, stats_h = self._side_heights(_SIDE_W)
            side_h = self._side_total(todo_h, stats_h)
            col_h = max(H - 48.0, 640.0, side_h)
            lay = _Layout(
                notebook=QRectF(left, top, _LEFT_W, _NAME_H),
                schedule=QRectF(mid_x, top, side_x - _GAP - mid_x, col_h),
                todo=QRectF(),
            )
            self._lay_side(lay, side_x, top, todo_h, stats_h)
            if has_stack:
                lay.stack_label = QRectF(left, top + _NAME_H + 8.0, _LEFT_W, 20.0)
                y = lay.stack_label.bottom() + 6.0
                lay.stack = QRectF(left - 10.0, y, _LEFT_W + 20.0, top + col_h - y)
            total = col_h
        elif W >= _TWO_FROM:
            inner = W - 2 * _MARGIN
            left = _MARGIN
            side_x = left + inner - _SIDE_W
            todo_h, stats_h = self._side_heights(_SIDE_W)
            body = top + _NAME_H + 14.0
            lay = _Layout(
                notebook=QRectF(left, top, inner, _NAME_H),
                schedule=QRectF(),
                todo=QRectF(),
            )
            y = self._lay_side(lay, side_x, body, todo_h, stats_h)
            if has_stack:
                lay.stack_label = QRectF(side_x, y + 10.0, _SIDE_W, 20.0)
                lay.stack = QRectF(side_x - 10.0, lay.stack_label.bottom() + 6.0, _SIDE_W + 20.0, 440.0)
                y = lay.stack.bottom()
            sched_h = max(H - 48.0 - _NAME_H - 14.0, 600.0, y - body)
            lay.schedule = QRectF(left, body, side_x - _GAP - left, sched_h)
            total = max(y, body + sched_h) - top
        else:
            inner = min(W - 2 * 20.0, 640.0)
            left = (W - inner) / 2
            todo_h, stats_h = self._side_heights(inner)
            lay = _Layout(notebook=QRectF(left, top, inner, _NAME_H), schedule=QRectF(), todo=QRectF())
            y = top + _NAME_H + 14.0
            n = max(1, len(self._actions))
            w = (inner - (n - 1) * 10.0) / n
            lay.actions = [QRectF(left + i * (w + 10.0), y, w, _TILE_H) for i in range(len(self._actions))]
            y += _TILE_H + 16.0
            if self._season is not None:
                lay.season = QRectF(left, y, inner, _SEASON_H)
                y += _SEASON_H + 16.0
            if ready_h := self._ready_height():
                lay.ready = QRectF(left, y, inner, ready_h)
                y += ready_h + 16.0
            lay.schedule = QRectF(left, y, inner, 560.0)
            y += 560.0 + 16.0
            lay.todo = QRectF(left, y, inner, todo_h)
            y += todo_h + 16.0
            if has_stack:
                lay.stack_label = QRectF(left, y, inner, 20.0)
                lay.stack = QRectF(left - 10.0, y + 26.0, inner + 20.0, 420.0)
                y = lay.stack.bottom() + 12.0
            lay.stats = QRectF(left, y, inner, stats_h)
            y += stats_h + 12.0
            if self._sync is not None:
                lay.sync = QRectF(left, y, inner, _SYNC_H)
                y += _SYNC_H
            total = y - top

        # Too tall for the window: it scrolls rather than squeezing the cards.
        self._max_scroll = max(0.0, total + 48.0 - H)
        self._scroll_y = min(self._scroll_y, self._max_scroll)
        self._scroll_goal = min(self._scroll_goal, self._max_scroll)
        return lay

    def _side_total(self, todo_h: float, stats_h: float) -> float:
        total = (_TILE_H + 16.0 if self._actions else 0.0) + todo_h + 16.0 + stats_h
        total += _SEASON_H + 16.0 if self._season is not None else 0.0
        total += self._ready_height() + 16.0 if self._ready_height() else 0.0
        return total + (12.0 + _SYNC_H if self._sync is not None else 0.0)

    def _lay_side(self, lay: _Layout, x: float, y: float, todo_h: float, stats_h: float) -> float:
        """New page and Search, the to-do list, the week and sync, down from *y*."""
        if self._actions:
            n = len(self._actions)
            w = (_SIDE_W - (n - 1) * 10.0) / n
            lay.actions = [QRectF(x + i * (w + 10.0), y, w, _TILE_H) for i in range(n)]
            y += _TILE_H + 16.0
        if self._season is not None:
            lay.season = QRectF(x, y, _SIDE_W, _SEASON_H)
            y += _SEASON_H + 16.0
        if ready_h := self._ready_height():
            lay.ready = QRectF(x, y, _SIDE_W, ready_h)
            y += ready_h + 16.0
        lay.todo = QRectF(x, y, _SIDE_W, todo_h)
        y += todo_h + 16.0
        lay.stats = QRectF(x, y, _SIDE_W, stats_h)
        y += stats_h
        if self._sync is not None:
            lay.sync = QRectF(x, y + 12.0, _SIDE_W, _SYNC_H)
            y += 12.0 + _SYNC_H
        return y

    def _logo_rect(self) -> QRectF:
        return QRectF()  # no logo here: its timer has nothing to repaint

    def _on_today_height(self) -> None:
        self._place_today()
        self.update()  # the cards behind it are painted here

    def _place_today(self) -> None:
        lay = self._layout()
        self._today.setGeometry(lay.todo.toRect())
        self._today.schedule.setGeometry(lay.schedule.toRect())
        self._today.show()
        self._today.schedule.show()
        if self._season is not None and lay.season is not None:
            self._season.setGeometry(lay.season.toRect())
            self._season.show()
        if self._ready is not None and lay.ready is not None:
            self._ready.setGeometry(lay.ready.toRect())
            self._ready.show()

    # ── Painting ─────────────────────────────────────────────────────

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        painter = QPainter(self)
        exposed = a0.rect() if a0 is not None else self.rect()
        painter.fillRect(exposed, self._bg)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self._theme is not None:
            stack = self._stack_rect
            if stack is not None and stack.toAlignedRect().contains(exposed):
                # A frame of the stack alone (hover, its own scroll): the rest of
                # the page is most of the cost and has not changed.
                self._targets = [(rect, name) for rect, name in self._targets if not name.startswith("page:")]
                self._sheet_rects = {}
                self._paint_stack(painter, self._theme, stack)
            else:
                self._paint_content(painter, self._theme)
        painter.end()

    def _font(self, px: float, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
        font = QFont(self.font())
        font.setPixelSize(round(px))
        font.setWeight(weight)
        return font

    def _paint_content(self, p: QPainter, t: Theme) -> None:
        self._targets = []
        self._sheet_rects = {}
        self._stack_rect = None
        lay = self._layout()

        # The notebook's name is its switcher, as in the sidebar.
        name_font = self._font(19, QFont.Weight.DemiBold)
        name = f"{self._notebook or 'Notebook'}  ▾"
        name_w = min(lay.notebook.width(), QFontMetricsF(name_font).horizontalAdvance(name) + 20.0)
        name_rect = QRectF(lay.notebook.left() - 10.0, lay.notebook.top(), name_w, 32.0)
        if self._hover == "notebook":
            self._fill(p, name_rect, t.hover_fill, 8.0)
        p.setFont(name_font)
        p.setPen(QColor(t.text))
        self._elided(p, name_rect.adjusted(10.0, 0, -4.0, 0), name)
        self._targets.append((name_rect, "notebook"))

        self._fill(p, lay.schedule, t.row_fill, _CARD_RADIUS + 4.0, edge=t.chip_edge)
        self._fill(p, lay.todo, t.row_fill, _CARD_RADIUS + 4.0, edge=t.chip_edge)
        for action, rect in zip(self._actions, lay.actions):
            self._paint_tile(p, t, action, rect, primary=action is self._actions[0])
        if lay.stats is not None:
            self._paint_stats(p, t, lay.stats)
        if lay.sync is not None:
            self._paint_sync(p, t, lay.sync)
        if lay.stack is not None and lay.stack_label is not None:
            p.setFont(self._font(15, QFont.Weight.DemiBold))
            p.setPen(QColor(t.text))
            p.drawText(lay.stack_label, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Recent")
            self._paint_stack(p, t, lay.stack)

    # ── The sheet stack ──────────────────────────────────────────────

    def _stack_geometry(self, area: QRectF) -> tuple[float, float, float]:
        """(sheet width, sheet height, the stack's full height) in *area*."""
        width = area.width() - 20.0
        height = round(width * THUMB.height() / THUMB.width()) + _STRIP
        full = 14.0 + (len(self._entries) - 1) * _STRIP + height + 48.0
        return width, height, full

    def _sheet_tops(self, area: QRectF, height: float) -> list[float]:
        """Each sheet's top. A tucked sheet sits a strip below the one before;
        one sliding out opens a gap above its strip for its page, so it covers
        none of the others. The gap pushes the sheets below it down, and
        further down the stack, where they would go past its foot, more and
        more the ones above it up."""
        page = height - _STRIP + _GAP_EXTRA
        base = [area.top() + 14.0 - self._stack_y + i * _STRIP for i in range(len(self._entries))]
        rooms = [area.bottom() - 48.0 - (y + height) for y in base]
        # From all of the gap at the stack's top to what fits at its foot, the
        # same step per sheet. Changing by a whole strip from one sheet to the
        # next, it moved the one the pointer had just reached out from under it.
        most = min(rooms[min(1, len(rooms) - 1)], area.height() - 48.0 - _STRIP) if rooms else 0.0
        least = max(0.0, rooms[-1]) if rooms else 0.0
        fits = min(page, least)
        down = [0.0] * len(base)
        up = [0.0] * len(base)
        for i, entry in enumerate(self._entries[1:], start=1):
            reveal = max(0.0, min(1.0, self._lift.get(self._sheet_target(entry), 0.0)))
            if reveal:
                share = (rooms[i] - least) / (most - least) if most > least else 1.0
                share = max(0.0, min(1.0, share))
                room = min(fits + (page - fits) * share, max(0.0, rooms[i]))
                down[i] = min(page, room) * reveal
                up[i] = page * reveal - down[i]
        tops, pushed_down, pushed_up = [], 0.0, sum(up)
        for i, y in enumerate(base):
            pushed_down += down[i]
            pushed_up -= up[i]
            tops.append(float(round(y + pushed_down - pushed_up)))
        return tops

    @staticmethod
    def _sheet_target(entry: StartEntry) -> str:
        return f"page:{entry.section_uid}|{entry.page_uid}"

    def _paint_stack(self, p: QPainter, t: Theme, area: QRectF) -> None:
        """The recent pages as sheets: the newest on top and whole, each
        older one tucked under the one before with its name strip showing.
        A hovered sheet slides out of the stack, which parts to make room."""
        self._stack_rect = QRectF(area)
        width, height, full = self._stack_geometry(area)
        self._max_stack = max(0.0, full - area.height())
        self._stack_y = min(self._stack_y, self._max_stack)
        self._stack_goal = min(self._stack_goal, self._max_stack)
        page = height - _STRIP + _GAP_EXTRA
        sheets = []
        for i, (entry, top) in enumerate(zip(self._entries, self._sheet_tops(area, height))):
            rect = QRectF(area.left() + 10.0, top, width, height)
            target = self._sheet_target(entry)
            # What shows of it: the whole of the first, the strip of the rest and what has slid out.
            out = page * max(0.0, min(1.0, self._lift.get(target, 0.0)))
            shown = rect if i == 0 else QRectF(rect.left(), rect.bottom() - _STRIP - out, width, _STRIP + out)
            visible = shown.intersected(area)
            if visible.height() > 4.0:
                self._targets.append((visible, target))
            sheets.append((i, entry, rect, target))
        p.save()
        p.setClipRect(area)
        lifted = []
        for i, entry, rect, target in reversed(sheets):
            if rect.bottom() < area.top() - 40.0 or rect.top() > area.bottom() + 40.0:
                continue
            if self._lift.get(target, 0.0) > 0.0:
                lifted.append((i, entry, rect, target))
                continue
            self._paint_sheet(p, t, area, i, entry, rect, target, 0.0)
        # The ones in motion over the rest, the most lifted last.
        for i, entry, rect, target in sorted(lifted, key=lambda s: self._lift.get(s[3], 0.0)):
            self._paint_sheet(p, t, area, i, entry, rect, target, self._lift[target])
        p.restore()
        # Fade into the page at the top and bottom, where the sheets scroll away.
        for edge, depth, at_top in ((area.top(), 14.0, True), (area.bottom(), 44.0, False)):
            band = QRectF(area.left(), edge if at_top else edge - depth, area.width(), depth)
            ramp = QLinearGradient(band.topLeft(), band.bottomLeft())
            clear = QColor(self._bg)
            clear.setAlpha(0)
            ramp.setColorAt(0.0, QColor(self._bg) if at_top else clear)
            ramp.setColorAt(1.0, clear if at_top else QColor(self._bg))
            if at_top and self._stack_y <= 0.5:
                continue
            p.fillRect(band, ramp)

    def _paint_sheet(self, p: QPainter, t: Theme, area: QRectF, index: int, entry: StartEntry,
                     rect: QRectF, target: str, lift: float) -> None:
        reveal = max(0.0, min(1.0, lift))
        p.save()
        if index > 0 and reveal < 1.0:
            # Sliding out of the stack: only what has come out from under the sheet above.
            out = (rect.height() - _STRIP) * reveal
            p.setClipRect(QRectF(rect.left() - 20.0, rect.bottom() - _STRIP - out - 12.0 * reveal,
                                 rect.width() + 40.0, _STRIP + out + 40.0).intersected(area))
        # Near the stack's edges the sheet tilts back and fades, like pages in a
        # flip book; one sliding out straightens up.
        strip_mid = rect.bottom() - _STRIP / 2
        to_edge = min(strip_mid - area.top(), area.bottom() - strip_mid)
        falloff = max(0.0, min(1.0, 1.0 - to_edge / _EDGE_FALLOFF)) if self._max_stack > 0 else 0.0
        falloff *= 1.0 - reveal
        centre = rect.center()
        transform = QTransform()
        transform.translate(centre.x(), centre.y() - _SHEET_LIFT_PX * lift)
        if falloff > 0.0:
            towards = -1.0 if strip_mid - area.top() < area.bottom() - strip_mid else 1.0
            transform.rotate(22.0 * falloff * towards, Qt.Axis.XAxis)
        scale = (1.0 - 0.06 * falloff) * (1.0 + 0.018 * lift)
        transform.scale(scale, scale)
        transform.translate(-centre.x(), -centre.y())
        p.setTransform(transform, True)
        p.setOpacity(1.0 - 0.55 * falloff)
        if lift == 0.0:
            # At rest a sheet looks the same at every scroll offset: drawn
            # once, then only moved. Painting each one afresh per frame made
            # the scroll miss frames.
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, falloff > 0.0)
            top, pixmap = self._sheet_pixmap(t, index, entry, rect, target)
            p.drawPixmap(rect.topLeft() + QPointF(-_SHEET_MARGIN, top - _SHEET_MARGIN), pixmap)
        else:
            self._draw_sheet(p, t, index, entry, rect, target, lift)
        p.restore()
        mapped = transform.mapRect(rect)
        self._sheet_rects[target] = mapped.intersected(area)

    def _sheet_pixmap(
        self, t: Theme, index: int, entry: StartEntry, rect: QRectF, target: str
    ) -> tuple[float, QPixmap]:
        """The sheet drawn at rest, and how far down the sheet the image starts.

        A tucked sheet is clipped to its strip, so only the strip is kept.
        """
        top = 0.0 if index == 0 else rect.height() - _STRIP - 4.0
        dpr = self.devicePixelRatioF()
        thumb = None if index > 0 else self._thumbs.get(self._thumb_key(entry))
        key = (target, entry, index == 0, target == self._hover, rect.width(), rect.height(),
               dpr, t.dark, t.accent, self._bg.rgba(), None if thumb is None else thumb.cacheKey())
        pixmap = self._sheet_cache.get(key)
        if pixmap is None:
            size = rect.size() + QSizeF(2 * _SHEET_MARGIN, 2 * _SHEET_MARGIN - top)
            pixmap = QPixmap((size * dpr).toSize())
            pixmap.setDevicePixelRatio(dpr)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.translate(0.0, -top)
            local = QRectF(QPointF(_SHEET_MARGIN, _SHEET_MARGIN), rect.size())
            self._draw_sheet(painter, t, index, entry, local, target, 0.0)
            painter.end()
            # Stale ones (a hover that moved on, an older theme) go with the next miss.
            self._sheet_cache = {k: v for k, v in self._sheet_cache.items() if k[0] != target}
            self._sheet_cache[key] = pixmap
        return top, pixmap

    def _draw_sheet(self, p: QPainter, t: Theme, index: int, entry: StartEntry,
                    rect: QRectF, target: str, lift: float) -> None:
        """The sheet itself, its shadow and its name strip, in *rect*."""
        radius = radius_for(_CARD_RADIUS)
        # Shadow: a soft one for every sheet, a deeper one as it is lifted.
        p.setPen(Qt.PenStyle.NoPen)
        depth = 0.35 + max(0.0, lift)
        strength = 34 if t.dark else 18
        for ring in range(3):
            spread = 1.0 + ring * 2.5
            p.setBrush(QColor(0, 0, 0, round(strength * depth / (ring + 1))))
            p.drawRoundedRect(rect.adjusted(-spread, -spread + 4.0 * depth, spread, spread + 4.0 * depth),
                              radius + spread, radius + spread)
        if lift > 0.0:
            # In motion: the card and its picture come from a cache, as at rest.
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            p.drawPixmap(rect.topLeft() - QPointF(1.0, 1.0), self._body_pixmap(t, entry, rect, target))
        else:
            self._draw_body(p, t, index, entry, rect, target)

        strip = QRectF(rect.left() + 16.0, rect.bottom() - _STRIP, rect.width() - 32.0, _STRIP)
        arrow = max(0.0, min(1.0, lift * 1.4 if index else lift))
        text_w = strip.width() - 40.0 * arrow
        if index == 0:
            p.setFont(self._font(11, QFont.Weight.DemiBold))
            p.setPen(QColor(t.accent))
            p.drawText(QRectF(strip.left(), strip.top() + 7.0, text_w, 14.0), Qt.AlignmentFlag.AlignVCenter, "CONTINUE")
            title_y, meta_y = strip.top() + 21.0, strip.top() + 39.0
        else:
            title_y, meta_y = strip.top() + 11.0, strip.top() + 31.0
        p.setFont(self._font(14.5, QFont.Weight.DemiBold))
        p.setPen(QColor(t.text))
        self._elided(p, QRectF(strip.left(), title_y, text_w, 19.0), entry.title)
        p.setFont(self._font(12))
        p.setPen(QColor(t.muted))
        self._elided(p, QRectF(strip.left(), meta_y, text_w, 16.0), f"{entry.section} · {_when(entry.edited)}")
        if arrow > 0.0:
            # A round "open" button slides in from the left as the sheet comes out.
            p.setOpacity(p.opacity() * arrow)
            accent = QColor(t.accent)
            c = QPointF(strip.right() - 14.0 - 6.0 * (1.0 - arrow), strip.center().y())
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(accent)
            p.drawEllipse(c, 14.0, 14.0)
            pen = QPen(ink_on(t, accent), 1.8)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.drawLine(QPointF(c.x() - 5.0, c.y()), QPointF(c.x() + 5.0, c.y()))
            p.drawPolyline([QPointF(c.x() + 1.0, c.y() - 4.0), QPointF(c.x() + 5.0, c.y()), QPointF(c.x() + 1.0, c.y() + 4.0)])

    def _body_pixmap(self, t: Theme, entry: StartEntry, rect: QRectF, target: str) -> QPixmap:
        """The card and picture of a sheet out of the stack, a pixel spare round it."""
        dpr = self.devicePixelRatioF()
        thumb = self._thumbs.get(self._thumb_key(entry))
        key = (target, entry, target == self._hover, rect.width(), rect.height(),
               dpr, t.dark, t.accent, self._bg.rgba(), None if thumb is None else thumb.cacheKey())
        pixmap = self._body_cache.get(key)
        if pixmap is None:
            pixmap = QPixmap(((rect.size() + QSizeF(2.0, 2.0)) * dpr).toSize())
            pixmap.setDevicePixelRatio(dpr)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            self._draw_body(painter, t, 0, entry, QRectF(QPointF(1.0, 1.0), rect.size()), target)
            painter.end()
            self._body_cache = {k: v for k, v in self._body_cache.items() if k[0] != target}
            self._body_cache[key] = pixmap
        return pixmap

    def _draw_body(self, p: QPainter, t: Theme, index: int, entry: StartEntry, rect: QRectF, target: str) -> None:
        """The card and its page picture: a sheet without its shadow and name."""
        radius = radius_for(_CARD_RADIUS)
        bg = QColor(self._bg)
        card = _over(bg, t.chip_fill)
        paper = _over(card, QColor(t.field))
        hovered = target == self._hover
        p.setPen(QPen(t.hover_edge if hovered else t.chip_edge, 1.0))
        p.setBrush(card)
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

        thumb = QRectF(rect.left() + 1.0, rect.top() + 1.0, rect.width() - 2.0, rect.height() - _STRIP - 1.0)
        clip = QPainterPath()
        clip.addRoundedRect(thumb, radius - 1.0, radius - 1.0)
        clip.addRect(thumb.adjusted(0, thumb.height() / 2, 0, 0))
        clip.setFillRule(Qt.FillRule.WindingFill)
        p.save()
        p.setClipPath(clip.simplified(), Qt.ClipOperation.IntersectClip)
        # A tucked sheet is all card above its strip: the sheet over it shrinks
        # as it tilts at the stack's edges, and its paper would show round it.
        tucked = index > 0
        p.fillRect(thumb, card if tucked else paper)
        pixmap = None if tucked else self._thumbs.get(self._thumb_key(entry))
        if pixmap is not None:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            source = QRectF(pixmap.rect())
            dpr = pixmap.devicePixelRatio()
            source.setHeight(min(source.height(), thumb.height() * dpr * source.width() / max(1.0, thumb.width() * dpr)))
            p.drawPixmap(QRectF(thumb.left(), thumb.top(), thumb.width(), thumb.width() * source.height() / source.width()),
                         pixmap, source)
        p.restore()
        p.setPen(QPen(t.chip_edge, 1.0))
        p.drawLine(QPointF(rect.left() + 1.0, thumb.bottom()), QPointF(rect.right() - 1.0, thumb.bottom()))

    # ── The right-hand column ────────────────────────────────────────

    def _paint_tile(self, p: QPainter, t: Theme, action: StartAction, rect: QRectF, *, primary: bool) -> None:
        """An action as a tile: its mark, its name, and where it goes and its keys."""
        accent = QColor(t.accent)
        ink = ink_on(t, accent) if primary else QColor(t.text)
        fill = accent if primary else None
        if primary:
            # Before the tile, which it lies on: the first target under a press wins.
            self._targets.append((self._templates_pill(rect), "action:templates"))
        with self._card(p, t, rect, f"action:{action.action_id}", fill=fill):
            if primary:
                self._paint_templates_pill(p, self._templates_pill(rect), ink)
            mark = QRectF(rect.left() + 16.0, rect.top() + 16.0, 20.0, 20.0)
            pen = QPen(ink if primary else accent, 2.0)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            c = mark.center()
            if action.action_id == "new_page":
                p.drawLine(QPointF(c.x() - 7, c.y()), QPointF(c.x() + 7, c.y()))
                p.drawLine(QPointF(c.x(), c.y() - 7), QPointF(c.x(), c.y() + 7))
            else:
                p.drawEllipse(QPointF(c.x() - 1.5, c.y() - 1.5), 6.0, 6.0)
                p.drawLine(QPointF(c.x() + 3.0, c.y() + 3.0), QPointF(c.x() + 7.5, c.y() + 7.5))
            p.setFont(self._font(14, QFont.Weight.DemiBold))
            p.setPen(ink)
            label = QRectF(rect.left() + 16.0, rect.bottom() - 40.0, rect.width() - 28.0, 18.0)
            self._elided(p, label, action.label)
            p.setFont(self._font(11.5))
            under = "  ·  ".join(part for part in (action.detail, action.keys) if part)
            if action.detail and p.fontMetrics().horizontalAdvance(under) > label.width():
                under = action.detail  # where it goes matters more than the keys
            if under:
                faint = QColor(ink if primary else t.faint)
                if primary:
                    faint.setAlphaF(0.8)
                p.setPen(faint)
                self._elided(p, label.translated(0, 18.0), under)

    def _templates_pill(self, tile: QRectF) -> QRectF:
        width = QFontMetricsF(self._font(11.5)).horizontalAdvance("Templates") + 32.0
        return QRectF(tile.right() - 10.0 - width, tile.top() + 10.0, width, 26.0)

    def _paint_templates_pill(self, p: QPainter, rect: QRectF, ink: QColor) -> None:
        """Beside New page: start it from a template instead."""
        wash = QColor(ink)
        wash.setAlphaF(0.30 if self._hover == "action:templates" else 0.16)
        self._fill(p, rect, wash, 9.0)
        p.setFont(self._font(11.5))
        p.setPen(ink)
        p.drawText(rect.adjusted(10.0, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, "Templates")
        pen = QPen(ink, 1.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        tip = QPointF(rect.right() - 12.0, rect.center().y() + 2.0)
        p.drawPolyline([tip + QPointF(-3.5, -3.5), tip, tip + QPointF(3.5, -3.5)])

    def _stats_height(self, width: float) -> float:
        rows = 0
        if self._stats is not None and self._stats.sections:
            rows = 1 if len(self._stats.sections[:4]) <= 2 or width > 360 else 2
        return 222.0 + (28.0 + rows * 20.0 if rows else 0.0)

    def _paint_stats(self, p: QPainter, t: Theme, rect: QRectF) -> None:
        """This week: pages written in, strokes against last week, a bar a
        day, and the sections most written in."""
        self._fill(p, rect, t.row_fill, _CARD_RADIUS + 4.0, edge=t.chip_edge)
        stats = self._stats
        inner = rect.adjusted(18.0, 16.0, -18.0, -16.0)
        today = date.today()
        monday = today - timedelta(days=today.weekday())
        p.setFont(self._font(15, QFont.Weight.DemiBold))
        p.setPen(QColor(t.text))
        p.drawText(QRectF(inner.left(), inner.top(), inner.width(), 20.0), Qt.AlignmentFlag.AlignVCenter, "This week")
        p.setFont(self._font(12))
        p.setPen(QColor(t.muted))
        sunday = monday + timedelta(days=6)
        p.drawText(QRectF(inner.left(), inner.top(), inner.width(), 20.0),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                   f"Mon {monday.day} – Sun {sunday.day}")

        y = inner.top() + 32.0
        numbers = [
            (str(stats.pages) if stats else "–", "page written in" if stats and stats.pages == 1 else "pages written in"),
            (f"{stats.total:,}" if stats else "–", "stroke" if stats and stats.total == 1 else "strokes"),
        ]
        x = inner.left()
        for value, words in numbers:
            p.setFont(self._font(24, QFont.Weight.DemiBold))
            p.setPen(QColor(t.text))
            value_w = QFontMetricsF(p.font()).horizontalAdvance(value)
            p.drawText(QRectF(x, y, value_w + 4.0, 28.0), Qt.AlignmentFlag.AlignVCenter, value)
            p.setFont(self._font(12))
            p.setPen(QColor(t.muted))
            words_w = QFontMetricsF(p.font()).horizontalAdvance(words)
            p.drawText(QRectF(x, y + 28.0, words_w + 4.0, 16.0), Qt.AlignmentFlag.AlignVCenter, words)
            x += max(value_w, words_w) + 22.0
        if stats is not None and stats.last_week_so_far:
            change = stats.total - stats.last_week_so_far
            badge_text = f"{'+' if change >= 0 else '−'}{abs(change):,} on last week"
            p.setFont(self._font(11.5, QFont.Weight.DemiBold))
            badge_w = QFontMetricsF(p.font()).horizontalAdvance(badge_text) + 18.0
            if x + badge_w <= inner.right() + 1.0:
                badge = QRectF(inner.right() - badge_w, y + 2.0, badge_w, 22.0)
                tint = QColor(t.accent)
                tint.setAlpha(36)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(tint)
                p.drawRoundedRect(badge, 11.0, 11.0)
                p.setPen(QColor(t.accent))
                p.drawText(badge, Qt.AlignmentFlag.AlignCenter, badge_text)

        # A bar a day: today in the accent, the days to come only outlined.
        y += 58.0
        bars_h = 50.0
        counts = stats.strokes if stats else (0,) * 7
        peak = max(max(counts), 1)
        gap = 8.0
        bar_w = (inner.width() - 6 * gap) / 7
        accent = QColor(t.accent)
        for i, count in enumerate(counts):
            day = monday + timedelta(days=i)
            bx = inner.left() + i * (bar_w + gap)
            if day > today:
                box = QRectF(bx, y, bar_w, bars_h)
                pen = QPen(QColor(t.border), 1.2, Qt.PenStyle.DashLine)
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(box.adjusted(0.6, 0.6, -0.6, -0.6), 5.0, 5.0)
            else:
                h = max(4.0, bars_h * count / peak)
                fill = QColor(accent)
                if day != today:
                    fill.setAlpha(110)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(fill)
                p.drawRoundedRect(QRectF(bx, y + bars_h - h, bar_w, h), 5.0, 5.0)
            p.setFont(self._font(11, QFont.Weight.Bold if day == today else QFont.Weight.Medium))
            p.setPen(QColor(t.accent if day == today else t.muted))
            p.drawText(QRectF(bx - 4.0, y + bars_h + 4.0, bar_w + 8.0, 14.0), Qt.AlignmentFlag.AlignCenter, f"{day:%a}"[0])

        sections = list(stats.sections[:4]) if stats else []
        if not sections:
            return
        y += bars_h + 30.0
        p.setFont(self._font(12))
        p.setPen(QColor(t.muted))
        p.drawText(QRectF(inner.left(), y, inner.width(), 16.0), Qt.AlignmentFlag.AlignVCenter, "Mostly in")
        y += 22.0
        total = sum(n for _name, n in sections)
        shades = (255, 175, 115, 70)
        x = inner.left()
        p.setPen(Qt.PenStyle.NoPen)
        for (name, n), alpha in zip(sections, shades):
            w = (inner.width() - 2.0 * (len(sections) - 1)) * n / total
            colour = QColor(accent)
            colour.setAlpha(alpha)
            p.setBrush(colour)
            p.drawRoundedRect(QRectF(x, y, max(3.0, w), 8.0), 3.0, 3.0)
            x += w + 2.0
        y += 16.0
        x = inner.left()
        p.setFont(self._font(12.5))
        metrics = QFontMetricsF(p.font())
        for (name, n), alpha in zip(sections, shades):
            words = f"{name}  {n}"
            w = 14.0 + metrics.horizontalAdvance(words) + 14.0
            if x > inner.left() and x + w > inner.right() + 14.0:
                x = inner.left()
                y += 20.0
            colour = QColor(accent)
            colour.setAlpha(alpha)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(colour)
            p.drawRoundedRect(QRectF(x, y + 5.0, 8.0, 8.0), 2.0, 2.0)
            p.setPen(QColor(t.text))
            name_w = metrics.horizontalAdvance(name)
            p.drawText(QRectF(x + 14.0, y, name_w + 2.0, 18.0), Qt.AlignmentFlag.AlignVCenter, name)
            p.setPen(QColor(t.muted))
            p.drawText(QRectF(x + 14.0 + name_w + 5.0, y, 40.0, 18.0), Qt.AlignmentFlag.AlignVCenter, str(n))
            x += w

    def _paint_sync(self, p: QPainter, t: Theme, rect: QRectF) -> None:
        link = "Sync now"
        p.setFont(self._font(12.5, QFont.Weight.DemiBold))
        link_w = QFontMetricsF(p.font()).horizontalAdvance(link) + 14.0
        link_rect = QRectF(rect.right() - link_w, rect.top(), link_w, rect.height())
        if self._hover == "sync":
            self._fill(p, link_rect, t.hover_fill, 8.0)
        p.setPen(QColor(t.accent))
        p.drawText(link_rect, Qt.AlignmentFlag.AlignCenter, link)
        self._targets.append((link_rect, "sync"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(t.faint))
        p.drawEllipse(QPointF(rect.left() + 10.0, rect.center().y()), 3.5, 3.5)
        p.setFont(self._font(12.5))
        p.setPen(QColor(t.muted))
        self._elided(p, QRectF(rect.left() + 22.0, rect.top(), link_rect.left() - rect.left() - 28.0, rect.height()), self._sync or "")

    @contextmanager
    def _card(self, p: QPainter, t: Theme, rect: QRectF, target: str, radius: float = _CARD_RADIUS,
              fill: QColor | None = None) -> Iterator[None]:
        """A card that can be clicked; what is painted inside rises with it on hover."""
        self._targets.append((rect, target))
        lift = self._lift.get(target, 0.0)
        p.save()
        if lift > 0.0:
            # A soft shadow: a few widening rings, fainter outwards.
            p.setPen(Qt.PenStyle.NoPen)
            strength = 30 if t.dark else 16
            for ring in range(3):
                spread = 1.0 + ring * 2.0
                p.setBrush(QColor(0, 0, 0, max(0, round(strength * lift / (ring + 1)))))
                r = radius_for(radius) + spread
                p.drawRoundedRect(rect.adjusted(-spread, -spread + 3.0 * lift, spread, spread + 3.0 * lift), r, r)
            p.translate(0.0, -_LIFT_PX * lift)
        # The lift says it is hovered; a wash only while motion is off.
        hovered = self._hover == target
        if fill is not None:
            shade = QColor(fill).lighter(108) if hovered and motion.factor() == 0 else QColor(fill)
            self._fill(p, rect, shade, radius)
        else:
            wash = t.hover_fill if hovered and motion.factor() == 0 else t.row_fill
            self._fill(p, rect, wash, radius, edge=t.hover_edge if hovered else t.chip_edge)
        try:
            yield
        finally:
            p.restore()

    @staticmethod
    def _fill(p: QPainter, rect: QRectF, fill: QColor, radius: float, edge: QColor | None = None) -> None:
        p.setPen(QPen(edge, 1.0) if edge is not None else Qt.PenStyle.NoPen)
        p.setBrush(fill)
        radius = radius_for(radius)
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

    @staticmethod
    def _elided(p: QPainter, rect: QRectF, text: str) -> None:
        shown = p.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, int(rect.width()))
        p.drawText(rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shown)

    # ── Input ────────────────────────────────────────────────────────

    def card_rect(self, section_uid: str, page_uid: str) -> QRectF | None:
        target = f"page:{section_uid}|{page_uid}"
        if target in self._sheet_rects:
            return QRectF(self._sheet_rects[target])
        return self.target_rect(target)

    def target_rect(self, target: str) -> QRectF | None:
        return next((QRectF(r) for r, name in self._targets if name == target), None)

    def _target_at(self, pos: QPointF) -> str:
        for rect, target in self._targets:
            if rect.contains(pos):
                return target
        return ""

    def _stack_area(self) -> QRectF | None:
        return self._layout().stack

    def _set_hover(self, target: str) -> None:
        if target == self._hover:
            return
        self._hover = target
        if target.startswith("page:"):
            self._thumb_first(target)
        self.setCursor(Qt.CursorShape.PointingHandCursor if target else Qt.CursorShape.ArrowCursor)
        self._glide.start()
        self.update()

    def _step_glide(self) -> None:
        """One frame of the hover lifts (a spring, a touch past and back) and
        of a wheel scroll easing to its goal."""
        speed = motion.factor()
        k = 1.0 if speed == 0 else min(1.0, 0.28 / speed)
        pull = 1.0 if speed == 0 else min(1.0, 0.16 / speed)
        moving = False
        whole = False  # whether more than the stack needs repainting
        for target in set(self._lift) | ({self._hover} - {""}):
            whole = whole or not target.startswith("page:")
            goal = 1.0 if target == self._hover else 0.0
            value = self._lift.get(target, 0.0)
            velocity = self._lift_v.get(target, 0.0)
            if speed == 0:
                value, velocity = goal, 0.0
            else:
                velocity = velocity * 0.7 + (goal - value) * pull
                value += velocity
            if abs(goal - value) < 0.004 and abs(velocity) < 0.004:
                value, velocity = goal, 0.0
            else:
                moving = True
            if value or velocity:
                self._lift[target] = value
                self._lift_v[target] = velocity
            else:
                self._lift.pop(target, None)
                self._lift_v.pop(target, None)
        if self._scroll_y != self._scroll_goal:
            self._scroll_y += (self._scroll_goal - self._scroll_y) * k
            if abs(self._scroll_goal - self._scroll_y) < 0.5:
                self._scroll_y = self._scroll_goal
            else:
                moving = True
            whole = True
            self._place_today()
        if self._stack_y != self._stack_goal:
            self._stack_y += (self._stack_goal - self._stack_y) * k
            if abs(self._stack_goal - self._stack_y) < 0.5:
                self._stack_y = self._stack_goal
            else:
                moving = True
        if not moving:
            self._glide.stop()
        if whole:
            self.update()
        else:
            self._update_stack()

    def scroll_by(self, dy: float) -> bool:
        """Move the page's content down by *dy* at once; False when it has no room to."""
        y = max(0.0, min(self._max_scroll, self._scroll_y - dy))
        moved = y != self._scroll_y
        self._scroll_y = self._scroll_goal = y
        if moved:
            self._place_today()
            self.update()
        return moved

    def scroll_stack_by(self, dy: float) -> bool:
        """The same for the Recent stack."""
        y = max(0.0, min(self._max_stack, self._stack_y - dy))
        moved = y != self._stack_y
        self._stack_y = self._stack_goal = y
        if moved:
            self._update_stack()
        return moved

    def _update_stack(self) -> None:
        # Only the stack: the calendar and to-do widgets under a whole-page
        # update would repaint on every frame of a scroll.
        if self._stack_rect is None:
            self.update()
        else:
            self.update(self._stack_rect.toAlignedRect())

    def _hover_at_cursor(self) -> None:
        if self._stack_y != self._stack_goal:
            self._rehover.start()
            return
        self._set_hover(self._target_at(QPointF(self.mapFromGlobal(self.cursor().pos()))))

    def _activate(self, target: str) -> None:
        kind, _, value = target.partition(":")
        if kind == "page":
            section_uid, _, page_uid = value.partition("|")
            self.page_requested.emit(section_uid, page_uid)
        elif kind == "action":
            self.action_requested.emit(value)
        elif kind == "sync":
            self.action_requested.emit("sync_now")
        elif kind == "notebook":
            rect = next(r for r, name in self._targets if name == "notebook")
            self.notebook_menu_requested.emit(self.mapToGlobal(rect.bottomLeft().toPoint() + QPoint(0, 6)))

    # Every event is taken here: anything let through lands on the canvas
    # underneath, which would start a stroke on a page that is not there.
    def mouseMoveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()
        if self._scrolled_at is not None:
            if (a0.position() - self._scrolled_at).manhattanLength() < 6.0:
                return
            self._scrolled_at = None
        if not self._rehover.isActive():
            self._set_hover(self._target_at(a0.position()))

    def mousePressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        focused = QApplication.focusWidget()
        if focused is not None and self._today.owns_focus():
            focused.clearFocus()  # commits the edit, as clicking away from a field does
        self._press = self._target_at(a0.position()) if a0.button() == Qt.MouseButton.LeftButton else ""
        self._press_at = a0.position()
        a0.accept()

    def mouseReleaseEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        pressed, self._press = self._press, ""
        a0.accept()
        # A sheet still sliding can leave a pointer that kept still.
        still = (a0.position() - self._press_at).manhattanLength() < 6.0
        if pressed and (still or self._target_at(a0.position()) == pressed):
            self._activate(pressed)

    def mouseDoubleClickEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()

    def wheelEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()
        self._touch.stop()
        stack = self._stack_area()
        on_stack = stack is not None and stack.contains(a0.position()) and self._max_stack > 0
        pixels = a0.pixelDelta().y()
        angle = a0.angleDelta().y()
        notches = angle / 120.0
        # A touchpad, or a wheel without notches, comes in small steps that
        # are already smooth: followed as they come, not eased after.
        fine = bool(pixels) or 0 < abs(angle) < 120
        if on_stack:
            # The stack scrolls as one piece: an open sheet folds away, and
            # none opens under the pointer until the pointer moves.
            self._set_hover("")
            self._scrolled_at = a0.position()
            if fine:
                step = pixels or notches * _STRIP * 1.5
                self.scroll_stack_by(step)
            else:
                self._stack_goal = max(0.0, min(self._max_stack, self._stack_goal - notches * _STRIP * 1.5))
                self._glide.start()
            return
        if not self._max_scroll:
            return
        if fine:
            pixels = pixels or notches * 80.0
            self.scroll_by(pixels)
            return
        # A wheel's notches ease to where they point.
        self._scroll_goal = max(0.0, min(self._max_scroll, self._scroll_goal - notches * 80.0))
        self._glide.start()

    def leaveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self._set_hover("")
        super().leaveEvent(a0)

    def event(self, e) -> bool:  # noqa: N802 (Qt override)
        etype = e.type()
        if etype in _INPUT:
            self._defer_thumbs()
        if etype in TOUCH_EVENTS:
            self._touch.handle(e)
            e.accept()
            return True
        return super().event(e)


def _when(stamp: float) -> str:
    return format_when(stamp) if stamp else ""
