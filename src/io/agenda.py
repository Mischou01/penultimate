"""The Start page's to-do list and today's schedule, in ``agenda.json``.

One file per notebook, in the notebook folder, so it travels with sync. The
to-do list is a running one: an item stays until it is ticked, and a ticked
item stays (struck through) for the rest of that day, then goes. Events belong
to a day; only today's and later ones are kept, and a repeating event for as
long as it repeats.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime
from pathlib import Path

from .file_io import _atomic_write_json

FILE_NAME = "agenda.json"


@dataclass(frozen=True)
class Todo:
    text: str
    done_at: float = 0.0
    uid: str = field(default_factory=lambda: uuid.uuid4().hex)
    edited: float = field(default_factory=time.time)
    # Where it sits in the list. A number of its own rather than the list's
    # order, so a move on one device survives a merge with an edit on another.
    rank: float = 0.0
    # When it was first written down; one from before this was kept starts at
    # its last change. An edit leaves it alone, so it tells how long one waits.
    created: float = 0.0

    def __post_init__(self) -> None:
        if not self.created:
            object.__setattr__(self, "created", self.edited)


REPEATS = ("day", "week", "month", "year")


@dataclass(frozen=True)
class Event:
    day: str  # ISO date
    start: int  # minutes after midnight
    end: int
    title: str
    uid: str = field(default_factory=lambda: uuid.uuid4().hex)
    edited: float = field(default_factory=time.time)
    location: str = ""
    notes: str = ""
    # "" or one of REPEATS, every *every* of them from *day* on, except *skip*.
    repeat: str = ""
    every: int = 1
    skip: tuple[str, ...] = ()

    def occurs_on(self, day: date) -> bool:
        if self.repeat not in REPEATS:
            return day.isoformat() == self.day
        if day.isoformat() in self.skip:
            return False
        first = date.fromisoformat(self.day)
        if day < first:
            return False
        every = max(1, int(self.every))
        if self.repeat in ("day", "week"):
            step = every * (7 if self.repeat == "week" else 1)
            return (day - first).days % step == 0
        if self.repeat == "month":
            months = (day.year - first.year) * 12 + day.month - first.month
            return day.day == first.day and months % every == 0
        # The 29th of February comes round in leap years only.
        return (day.month, day.day) == (first.month, first.day) and (day.year - first.year) % every == 0

    def repeat_words(self) -> str:
        """"Every week", "Every 2 months"; "" when it does not repeat."""
        if self.repeat not in REPEATS:
            return ""
        every = max(1, int(self.every))
        return f"Every {self.repeat}" if every == 1 else f"Every {every} {self.repeat}s"


@dataclass
class Agenda:
    todos: list[Todo] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)

    # ── reading ──────────────────────────────────────────────────────

    def visible_todos(self, today: date | None = None) -> list[Todo]:
        today = today or date.today()
        kept = [t for t in self.todos if not t.done_at or _day(t.done_at) >= today]
        return sorted(kept, key=lambda t: t.rank)  # stable: unranked keep the file's order

    def waiting_todos(self, since: float) -> list[Todo]:
        """The open ones written down at *since* or before."""
        return [t for t in self.visible_todos() if not t.done_at and t.created <= since]

    def events_on(self, day: date | None = None) -> list[Event]:
        day = day or date.today()
        return sorted((e for e in self.events if e.occurs_on(day)), key=lambda e: e.start)

    # ── editing ──────────────────────────────────────────────────────

    def add_todo(self, text: str) -> Todo:
        """A new to-do, at the top of the list."""
        todo = Todo(text=text, rank=min((t.rank for t in self.todos), default=0.0) - 1.0)
        self.todos.append(todo)
        return todo

    def move_todo(self, uid: str, before: str | None) -> None:
        """Put *uid* just above *before*, or at the end with None."""
        order = [t for t in self.visible_todos() if t.uid != uid]
        if len({t.rank for t in self.todos}) < len(self.todos):
            # Ranks that tie (older files have none) are spread out first. Not
            # an edit: only the moved one's should win a merge.
            ranks = {t.uid: float(i) for i, t in enumerate(self.visible_todos())}
            self.todos = [replace(t, rank=ranks.get(t.uid, t.rank)) for t in self.todos]
            order = [t for t in self.visible_todos() if t.uid != uid]
        at = next((i for i, t in enumerate(order) if t.uid == before), len(order))
        above = order[at - 1].rank if at > 0 else None
        below = order[at].rank if at < len(order) else None
        if above is None and below is None:
            return
        rank = below - 1.0 if above is None else above + 1.0 if below is None else (above + below) / 2
        self._swap_todo(uid, rank=rank)

    def set_done(self, uid: str, done: bool) -> None:
        self._swap_todo(uid, done_at=time.time() if done else 0.0)

    def rename_todo(self, uid: str, text: str) -> None:
        self._swap_todo(uid, text=text)

    def remove_todo(self, uid: str) -> None:
        self.todos = [t for t in self.todos if t.uid != uid]

    def add_event(self, start: int, end: int, title: str, day: date | None = None) -> Event:
        event = Event(day=(day or date.today()).isoformat(), start=start, end=end, title=title)
        self.events.append(event)
        return event

    def update_event(self, uid: str, **changes) -> None:
        self.events = [
            replace(e, edited=time.time(), **changes) if e.uid == uid else e for e in self.events
        ]

    def remove_event(self, uid: str) -> None:
        self.events = [e for e in self.events if e.uid != uid]

    def skip_day(self, uid: str, day: date | None = None) -> None:
        """Leave one day out of a repeating event; a one-off goes altogether."""
        event = next((e for e in self.events if e.uid == uid), None)
        if event is None:
            return
        if event.repeat in REPEATS:
            self.update_event(uid, skip=(*event.skip, (day or date.today()).isoformat()))
        else:
            self.remove_event(uid)

    def _swap_todo(self, uid: str, **changes) -> None:
        self.todos = [
            replace(t, edited=time.time(), **changes) if t.uid == uid else t for t in self.todos
        ]

    # ── on disk ──────────────────────────────────────────────────────

    def to_dict(self, today: date | None = None) -> dict:
        """What is saved: the past is left behind on the way out."""
        today = today or date.today()
        iso = today.isoformat()
        events = []
        for e in self.events:
            if e.day >= iso or e.repeat in REPEATS:
                item = asdict(e)
                item["skip"] = [d for d in e.skip if d >= iso]
                events.append(item)
        return {
            "version": 1,
            "todos": [asdict(t) for t in self.visible_todos(today)],
            "events": events,
        }

    @classmethod
    def from_dict(cls, data: dict) -> Agenda:
        return cls(
            todos=[_build(Todo, item) for item in data.get("todos") or []],
            events=[_build(Event, item) for item in data.get("events") or []],
        )


def _day(stamp: float) -> date:
    return datetime.fromtimestamp(stamp).date()


def _build(kind, item: dict):
    names = kind.__dataclass_fields__
    values = {k: v for k, v in item.items() if k in names}
    if "skip" in values:
        values["skip"] = tuple(values["skip"] or ())
    return kind(**values)


_TIME = r"(\d{1,2})(?:[:.h](\d{2}))?\s*(am|pm)?"
_RANGE = re.compile(rf"{_TIME}\s*(?:-|–|—|to)\s*{_TIME}", re.IGNORECASE)
_SINGLE = re.compile(_TIME, re.IGNORECASE)


def _minutes(hour: str, minute: str | None, meridiem: str | None) -> int | None:
    h, m = int(hour), int(minute or 0)
    if meridiem:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if meridiem.lower() == "pm" else 0)
    if h > 24 or m > 59 or (h == 24 and m):
        return None
    return h * 60 + m


def parse_clock(text: str) -> int | None:
    """Minutes after midnight for one time of day — "14:30", "9", "2:30pm" — or None."""
    match = _SINGLE.fullmatch(text.strip())
    return _minutes(*match.group(1, 2, 3)) if match else None


def _time_span(text: str) -> tuple[int, int] | None:
    """*text* as a whole is a time or a range of them: "14:30", "9-10:15", "3pm"."""
    text = text.strip()
    match = _RANGE.fullmatch(text)
    if match:
        start = _minutes(*match.group(1, 2, 3))
        end = _minutes(*match.group(4, 5, 6))
        if start is None or end is None:
            return None
        return start, end if end > start else min(start + 60, 24 * 60)
    match = _SINGLE.fullmatch(text)
    # A bare number is too likely to be part of the title ("3 chapters").
    if match and (match.group(2) or match.group(3)):
        start = _minutes(*match.group(1, 2, 3))
        if start is not None:
            return start, min(start + 60, 24 * 60)
    return None


def parse_event(text: str, default_start: int) -> tuple[int, int, str] | None:
    """(start, end, title) from what was typed, or None when there is no title.

    A time or range may lead or trail the title; without one the event starts
    at *default_start* and lasts an hour.
    """
    words = text.split()
    for cut in range(min(4, len(words)), 0, -1):
        span = _time_span(" ".join(words[:cut]))
        rest = words[cut:]
        if span is None:
            span = _time_span(" ".join(words[-cut:]))
            rest = words[:-cut]
            # "Call at 3pm": the "at" went with the time.
            if rest and rest[-1].lower() in ("at", "@"):
                rest = rest[:-1]
        if span is not None and rest:
            return (*span, " ".join(rest))
    title = text.strip()
    if not title:
        return None
    return default_start, min(default_start + 60, 24 * 60), title


def path_for(workspace_path: Path | str) -> Path:
    return Path(workspace_path) / FILE_NAME


def load(workspace_path: Path | str, *, strict: bool = False) -> Agenda:
    """The notebook's agenda; empty when there is none. *strict* raises on a
    file that cannot be read rather than starting empty, for a writer that
    would otherwise save that empty list over it."""
    try:
        data = json.loads(path_for(workspace_path).read_bytes())
    except FileNotFoundError:
        return Agenda()
    except (OSError, ValueError) as exc:
        if strict:
            raise
        print(f"Agenda unreadable, starting empty: {exc}")
        return Agenda()
    try:
        return Agenda.from_dict(data)
    except (TypeError, ValueError, AttributeError) as exc:
        if strict:
            raise ValueError(f"agenda.json is malformed: {exc}") from exc
        print(f"Agenda malformed, starting empty: {exc}")
        return Agenda()


def save(workspace_path: Path | str, agenda: Agenda) -> None:
    _atomic_write_json(path_for(workspace_path), agenda.to_dict(), indent=1)


def merge(base: dict | None, ours: dict, theirs: dict) -> dict:
    """Both devices changed the agenda: keep both sides' edits.

    Per list, by uid. Gone from one side but in the base means removed there,
    and stays removed; on both sides, the later edit wins; new on either side,
    it is kept. The order is ours, with theirs' new items after.
    """
    out = dict(ours)
    for key in ("todos", "events"):
        base_ids = {item["uid"] for item in (base or {}).get(key) or []}
        mine = {item["uid"]: item for item in ours.get(key) or []}
        other = {item["uid"]: item for item in theirs.get(key) or []}
        merged = []
        for uid, item in mine.items():
            if uid in other:
                merged.append(max(item, other[uid], key=lambda i: i.get("edited", 0.0)))
            elif uid not in base_ids:
                merged.append(item)  # new here
        merged += [item for uid, item in other.items() if uid not in mine and uid not in base_ids]
        out[key] = merged
    return out
