"""Templates that start by themselves: "after each lecture, start a page in …".

One small file per rule in ``.templates/rules/``, so two devices changing
different rules never meet in one file. A rule remembers the last time it was
dealt with (``done``); that travels with it, so a page started on one device is
not offered again on the other.

An event is matched by its title rather than its uid: another calendar gives
every lecture of a series a uid of its own.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path

from .agenda import Event
from .file_io import _atomic_write_json
from .templates import TEMPLATES_DIR

RULES_DIR = "rules"

# What starts one.
EVENT_BEFORE, EVENT_STARTS, EVENT_ENDS, LAST_EVENT = "before", "starts", "ends", "last"
DAY = "day"
PAGE_AGES, PAGE_COUNT, QUIET = "ages", "count", "quiet"
NAMES_EVENT = (EVENT_BEFORE, EVENT_STARTS, EVENT_ENDS)
WATCHES_SECTION = (PAGE_AGES, PAGE_COUNT, QUIET)
_SPANS = {1: "1 day", 3: "3 days", 7: "1 week", 14: "2 weeks", 30: "30 days"}
# How much of it, for those that need a number: minutes, days, pages, days.
AMOUNTS: dict[str, dict[int, str]] = {
    EVENT_BEFORE: {
        10: "10 minutes", 30: "30 minutes", 60: "1 hour", 120: "2 hours", 1440: "1 day",
    },
    PAGE_AGES: _SPANS,
    PAGE_COUNT: {3: "3", 5: "5", 10: "10", 20: "20"},
    QUIET: _SPANS,
}
# The days one can come round on: these, or a weekday as "0" (Monday) to "6".
DAYS: dict[str, str] = {
    "daily": "every day",
    "weekdays": "every weekday",
    **{str(i): f"every {name}" for i, name in enumerate(
        ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
    )},
    "month": "the first of the month",
    "month_end": "the last day of the month",
}
# What it does.
NEW_PAGE, ADD = "page", "add"
# A missed one is still worth offering for this long; older ones are let go.
_LOOK_BACK_DAYS = 6
_LOOK_AHEAD_DAYS = 35

EventsOn = Callable[[date], Iterable[Event]]


@dataclass(frozen=True)
class World:
    """What rules look at."""

    events_on: EventsOn
    # Of a section, or with "" of them all: when each page was made. Those a
    # rule made are left out, or it would answer its own pages for ever.
    pages_made: Callable[[str], list[datetime]] = lambda _section: []
    last_written: Callable[[str], datetime | None] = lambda _section: None


@dataclass(frozen=True)
class Rule:
    template: str
    when: str = EVENT_ENDS
    event: str = ""  # the event's title, or "" for any
    day: str = "0"
    at: int = 0  # minutes into that day
    amount: int = 0  # see AMOUNTS
    source: str = ""  # the section watched, or "" for all
    action: str = NEW_PAGE
    section: str = ""  # where a new page goes
    page: str = ""  # what is added to
    ask: bool = True  # wait on the Start page, rather than do it straight away
    on: bool = True
    done: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    made: tuple[str, ...] = ()  # the pages it made, the latest of them
    uid: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    def moments(self, day: date, world: World) -> list[datetime]:
        """When on *day* this comes due."""
        midnight = datetime.combine(day, time())
        amount = max(1, self.amount)
        if self.when == DAY:
            due = (
                self.day == "daily"
                or (self.day == "weekdays" and day.weekday() < 5)
                or (self.day == "month" and day.day == 1)
                or (self.day == "month_end" and (day + timedelta(days=1)).day == 1)
                or self.day == str(day.weekday())
            )
            return [midnight + timedelta(minutes=self.at)] if due else []
        if self.when in NAMES_EVENT:
            lead = amount if self.when == EVENT_BEFORE else 0
            wanted = _key(self.event)
            found = []
            for ahead in range(lead // 1440 + 2 if lead else 1):
                for event in world.events_on(day + timedelta(days=ahead)):
                    if not wanted or _key(event.title) == wanted:
                        minutes = event.end if self.when == EVENT_ENDS else event.start
                        found.append(midnight + timedelta(days=ahead, minutes=minutes - lead))
            return sorted(moment for moment in found if not lead or moment.date() == day)
        if self.when == LAST_EVENT:
            ends = [event.end for event in world.events_on(day)]
            return [midnight + timedelta(minutes=max(ends))] if ends else []
        if self.when == PAGE_AGES:
            # Once a day, however many pages that day saw.
            made_on = day - timedelta(days=amount)
            return [midnight] if any(m.date() == made_on for m in world.pages_made(self.source)) else []
        if self.when == PAGE_COUNT:
            each = sorted(world.pages_made(self.source))[amount - 1 :: amount]
            return [moment for moment in each if moment.date() == day]
        if self.when == QUIET:
            last = world.last_written(self.source)
            moment = last + timedelta(days=amount) if last is not None else None
            return [moment] if moment is not None and moment.date() == day else []
        return []

    def day_of(self, moment: datetime) -> date:
        """The date a page made for *moment* is about: a page made ahead of an
        event is about the event's day."""
        if self.when == EVENT_BEFORE:
            moment += timedelta(minutes=max(1, self.amount))
        return moment.date()

    def due(self, now: datetime, world: World) -> datetime | None:
        """The latest time this came due and has not been dealt with.

        Only the latest: a week away should not leave five pages waiting.
        """
        try:
            done = datetime.fromisoformat(self.done)
        except ValueError:
            done = now
        for back in range(_LOOK_BACK_DAYS + 1):
            day = now.date() - timedelta(days=back)
            for moment in reversed(self.moments(day, world)):
                if moment <= now:
                    return moment if moment > done else None
        return None

    def next(self, now: datetime, world: World) -> datetime | None:
        """The next time this comes due; None if not in the weeks ahead."""
        for ahead in range(_LOOK_AHEAD_DAYS + 1):
            for moment in self.moments(now.date() + timedelta(days=ahead), world):
                if moment > now:
                    return moment
        return None


