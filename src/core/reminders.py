"""Desktop notifications: before each event of the notebook's schedule, and
once a day about to-dos that have waited for over a week.

The phone app does the same with the same rules (``data/Reminders.kt`` on the
android branch). Here they only come while the app is running.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

from PySide6.QtCore import QObject, QTimer

from ..io import agenda as agenda_io
from .notifier import Notifier
from .preferences import get_pref, set_pref

LEADS = [
    ("At the start", 0),
    ("5 minutes", 5),
    ("10 minutes", 10),
    ("15 minutes", 15),
    ("30 minutes", 30),
    ("1 hour", 60),
]
_OLD = timedelta(days=7)
_NAMED = 3  # to-dos spelled out in the notification
# Woken by a suspend or a late timer: an event already going on is only worth
# mentioning this long after its reminder was due.
_LATE = timedelta(minutes=15)
# Never asleep for longer, so a synced schedule, a changed clock or a resume
# from suspend is caught up with.
_LOOK_EVERY_MS = 60_000


@dataclass(frozen=True)
class Reminder:
    key: str  # names the time too: a moved event is due again
    day: date
    at: datetime
    start: datetime
    end: datetime
    title: str
    text: str
    todos: bool = False  # the day's one about old to-dos, not an event's


def clock(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _todo_reminder(agenda: agenda_io.Agenda, day: date, minute: int) -> list[Reminder]:
    """The one for *day*, due until midnight; none when nothing has waited that long."""
    at = datetime.combine(day, time(*divmod(minute, 60)))
    old = [t.text for t in agenda.waiting_todos((at - _OLD).timestamp())]
    if not old:
        return []
    midnight = datetime.combine(day + timedelta(days=1), time())
    title = "1 to-do has" if len(old) == 1 else f"{len(old)} to-dos have"
    more = [f"and {len(old) - _NAMED} more"] if len(old) > _NAMED else []
    return [Reminder(
        f"todos/{day.isoformat()}", day, at, midnight, midnight,
        f"{title} been waiting for over a week", "\n".join(old[:_NAMED] + more), todos=True,
    )]


def _reminder(event: agenda_io.Event, day: date, lead: int) -> Reminder:
    midnight = datetime.combine(day, time())
    start, end = event.start, max(event.start, event.end)

    begins = midnight + timedelta(minutes=start)
    times = f"{clock(start)} – {clock(end)}" if end > start else clock(start)
    return Reminder(
        f"{event.uid}/{day.isoformat()}/{start}",
        day,
        begins - timedelta(minutes=lead),
        begins,
        midnight + timedelta(minutes=max(end, start + 1)),
        event.title.strip() or "Event",
        " · ".join(part for part in (times, event.location.strip()) if part),
    )


def plan(
    agenda: agenda_io.Agenda, now: datetime, lead: int | None, todo_minute: int | None = None
) -> tuple[list[Reminder], datetime | None]:
    """What is due at *now*, and when the next one is (today or tomorrow).
    None for *lead* or *todo_minute* leaves out events or to-dos."""
    reminders: list[Reminder] = []
    for ahead in (-1, 0, 1):
        day = now.date() + timedelta(days=ahead)
        if lead is not None:
            reminders += [_reminder(event, day, lead) for event in agenda.events_on(day)]
        if todo_minute is not None:
            reminders += _todo_reminder(agenda, day, todo_minute)
    due = [
        r for r in reminders
        if r.at <= now and (now < r.start or (now < r.end and now < r.at + _LATE))
    ]
    return due, min((r.at for r in reminders if r.at > now), default=None)


class Reminders(QObject):
    """Shows what is due and sleeps until the next one. Nothing runs while it is off."""

    def __init__(
        self, workspace: Callable[[], Path | None], notifier: Notifier, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self._workspace = workspace
        self._shown: set[str] = set()
        self._notifier = notifier
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.check)

    def check(self) -> None:
        """Catch up with the clock, the schedule and the settings."""
        self._timer.stop()
        lead = get_pref("event_reminder_lead") if get_pref("event_reminders") else None
        minute = get_pref("todo_reminder_time") if get_pref("todo_reminders") else None
        if lead is None and minute is None:
            self._settle([])
            return
        wait = _LOOK_EVERY_MS
        path, now = self._workspace(), datetime.now()
        try:
            agenda = agenda_io.load(path, strict=True) if path else agenda_io.Agenda()
        except (OSError, ValueError):
            pass  # half-written by another program: what is showing stays
        else:
            due, upcoming = plan(agenda, now, lead, minute)
            self._settle(due)
            if upcoming is not None:
                wait = min(wait, int((upcoming - now).total_seconds() * 1000) + 50)
        self._timer.start(wait)

    def _settle(self, due: list[Reminder]) -> None:
        keys = {r.key for r in due}
        told = get_pref("todo_reminder_day")
        new = [
            r for r in due
            if r.key not in self._shown and not (r.todos and r.day.isoformat() == told)
        ]
        for gone in self._shown - keys:
            self._notifier.withdraw(gone)
        self._shown = keys
        for reminder in new:
            self._notifier.show(reminder)
            if reminder.todos:
                set_pref("todo_reminder_day", reminder.day.isoformat())

    def stop(self) -> None:
        self._timer.stop()
