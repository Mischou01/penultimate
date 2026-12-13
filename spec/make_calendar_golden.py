"""Record how the desktop reads other calendars' iCal feeds, for the phone's
port (android/format/.../calendar/Ical.kt).

``spec/fixtures/calendar_expand.json`` holds, per feed, read in a given time
zone over a window of days, what ``io.calendars.expand`` makes of it: each
day's events as ``[title, start minute, end minute, all day]``.

    .venv/bin/python spec/make_calendar_golden.py
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.io import calendars as cal_io  # noqa: E402

OUT = Path(__file__).resolve().parent / "fixtures" / "calendar_expand.json"


def _feed(*events: str, head: str = "") -> str:
    body = "".join(f"BEGIN:VEVENT\r\n{e.strip()}\r\nEND:VEVENT\r\n" for e in events)
    return f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//spec//EN\r\n{head}{body}END:VCALENDAR\r\n"


SCHOOL = _feed(
    """UID:maths
DTSTART;TZID=Europe/Berlin:20261214T080000
DTEND;TZID=Europe/Berlin:20261214T093000
RRULE:FREQ=WEEKLY;BYDAY=MO,WE
EXDATE;TZID=Europe/Berlin:20261216T080000
SUMMARY:Maths
LOCATION:Room 12""",
    """UID:maths
RECURRENCE-ID;TZID=Europe/Berlin:20261221T080000
DTSTART;TZID=Europe/Berlin:20261221T100000
DTEND;TZID=Europe/Berlin:20261221T113000
SUMMARY:Maths (moved)""",
    """UID:ny
DTSTART:20261215T170000Z
DTEND:20261215T180000Z
SUMMARY:Call New York""",
    """UID:trip
DTSTART;VALUE=DATE:20261217
DTEND;VALUE=DATE:20261219
SUMMARY:Trip""",
    """UID:late
DTSTART:20261218T230000
DTEND:20261219T013000
SUMMARY:Night shift""",
    """UID:gone
DTSTART:20261215T120000
DTEND:20261215T130000
STATUS:CANCELLED
SUMMARY:Cancelled lunch""",
    """UID:long
DTSTART;TZID=Europe/Berlin:20261219T180000
DTEND;TZID=Europe/Berlin:20261221T090000
SUMMARY:Weekend away""",
    """UID:folded
DTSTART:20261222T140000
DURATION:PT45M
SUMMARY:A title that goes on for so long that the feed folds it onto a second
  line\\, with a comma""",
)

GOOGLE = _feed(
    """UID:standup
DTSTART:20261214T093000
DTEND:20261214T094500
RRULE:FREQ=DAILY;BYDAY=MO,TU,WE,TH,FR;UNTIL=20261222T235959
SUMMARY:Stand-up""",
    """UID:utc
DTSTART:20261216T150000Z
DTEND:20261216T160000Z
SUMMARY:Review""",
    head="X-WR-CALNAME:Work\r\nX-WR-TIMEZONE:America/New_York\r\n",
)

RULES = _feed(
    """UID:second-tuesday
DTSTART;TZID=Europe/Zurich:20261208T190000
DTEND;TZID=Europe/Zurich:20261208T210000
RRULE:FREQ=MONTHLY;BYDAY=2TU
SUMMARY:Club""",
    """UID:birthday
DTSTART;VALUE=DATE:20230105
RRULE:FREQ=YEARLY
SUMMARY:Birthday""",
    """UID:fortnight
DTSTART;TZID=Europe/Zurich:20261202T070000
DTEND;TZID=Europe/Zurich:20261202T080000
RRULE:FREQ=WEEKLY;INTERVAL=2;COUNT=4
SUMMARY:Run""",
    """UID:no-end
DTSTART;TZID=Europe/Zurich:20261210T120000
SUMMARY:Reminder""",
    """UID:weekly-all-day
DTSTART;VALUE=DATE:20261201
RRULE:FREQ=WEEKLY
EXDATE;VALUE=DATE:20261215
SUMMARY:Bins""",
    """UID:last-day
DTSTART;TZID=Europe/Zurich:20261130T170000
DURATION:PT1H
RRULE:FREQ=MONTHLY;BYMONTHDAY=-1
SUMMARY:Invoices""",
)

DST = _feed(
    """UID:yoga
DTSTART;TZID=Europe/Berlin:20270322T090000
DTEND;TZID=Europe/Berlin:20270322T100000
RRULE:FREQ=WEEKLY
SUMMARY:Yoga""",
    """UID:call
DTSTART:20270322T080000Z
DTEND:20270322T083000Z
RRULE:FREQ=WEEKLY
SUMMARY:Call""",
)

CASES = [
    ("school in Berlin", SCHOOL, "Europe/Berlin", "2026-12-14", "2026-12-28"),
    ("school in New York", SCHOOL, "America/New_York", "2026-12-14", "2026-12-24"),
    ("google with its own zone", GOOGLE, "Europe/Berlin", "2026-12-14", "2026-12-24"),
    ("rules", RULES, "Europe/Zurich", "2026-12-01", "2027-02-01"),
    ("over the clock change", DST, "Europe/Berlin", "2027-03-20", "2027-04-06"),
]


def build() -> list[dict]:
    out = []
    for name, ics, zone, first, last in CASES:
        days = cal_io.expand(
            cal_io.parse(ics.encode()), date.fromisoformat(first), date.fromisoformat(last), tz=ZoneInfo(zone)
        )
        out.append({
            "name": name,
            "zone": zone,
            "first": first,
            "last": last,
            "ics": ics,
            "days": {
                d.isoformat(): [[e.title, e.start, e.end, e.all_day] for e in events]
                for d, events in sorted(days.items())
            },
        })
    return out


def main() -> None:
    OUT.write_text(json.dumps(build(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
