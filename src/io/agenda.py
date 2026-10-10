"""The Start page's to-do list and today's schedule, in ``agenda.json``.

One file per notebook, in the notebook folder, so it travels with sync. The
to-do list is a running one: an item stays until it is ticked, and a ticked
item stays (struck through) for the rest of that day, then goes. Events belong
to a day; only today's and later ones are kept.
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


@dataclass(frozen=True)
class Event:
    day: str  # ISO date
    start: int  # minutes after midnight
    end: int
    title: str
    uid: str = field(default_factory=lambda: uuid.uuid4().hex)
    edited: float = field(default_factory=time.time)


@dataclass
class Agenda:
    todos: list[Todo] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)

    # ── reading ──────────────────────────────────────────────────────

    def visible_todos(self, today: date | None = None) -> list[Todo]:
        today = today or date.today()
        return [t for t in self.todos if not t.done_at or _day(t.done_at) >= today]

    def events_on(self, day: date | None = None) -> list[Event]:
        iso = (day or date.today()).isoformat()
        return sorted((e for e in self.events if e.day == iso), key=lambda e: e.start)

    # ── editing ──────────────────────────────────────────────────────

    def add_todo(self, text: str) -> Todo:
        todo = Todo(text=text)
        self.todos.append(todo)
        return todo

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

    def _swap_todo(self, uid: str, **changes) -> None:
        self.todos = [
            replace(t, edited=time.time(), **changes) if t.uid == uid else t for t in self.todos
        ]

    # ── on disk ──────────────────────────────────────────────────────

    def to_dict(self, today: date | None = None) -> dict:
        """What is saved: the past is left behind on the way out."""
        today = today or date.today()
        return {
            "version": 1,
            "todos": [asdict(t) for t in self.visible_todos(today)],
            "events": [asdict(e) for e in self.events if e.day >= today.isoformat()],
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
    return kind(**{k: v for k, v in item.items() if k in names})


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


def load(workspace_path: Path | str) -> Agenda:
    try:
        data = json.loads(path_for(workspace_path).read_bytes())
    except FileNotFoundError:
        return Agenda()
    except (OSError, ValueError) as exc:
        print(f"Agenda unreadable, starting empty: {exc}")
        return Agenda()
    try:
        return Agenda.from_dict(data)
    except (TypeError, ValueError, AttributeError) as exc:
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
