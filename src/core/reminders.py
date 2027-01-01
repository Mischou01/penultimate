"""Desktop notifications: before each event of the notebook's schedule, and
once a day about to-dos that have waited for over a week.

The phone app does the same with the same rules (``data/Reminders.kt`` on the
android branch). Here they only come while the app is running.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

from PySide6.QtCore import QObject, QTimer

from ..io import agenda as agenda_io
from .notifier import Notifier
from .preferences import get_pref, set_pref

_DAY = 24 * 60
MAX_LEAD = 30 * _DAY  # minutes before an event
_LEAD_PART = r"(\d{1,5}(?:[.,]\d{1,5})?)\s*(m|mins?|minutes?|h|hrs?|hours?|d|days?)"
_LEAD = re.compile(rf"{_LEAD_PART}(?:\s*(?:,|and)?\s*{_LEAD_PART})*", re.IGNORECASE)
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


def parse_lead(text: str) -> int | None:
    """Minutes before an event — "45", "2 hours", "1h 30m", "at the start" — or None."""
    text = text.strip().lower().removesuffix("before").strip()
    if text in ("at the start", "start"):
        return 0
    if re.fullmatch(r"[0-9]+", text):
        text += "m"
    if not _LEAD.fullmatch(text):
        return None
    size = {"m": 1, "h": 60, "d": _DAY}
    minutes = round(sum(
        float(number.replace(",", ".")) * size[unit[0]]
        for number, unit in re.findall(_LEAD_PART, text)
    ))
    return minutes if minutes <= MAX_LEAD else None


def lead_text(minutes: int) -> str:
    """The largest unit that says it in a whole number: "90 minutes", "2 days"."""
    if minutes == 0:
        return "At the start"
    size, unit = next(
        (size, unit) for size, unit in ((_DAY, "day"), (60, "hour"), (1, "minute"))
        if minutes % size == 0
    )
    count = minutes // size
    return f"{count} {unit}" + ("s" if count != 1 else "")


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
    at = begins - timedelta(minutes=lead)
    times = f"{clock(start)} – {clock(end)}" if end > start else clock(start)
    if at.date() != day:
        times = f"{day:%a} {day.day} {day:%b}, {times}"
    return Reminder(
        f"{event.uid}/{day.isoformat()}/{start}",
        day,
        at,
        begins,
        midnight + timedelta(minutes=max(end, start + 1)),
        event.title.strip() or "Event",
        " · ".join(part for part in (times, event.location.strip()) if part),
    )


def plan(
    agenda: agenda_io.Agenda, now: datetime, lead: int | None, todo_minute: int | None = None
) -> tuple[list[Reminder], datetime | None]:
    """What is due at *now*, and when the next one is (if that is by tomorrow).
    None for *lead* or *todo_minute* leaves out events or to-dos."""
    reminders: list[Reminder] = []
    for ahead in range(-1, 2 + -(-(lead or 0) // _DAY)):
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
        told_todos = get_pref("todo_reminder_day")
        told = set(get_pref("event_reminders_told").splitlines())
        new = [
            r for r in due
            if r.key not in self._shown
            and not (r.day.isoformat() == told_todos if r.todos else r.key in told)
        ]
        for gone in self._shown - keys:
            self._notifier.withdraw(gone)
        self._shown = keys
        for reminder in new:
            self._notifier.show(reminder)
            if reminder.todos:
                set_pref("todo_reminder_day", reminder.day.isoformat())
        if events := {r.key for r in new if not r.todos}:
            today = date.today().isoformat()
            kept = {key for key in told if key.rsplit("/", 2)[1] >= today}
            set_pref("event_reminders_told", "\n".join(sorted(kept | events)))

    def stop(self) -> None:
        self._timer.stop()
