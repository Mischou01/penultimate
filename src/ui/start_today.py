"""The Start page's Today card: a running to-do list and the schedule.

The schedule is a window of hours that follows the clock: it opens an hour
before now and runs as far as the card has room, with whatever falls outside
it counted at the edges. What is over today is not shown at all. It shows one
day or the whole week (Monday to Sunday), under a strip of the week's days.
The arrows by its heading (or a sideways swipe on a touchpad) page through
the days or weeks ahead, up to a year; earlier days are not kept, so there is
nothing to go back to before today, and this week's past days show only what
repeats. Click an empty slot to add an event there, click an
event to change it, drag or scroll to move through the day; emptying an
event's or a to-do's text removes it. Right-click an event (hold it, by finger)
for its details: where, notes, and whether it repeats. To-dos are reordered by
dragging their grip.

With ``touch`` the card is sized for a finger: taller rows, the to-do list
grows instead of scrolling inside the page that scrolls, and a to-do's remove
button shows while you are editing it rather than on hover.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

from PySide6.QtCore import (
    QEvent,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QUrl,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QBoxLayout,
    QButtonGroup,
    QFrame,
    QPlainTextEdit,
    QPushButton,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..core import feature_use, motion
from ..core.glass_dialog import glass_choose, glass_form
from ..core.glass_menu import GlassMenu, add_glass_submenu
from ..core.glass_popup import css_radius, radius_for
from ..core.preferences import get_pref, set_pref
from ..core.sliding_pill import spring_curve
from ..core.theme import Theme
from ..core.week_stats import monday_of
from ..io import agenda as agenda_io
from ..io.agenda import REPEATS, Agenda, Event, Todo
from ..io.calendars import OutsideEvent

_QWIDGETSIZE_MAX = (1 << 24) - 1  # not exported by PySide6
# From this width the card lays its two halves side by side.
WIDE_FROM = 560
_LABEL_W = 46.0
# Between the week view's day columns, and the day strip's tiles over them.
_COL_GAP = 4.0
# A drag shorter than this is a click, which is what a finger's tap wobbles by.
_DRAG_SLOP = 8.0
# Events move and stretch in steps of this many minutes.
_SNAP_MIN = 15
# How close to an event's top or bottom edge a press stretches it, not moves it.
_EDGE_PX = 6.0
_TOUCH_EDGE_PX = 16.0  # the same for a finger
# Holding something this near a scrolling edge scrolls; deeper is faster.
_EDGE_ZONE = 28.0
# A finger held still on an event this long opens its details.
_HOLD_MS = 450
# How far ahead the schedule pages: what the phone's day view reaches too.
_DAYS_AHEAD = 365
# Sideways touchpad travel that turns one day.
_SWIPE_PX = 90.0


def _edge_push(y: float, top: float, bottom: float) -> float:
    """-1…1: how far into the zone at either edge *y* is, past the edge included."""
    if y < top + _EDGE_ZONE:
        return -min(1.0, (top + _EDGE_ZONE - y) / (2 * _EDGE_ZONE))
    if y > bottom - _EDGE_ZONE:
        return min(1.0, (y - bottom + _EDGE_ZONE) / (2 * _EDGE_ZONE))
    return 0.0


def maps_url(place: str) -> QUrl:
    url = QUrl("https://www.google.com/maps/search/")
    url.setQuery("api=1&query=" + bytes(QUrl.toPercentEncoding(place)).decode())
    return url


def _hhmm(minutes: int) -> str:
    minutes = max(0, min(24 * 60, minutes))
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def ink_on(theme: Theme, fill: QColor) -> QColor:
    """Whichever of the page's two inks reads on *fill*: the accent is dark
    in some colourways and light in others."""
    return QColor(theme.window if fill.lightness() > 150 else "#ffffff")


class _Field(QLineEdit):
    """A line edit that tells an on-screen keyboard what its Enter key does.

    Left to itself Qt asks for "Next" whenever another field follows, and Next
    moves the focus on and closes the keyboard instead of entering.
    """

    def __init__(self, text: str = "", parent: QWidget | None = None, *, enter: Qt.EnterKeyType) -> None:
        super().__init__(text, parent)
        self._enter = enter

    def inputMethodQuery(self, query):  # noqa: N802 (Qt override)
        if query == Qt.InputMethodQuery.ImEnterKeyType:
            return self._enter
        return super().inputMethodQuery(query)

    def committed_text(self) -> str:
        """The text, including the word a phone's keyboard is still composing,
        which is not part of it until committed."""
        if self.hasFocus():
            QGuiApplication.inputMethod().commit()
        return self.text().strip()


def event_colour(theme: Theme, event: Event) -> QColor:
    """The colour an event is drawn in: its calendar's. The notebook's own
    calendar is the accent."""
    if isinstance(event, OutsideEvent) and event.colour:
        return QColor(event.colour)
    return QColor(theme.accent)


def read_only(event: Event) -> bool:
    """From another calendar: shown and opened, never changed here."""
    return isinstance(event, OutsideEvent)


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _font(widget: QWidget, px: float, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    font = QFont(widget.font())
    font.setPixelSize(round(px))
    font.setWeight(weight)
    return font


class TodayPanel(QWidget):
    """Lives on the Start page; the page paints the card behind it.

    With ``split`` the panel is only the to-do list, and the schedule is a
    widget of its own, :attr:`schedule`, beside it on *parent*: the Start page
    places the two as separate cards. Otherwise the schedule is inside the panel.
    """

    changed = Signal()
    wanted_height_changed = Signal()  # the list grew or shrank: see wanted_height

    def __init__(self, parent: QWidget | None = None, *, touch: bool = False, split: bool = False) -> None:
        super().__init__(parent)
        self.touch = touch
        self._split = split
        # Day or week: remembered on the Start page, always the day elsewhere.
        self._week = split and get_pref("start_calendar_view") == "week"
        self.row_h = 44 if touch else 30
        self.text_px = 15 if touch else 14
        self._theme: Theme | None = None
        self._workspace: Path | None = None
        self._agenda = Agenda()
        # Other calendars' events on a day (core/calendar_feeds), none by default.
        self._outside: Callable[[date], list[OutsideEvent]] = lambda _day: []
        # The file as last read or written: what a sync's copy is merged against.
        self._base: dict = {}
        self._stamp: tuple[int, int] | None = None
        # A to-do being dragged by its grip: (its row, where in it it was held).
        self._todo_drag: tuple[_TodoRow, float] | None = None
        self._slots: dict[QWidget, int] = {}
        self._list_edge = QTimer(self)
        self._list_edge.setInterval(16)
        self._list_edge.timeout.connect(self._on_list_edge)
        self._drag_gy = 0.0
        self._scroll_rest = 0.0  # what a finger's scroll still owes, under a whole pixel
        # A to-do just ticked stays put a moment, so the tick is seen, then sinks.
        self._resort = QTimer(self)
        self._resort.setSingleShot(True)
        self._resort.setInterval(450)
        self._resort.timeout.connect(self._on_resort)
        self._day = date.today()
        # The day the schedule shows: today, or one ahead of it.
        self._shown = self._day
        self._list_wanted = 0

        # Given the width, the to-dos and the schedule sit side by side;
        # without it (a narrow window, a phone) the schedule goes underneath.
        self._wide = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        self._title = QLabel("Today")
        self._title.setObjectName("todayTitle")
        layout.addWidget(self._title)
        self._title.setVisible(not split)

        self._body = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        layout.addLayout(self._body, 1)

        self._todo_col = QVBoxLayout()
        self._todo_col.setSpacing(6)
        self._todo_label = QLabel("To-do" if split else "TO-DO")
        self._todo_label.setObjectName("todayTitle" if split else "todayHeading")
        self._todo_count = QLabel()
        self._todo_count.setObjectName("todayAside")
        self._todo_col.addLayout(self._heading(self._todo_label, self._todo_count))

        self._rows_host = QWidget()
        self._rows_host.setObjectName("todayRows")
        self._rows = QVBoxLayout(self._rows_host)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(0)
        self._rows.addStretch(1)
        self._scroll = QScrollArea()
        self._scroll.setObjectName("todayScroll")
        self._scroll.setWidget(self._rows_host)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        if touch:
            self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._todo_col.addWidget(self._scroll, 1)

        # Enter keeps the field and the keyboard for the next to-do.
        self._add = _Field(enter=Qt.EnterKeyType.EnterKeyReturn)
        self._add.setObjectName("todayAdd")
        self._add.setPlaceholderText("Add a to-do")
        self._add.returnPressed.connect(self._on_add_todo)
        if touch:
            # Typed and tapped away from: kept, not left half-entered.
            self._add.editingFinished.connect(self._on_add_todo)
            # Only a tap focuses it: taking the focus as the window comes up
            # scrolled the page to it and raised the keyboard unasked.
            self._add.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self._todo_col.addWidget(self._add)
        if split:
            self._todo_col.addStretch(1)  # sized to fit; any spare room goes under the list
        self._body.addLayout(self._todo_col)

        self._rule = QFrame()
        self._rule.setObjectName("todayRule")
        self._rule.setFixedWidth(1)
        self._rule.hide()
        self._body.addWidget(self._rule)

        self.schedule = QWidget(parent if split else None)
        self.schedule.setObjectName("todaySchedule")
        self._sched_col = QVBoxLayout(self.schedule)
        self._sched_col.setContentsMargins(*((22, 18, 22, 14) if split else (0, 0, 0, 0)))
        self._sched_col.setSpacing(12 if split else 8)
        self._schedule_label = QLabel()
        self._schedule_label.setObjectName("todayKicker")
        self._day_heading = QLabel()
        self._day_heading.setObjectName("todayDay")
        for label in (self._schedule_label, self._day_heading):
            # Cut rather than widen the card: the header stacks first (_arrange_header).
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(self._schedule_label)
        names.addWidget(self._day_heading)
        # Shown once the schedule has been moved off the present hour or day.
        self._now_link = QPushButton("Back to now")
        self._now_link.setObjectName("todayLink")
        self._now_link.setCursor(Qt.CursorShape.PointingHandCursor)
        self._now_link.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._now_link.hide()
        self._prev_day = _DayArrow(self, -1)
        self._next_day = _DayArrow(self, 1)
        self._prev_day.clicked.connect(lambda: self.step(-1))
        self._next_day.clicked.connect(lambda: self.step(1))
        self._view_switch = _ViewSwitch(self)
        self._tools = QHBoxLayout()
        self._tools.setContentsMargins(0, 0, 0, 0)
        self._tools.setSpacing(2)
        self._tools.addStretch(1)
        self._tools.addWidget(self._now_link)
        self._tools.addSpacing(8)
        self._tools.addWidget(self._prev_day)
        self._tools.addWidget(self._next_day)
        self._tools.addSpacing(10)
        self._tools.addWidget(self._view_switch)
        # Names and tools in a row; one over the other when the card is narrow.
        self._header = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._header.setContentsMargins(0, 0, 0, 0)
        self._header.setSpacing(8)
        self._header.addLayout(names, 1)
        self._header.addLayout(self._tools)
        self._sched_col.addLayout(self._header)
        self.schedule.installEventFilter(self)
        self._strip = _DayStrip(self)
        self._sched_col.addWidget(self._strip)
        self._all_day = _AllDay(self)
        self._sched_col.addWidget(self._all_day)
        self._timeline = _Timeline(self)
        self._now_link.clicked.connect(self._on_now_link)
        self._sched_col.addWidget(self._timeline, 1)
        if not split:
            self._body.addWidget(self.schedule, 1)
        self._update_day_heading()
        self._arrange()

        # The now line moves, and the day can turn over while the page is up.
        self._clock = QTimer(self)
        self._clock.setInterval(30_000)
        self._clock.timeout.connect(self._on_clock)

    @staticmethod
    def _heading(label: QLabel, aside: QWidget) -> QHBoxLayout:
        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(label)
        line.addStretch(1)
        line.addWidget(aside)
        return line

    def _arrange(self) -> None:
        wide = self._wide
        self._body.setDirection(
            QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom
        )
        self._body.setSpacing(18 if wide else 14)
        self._body.setStretch(0, 1 if wide else 0)
        self._rule.setVisible(wide)
        if wide:  # the list fills its column; _fit_list sizes it otherwise
            self._scroll.setMinimumHeight(0)
            self._scroll.setMaximumHeight(_QWIDGETSIZE_MAX)

    # ── Hosting ──────────────────────────────────────────────────────

    def set_workspace(self, path: Path | str | None) -> None:
        path = Path(path) if path else None
        if path != self._workspace:
            self._workspace = path
            self._reload()

    def set_theme(self, theme: Theme) -> None:
        if self._theme == theme:
            return
        self._theme = theme
        t, r = theme, css_radius
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(t.faint))
        self.setPalette(palette)
        self.schedule.setPalette(palette)
        css = f"""
            QLabel#todayTitle, QLabel#todayDay {{ color: {t.text}; }}
            QLabel#todayKicker {{ color: {t.accent}; }}
            QWidget#todaySchedule {{ background: transparent; }}
            QLabel#todayHeading {{ color: {t.muted}; }}
            QLabel#todayAside {{ color: {t.faint}; }}
            QFrame#todayRule {{ background: {t.border}; }}
            QPushButton#todayLink {{
                background: transparent; border: none; padding: 0; color: {t.accent};
            }}
            QScrollArea#todayScroll, QWidget#todayRows {{ background: transparent; }}
            QLineEdit {{
                background: transparent; border: none; padding: 2px 0;
                color: {t.text}; selection-background-color: {t.selection};
                selection-color: {t.text};
            }}
            QLineEdit[done="true"] {{ color: {t.faint}; }}
            QTextEdit {{
                background: transparent; border: none;
                color: {t.text}; selection-background-color: {t.selection};
                selection-color: {t.text};
            }}
            QTextEdit[done="true"] {{ color: {t.faint}; }}
            QLineEdit#todayAdd {{
                background: {t.field}; border: 1px solid {t.border};
                border-radius: {r(8)}px; padding: 6px 10px; margin-top: 6px;
            }}
            QLineEdit#todayAdd:focus {{ border-color: {t.accent}; }}
            QLineEdit#timelineEditor {{
                background: {t.field}; border: 1px solid {t.accent};
                border-radius: {r(6)}px; padding: 0 8px;
            }}
            QScrollBar:vertical {{ background: transparent; width: 6px; margin: 0; }}
            QScrollBar::handle:vertical {{ background: {t.slider}; border-radius: {r(3)}px; min-height: 24px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
        """
        self.setStyleSheet(css)
        if self._split:  # not a child of the panel, so not styled by it
            self.schedule.setStyleSheet(css)
        self._title.setFont(_font(self, 17, QFont.Weight.DemiBold))
        if self._split:
            self._todo_label.setFont(_font(self, 15, QFont.Weight.DemiBold))
            self._todo_count.setFont(_font(self, 12))
        else:
            self._todo_label.setFont(_font(self, 11, QFont.Weight.DemiBold))
            self._todo_count.setFont(_font(self, 11))
        self._schedule_label.setFont(_font(self, 13 if self._split else 11, QFont.Weight.DemiBold))
        self._day_heading.setFont(_font(self, 25 if self._split else 17, QFont.Weight.Bold))
        self._now_link.setFont(_font(self, 12, QFont.Weight.Medium))
        self._now_link.setFixedHeight(28)
        for arrow in (self._prev_day, self._next_day):
            arrow.setFixedSize(28, 28)
        self._view_switch.update_size()
        self._add.setFont(_font(self, self.text_px))
        self._rebuild_rows()
        self._timeline.update()
        self._strip.update()
        self.wanted_height_changed.emit()  # the fonts moved the heading and the field

    def resizeEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(a0)
        wide = self._is_wide(self.width())
        if wide != self._wide:
            self._wide = wide
            self._arrange()
        self._fit_list()
        if wide:  # the list's own height settles with the layout, a tick on
            QTimer.singleShot(0, self, self._fit_list)

    def _is_wide(self, width: float) -> bool:
        return not self.touch and not self._split and width >= WIDE_FROM

    def eventFilter(self, obj, e) -> bool:  # noqa: N802 (Qt override)
        if obj is self.schedule and e.type() == QEvent.Type.Resize:
            self._arrange_header()
        return super().eventFilter(obj, e)

    def _arrange_header(self) -> None:
        margins = self._sched_col.contentsMargins()
        room = self.schedule.width() - margins.left() - margins.right()
        names = max(self._schedule_label.sizeHint().width(), self._day_heading.sizeHint().width())
        tools = sum(
            self._tools.itemAt(i).sizeHint().width() for i in range(1, self._tools.count())
        ) + self._tools.spacing() * (self._tools.count() - 2)
        row = room >= names + tools + 24
        self._header.setDirection(QBoxLayout.Direction.LeftToRight if row else QBoxLayout.Direction.TopToBottom)

    def owns_focus(self) -> bool:
        """Whether a field of the list or the schedule is being typed into."""
        focused = QApplication.focusWidget()
        return focused is not None and (self.isAncestorOf(focused) or self.schedule.isAncestorOf(focused))

    def showEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().showEvent(a0)
        self._timeline.follow_clock()
        self._on_clock()
        self._clock.start()

    def hideEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self._clock.stop()
        super().hideEvent(a0)

    def agenda(self) -> Agenda:
        return self._agenda

    def set_outside(self, events_on: Callable[[date], list[OutsideEvent]]) -> None:
        """Where other calendars' events come from."""
        self._outside = events_on
        self.outside_changed()

    def outside_changed(self) -> None:
        self._all_day.sync()
        self._timeline.update()
        self._strip.update()

    def events_on(self, day: date) -> list[Event]:
        """The day's timed events, the notebook's own and other calendars'."""
        outside = [e for e in self._outside(day) if not e.all_day]
        return sorted([*self._agenda.events_on(day), *outside], key=lambda e: e.start)

    def all_day_on(self, day: date) -> list[OutsideEvent]:
        return [e for e in self._outside(day) if e.all_day]

    def drag_area(self) -> QWidget:
        """Where a drag moves the schedule, so a page scrolling by finger leaves it be."""
        return self._timeline

    def drag_areas(self) -> list[QWidget]:
        """Everything a finger drags that is not the page: the schedule and the to-dos' grips."""
        rows = (self._rows.itemAt(i).widget() for i in range(self._rows.count() - 1))
        return [self._timeline, *(row.grip for row in rows if isinstance(row, _TodoRow))]

    # ── The file ─────────────────────────────────────────────────────

    def _file_stamp(self) -> tuple[int, int] | None:
        if self._workspace is None:
            return None
        try:
            st = agenda_io.path_for(self._workspace).stat()
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size)

    def _reload(self) -> None:
        self._agenda = agenda_io.load(self._workspace) if self._workspace else Agenda()
        self._base = self._agenda.to_dict()
        self._stamp = self._file_stamp()
        self._rebuild_rows()
        self._timeline.update()
        self._strip.update()

    def _save(self) -> bool:
        """Write the agenda. True when a copy synced in meanwhile was merged
        in, so what is shown may be behind."""
        merged = False
        if self._workspace is not None:
            if self._file_stamp() != self._stamp:
                # Landed since the last look (the clock checks only every 30 s):
                # written over, the other device's edits would be lost.
                theirs = agenda_io.load(self._workspace).to_dict()
                ours = agenda_io.merge(self._base, self._agenda.to_dict(), theirs)
                self._agenda = Agenda.from_dict(ours)
                merged = True
            try:
                agenda_io.save(self._workspace, self._agenda)
            except OSError as exc:
                print(f"Agenda not saved: {exc}")
            self._stamp = self._file_stamp()
            self._base = self._agenda.to_dict()
        self._strip.update()  # its dots
        self.changed.emit()
        return merged

    def refresh(self) -> None:
        """Take up a copy written elsewhere, unless a line is being typed into."""
        if not self.owns_focus() and self._todo_drag is None and self._file_stamp() != self._stamp:
            self._reload()

    def _on_clock(self) -> None:
        self.refresh()
        if date.today() != self._day:
            self._day = date.today()
            # Midnight passed on what was today: the new today takes its place.
            self._shown = max(self._shown, self._day)
            self._update_day_heading()
            self._timeline.follow_clock()
            self._rebuild_rows()
        self._timeline.update()
        self._strip.update()

    # ── Days ─────────────────────────────────────────────────────────

    def shown_day(self) -> date:
        return self._shown

    def showing_today(self) -> bool:
        return self._shown == self._day

    def week_mode(self) -> bool:
        return self._week

    def week_days(self) -> list[date]:
        """Monday to Sunday of the week the shown day is in."""
        monday = monday_of(self._shown)
        return [monday + timedelta(days=i) for i in range(7)]

    def on_present(self) -> bool:
        """Showing today, or in the week view this week."""
        if self._week:
            return monday_of(self._shown) == monday_of(self._day)
        return self.showing_today()

    def show_day(self, day: date, *, animate: bool = True) -> None:
        """Page the schedule to *day*, sliding the way time goes."""
        day = max(self._day, min(self._day + timedelta(days=_DAYS_AHEAD), day))
        if day == self._shown:
            return
        self._timeline.cancel_edit()
        if animate and (not self._week or monday_of(day) != monday_of(self._shown)):
            self._timeline.begin_slide(1 if day > self._shown else -1)
        self._shown = day
        self._update_day_heading()
        self._timeline.follow_clock()
        self._timeline.update()

    def step(self, direction: int) -> None:
        """A day on or back, or in the week view a week."""
        self.show_day(self._shown + timedelta(days=direction * (7 if self._week else 1)))

    def select_day(self, day: date) -> None:
        """In the week view, make *day* the one an edit there belongs to. Nothing moves."""
        if day >= self._day and day != self._shown:
            self._shown = day
            self._strip.update()

    def pick_day(self, day: date) -> None:
        """A day chosen from the strip: shown on its own."""
        if day < self._day:
            return
        was_week = self._week
        self.set_view(False)
        self.show_day(day, animate=not was_week)

    def set_view(self, week: bool) -> None:
        if week == self._week:
            return
        self._timeline.cancel_edit()
        self._timeline.begin_fade()
        self._week = week
        if self._split:
            set_pref("start_calendar_view", "week" if week else "day")
        self._view_switch.set_week(week)
        self._strip.set_week(week)
        self._update_day_heading()
        self._timeline.follow_clock()
        self._timeline.update()

    def day_name(self) -> str:
        """The shown day as a heading or a title says it."""
        day = self._shown
        if day == self._day:
            return "Today"
        if day == self._day + timedelta(days=1):
            return "Tomorrow"
        if day < self._day + timedelta(days=7):
            return f"{day:%A}"
        return f"{day:%a} {day.day} {day:%b}" + (f" {day.year}" if day.year != self._day.year else "")

    def _week_name(self) -> str:
        weeks = (monday_of(self._shown) - monday_of(self._day)).days // 7
        if weeks == 0:
            return "This week"
        if weeks == 1:
            return "Next week"
        return f"Week {self._shown.isocalendar()[1]}"

    def _heading_text(self) -> str:
        year = lambda d: f" {d.year}" if d.year != self._day.year else ""  # noqa: E731
        if not self._week:
            day = self._shown
            return f"{day:%A}, {day.day} {day:%B}{year(day)}"
        first, last = self.week_days()[0], self.week_days()[-1]
        if first.month == last.month:
            return f"{first.day} – {last.day} {last:%B}{year(last)}"
        return f"{first.day} {first:%B} – {last.day} {last:%B}{year(last)}"

    def _update_day_heading(self) -> None:
        present = self.on_present()
        self._schedule_label.setText(self._week_name() if self._week else self.day_name())
        self._day_heading.setText(self._heading_text())
        self._now_link.setText("Back to now" if present else "Today")
        self._now_link.setVisible(not present)
        self._arrange_header()
        unit = "week" if self._week else "day"
        self._prev_day.setToolTip(f"{unit.capitalize()} before")
        self._next_day.setToolTip(f"Next {unit}")
        self._prev_day.setEnabled(monday_of(self._shown) > monday_of(self._day) if self._week else not self.showing_today())
        self._next_day.setEnabled(self._shown < self._day + timedelta(days=_DAYS_AHEAD))
        self._strip.update()
        self._all_day.sync()

    def _on_now_link(self) -> None:
        if self.on_present():
            self._timeline.back_to_now()
        else:
            self.show_day(self._day)

    # ── To-dos ───────────────────────────────────────────────────────

    def _listed_todos(self) -> list[Todo]:
        """What is left to do first; the ticked ones wait under it for tomorrow."""
        return sorted(self._agenda.visible_todos(), key=lambda todo: bool(todo.done_at))

    def _rebuild_rows(self) -> None:
        """Rows afresh from the agenda."""
        self._todo_drag = None  # the row being held goes with the rest
        self._list_edge.stop()
        while self._rows.count() > 1:
            item = self._rows.takeAt(0)
            if item.widget() is not None:
                # Hidden now: it is only deleted on a later turn of the loop,
                # and until then it would be drawn under the new rows.
                item.widget().hide()
                item.widget().deleteLater()
        todos = self._listed_todos()
        for todo in todos:
            self._rows.insertWidget(self._rows.count() - 1, _TodoRow(todo, self))
        rows = len(todos)
        self._fit_list()
        left = sum(1 for todo in todos if not todo.done_at)
        self._todo_count.setText(f"{left} left" if left else "All done" if rows else "")

    def _fit_list(self) -> None:
        """As tall as its rows, up to a cap; past that it scrolls. On a phone
        the page around it scrolls, and a list scrolling inside would fight it."""
        rows = [self._rows.itemAt(i).widget() for i in range(self._rows.count() - 1)]
        wanted = sum(row.wanted_height() for row in rows)
        if self._wide:
            overflows = wanted > self._scroll.height()
        else:
            cap = wanted
            if self._split:
                # wanted_height's own rule, not the card's current height: a list
                # filled while the card was still empty's size never got capped.
                cap = 8 * self.row_h
            elif not self.touch:
                # Whatever the card has left once the schedule keeps four hours.
                cap = max(3 * self.row_h, self.height() - self._chrome_height() - self._timeline.wanted_height())
            overflows = wanted > cap
            self._scroll.setFixedHeight(min(wanted, cap))
        # Room for the scroll bar, which otherwise lies over the text.
        self._rows.setContentsMargins(0, 0, 10 if overflows else 0, 0)
        if wanted != self._list_wanted:
            self._list_wanted = wanted
            self.wanted_height_changed.emit()

    def _chrome_height(self) -> int:
        """Stacked: everything but the list and the schedule."""
        # The list's fixed height has often just changed, and the nested
        # layouts' minimums still count the old one until the next pass of the
        # event loop; invalidate() alone dirties only the top one.
        self.layout().invalidate()
        self.layout().activate()
        if self._split:
            return self.layout().minimumSize().height() - self._scroll.height()
        return self.layout().minimumSize().height() - self._scroll.height() - self._timeline.minimumHeight()

    def wanted_height(self, width: float | None = None) -> int:
        """The height that suits the card at *width*. The Start page gives it
        this much, and scrolls if the window is shorter."""
        if self._split:  # the list alone, up to eight rows of it
            return self._chrome_height() + min(self._list_wanted, 8 * self.row_h)
        if not self._is_wide(self.width() if width is None else width):
            # The list up to six rows of it, over four hours of schedule.
            return self._chrome_height() + min(self._list_wanted, 6 * self.row_h) + self._timeline.wanted_height()
        margins = self.layout().contentsMargins()
        around = (
            margins.top() + margins.bottom() + self._title.sizeHint().height() + self.layout().spacing()
            + self._todo_label.sizeHint().height() + self._add.sizeHint().height() + 2 * self._todo_col.spacing()
        )
        # Side by side the list sets the height: five to nine rows of it.
        return around + max(5 * self.row_h, min(self._list_wanted, 9 * self.row_h))

    def _on_add_todo(self) -> None:
        text = self._add.committed_text()
        if not text:
            return
        feature_use.mark("todos")
        self._agenda.add_todo(text)
        self._add.clear()
        self._save()
        self._rebuild_rows()
        self._scroll.verticalScrollBar().setValue(0)  # where the new one is

    def _on_todo_toggled(self, uid: str, done: bool) -> None:
        self._agenda.set_done(uid, done)
        if self._save():
            self._rebuild_rows()  # a synced copy came in: show it now
        else:
            self._resort.start()
        left = sum(1 for todo in self._agenda.visible_todos() if not todo.done_at)
        self._todo_count.setText(f"{left} left" if left else "All done")

    def _on_resort(self) -> None:
        focused = self.focusWidget()
        typing = focused is not None and focused.hasFocus() and self._rows_host.isAncestorOf(focused)
        if typing or self._todo_drag is not None:
            self._resort.start()  # not while a to-do is being typed into, or held
            return
        rows = {row.uid: row for row in self._row_widgets()}
        order = [todo.uid for todo in self._listed_todos()]
        if rows.keys() != set(order):
            self._rebuild_rows()
            return
        # The same rows moved, not new ones: a layout gives no place to a widget
        # until it is shown, so new ones would all glide to the top of the list.
        before = {row: row.pos() for row in rows.values()}
        for index, uid in enumerate(order):
            self._rows.removeWidget(rows[uid])
            self._rows.insertWidget(index, rows[uid])
        self._settle_rows()
        for row, pos in before.items():
            if row.pos() != pos:
                _slide(row, pos)

    def _on_todo_edited(self, uid: str, text: str) -> None:
        current = next((t for t in self._agenda.todos if t.uid == uid), None)
        if current is None or current.text == text:
            return
        if text:
            self._agenda.rename_todo(uid, text)
        else:
            self._agenda.remove_todo(uid)
        # A renamed row already reads right. Rebuilt, the rows would go from
        # under the very click that ended the edit, and a tick would be lost.
        if self._save() or not text:
            QTimer.singleShot(0, self, self._rebuild_rows)  # not from inside the row's own signal

    def _on_todo_removed(self, uid: str) -> None:
        self._agenda.remove_todo(uid)
        self._save()
        QTimer.singleShot(0, self, self._rebuild_rows)

    # ── Dragging a to-do ─────────────────────────────────────────────

    def _row_widgets(self) -> list[_TodoRow]:
        return [self._rows.itemAt(i).widget() for i in range(self._rows.count() - 1)]

    def _todo_drag_begin(self, row: _TodoRow, gy: float) -> None:
        if self._todo_drag is not None:
            return
        self._settle_rows()
        self._todo_drag = (row, gy - row.mapToGlobal(QPoint(0, 0)).y())
        self._drag_gy = gy
        row.set_lifted(True)
        row.raise_()

    def _todo_drag_move(self, gy: float) -> None:
        if self._todo_drag is None:
            return
        self._drag_gy = gy
        self._place_dragged()
        if not self.touch:  # on a phone the list never scrolls inside the page
            top = self._scroll.viewport().mapToGlobal(QPoint(0, 0)).y()
            push = _edge_push(gy, top, top + self._scroll.viewport().height())
            if push and not self._list_edge.isActive():
                self._list_edge.start()

    def _on_list_edge(self) -> None:
        top = self._scroll.viewport().mapToGlobal(QPoint(0, 0)).y()
        push = _edge_push(self._drag_gy, top, top + self._scroll.viewport().height())
        bar = self._scroll.verticalScrollBar()
        if self._todo_drag is None or not push or bar.maximum() == 0:
            self._list_edge.stop()
            return
        bar.setValue(bar.value() + round(push * 14))
        self._place_dragged()

    def _place_dragged(self) -> None:
        """The held row under the pointer, and the others out of its way."""
        row, held_at = self._todo_drag
        rows = self._row_widgets()
        top = self._rows_host.mapFromGlobal(QPoint(0, round(self._drag_gy - held_at))).y()
        centre = top + row.height() / 2
        # Ticked ones stay under the open ones; the held one moves among those.
        others = [r for r in rows if r is not row and not r.done]
        index = sum(1 for r in others if self._slots.get(r, 0) < centre)
        if rows.index(row) != index:
            before = {r: r.pos() for r in rows}
            self._rows.removeWidget(row)
            self._rows.insertWidget(index, row)
            self._settle_rows()
            for r in rows:
                if r is not row and r.pos() != before[r]:
                    _slide(r, before[r])
        lowest = max(0, self._rows_host.height() - row.height())
        row.move(0, max(0, min(lowest, top)))
        row.raise_()

    def _settle_rows(self) -> None:
        """Lay the rows out now, and note where each one's middle is."""
        self._rows.activate()
        self._slots = {r: r.geometry().center().y() for r in self._row_widgets()}

    def _todo_drag_end(self) -> None:
        if self._todo_drag is None:
            return
        row, _held_at = self._todo_drag
        self._todo_drag = None
        self._list_edge.stop()
        row.set_lifted(False)
        held = row.pos()
        self._rows.invalidate()
        self._settle_rows()
        _slide(row, held)
        rows = self._row_widgets()
        index = rows.index(row)
        following = rows[index + 1] if index + 1 < len(rows) else None
        before = following.uid if following is not None and not following.done else None
        order = [t.uid for t in self._agenda.visible_todos() if not t.done_at]
        if order.index(row.uid) == (order.index(before) - 1 if before else len(order) - 1):
            return  # back where it was
        self._agenda.move_todo(row.uid, before)
        if self._save():
            self._rebuild_rows()

    # ── A finger on the cards ────────────────────────────────────────
    # Told by the Start page (start_touch.py) what the finger on it is doing.

    def touch_hold(self, child: QWidget, at: QPointF) -> bool:
        """A finger has rested on *child*: pick up the event or to-do there."""
        if child is self._timeline:
            return self._timeline.hold_at(self._timeline.mapFromGlobal(at))
        row = next((r for r in self._row_widgets() if r is child or r.isAncestorOf(child)), None)
        if row is None or row.done or row.is_changed():
            return False  # an edit to keep rebuilds the list, and the row with it
        self._todo_drag_begin(row, at.y())
        return True

    def touch_drag(self, at: QPointF) -> None:
        if self._todo_drag is not None:
            self._todo_drag_move(at.y())
        else:
            self._timeline.drag_held(self._timeline.mapFromGlobal(at).y())

    def touch_drop(self, *, keep: bool = True) -> None:
        if self._todo_drag is not None:
            self._todo_drag_end()
        else:
            self._timeline.drop_held(keep=keep)

    def touch_scroller(self, child: QWidget) -> Callable[[float], bool] | None:
        """What scrolls the thing *child* is in. Never tied to *child* itself:
        a to-do's row can be rebuilt while the finger is still moving."""
        if child is self._timeline:
            return self._timeline.scroll_by
        return self._scroll_list_by if self._scroll.isAncestorOf(child) else None

    def _scroll_list_by(self, dy: float) -> bool:
        bar = self._scroll.verticalScrollBar()
        if bar.value() == (bar.minimum() if dy > 0 else bar.maximum()):
            return False
        self._scroll_rest += dy
        whole = int(self._scroll_rest)
        self._scroll_rest -= whole
        bar.setValue(bar.value() - whole)
        return True

    # ── Events ───────────────────────────────────────────────────────

    def _commit_event(self, uid: str, text: str, default_start: int) -> None:
        parsed = agenda_io.parse_event(text, default_start)
        if uid and parsed is None:
            self._agenda.skip_day(uid, self._shown)  # a repeating one only loses this day
        elif uid:
            start, end, title = parsed
            if agenda_io.parse_event(text, -1)[0] < 0:  # no time typed: a rename
                self._agenda.update_event(uid, title=title)
            else:
                self._agenda.update_event(uid, start=start, end=end, title=title)
        elif parsed is not None:
            self._agenda.add_event(*parsed, day=self._shown)
        else:
            return
        self._save()
        self._timeline.update()

    def _retime_event(self, uid: str, start: int, end: int) -> None:
        self._agenda.update_event(uid, start=start, end=end)
        self._save()
        self._timeline.update()

    def _change_event(self, uid: str, **changes) -> None:
        self._agenda.update_event(uid, **changes)
        self._save()
        self._timeline.update()

    def _event_menu(self, event: Event, at: QPoint) -> None:
        menu = GlassMenu(self)
        menu.addAction("Details…").triggered.connect(lambda: self._event_details(event))
        if event.location:
            menu.addAction("Open in Maps").triggered.connect(
                lambda: QDesktopServices.openUrl(maps_url(event.location))
            )
        if read_only(event):
            menu.exec(at)
            return
        repeat = add_glass_submenu(menu, "Repeat")
        current = (event.repeat if event.repeat in REPEATS else "", max(1, event.every))
        for label, choice in (("Never", ""), ("Every day", "day"), ("Every week", "week"),
                              ("Every month", "month"), ("Every year", "year")):
            action = repeat.addAction(label)
            action.setCheckable(True)
            action.setChecked(current == (choice, 1) or not choice and not current[0])
            action.triggered.connect(lambda _=False, c=choice: self._change_event(event.uid, repeat=c, every=1))
        custom = repeat.addAction("Custom…")
        custom.setCheckable(True)
        custom.setChecked(bool(current[0]) and current[1] > 1)
        custom.triggered.connect(lambda: self._event_details(event))
        menu.addSeparator()
        if event.repeat in REPEATS:
            skip = "Skip Today" if self.showing_today() else "Skip This Day"
            menu.addAction(skip).triggered.connect(lambda: self._delete_event(event, only_today=True))
            menu.addAction("Delete All Repeats").triggered.connect(lambda: self._delete_event(event))
        else:
            menu.addAction("Delete").triggered.connect(lambda: self._delete_event(event))
        menu.exec(at)

    def _delete_event(self, event: Event, *, only_today: bool = False) -> None:
        if only_today:
            self._agenda.skip_day(event.uid, self._shown)
        else:
            self._agenda.remove_event(event.uid)
        self._save()
        self._timeline.update()

    def _event_details(self, event: Event) -> None:
        """Where, notes, and how it repeats, in a card over the window."""
        self._timeline.cancel_edit()
        if read_only(event):
            self._outside_details(event)
            return
        form = _EventForm(event, self)
        answer = glass_form(
            self,
            f"{self.day_name()}, {_hhmm(event.start)}–{_hhmm(event.end)}",
            form,
            buttons=[("Delete", "delete", "ghost"), ("Cancel", None, "ghost"), ("Save", "save", "primary")],
        )
        if answer == "save":
            self._change_event(event.uid, **form.values(event))
        elif answer == "delete":
            if event.repeat in REPEATS:
                which = glass_choose(
                    self, "Delete a repeating event", f"“{event.title}” repeats {event.repeat_words().lower()}.",
                    [("Only today" if self.showing_today() else "Only this day", "today"), ("Every time", "all")], default=0,
                )
                if which is None:
                    return
                self._delete_event(event, only_today=which == "today")
            else:
                self._delete_event(event)


    def _outside_details(self, event: OutsideEvent) -> None:
        """Another calendar's event: what it says, to read."""
        day = date.fromisoformat(event.day)
        name = self.day_name() if day == self._shown else f"{day:%a} {day.day} {day:%b}"
        when = "All day" if event.all_day else f"{_hhmm(event.start)}–{_hhmm(event.end)}"
        body = QWidget()
        lines = QVBoxLayout(body)
        lines.setContentsMargins(0, 0, 0, 0)
        lines.setSpacing(6)
        title = QLabel(event.title)
        title.setWordWrap(True)
        title.setFont(_font(self, 15, QFont.Weight.DemiBold))
        lines.addWidget(title)
        colour = event.colour or (self._theme.accent if self._theme else "")
        source = QLabel(f'<span style="color:{colour}">●</span>&nbsp; {_html(event.calendar_name or "Other calendar")}')
        lines.addWidget(source)
        for text in (event.location, event.notes):
            if text:
                label = QLabel(text)
                label.setWordWrap(True)
                label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                lines.addWidget(label)
        buttons = [("Close", None, "primary")]
        if event.location:
            buttons.insert(0, ("Open in Maps", "maps", "ghost"))
        if glass_form(self, f"{name}, {when}", body, buttons=buttons) == "maps":
            QDesktopServices.openUrl(maps_url(event.location))


def _html(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _touch_sized(button: QAbstractButton, panel: TodayPanel, size: int) -> None:
    side = panel.row_h - 4 if panel.touch else size
    button.setFixedSize(side, side)
    if panel.touch:
        # Tapping it must not take the focus from the field being edited.
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)


def _slide(widget: QWidget, start: QPoint) -> None:
    """Glide *widget* from *start* to where its layout has just put it."""
    end = widget.pos()
    running = getattr(widget, "_slide_anim", None)
    if running is not None:
        running.stop()
    anim = QPropertyAnimation(widget, b"pos", widget)
    motion.timed(anim, 240)
    anim.setStartValue(start)
    anim.setEndValue(end)
    anim.setEasingCurve(spring_curve())
    widget._slide_anim = anim
    widget.move(start)
    anim.start()


def _centred(p: QPainter, widget: QWidget, size: int) -> None:
    """Paint a *size* glyph in the middle of a button that may be bigger."""
    p.translate((widget.width() - size) / 2, (widget.height() - size) / 2)


class _Check(QAbstractButton):
    def __init__(self, panel: TodayPanel, done: bool) -> None:
        super().__init__()
        self._panel = panel
        self.setCheckable(True)
        self.setChecked(done)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        _touch_sized(self, panel, 22)
        # How far the tick has filled in: springs to 1 when ticked, back to 0 when not.
        self._fill = 1.0 if done else 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(spring_curve())
        motion.timed(self._anim, 260)
        self._anim.valueChanged.connect(self._on_fill)
        self.toggled.connect(self._animate)

    def _animate(self, done: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._fill)
        self._anim.setEndValue(1.0 if done else 0.0)
        self._anim.start()

    def _on_fill(self, value) -> None:
        self._fill = float(value)
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt override)
        return self.size()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        t = self._panel._theme
        if t is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        _centred(p, self, 22)
        r = QRectF(3.5, 3.5, 15, 15)
        fill = self._fill
        if fill < 1.0:
            edge = QColor(t.accent if self.underMouse() or fill > 0.0 else t.muted)
            p.setPen(QPen(edge, 1.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(r)
        if fill > 0.0:
            # The dot grows from the middle, a touch past full size and back.
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(t.accent))
            grow = 7.5 * fill
            p.drawEllipse(r.center(), grow, grow)
            p.setOpacity(max(0.0, min(1.0, fill * 1.6 - 0.6)))
            pen = QPen(ink_on(t, QColor(t.accent)), 1.8)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.drawPolyline([QPointF(7.2, 11.2), QPointF(9.8, 13.8), QPointF(14.8, 8.4)])
        p.end()


class _Remove(QAbstractButton):
    def __init__(self, panel: TodayPanel) -> None:
        super().__init__()
        self._panel = panel
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        _touch_sized(self, panel, 20)
        # It shows while its to-do is edited: taking the focus would hide it mid-click.
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setToolTip("Remove")

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt override)
        return self.size()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        t = self._panel._theme
        if t is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        _centred(p, self, 20)
        p.setPen(QPen(QColor(t.text if self.underMouse() else t.faint), 1.4))
        p.drawLine(QPointF(6.5, 6.5), QPointF(13.5, 13.5))
        p.drawLine(QPointF(13.5, 6.5), QPointF(6.5, 13.5))
        p.end()


