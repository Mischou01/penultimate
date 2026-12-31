"""This week's writing, for the Start page: strokes per day and where they went.

Only pages edited since the start of last week can hold a stroke made since
then, so only those are read. A page counts as written in when it has a stroke
from this week or was last edited this week (typing leaves no stroke times).
Run off the GUI thread: every candidate page file is parsed.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path


@dataclass(frozen=True)
class WeekStats:
    monday: date
    strokes: tuple[int, ...]  # Monday to Sunday
    # Last week's strokes up to the same weekday as today: a fair comparison
    # for a week that is not over yet.
    last_week_so_far: int
    pages: int
    sections: tuple[tuple[str, int], ...]  # pages written in, most first

    @property
    def total(self) -> int:
        return sum(self.strokes)


def monday_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _stamp(day: date) -> float:
    return datetime.combine(day, time()).timestamp()


def scan(pages: list[tuple[str, str, float]], today: date | None = None) -> WeekStats:
    """*pages* are (section title, page file, last edited stamp)."""
    today = today or date.today()
    monday = monday_of(today)
    last_monday = monday - timedelta(days=7)
    this_from, until = _stamp(monday), _stamp(monday + timedelta(days=7))
    last_from = _stamp(last_monday)
    last_until = _stamp(last_monday + timedelta(days=today.weekday() + 1))
    strokes = [0] * 7
    last_week = 0
    sections: Counter[str] = Counter()
    for section, file, edited in pages:
        if edited < last_from or not file:
            continue
        written = this_from <= edited < until
        try:
            data = json.loads(Path(file).read_bytes())
        except (OSError, ValueError):
            data = None
        # Both dates the same: made, and never edited since (an example page).
        written = written and (data or {}).get("created_at") != edited
        for stroke in (data or {}).get("strokes") or []:
            try:
                made = float(stroke.get("created_at") or 0.0)
            except (AttributeError, TypeError, ValueError):
                continue
            if this_from <= made < until:
                strokes[(datetime.fromtimestamp(made).date() - monday).days] += 1
                written = True
            elif last_from <= made < last_until:
                last_week += 1
        if written:
            sections[section] += 1
    return WeekStats(
        monday=monday,
        strokes=tuple(strokes),
        last_week_so_far=last_week,
        pages=sum(sections.values()),
        sections=tuple(sections.most_common()),
    )