def _key(title: str) -> str:
    return " ".join(title.split()).casefold()


def _dir(workspace_path: Path | str) -> Path:
    return Path(workspace_path) / TEMPLATES_DIR / RULES_DIR


def list_rules(workspace_path: Path | str | None) -> list[Rule]:
    if not workspace_path:
        return []
    found = []
    for path in sorted(_dir(workspace_path).glob("*.json")):
        try:
            rule = rule_from_dict(path.stem, json.loads(path.read_bytes()))
        except (OSError, ValueError, AttributeError):
            continue  # half-synced: it is back on the next look
        if rule is not None:
            found.append(rule)
    return found


def rule_from_dict(uid: str, data: dict) -> Rule | None:
    known = Rule.__dataclass_fields__
    kept = {k: v for k, v in data.items() if k in known}
    try:
        rule = Rule(**{**kept, "uid": uid, "made": tuple(data.get("made") or ())})
    except TypeError:
        return None
    texts, numbers = (rule.done, rule.event, rule.source), (rule.at, rule.amount)
    good = all(isinstance(t, str) for t in texts) and all(isinstance(n, int) for n in numbers)
    return rule if good else None


def save_rule(workspace_path: Path | str, rule: Rule) -> None:
    data = asdict(rule)
    data.pop("uid")
    _atomic_write_json(_dir(workspace_path) / f"{rule.uid}.json", data, separators=(",", ":"))


def delete_rule(workspace_path: Path | str, uid: str) -> None:
    (_dir(workspace_path) / f"{uid}.json").unlink(missing_ok=True)


def sentence(rule: Rule, *, section: str = "", page: str = "", source: str = "") -> str:
    """*rule* in words, without the template's name. *source* is the section
    it watches."""
    amount = AMOUNTS.get(rule.when, {}).get(rule.amount, str(rule.amount))
    event = rule.event or "any event"
    where = f"in {source or 'a section that is gone'}" if rule.source else "in any section"
    if rule.when == DAY:
        lead = DAYS.get(rule.day, "a day")
        if rule.day.startswith("month"):
            lead = f"on {lead}"
        lead += f" at {clock(rule.at)}" if rule.at else ""
    else:
        lead = {
            EVENT_BEFORE: f"{amount} before {event}",
            EVENT_STARTS: f"when {event} starts",
            EVENT_ENDS: f"after {event}",
            LAST_EVENT: "after the last event of the day",
            PAGE_AGES: f"{amount} after a new page {where}",
            PAGE_COUNT: f"after every {amount} new pages {where}",
            QUIET: f"after {amount} without writing {where}",
        }.get(rule.when, "never")
    lead = lead[0].upper() + lead[1:]
    if rule.action == ADD:
        return f"{lead}, add it to {page or 'a page that is gone'}"
    return f"{lead}, start a page in {section or 'a section that is gone'}"


def clock(minutes: int) -> str:
    return f"{minutes // 60:02}:{minutes % 60:02}"