class _Grip(QWidget):
    """Six dots to hold a to-do by and drag it up or down the list."""

    def __init__(self, row: _TodoRow, panel: TodayPanel) -> None:
        super().__init__()
        self._row = row
        self._panel = panel
        self.setFixedSize(20 if panel.touch else 12, panel.row_h if panel.touch else 22)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        t = self._panel._theme
        if t is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(t.text if self.underMouse() or self._row.lifted else t.faint))
        cx, cy = self.width() / 2, self.height() / 2
        for dx in (-2.5, 2.5):
            for dy in (-5.0, 0.0, 5.0):
                p.drawEllipse(QPointF(cx + dx, cy + dy), 1.3, 1.3)
        p.end()

    def mousePressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()
        if a0.button() == Qt.MouseButton.LeftButton:
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self._panel._todo_drag_begin(self._row, a0.globalPosition().y())

    def mouseMoveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()
        if a0.buttons() & Qt.MouseButton.LeftButton:
            self._panel._todo_drag_move(a0.globalPosition().y())

    def mouseReleaseEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self._panel._todo_drag_end()


class _TodoText(QTextEdit):
    """A to-do's text, wrapped over as many lines as it needs and edited in
    place. Enter or clicking away keeps the edit, Esc puts the text back."""

    editingFinished = Signal()  # noqa: N815 (named after QLineEdit's)
    height_changed = Signal()

    def __init__(self, text: str) -> None:
        super().__init__()
        self._kept = text
        self.setAcceptRichText(False)
        self.setFrameShape(QTextEdit.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTabChangesFocus(True)
        self.document().setDocumentMargin(0)
        self.viewport().setAutoFillBackground(False)
        self.setPlainText(text)
        self.textChanged.connect(self._fit)

    def committed_text(self) -> str:
        return " ".join(self.toPlainText().split())  # a pasted line break is a space

    def kept_text(self) -> str:
        return self._kept

    def _fit(self) -> None:
        doc = self.document()
        doc.setTextWidth(self.viewport().width())
        height = math.ceil(doc.size().height())
        if height != self.height():
            self.setFixedHeight(height)
            self.height_changed.emit()

    def resizeEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(a0)
        self._fit()

    def keyPressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if a0.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.clearFocus()
        elif a0.key() == Qt.Key.Key_Escape:
            self.setPlainText(self._kept)
            self.clearFocus()
        else:
            super().keyPressEvent(a0)

    def focusOutEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().focusOutEvent(a0)
        cursor = self.textCursor()
        cursor.clearSelection()
        self.setTextCursor(cursor)
        self._kept = self.committed_text()
        if self.toPlainText() != self._kept:
            self.setPlainText(self._kept)
        self.editingFinished.emit()

    def wheelEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.ignore()  # the list scrolls, not the one to-do under the pointer


class _TodoRow(QWidget):
    _PAD = 4

    def __init__(self, todo: Todo, panel: TodayPanel) -> None:
        super().__init__()
        self._uid = todo.uid
        self._panel = panel
        self._touch = panel.touch
        self.done = bool(todo.done_at)
        self.lifted = False
        row = QHBoxLayout(self)
        row.setContentsMargins(0, self._PAD, self._PAD, self._PAD)
        row.setSpacing(6)
        # Ticked ones are not moved: they sit under the rest until tomorrow.
        self.grip = _Grip(self, panel)
        policy = self.grip.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.grip.setSizePolicy(policy)
        row.addWidget(self.grip, 0, Qt.AlignmentFlag.AlignTop)
        self.grip.setVisible(panel.touch and not self.done)  # once parented, or it is a window
        check = _Check(panel, bool(todo.done_at))
        check.toggled.connect(self._show_done)
        check.toggled.connect(lambda done: panel._on_todo_toggled(self._uid, done))
        row.addWidget(check, 0, Qt.AlignmentFlag.AlignTop)
        font = _font(panel, panel.text_px)
        font.setStrikeOut(bool(todo.done_at))
        if panel.touch:
            # One line under a finger: the phone's keyboard handling is built
            # around a line edit.
            self.setFixedHeight(panel.row_h)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(4)
            self._edit = _Field(todo.text, enter=Qt.EnterKeyType.EnterKeyDone)
            self._edit.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
            self._edit.setCursorPosition(0)
            self._edit.installEventFilter(self)
            row.addWidget(self._edit, 1)
        else:
            self._edit = _TodoText(todo.text)
            self._edit.height_changed.connect(self._on_text_height)
            self._edit.installEventFilter(self)
            # The first line sits level with the checkbox.
            self._top = max(0, (22 - QFontMetrics(font).height()) // 2)
            holder = QVBoxLayout()
            holder.setContentsMargins(0, self._top, 0, 0)
            holder.addWidget(self._edit)
            holder.addStretch(1)
            row.addLayout(holder, 1)
        self._edit.setFont(font)
        self._edit.setProperty("done", bool(todo.done_at))
        self._edit.editingFinished.connect(
            lambda: panel._on_todo_edited(self._uid, self._edit.committed_text())
        )
        self._remove = _Remove(panel)
        self._remove.clicked.connect(lambda: panel._on_todo_removed(self._uid))
        # Its place is kept while hidden, or showing it would re-wrap the text.
        policy = self._remove.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self._remove.setSizePolicy(policy)
        self._remove.setVisible(False)
        row.addWidget(self._remove, 0, Qt.AlignmentFlag.AlignTop)

    @property
    def uid(self) -> str:
        return self._uid

    def _show_done(self, done: bool) -> None:
        """Struck through at once; the row moves to its place a moment later."""
        self.done = done
        font = self._edit.font()
        font.setStrikeOut(done)
        self._edit.setFont(font)
        self._edit.setProperty("done", done)
        self._edit.style().unpolish(self._edit)
        self._edit.style().polish(self._edit)
        self.grip.setVisible(self._touch and not done)

    def set_lifted(self, lifted: bool) -> None:
        self.lifted = lifted
        if not lifted and not self._touch and not self.underMouse():
            self._remove.setVisible(False)
            self.grip.setVisible(False)
        self.update()
        self.grip.update()

    def is_edited(self) -> bool:
        return self._edit.hasFocus()

    def is_changed(self) -> bool:
        """Whether its text is being edited and no longer what was kept."""
        return self.is_edited() and self._edit.committed_text() != self._edit.kept_text()

    def wanted_height(self) -> int:
        if self._touch:
            return self._panel.row_h
        return max(self._panel.row_h, self._edit.height() + self._top + 2 * self._PAD)

    def _on_text_height(self) -> None:
        self.setFixedHeight(self.wanted_height())
        QTimer.singleShot(0, self._panel, self._panel._fit_list)

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        t = self._panel._theme
        if t is None or not (self.lifted or not self._touch and (self.underMouse() or self._edit.hasFocus())):
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if self.lifted:  # held up off the list: opaque, with an edge
            p.setBrush(QColor(t.field))
            p.setPen(QPen(QColor(t.accent), 1.0))
        else:
            p.setBrush(t.hover_fill)
        p.drawRoundedRect(rect, radius_for(8), radius_for(8))
        p.end()

    # A mouse shows the remove button on hover; a finger has none, so it
    # shows on the to-do being edited.
    def enterEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if not self._touch:
            self._remove.setVisible(True)
            self.grip.setVisible(not self.done)
            self.update()
        super().enterEvent(a0)

    def leaveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        if not self._touch and not self.lifted:
            self._remove.setVisible(self.is_edited())
            self.grip.setVisible(False)
            self.update()
        super().leaveEvent(a0)

    def eventFilter(self, obj, e) -> bool:  # noqa: N802 (Qt override)
        if e.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            hovered = not self._touch and self.underMouse()
            self._remove.setVisible(e.type() == QEvent.Type.FocusIn or hovered)
            self.update()
        return super().eventFilter(obj, e)


class _DayArrow(QAbstractButton):
    """‹ or ›: a step to the day before or after, drawn to sit on the heading's line."""

    def __init__(self, panel: TodayPanel, step: int) -> None:
        super().__init__(panel)
        self._panel = panel
        self._step = step
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setToolTip("Next day" if step > 0 else "Day before")

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt override)
        return QSize(22, 16)

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        t = self._panel._theme
        if t is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self.underMouse() and self.isEnabled():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(t.hover_fill)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 0, -1, 0), radius_for(5), radius_for(5))
        colour = QColor(t.muted if self.isEnabled() else t.faint)
        if not self.isEnabled():
            colour.setAlphaF(0.45)
        p.setPen(QPen(colour, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        c = QRectF(self.rect()).center()
        h = self.height() * 0.22
        w = h * 0.6 * self._step
        p.drawPolyline([QPointF(c.x() - w, c.y() - h), QPointF(c.x() + w, c.y()), QPointF(c.x() - w, c.y() + h)])
        p.end()

    def enterEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self.update()
        super().enterEvent(a0)

    def leaveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self.update()
        super().leaveEvent(a0)


class _ViewSwitch(QWidget):
    """Day | Week, with a pill that slides to the one shown."""

    _LABELS = ("Day", "Week")

    def __init__(self, panel: TodayPanel) -> None:
        super().__init__(panel)
        self._panel = panel
        self._pos = 1.0 if panel.week_mode() else 0.0
        self._hover = -1
        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(spring_curve())
        motion.timed(self._anim, 380)
        self._anim.valueChanged.connect(self._on_pos)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self.update_size()

    def update_size(self) -> None:
        metrics = QFontMetrics(_font(self, 13, QFont.Weight.DemiBold))
        half = max(metrics.horizontalAdvance(word) for word in self._LABELS) + 30
        self.setFixedSize(2 * half + 6, 32)

    def set_week(self, week: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if week else 0.0)
        self._anim.start()

    def _on_pos(self, value) -> None:
        self._pos = float(value)
        self.update()

    def _halves(self) -> list[QRectF]:
        inner = QRectF(self.rect()).adjusted(3, 3, -3, -3)
        w = inner.width() / 2
        return [QRectF(inner.left() + i * w, inner.top(), w, inner.height()) for i in range(2)]

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        t = self._panel._theme
        if t is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(t.chip_fill)
        p.drawRoundedRect(QRectF(self.rect()), radius_for(10), radius_for(10))
        halves = self._halves()
        pill = halves[0].translated(halves[0].width() * self._pos, 0)
        p.setBrush(QColor(t.field))
        p.setPen(QPen(t.chip_edge, 1.0))
        p.drawRoundedRect(pill.adjusted(0.5, 0.5, -0.5, -0.5), radius_for(8), radius_for(8))
        p.setFont(_font(self, 13, QFont.Weight.DemiBold))
        shown = round(self._pos)
        for i, (half, word) in enumerate(zip(halves, self._LABELS)):
            p.setPen(QColor(t.text if i == shown or i == self._hover else t.muted))
            p.drawText(half, Qt.AlignmentFlag.AlignCenter, word)
        p.end()

    def mouseMoveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        hover = 0 if a0.position().x() < self.width() / 2 else 1
        if hover != self._hover:
            self._hover = hover
            self.update()

    def leaveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self._hover = -1
        self.update()
        super().leaveEvent(a0)

    def mousePressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()
        if a0.button() == Qt.MouseButton.LeftButton:
            self._panel.set_view(a0.position().x() >= self.width() / 2)


class _DayStrip(QWidget):
    """The shown week's days, Monday to Sunday: a click shows that day.

    Over the day view each day is a tile with a dot per calendar it has
    events from; over the week view the tiles shrink into the columns' heads.
    """

    def __init__(self, panel: TodayPanel) -> None:
        super().__init__(panel)
        self._panel = panel
        self._t = 1.0 if panel.week_mode() else 0.0
        self._hover = -1
        self._press = -1
        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(spring_curve())
        motion.timed(self._anim, 380)
        self._anim.valueChanged.connect(self._on_t)
        self.setMouseTracking(True)
        self.setFixedHeight(self._height())

    def _height(self) -> int:
        return round(_lerp(58.0, 42.0, self._t))

    def set_week(self, week: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._t)
        self._anim.setEndValue(1.0 if week else 0.0)
        self._anim.start()

    def _on_t(self, value) -> None:
        self._t = float(value)
        self.setFixedHeight(self._height())
        self.update()

    def _cells(self) -> list[tuple[QRectF, date]]:
        """Lined up with the week view's columns, however far the morph has got."""
        left = _LABEL_W * self._t
        gap = _lerp(6.0, _COL_GAP, self._t)
        width = self.width() - left - 2.0 * self._t
        cell_w = (width - 6 * gap) / 7
        return [
            (QRectF(left + i * (cell_w + gap), 0.0, cell_w, self.height()), day)
            for i, day in enumerate(self._panel.week_days())
        ]

    def _index_at(self, pos: QPointF) -> int:
        today = date.today()
        for i, (rect, day) in enumerate(self._cells()):
            if rect.contains(pos) and day >= today:
                return i
        return -1

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        t = self._panel._theme
        if t is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        today = date.today()
        shown = self._panel.shown_day()
        accent = QColor(t.accent)
        day_view = self._t < 0.5
        dots_alpha = max(0.0, 1.0 - self._t * 2.0)
        name_font = _font(self, 10.5, QFont.Weight.DemiBold)
        name_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.6)
        num_font = _font(self, _lerp(18.0, 15.0, self._t), QFont.Weight.DemiBold)
        name_h = QFontMetrics(name_font).height()
        num_h = QFontMetrics(num_font).height()
        for i, (rect, day) in enumerate(self._cells()):
            past = day < today
            fill, edge = t.chip_fill, t.chip_edge
            ink, name_ink = QColor(t.text), QColor(t.muted)
            if day == today:
                fill = QColor(accent)
                fill.setAlpha(34)
                edge = QColor(accent)
                edge.setAlpha(110)
                ink = name_ink = QColor(accent)
            if i == self._hover:
                fill = t.hover_fill
            if day_view and day == shown:
                fill = edge = QColor(accent)
                ink = name_ink = ink_on(t, accent)
            p.setOpacity(0.45 if past else 1.0)
            p.setPen(QPen(edge, 1.0))
            p.setBrush(fill)
            p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius_for(10), radius_for(10))
            content = name_h + num_h + 8.0 * dots_alpha
            top = rect.top() + (rect.height() - content) / 2
            p.setFont(name_font)
            p.setPen(name_ink)
            p.drawText(QRectF(rect.left(), top, rect.width(), name_h), Qt.AlignmentFlag.AlignCenter, f"{day:%a}".upper())
            p.setFont(num_font)
            p.setPen(ink)
            p.drawText(QRectF(rect.left(), top + name_h - 1, rect.width(), num_h), Qt.AlignmentFlag.AlignCenter, str(day.day))
            if dots_alpha > 0.0:
                colours = []
                for event in [*self._panel.all_day_on(day), *self._panel.events_on(day)]:
                    colour = event_colour(t, event)
                    if colour not in colours:
                        colours.append(colour)
                colours = colours[:3]
                y = top + name_h + num_h + 3.0
                x = rect.center().x() - (len(colours) * 8 - 3) / 2
                p.setPen(Qt.PenStyle.NoPen)
                for colour in colours:
                    dot = QColor(ink if day_view and day == shown else colour)
                    dot.setAlphaF(dot.alphaF() * dots_alpha)
                    p.setBrush(dot)
                    p.drawEllipse(QRectF(x, y, 5, 5))
                    x += 8
        p.end()

    def mouseMoveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        hover = self._index_at(a0.position())
        if hover != self._hover:
            self._hover = hover
            self.setCursor(Qt.CursorShape.PointingHandCursor if hover >= 0 else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self._hover = -1
        self.update()
        super().leaveEvent(a0)

    def mousePressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()
        self._press = self._index_at(a0.position()) if a0.button() == Qt.MouseButton.LeftButton else -1

    def mouseReleaseEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()
        index, self._press = self._press, -1
        if index >= 0 and index == self._index_at(a0.position()):
            self._panel.pick_day(self._cells()[index][1])


class _AllDay(QWidget):
    """Other calendars' all-day events over the hours: the shown day's, or in
    the week view each day's over its column. Hidden when there are none."""

    _CHIP_H = 20.0
    _GAP = 3.0
    _MAX_ROWS = 2  # past that, the last row says how many more

    def __init__(self, panel: TodayPanel) -> None:
        super().__init__(panel)
        self._panel = panel
        self._chips: list[tuple[QRectF, list[OutsideEvent]]] = []
        self.setMouseTracking(True)
        self.hide()

    def _days(self) -> list[date]:
        return self._panel.week_days() if self._panel.week_mode() else [self._panel.shown_day()]

    def _lanes(self) -> list[tuple[float, float, date]]:
        """(left, width, day) of each day's lane, lined up with the timeline's."""
        if not self._panel.week_mode():
            return [(_LABEL_W + 4, self.width() - _LABEL_W - 6, self._panel.shown_day())]
        lane_w = self.width() - _LABEL_W - 2.0
        col_w = (lane_w - 6 * _COL_GAP) / 7
        return [(_LABEL_W + i * (col_w + _COL_GAP) + 2, col_w - 4, day) for i, day in enumerate(self._days())]

    def sync(self) -> None:
        rows = min(self._MAX_ROWS, max((len(self._panel.all_day_on(d)) for d in self._days()), default=0))
        if not rows:
            self.hide()
            return
        self.setFixedHeight(round(rows * (self._CHIP_H + self._GAP)))
        self.show()
        self.update()

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        t = self._panel._theme
        if t is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setFont(_font(self, 10.5))
        p.setPen(QColor(t.faint))
        p.drawText(QRectF(0, 0, _LABEL_W - 8, self._CHIP_H), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "all day")
        self._chips = []
        today = date.today()
        for left, width, day in self._lanes():
            events = self._panel.all_day_on(day)
            shown = events if len(events) <= self._MAX_ROWS else events[: self._MAX_ROWS - 1]
            p.setOpacity(0.5 if day < today else 1.0)
            for row, event in enumerate(shown):
                rect = QRectF(left, row * (self._CHIP_H + self._GAP), width, self._CHIP_H)
                colour = event_colour(t, event)
                fill = QColor(colour)
                fill.setAlpha(46)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(fill)
                p.drawRoundedRect(rect, radius_for(5), radius_for(5))
                p.setBrush(colour)
                p.drawRoundedRect(QRectF(rect.left(), rect.top(), 3, rect.height()), 1.5, 1.5)
                p.setPen(QColor(t.text))
                p.setFont(_font(self, 11.5, QFont.Weight.Medium))
                text = rect.adjusted(8, 0, -4, 0)
                p.drawText(text, Qt.AlignmentFlag.AlignVCenter,
                           p.fontMetrics().elidedText(event.title, Qt.TextElideMode.ElideRight, int(text.width())))
                self._chips.append((rect, [event]))
            rest = events[len(shown):]
            if rest:
                rect = QRectF(left, len(shown) * (self._CHIP_H + self._GAP), width, self._CHIP_H)
                p.setPen(QColor(t.muted))
                p.setFont(_font(self, 11))
                p.drawText(rect.adjusted(8, 0, -4, 0), Qt.AlignmentFlag.AlignVCenter, f"+{len(rest)} more")
                self._chips.append((rect, rest))
        p.end()

    def _hit(self, pos: QPointF) -> list[OutsideEvent] | None:
        return next((events for rect, events in self._chips if rect.contains(pos)), None)

    def mouseMoveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        events = self._hit(a0.position())
        self.setCursor(Qt.CursorShape.PointingHandCursor if events else Qt.CursorShape.ArrowCursor)
        self.setToolTip("\n".join(f"{e.title} · {e.calendar_name}" for e in events) if events else "")

    def mousePressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()

    def mouseReleaseEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()
        events = self._hit(a0.position())
        if not events:
            return
        if len(events) == 1:
            self._panel._outside_details(events[0])
            return
        menu = GlassMenu(self)
        for event in events:
            menu.addAction(event.title).triggered.connect(lambda _=False, e=event: self._panel._outside_details(e))
        menu.exec(a0.globalPosition().toPoint())


class _Timeline(QWidget):
    """The shown day's hours (on today from a little before now), with the
    events laid on them; in the week view, the week's seven days side by side."""

    def __init__(self, panel: TodayPanel) -> None:
        super().__init__(panel)
        self._panel = panel
        self._hour_h = 48.0 if panel.touch else 40.0
        self.setMouseTracking(True)
        if panel.touch:
            self.setFixedHeight(round(self._hour_h * 5 + 24))
        else:
            self.setMinimumHeight(round(self._hour_h * 3))
        # The hour at the top, fractional while something is dragged past an edge.
        self._first_hour = 0.0
        # (where the press was, the first hour then, whether it became a drag)
        self._press: tuple[QPointF, float, bool] | None = None
        self._hover_slot = -1
        self._hover_col = -1  # the week view's column under the pointer
        # An event being moved or stretched with the mouse: (the event,
        # "move" | "top" | "bottom", where the press was, moved yet, first hour then)
        self._grab: tuple[Event, str, float, bool, float] | None = None
        self._grab_span: tuple[int, int] | None = None  # where it is held now
        self._grab_y = 0.0
        self._held = False  # by a finger, which needs showing: it has no cursor to change
        # Held at an edge, the hours scroll on under the event.
        self._edge = QTimer(self)
        self._edge.setInterval(16)
        self._edge.timeout.connect(self._on_edge)
        # A finger resting on an event opens its details.
        self._hold = QTimer(self)
        self._hold.setSingleShot(True)
        self._hold.setInterval(_HOLD_MS)
        self._hold.timeout.connect(self._on_hold)
        self._hold_event: tuple[Event, date] | None = None
        self._event_rects: list[tuple[QRectF, Event, date]] = []
        # The "earlier"/"later" notes at the edges, and the hour each jumps to.
        self._jump_rects: list[tuple[QRectF, int]] = []
        self._editor = _Field(parent=self, enter=Qt.EnterKeyType.EnterKeyDone)
        self._editor.setObjectName("timelineEditor")
        self._editor.hide()
        self._editor.editingFinished.connect(self._finish_edit)
        self._editor.installEventFilter(self)
        self._editing: tuple[str, int] | None = None  # (event uid or "", default start)
        # Paging to another day: the day left behind slides out as the new one slides in.
        self._slide_from: date | None = None
        self._slide_dir = 1
        self._slide = QVariantAnimation(self)
        self._slide.setStartValue(0.0)
        self._slide.setEndValue(1.0)
        self._slide.setEasingCurve(spring_curve())
        motion.timed(self._slide, 320)
        self._slide.valueChanged.connect(self.update)
        self._slide.finished.connect(self._end_slide)
        # Switching between day and week: the one left fades as the other comes up.
        self._fade_from: bool | None = None  # whether it was the week
        self._fade = QVariantAnimation(self)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        motion.timed(self._fade, 260)
        self._fade.valueChanged.connect(self.update)
        self._fade.finished.connect(self._end_fade)
        # A sideways swipe turns one day, then waits for the fingers to rest.
        self._swipe_travel = 0.0
        self._swipe_spent = False
        self._swipe_rest = QTimer(self)
        self._swipe_rest.setSingleShot(True)
        self._swipe_rest.setInterval(220)
        self._swipe_rest.timeout.connect(self._rest_swipe)

    def wanted_height(self) -> int:
        """Room for four hours and the note under them."""
        return round(self._hour_h * 4 + 24)

    # ── The window of hours ──────────────────────────────────────────

    def _hours_shown(self) -> float:
        # Less a strip at the foot, kept clear of events for the "later" note.
        return max(2.0, (self.height() - 24) / self._hour_h)

    def _scroll_to(self, first_hour: float) -> None:
        self._first_hour = max(0.0, min(24 - self._hours_shown(), first_hour))
        self._hover_slot = -1
        moved = abs(self._first_hour - self._clock_hour()) > 0.05
        self._panel._now_link.setVisible(moved or not self._panel.on_present())
        self.update()

    def _clock_hour(self) -> float:
        """Where the window opens: an hour before now today (this week, in the
        week view); otherwise an hour before the first event, or at eight."""
        panel = self._panel
        if panel.on_present():
            hour = datetime.now().hour - 1.0
        else:
            days = panel.week_days() if panel.week_mode() else [panel.shown_day()]
            starts = [e.start for day in days for e in panel.events_on(day)]
            hour = min(starts) // 60 - 1.0 if starts else 8.0
        return max(0.0, min(24 - self._hours_shown(), hour))

    def follow_clock(self) -> None:
        self._first_hour = self._clock_hour()
        self._panel._now_link.setVisible(not self._panel.on_present())

    def begin_slide(self, direction: int) -> None:
        if motion.factor() == 0 or not self.isVisible():
            return
        self._slide_from = self._panel.shown_day()
        self._slide_dir = direction
        self._hover_slot = -1
        self._slide.stop()
        self._slide.start()

    def _end_slide(self) -> None:
        self._slide_from = None
        self.update()

    def begin_fade(self) -> None:
        if motion.factor() == 0 or not self.isVisible():
            return
        self._fade_from = self._panel.week_mode()
        self._hover_slot = -1
        self._fade.stop()
        self._fade.start()

    def _end_fade(self) -> None:
        self._fade_from = None
        self.update()

    def _swipe(self, px: float) -> None:
        self._swipe_rest.start()
        if self._swipe_spent:
            return
        self._swipe_travel += px
        if abs(self._swipe_travel) >= _SWIPE_PX:
            # Content pushed left (scrolling right) brings on the next day.
            step = 1 if self._swipe_travel < 0 else -1
            self._swipe_spent = True
            self._swipe_travel = 0.0
            self._panel.step(step)

    def _rest_swipe(self) -> None:
        self._swipe_spent = False
        self._swipe_travel = 0.0

    def back_to_now(self) -> None:
        self._scroll_to(self._clock_hour())

    def resizeEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(a0)
        if a0.oldSize().height() != a0.size().height():  # only the height changes the hours
            self.follow_clock()

    def wheelEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()
        angle = a0.angleDelta()
        if abs(angle.x()) > abs(angle.y()):
            pixels = a0.pixelDelta().x()
            self._swipe(pixels if pixels else angle.x() * _SWIPE_PX / 120)
        elif angle.y():
            self._scroll_to(round(self._first_hour) + (-1 if angle.y() > 0 else 1))

    def _y_for(self, minutes: float) -> float:
        return (minutes / 60.0 - self._first_hour) * self._hour_h + 8.0

    def _minutes_at(self, y: float) -> int:
        minutes = ((y - 8.0) / self._hour_h + self._first_hour) * 60.0
        return max(0, min(23 * 60 + 30, int(minutes // 30) * 30))

    def _columns(self) -> list[tuple[QRectF, date]]:
        """The week view's seven columns, Monday first."""
        lane_w = self.width() - _LABEL_W - 2.0
        col_w = (lane_w - 6 * _COL_GAP) / 7
        return [
            (QRectF(_LABEL_W + i * (col_w + _COL_GAP), 0.0, col_w, self.height()), day)
            for i, day in enumerate(self._panel.week_days())
        ]

    def _col_at(self, pos: QPointF) -> int:
        if not self._panel.week_mode():
            return -1
        return next((i for i, (rect, _day) in enumerate(self._columns()) if rect.left() <= pos.x() <= rect.right()), -1)

    def _with_grab(self, events: list[Event]) -> list[Event]:
        """*events* with the one being dragged where it is held."""
        if self._grab is None or self._grab_span is None:
            return events
        held = self._grab[0].uid
        start, end = self._grab_span
        return sorted(
            (replace(e, start=start, end=end) if e.uid == held else e for e in events),
            key=lambda e: e.start,
        )

    # ── Painting ─────────────────────────────────────────────────────

    def paintEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        t = self._panel._theme
        if t is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        hours = self._hours_shown()
        last_hour = self._first_hour + hours
        lane_left = _LABEL_W
        lane_w = self.width() - lane_left - 2.0
        day = self._panel.shown_day()
        week = self._panel.week_mode()

        # Paging between days: only the events travel; the hours down the
        # side are the same for both days and stay put.
        sliding = self._slide_from is not None
        progress = float(self._slide.currentValue() or 0.0) if sliding else 1.0
        travel = min(lane_w * 0.3, 120.0) * self._slide_dir
        shift_in = travel * (1.0 - progress)
        fading = self._fade_from is not None
        fade = float(self._fade.currentValue() or 0.0) if fading else 1.0

        # The notes at the edges: what lies outside the window (a click goes
        # there), or how to begin on an empty day. The week view notes each
        # column's own, at its head and foot.
        notes: list[tuple[QRectF, str]] = []
        self._jump_rects = []
        if not week:
            events = self._with_grab(self._panel.events_on(day))
            first, last = self._first_hour * 60, last_hour * 60
            earlier = [e for e in events if e.end <= first]
            later = [e for e in events if e.start >= last]
            if earlier:
                notes.append(self._note(f"↑ {len(earlier)} earlier", top=True))
                self._jump_rects.append((notes[-1][0], earlier[-1].start // 60))
            if later:
                nxt = later[0]
                notes.append(self._note(f"↓ {len(later)} later · {_hhmm(nxt.start)} {nxt.title}", top=False))
                self._jump_rects.append((notes[-1][0], nxt.start // 60 - hours + 2))
            elif not events and self._editing is None and self._hover_slot < 0:
                hint = "Click a time to add an event" if self._panel.showing_today() else "Nothing planned · click a time to add"
                notes.append(self._note(hint, top=False))

        p.setFont(_font(self, 11))
        for h in range(math.floor(self._first_hour), math.ceil(last_hour) + 1):
            y = self._y_for(h * 60)
            if y > self.height() - 2:
                break
            if y < 0:
                continue
            p.setPen(QColor(t.faint))
            p.drawText(QRectF(0, y - 8, _LABEL_W - 8, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{h % 24:02d}:00")
            edge = QColor(t.border)
            p.setPen(QPen(edge, 1.0))
            # A line stops short of a note rather than striking it through.
            right = min([r.left() - 6 for r, _ in notes if r.top() <= y <= r.bottom()], default=self.width())
            p.drawLine(QPointF(lane_left, y), QPointF(right, y))

        if self._hover_slot >= 0 and self._editing is None and self._grab is None and not sliding and not fading:
            y = self._y_for(self._hover_slot)
            if week and 0 <= self._hover_col < 7:
                col = self._columns()[self._hover_col][0]
                ghost = QRectF(col.left() + 2, y + 1, col.width() - 4, self._hour_h / 2 - 2)
                label = _hhmm(self._hover_slot)
            else:
                ghost = QRectF(lane_left + 4, y + 1, lane_w - 4, self._hour_h / 2 - 2)
                label = f"+  {_hhmm(self._hover_slot)}"
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(t.hover_fill)
            p.drawRoundedRect(ghost, radius_for(6), radius_for(6))
            p.setPen(QColor(t.muted))
            p.drawText(ghost.adjusted(8, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, label)

        p.save()
        p.setClipRect(QRectF(lane_left, 0, self.width() - lane_left, self.height()))
        self._event_rects = []
        if fading:
            self._paint_view(p, t, self._fade_from, day, 0.0, 1.0 - fade, record=False)
        if sliding:
            self._paint_view(p, t, week, self._slide_from, -travel * progress, max(0.0, 1.0 - progress) * fade, record=False)
        self._paint_view(p, t, week, day, shift_in, min(1.0, progress) * fade, record=True)
        p.restore()

        p.setFont(_font(self, 11))
        p.setPen(QColor(t.muted))
        p.setOpacity(min(1.0, progress))
        for rect, text in notes:
            p.drawText(rect.translated(shift_in, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text)
        p.end()

    def _paint_view(self, p: QPainter, t: Theme, week: bool, day: date, dx: float, opacity: float, *, record: bool) -> None:
        if opacity <= 0.0:
            return
        p.setOpacity(opacity)
        if week:
            self._paint_week(p, t, day, dx, opacity, record=record)
        else:
            events = self._with_grab(self._panel.events_on(day))
            self._paint_blocks(p, t, events, day, QRectF(_LABEL_W + 4 + dx, 0, self.width() - _LABEL_W - 6, 0), record=record)
            if day == date.today():
                self._paint_now(p, t, _LABEL_W, self.width())
        p.setOpacity(1.0)

    def _paint_week(self, p: QPainter, t: Theme, day: date, dx: float, opacity: float, *, record: bool) -> None:
        """The week *day* is in, a column a day; this week's past days dimmed."""
        today = date.today()
        first = self._first_hour * 60
        last = (self._first_hour + self._hours_shown()) * 60
        monday = monday_of(day)
        small = _font(self, 10.5, QFont.Weight.Medium)
        for i, (rect, _shown_day) in enumerate(self._columns()):
            col_day = monday + timedelta(days=i)
            rect = rect.translated(dx, 0)
            if col_day == today:
                tint = QColor(t.accent)
                tint.setAlpha(16)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(tint)
                p.drawRoundedRect(rect, radius_for(8), radius_for(8))
            p.setOpacity(opacity * (0.5 if col_day < today else 1.0))
            events = self._with_grab(self._panel.events_on(col_day))
            self._paint_blocks(p, t, events, col_day, rect.adjusted(2, 0, -2, 0), compact=True, record=record)
            # What lies above or below the window, counted at the column's head and foot.
            earlier = [e for e in events if e.end <= first]
            later = [e for e in events if e.start >= last]
            p.setFont(small)
            p.setPen(QColor(t.muted))
            if earlier:
                note = QRectF(rect.left(), 0.0, rect.width(), 14.0)
                p.drawText(note, Qt.AlignmentFlag.AlignCenter, f"↑ {len(earlier)}")
                if record:
                    self._jump_rects.append((note, earlier[-1].start // 60))
            if later:
                note = QRectF(rect.left(), self.height() - 16.0, rect.width(), 14.0)
                p.drawText(note, Qt.AlignmentFlag.AlignCenter, f"↓ {len(later)}")
                if record:
                    self._jump_rects.append((note, round(later[0].start // 60 - self._hours_shown() + 2)))
            p.setOpacity(opacity)
            if col_day == today:
                self._paint_now(p, t, rect.left(), rect.right(), dot=True)

    def _paint_blocks(self, p: QPainter, t: Theme, events: list[Event], day: date, lane: QRectF,
                      *, compact: bool = False, record: bool) -> None:
        """*events* as blocks across *lane*'s width, side by side where they
        overlap. Today's that are over are faded."""
        now = datetime.now()
        over = now.hour * 60 + now.minute if day == now.date() else 0
        opacity = p.opacity()
        first = self._first_hour * 60
        last = (self._first_hour + self._hours_shown()) * 60
        shown = [e for e in events if e.end > first and e.start < last]
        for event, index, lanes in _lanes(shown):
            top = self._y_for(max(event.start, first))
            bottom = self._y_for(min(event.end, last))
            w = lane.width() / lanes
            rect = QRectF(lane.left() + index * w, top + 1, w - (2 if compact else 3), max(18.0, bottom - top - 2))
            colour = event_colour(t, event)
            fill = QColor(colour)
            fill.setAlpha(46)
            dragged = self._grab is not None and self._grab[0].uid == event.uid
            held = self._held and dragged
            p.setOpacity(opacity * (0.55 if event.end <= over and not dragged else 1.0))
            p.setPen(QPen(colour, 1.6) if held else Qt.PenStyle.NoPen)
            p.setBrush(fill)
            p.drawRoundedRect(rect, radius_for(6), radius_for(6))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(colour)
            p.drawRoundedRect(QRectF(rect.left(), rect.top(), 3, rect.height()), 1.5, 1.5)
            text_rect = rect.adjusted(9 if compact else 10, 2, -4 if compact else -6, -2)
            if event.repeat in REPEATS and text_rect.width() > 60:
                _paint_repeat_mark(p, QPointF(rect.right() - 9, rect.top() + 9), QColor(t.faint))
                text_rect.setRight(text_rect.right() - 12)
            p.setPen(QColor(t.text))
            p.setFont(_font(self, 12 if compact else 13, QFont.Weight.Medium))
            title = p.fontMetrics().elidedText(event.title, Qt.TextElideMode.ElideRight, int(text_rect.width()))
            span = f"{_hhmm(event.start)}–{_hhmm(event.end)}"
            if compact:
                if rect.height() >= 34:
                    p.drawText(QRectF(text_rect.left(), text_rect.top(), text_rect.width(), 16), Qt.AlignmentFlag.AlignVCenter, title)
                    p.setFont(_font(self, 10.5))
                    p.setPen(QColor(t.faint))
                    p.drawText(QRectF(text_rect.left(), text_rect.top() + 15, text_rect.width(), 14),
                               Qt.AlignmentFlag.AlignVCenter, _hhmm(event.start))
                else:
                    p.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter, title)
            elif rect.height() >= 36:
                p.drawText(QRectF(text_rect.left(), text_rect.top(), text_rect.width(), 18), Qt.AlignmentFlag.AlignVCenter, title)
                p.setFont(_font(self, 11))
                p.setPen(QColor(t.faint))
                when = span + (f" · {event.location}" if event.location else "")
                when = p.fontMetrics().elidedText(when, Qt.TextElideMode.ElideRight, int(text_rect.width()))
                p.drawText(QRectF(text_rect.left(), text_rect.top() + 17, text_rect.width(), 15), Qt.AlignmentFlag.AlignVCenter, when)
            else:
                small = QFontMetrics(_font(self, 11))
                span_w = small.horizontalAdvance(span) + 8
                if text_rect.width() - span_w > 60:
                    title = p.fontMetrics().elidedText(event.title, Qt.TextElideMode.ElideRight, int(text_rect.width() - span_w))
                    p.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter, title)
                    p.setFont(_font(self, 11))
                    p.setPen(QColor(t.faint))
                    p.drawText(text_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, span)
                else:
                    p.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter, title)
            if record:
                self._event_rects.append((rect, event, day))
        p.setOpacity(opacity)

    def _paint_now(self, p: QPainter, t: Theme, left: float, right: float, *, dot: bool = False) -> None:
        """The now line from *left* to *right*, its time pill in the hours column."""
        now = datetime.now()
        now_min = now.hour * 60 + now.minute
        if not self._first_hour * 60 <= now_min <= (self._first_hour + self._hours_shown()) * 60:
            return
        y = self._y_for(now_min)
        accent = QColor(t.accent)
        p.setPen(QPen(accent, 2.0 if dot else 1.6))
        p.drawLine(QPointF(left, y), QPointF(right, y))
        p.save()
        p.setClipping(False)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(accent)
        if dot:
            p.drawEllipse(QPointF(left, y), 3.5, 3.5)
        pill = QRectF(2, y - 9, _LABEL_W - 6, 18)
        p.drawRoundedRect(pill, 9, 9)
        p.setPen(ink_on(t, accent))
        p.setFont(_font(self, 11, QFont.Weight.DemiBold))
        p.drawText(pill, Qt.AlignmentFlag.AlignCenter, now.strftime("%H:%M"))
        p.restore()

    def _note(self, text: str, *, top: bool) -> tuple[QRectF, str]:
        """Where a small label at the lane's top or bottom right goes."""
        metrics = QFontMetrics(_font(self, 11))
        text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, int(self.width() - _LABEL_W - 16))
        w = metrics.horizontalAdvance(text) + 2.0
        return QRectF(self.width() - w, 0.0 if top else self.height() - 16.0, w, 16.0), text

    def _jump_at(self, pos: QPointF) -> int | None:
        return next((hour for rect, hour in self._jump_rects if rect.contains(pos)), None)

    # ── Input ────────────────────────────────────────────────────────

    def _event_at(self, pos: QPointF) -> tuple[Event, date] | None:
        for rect, event, day in self._event_rects:
            if rect.contains(pos):
                return event, day
        return None

    def _grip_at(self, pos: QPointF, reach: float = _EDGE_PX) -> tuple[Event, str, date] | None:
        """The event under *pos*, what a drag from there does to it, and its day."""
        for rect, event, day in self._event_rects:
            if rect.contains(pos) and read_only(event):
                return event, "look", day
            if rect.contains(pos):
                edge = min(reach, rect.height() / 4)
                # An end that is off the window has no edge here to pull.
                if pos.y() - rect.top() <= edge and event.start >= self._first_hour * 60:
                    return event, "top", day
                if rect.bottom() - pos.y() <= edge and self._y_for(event.end) <= rect.bottom() + 3:
                    return event, "bottom", day
                return event, "move", day
        return None

    def _drag_event(self, y: float) -> None:
        event, mode, press_y, _moved, first0 = self._grab
        hours = (y - press_y) / self._hour_h + self._first_hour - first0
        delta = round(hours * 60 / _SNAP_MIN) * _SNAP_MIN
        start, end = event.start, event.end
        if mode == "move":
            delta = max(-start, min(24 * 60 - end, delta))
            start, end = start + delta, end + delta
        elif mode == "top":
            start = max(0, min(end - _SNAP_MIN, start + delta))
        else:
            end = max(start + _SNAP_MIN, min(24 * 60, end + delta))
        if (start, end) != (self._grab_span or (event.start, event.end)):
            self._grab = (event, mode, press_y, True, first0)
            self._grab_span = (start, end)
            self.update()

    def hold_at(self, pos: QPointF) -> bool:
        """A finger has rested on *pos*: the event there is picked up, to be
        moved or, held by an end, stretched."""
        grip = self._grip_at(pos, _TOUCH_EDGE_PX)
        if grip is None or grip[2] < date.today() or grip[1] == "look":
            return False
        self._finish_edit()
        self._grab, self._grab_span = (grip[0], grip[1], pos.y(), False, self._first_hour), None
        self._grab_y = pos.y()
        self._held = True
        self._panel.select_day(grip[2])
        self.update()
        return True

    def drag_held(self, y: float) -> None:
        if self._grab is None:
            return
        self._grab_y = y
        self._drag_event(y)
        if self._grab_push() and not self._edge.isActive():
            self._edge.start()

    def drop_held(self, *, keep: bool) -> None:
        """The finger is up: the event stays where it was taken, or shows its
        menu if it was only held."""
        self._edge.stop()
        grab, span = self._grab, self._grab_span
        self._grab = self._grab_span = None
        self._held = False
        self.update()
        if grab is None or not keep:
            return
        event, _mode, y, moved, _first = grab
        if not moved:
            at = self.mapToGlobal(QPoint(self.width() // 2, round(y)))
            # A tick on: the menu runs its own loop, and the touch has to end first.
            QTimer.singleShot(0, self, lambda: self._panel._event_menu(event, at))
        elif span != (event.start, event.end):
            self._panel._retime_event(event.uid, *span)

    def scroll_by(self, dy: float) -> bool:
        before = self._first_hour
        self._scroll_to(before - dy / self._hour_h)
        return self._first_hour != before

    def _grab_push(self) -> float:
        """How hard the held event leans on an edge, counting only the edge it
        is being taken towards: one picked up near the top and pulled down
        should not set the day scrolling up."""
        if self._grab is None:
            return 0.0
        push = _edge_push(self._grab_y, 0.0, self.height() - 16.0)
        towards = self._grab_y - self._grab[2]
        return push if push * towards > 0 else 0.0

    def _on_edge(self) -> None:
        """Held past the top or bottom: the day scrolls on under the event."""
        push = self._grab_push()
        before = self._first_hour
        if push:
            # Up to five hours a second, gentle at the zone's start.
            self._scroll_to(self._first_hour + push * abs(push) * 5.0 * self._edge.interval() / 1000)
        if self._first_hour == before:
            self._edge.stop()
            return
        self._drag_event(self._grab_y)

    def _slot_at(self, pos: QPointF) -> tuple[int, int]:
        """(minutes, column) a click at *pos* would add an event at; minutes -1 when none."""
        if pos.x() < _LABEL_W:
            return -1, -1
        col = self._col_at(pos)
        if self._panel.week_mode():
            if col < 0 or self._columns()[col][1] < date.today():
                return -1, -1
        return self._minutes_at(pos.y()), col

    def mouseMoveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        pos = a0.position()
        if self._grab is not None and a0.buttons() & Qt.MouseButton.LeftButton:
            self.drag_held(pos.y())
            a0.accept()
            return
        if self._press is not None and a0.buttons() & Qt.MouseButton.LeftButton:
            origin, hour0, dragged = self._press
            dy = pos.y() - origin.y()
            if dragged or abs(dy) > _DRAG_SLOP:
                self._hold.stop()
                self._press = (origin, hour0, True)
                self._scroll_to(hour0 - dy / self._hour_h)
                a0.accept()
                return
        if self._panel.touch:
            a0.accept()  # no hover under a finger
            return
        grip = None if self._jump_at(pos) is not None else self._grip_at(pos)
        over_event = grip is not None or self._jump_at(pos) is not None
        self.setToolTip(_event_tip(grip[0]) if grip is not None else "")
        slot, col = (-1, -1) if over_event else self._slot_at(pos)
        if grip is not None and grip[1] in ("top", "bottom"):
            self.setCursor(Qt.CursorShape.SizeVerCursor)
        else:
            self.setCursor(Qt.CursorShape.PointingHandCursor if over_event or slot >= 0 else Qt.CursorShape.ArrowCursor)
        if (slot, col) != (self._hover_slot, self._hover_col):
            self._hover_slot, self._hover_col = slot, col
            self.update()
        a0.accept()

    def leaveEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        self._hover_slot = -1
        self.update()
        super().leaveEvent(a0)

    def mousePressEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()
        if a0.button() != Qt.MouseButton.LeftButton:
            return
        self._finish_edit()  # clicking elsewhere keeps what was typed, on the day it was typed for
        pos = a0.position()
        # Under a finger a drag moves through the day, wherever it starts.
        grip = None if self._panel.touch or self._jump_at(pos) is not None else self._grip_at(pos)
        if grip is not None and (grip[2] < date.today() or grip[1] == "look"):
            grip = None  # this week's past days, and other calendars, are only to look at
        if grip is not None:
            self._grab, self._grab_span = (grip[0], grip[1], pos.y(), False, self._first_hour), None
            self._grab_y = pos.y()
            self._panel.select_day(grip[2])
        else:
            self._press = (pos, self._first_hour, False)
            self._hold_event = self._event_at(pos) if self._panel.touch else None
            if self._hold_event is not None:
                self._hold.start()

    def mouseReleaseEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()
        self._hold.stop()
        self._edge.stop()
        grab, span = self._grab, self._grab_span
        self._grab = self._grab_span = None
        if grab is not None and a0.button() == Qt.MouseButton.LeftButton:
            event = grab[0]
            if grab[3] and span is not None:
                if span != (event.start, event.end):
                    self._panel._retime_event(event.uid, *span)
                self.update()
            else:  # a click: rename it
                self._edit_event(event, self._panel.shown_day())
            return
        press, self._press = self._press, None
        if press is None or press[2] or a0.button() != Qt.MouseButton.LeftButton:
            return
        pos = press[0]
        jump = self._jump_at(pos)
        hit = self._event_at(pos)
        if jump is not None:
            self._scroll_to(jump)
        elif hit is not None:
            if read_only(hit[0]):
                self._panel._outside_details(hit[0])
            elif hit[1] >= date.today():
                self._panel.select_day(hit[1])
                self._edit_event(*hit)
        else:
            start, col = self._slot_at(pos)
            if start < 0:
                return
            over = None
            if col >= 0:
                rect, day = self._columns()[col]
                self._panel.select_day(day)
                over = rect.adjusted(2, 0, -2, 0)
            self._open_editor("", start, "", self._y_for(start), over)

    def _on_hold(self) -> None:
        held, self._hold_event = self._hold_event, None
        if held is not None and self._press is not None and not self._press[2] and (held[1] >= date.today() or read_only(held[0])):
            self._press = None  # the lift is not a tap as well
            self._panel.select_day(held[1])
            self._panel._event_details(held[0])

    def contextMenuEvent(self, a0) -> None:  # noqa: N802 (Qt override)
        a0.accept()
        hit = self._event_at(QPointF(a0.pos()))
        if hit is not None and self._editing is None and (hit[1] >= date.today() or read_only(hit[0])):
            if not read_only(hit[0]):
                self._panel.select_day(hit[1])
            self._panel._event_menu(hit[0], a0.globalPos())

    def _edit_event(self, event: Event, day: date | None = None) -> None:
        """Rename *event* where it sits (on *day*, in the week view). Its times
        are dragged, or typed in front of the title ("9-10:30 Gym")."""
        rect = next((r for r, e, d in self._event_rects if e.uid == event.uid and day in (None, d)), None)
        y = rect.top() - 1 if rect is not None else self._y_for(event.start)
        self._open_editor(event.uid, event.start, event.title, y, rect)

    def _open_editor(self, uid: str, start: int, text: str, y: float, over: QRectF | None = None) -> None:
        self._editing = (uid, start)
        self._hover_slot = -1
        editor = self._editor
        editor.setFont(_font(self, 15 if self._panel.touch else 13))
        editor_h = 36.0 if self._panel.touch else 26.0
        narrow = over is not None and over.width() < 140
        editor.setPlaceholderText("Event title" if uid or narrow else f"{_hhmm(start)}  New event")
        editor.setText(text)
        left, width = _LABEL_W + 4, self.width() - _LABEL_W - 6
        if over is not None:  # exactly over the event, however wide its lane
            left, width = over.left(), over.width()
        y = max(0.0, min(self.height() - editor_h, y))
        editor.setGeometry(round(left), round(y + 1), round(width), round(editor_h))
        editor.show()
        editor.raise_()
        editor.setFocus()
        editor.selectAll()
        self.update()

    def _finish_edit(self) -> None:
        if self._editing is None:
            return
        text = self._editor.committed_text()
        if self._editing is None:
            return  # committing the keyboard's word finished the edit already
        uid, start = self._editing
        self._editing = None
        self._editor.hide()
        if uid or text:
            self._panel._commit_event(uid, text, start)
        self.update()

    def cancel_edit(self) -> None:
        self._editing = None
        self._editor.hide()  # hiding takes the focus, which would commit: _editing is gone first
        self.update()

    def eventFilter(self, obj, e) -> bool:  # noqa: N802 (Qt override)
        if obj is self._editor and e.type() == QEvent.Type.KeyPress and e.key() == Qt.Key.Key_Escape:
            self.cancel_edit()
            return True
        return super().eventFilter(obj, e)


class _EventForm(QWidget):
    """An event's details, in the card glass_form puts round it."""

    def __init__(self, event: Event, panel: TodayPanel) -> None:
        super().__init__()
        touch = panel.touch
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 6)
        layout.setSpacing(6)

        def caption(words: str) -> None:
            label = QLabel(words)
            label.setObjectName("dlgCaption")
            layout.addSpacing(4)
            layout.addWidget(label)

        caption("TITLE")
        self._title = QLineEdit(event.title)
        self._title.setObjectName("dlgField")
        layout.addWidget(self._title)
        self.setFocusProxy(self._title)

        caption("WHERE")
        where = QHBoxLayout()
        where.setSpacing(8)
        self._location = QLineEdit(event.location)
        self._location.setObjectName("dlgField")
        self._location.setPlaceholderText("Add a place or an address")
        where.addWidget(self._location, 1)
        maps = QPushButton("Maps")
        maps.setObjectName("dlgGhost")
        maps.setFixedHeight(32)
        maps.setCursor(Qt.CursorShape.PointingHandCursor)
        maps.setToolTip("Open in Google Maps")
        maps.clicked.connect(
            lambda: self._location.text().strip() and QDesktopServices.openUrl(maps_url(self._location.text().strip()))
        )
        self._location.textChanged.connect(lambda text: maps.setEnabled(bool(text.strip())))
        maps.setEnabled(bool(event.location))
        where.addWidget(maps)
        layout.addLayout(where)

        caption("NOTES")
        self._notes = QPlainTextEdit(event.notes)
        self._notes.setObjectName("dlgField")
        self._notes.setPlaceholderText("Anything to remember")
        self._notes.setTabChangesFocus(True)
        self._notes.setFixedHeight(96 if touch else 78)
        layout.addWidget(self._notes)

        caption("REPEAT")
        chips = QHBoxLayout()
        chips.setSpacing(6)
        self._repeat = QButtonGroup(self)
        repeat = event.repeat if event.repeat in REPEATS else ""
        for label, value in (("Never", ""), ("Daily", "day"), ("Weekly", "week"), ("Monthly", "month"), ("Yearly", "year")):
            chip = QPushButton(label)
            chip.setObjectName("dlgChip")
            chip.setCheckable(True)
            chip.setChecked(value == repeat)
            chip.setFixedHeight(36 if touch else 26)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setProperty("repeat", value)
            self._repeat.addButton(chip)
            chips.addWidget(chip)
        chips.addStretch(1)
        layout.addLayout(chips)

        # How many of them between one time and the next: "every 2 weeks".
        self._every_row = QWidget()
        every = QHBoxLayout(self._every_row)
        every.setContentsMargins(0, 2, 0, 0)
        every.setSpacing(8)
        words = QLabel("Every")
        words.setObjectName("dlgDetail")
        every.addWidget(words)
        self._every = QSpinBox()
        self._every.setObjectName("dlgSpin")
        self._every.setRange(1, 99)
        self._every.setValue(max(1, event.every))
        self._every.setFixedWidth(64)
        self._every.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._every.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        every.addWidget(self._every)
        self._unit = QLabel()
        self._unit.setObjectName("dlgDetail")
        every.addWidget(self._unit)
        every.addStretch(1)
        layout.addWidget(self._every_row)
        self._repeat.buttonToggled.connect(lambda *_: self._sync_every())
        self._every.valueChanged.connect(lambda *_: self._sync_every())
        self._sync_every()

    def _chosen(self) -> str:
        button = self._repeat.checkedButton()
        return button.property("repeat") if button is not None else ""

    def _sync_every(self) -> None:
        unit = self._chosen()
        self._every_row.setVisible(bool(unit))
        if unit:
            self._unit.setText(unit + ("s" if self._every.value() > 1 else ""))

    def values(self, event: Event) -> dict:
        repeat = self._chosen()
        return {
            "title": " ".join(self._title.text().split()) or event.title,
            "location": self._location.text().strip(),
            "notes": self._notes.toPlainText().strip(),
            "repeat": repeat,
            "every": self._every.value() if repeat else 1,
        }


def _event_tip(event: Event) -> str:
    lines = [event.title, f"{_hhmm(event.start)}–{_hhmm(event.end)}"]
    if read_only(event):
        lines.append(event.calendar_name)
    lines += [words for words in (event.repeat_words(), event.location, event.notes) if words]
    return "\n".join(lines)


def _paint_repeat_mark(p: QPainter, centre: QPointF, colour: QColor) -> None:
    """A small circling arrow: drawn, since ↻ is missing from some phones' fonts."""
    p.save()
    pen = QPen(colour, 1.3)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    r = 4.0
    p.drawArc(QRectF(centre.x() - r, centre.y() - r, 2 * r, 2 * r), 100 * 16, 280 * 16)
    tip = QPointF(centre.x() + r * math.cos(math.radians(100)), centre.y() - r * math.sin(math.radians(100)))
    head = QPainterPath(tip + QPointF(-2.6, -2.2))
    head.lineTo(tip)
    head.lineTo(tip + QPointF(-2.4, 2.6))
    p.drawPath(head)
    p.restore()


def _lanes(events: list[Event]) -> list[tuple[Event, int, int]]:
    """Overlapping events side by side: (event, lane, lanes in its cluster)."""
    out: list[tuple[Event, int, int]] = []
    cluster: list[tuple[Event, int]] = []
    lane_ends: list[int] = []
    cluster_end = -1
    for event in sorted(events, key=lambda e: (e.start, e.end)):
        if cluster and event.start >= cluster_end:
            out.extend((ev, lane, len(lane_ends)) for ev, lane in cluster)
            cluster, lane_ends = [], []
        lane = next((i for i, end in enumerate(lane_ends) if end <= event.start), len(lane_ends))
        if lane == len(lane_ends):
            lane_ends.append(event.end)
        else:
            lane_ends[lane] = event.end
        cluster.append((event, lane))
        cluster_end = event.end if len(cluster) == 1 else max(cluster_end, event.end)
    out.extend((ev, lane, len(lane_ends)) for ev, lane in cluster)
    return out
