"""Other calendars' events, shown beside the notebook's own on the Start page.

The list of calendars belongs to the app, not to one notebook: each device
keeps it, and every notebook carries a copy as ``calendars.json``, which is how
it reaches the other devices (the notebook is what syncs). Opening a notebook
or syncing one merges its copy into the device's list and back. A calendar
shows in every notebook unless it is limited to some of them.

The list holds a name, a colour and what kind of source each calendar is.
Never a link: a private iCal address is a password in all but name, and the
notebook goes to the cloud. Each device keeps its own links (in the keyring),
its own copy of each feed and which calendars it hides. One that has no link
here yet is listed, waiting for it, and shows nothing.

Outside events are only read, never written into ``agenda.json``.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, tzinfo
from pathlib import Path

from .agenda import Event
from .file_io import _atomic_write_json

FILE_NAME = "calendars.json"

# A calendar's colour unless one is chosen: the first one no calendar has yet.
COLOURS = {
    "#d9774b": "Terracotta",
    "#5f9e6e": "Sage",
    "#a066b0": "Plum",
    "#c9a227": "Ochre",
    "#3f9c9c": "Teal",
    "#d0627f": "Rose",
    "#7489c4": "Periwinkle",
    "#8c7a5b": "Taupe",
}
PALETTE = tuple(COLOURS)

_MAX_FEED_BYTES = 20 * 1024 * 1024
_TIMEOUT_S = 30
_UNTITLED = "(No title)"


# ── The list, in the notebook ────────────────────────────────────────


@dataclass(frozen=True)
class Calendar:
    """One calendar of an account. An iCal link is an account with one."""

    uid: str
    name: str
    colour: str
    # The notebooks (by uid) it shows in; none means all of them.
    notebooks: tuple[str, ...] = ()


@dataclass(frozen=True)
class Account:
    uid: str
    kind: str  # "ical" so far; "caldav" and "google" later
    calendars: tuple[Calendar, ...]
    edited: float = field(default_factory=time.time)
    # Whatever a newer app wrote that this one doesn't know: kept, not stripped.
    extras: tuple[tuple[str, object], ...] = ()

    @property
    def secret_name(self) -> str:
        """The keyring entry this device keeps the account's link or password in."""
        return f"calendar-{self.uid}"


@dataclass
class Calendars:
    accounts: list[Account] = field(default_factory=list)
    # Account uid → when it was removed, so an older copy can't bring it back.
    removed: dict[str, float] = field(default_factory=dict)
    # The notebooks the list has been in: uid → {"title", "edited"}, to name them.
    notebooks: dict[str, dict] = field(default_factory=dict)

    def all(self) -> list[tuple[Account, Calendar]]:
        return [(a, c) for a in self.accounts for c in a.calendars]

    def find(self, calendar_uid: str) -> tuple[Account, Calendar] | None:
        return next(((a, c) for a, c in self.all() if c.uid == calendar_uid), None)

    def next_colour(self) -> str:
        used = {c.colour for _a, c in self.all()}
        return next((c for c in PALETTE if c not in used), PALETTE[len(used) % len(PALETTE)])

    def add_ical(self, name: str) -> Account:
        uid = uuid.uuid4().hex
        account = Account(uid=uid, kind="ical", calendars=(Calendar(uid, name, self.next_colour()),))
        self.accounts.append(account)
        return account

    def change(self, calendar_uid: str, **changes) -> None:
        """Rename or recolour a calendar, or choose the notebooks it shows in."""
        self.accounts = [
            replace(a, edited=time.time(), calendars=tuple(
                replace(c, **changes) if c.uid == calendar_uid else c for c in a.calendars
            )) if any(c.uid == calendar_uid for c in a.calendars) else a
            for a in self.accounts
        ]

    def remove_account(self, account_uid: str) -> None:
        self.accounts = [a for a in self.accounts if a.uid != account_uid]
        self.removed[account_uid] = time.time()

    def met(self, notebook_uid: str, title: str) -> None:
        """The list is in this notebook: know it by its title."""
        known = self.notebooks.get(notebook_uid)
        if notebook_uid and (known is None or known.get("title") != title):
            self.notebooks[notebook_uid] = {"title": title, "edited": time.time()}

    @staticmethod
    def shows_in(calendar: Calendar, notebook_uid: str) -> bool:
        return not calendar.notebooks or notebook_uid in calendar.notebooks

    def to_dict(self) -> dict:
        return {
            "version": 1,
            "accounts": [_account_dict(a) for a in self.accounts],
            "removed": dict(sorted(self.removed.items())),
            "notebooks": dict(sorted(self.notebooks.items())),
        }

    @classmethod
    def from_dict(cls, data: dict) -> Calendars:
        return cls(
            accounts=[_build_account(item) for item in data.get("accounts") or []],
            removed={str(k): float(v) for k, v in (data.get("removed") or {}).items()},
            notebooks={str(k): dict(v) for k, v in (data.get("notebooks") or {}).items() if isinstance(v, dict)},
        )


def _account_dict(account: Account) -> dict:
    return {
        **dict(account.extras),
        "uid": account.uid,
        "kind": account.kind,
        "edited": account.edited,
        "calendars": [
            {"uid": c.uid, "name": c.name, "colour": c.colour, **({"notebooks": list(c.notebooks)} if c.notebooks else {})}
            for c in account.calendars
        ],
    }


def _build_account(item: dict) -> Account:
    known = ("uid", "kind", "edited", "calendars")
    return Account(
        uid=str(item["uid"]),
        kind=str(item.get("kind") or "ical"),
        edited=float(item.get("edited") or 0.0),
        calendars=tuple(
            Calendar(str(c["uid"]), str(c.get("name") or ""), str(c.get("colour") or PALETTE[0]),
                     tuple(str(n) for n in c.get("notebooks") or ()))
            for c in item.get("calendars") or []
        ),
        extras=tuple((k, v) for k, v in item.items() if k not in known),
    )


def path_for(folder: Path | str) -> Path:
    """The list in a notebook, or the device's own in its calendars folder."""
    return Path(folder) / FILE_NAME


def load(workspace_path: Path | str) -> Calendars:
    try:
        return Calendars.from_dict(json.loads(path_for(workspace_path).read_bytes()))
    except FileNotFoundError:
        return Calendars()
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        print(f"Calendar list unreadable: {exc}")
        return Calendars()


def save(workspace_path: Path | str, calendars: Calendars) -> None:
    _atomic_write_json(path_for(workspace_path), calendars.to_dict(), indent=1)


def combine(ours: dict, theirs: dict) -> dict:
    """Two copies of the list as one: what either has, the later edit of what
    both have, and nothing that either removed.

    No common base is needed, which is what lets copies meet in any order: the
    device's and each notebook's, and two devices' in a sync.
    """
    def later(a: dict, b: dict) -> dict:
        out = dict(a)
        for key, item in b.items():
            out[key] = max(a.get(key, item), item, key=lambda i: float(i.get("edited") or 0.0))
        return out

    removed = dict(ours.get("removed") or {})
    for uid, when in (theirs.get("removed") or {}).items():
        removed[uid] = max(float(when), float(removed.get(uid, 0.0)))
    accounts = later({i["uid"]: i for i in ours.get("accounts") or []}, {i["uid"]: i for i in theirs.get("accounts") or []})
    return {
        **ours, **{k: v for k, v in theirs.items() if k not in ours},
        "accounts": [item for uid, item in accounts.items() if uid not in removed],
        "removed": dict(sorted(removed.items())),
        "notebooks": dict(sorted(later(ours.get("notebooks") or {}, theirs.get("notebooks") or {}).items())),
    }


def merge(base: dict | None, ours: dict, theirs: dict) -> dict:
    """The cloud sync's merge (io/cloud_sync): the base isn't needed, see combine."""
    return combine(ours, theirs)


# ── Fetching a feed ──────────────────────────────────────────────────


class FeedError(Exception):
    """Said in Settings as "Couldn't refresh <calendar>: <this>"."""


def http_url(link: str) -> str:
    """The address to fetch: ``webcal://`` is ``https://``. Raises FeedError
    for anything that isn't a web address."""
    link = link.strip()
    parts = urllib.parse.urlsplit(link)
    scheme = parts.scheme.lower()
    if scheme in ("webcal", "webcals"):
        parts = parts._replace(scheme="https")
    elif scheme not in ("http", "https"):
        raise FeedError("That isn't a web address. iCal links start with https:// or webcal://.")
    if not parts.netloc:
        raise FeedError("That address has no server in it.")
    return urllib.parse.urlunsplit(parts)


@dataclass(frozen=True)
class Fetched:
    data: bytes | None  # None: unchanged since the copy we have
    etag: str = ""
    modified: str = ""


def fetch(link: str, *, etag: str = "", modified: str = "") -> Fetched:
    """The feed at *link*, or None in ``data`` when it hasn't changed since
    the copy *etag* and *modified* describe. Error text never repeats the link."""
    url = http_url(link)
    host = urllib.parse.urlsplit(url).hostname or "the server"
    headers = {"User-Agent": "Penultimate", "Accept": "text/calendar, */*;q=0.5"}
    if etag:
        headers["If-None-Match"] = etag
    if modified:
        headers["If-Modified-Since"] = modified
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_S) as response:
            data = response.read(_MAX_FEED_BYTES + 1)
            if len(data) > _MAX_FEED_BYTES:
                raise FeedError("The calendar is larger than 20 MB.")
            return Fetched(data, response.headers.get("ETag") or "", response.headers.get("Last-Modified") or "")
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return Fetched(None, etag, modified)
        if exc.code in (401, 403):
            raise FeedError(f"{host} refused the link. It may have been reset: copy it again.") from None
        if exc.code in (404, 410):
            raise FeedError(f"{host} has nothing at that link any more.") from None
        raise FeedError(f"{host} answered with an error ({exc.code}).") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError) as exc:
        reason = getattr(exc, "reason", None) or exc
        raise FeedError(f"Couldn't reach {host} ({str(reason)[:80]}).") from None


# ── Reading a feed ───────────────────────────────────────────────────


@dataclass(frozen=True)
class OutsideEvent(Event):
    """An event from another calendar, on one day: shown, never saved."""

    calendar: str = ""  # its Calendar's uid
    calendar_name: str = ""
    colour: str = ""
    all_day: bool = False


def parse(data: bytes):
    """The feed as an ``icalendar.Calendar``. Raises ValueError when it isn't one."""
    import icalendar

    try:
        cal = icalendar.Calendar.from_ical(data)
    except Exception as exc:  # noqa: BLE001 - the library raises many kinds
        raise ValueError(f"not an iCal file ({str(exc)[:80]})") from None
    if getattr(cal, "name", "") != "VCALENDAR":
        raise ValueError("not an iCal file")
    return cal


def feed_name(cal) -> str:
    """The name the feed gives itself, or ""."""
    return str(cal.get("X-WR-CALNAME") or "").strip()


def expand(cal, first: date, last: date, *, calendar: Calendar | None = None,
           tz: tzinfo | None = None) -> dict[date, list[OutsideEvent]]:
    """Every occurrence from *first* up to *last* (not included), by local day.

    Repeats, their exceptions and moved occurrences are worked out; times are
    turned into *tz* (this computer's own zone when None). Something that goes
    on for a day or more sits in the day's all-day strip; something that
    crosses midnight is split across the two days.
    """
    import recurring_ical_events

    calendar = calendar or Calendar("", "", PALETTE[0])
    days: dict[date, list[OutsideEvent]] = {}
    # A day either side: what the feed's own zone puts on a neighbouring day
    # can land inside the window here.
    found = recurring_ical_events.of(cal, skip_bad_series=True).between(
        first - timedelta(days=1), last + timedelta(days=1)
    )
    for comp in found:
        if str(comp.get("STATUS") or "").upper() == "CANCELLED":
            continue
        start = comp.get("DTSTART")
        if start is None:
            continue
        start = start.dt
        end = comp.get("DTEND").dt if comp.get("DTEND") is not None else start
        base = OutsideEvent(
            day="", start=0, end=0,
            title=str(comp.get("SUMMARY") or "").strip() or _UNTITLED,
            uid="", edited=0.0,
            location=str(comp.get("LOCATION") or "").strip(),
            notes=str(comp.get("DESCRIPTION") or "").strip()[:4000],
            calendar=calendar.uid, calendar_name=calendar.name, colour=calendar.colour,
        )
        key = f"{calendar.uid}/{comp.get('UID') or ''}/{start.isoformat()}"
        for day, s, e, all_day in _pieces(start, end, tz):
            if first <= day < last:
                days.setdefault(day, []).append(replace(
                    base, day=day.isoformat(), start=s, end=e, all_day=all_day, uid=f"{key}/{day.isoformat()}",
                ))
    for events in days.values():
        events.sort(key=lambda e: (not e.all_day, e.start, e.end, e.title))
    return days


def _local(value: datetime, tz: tzinfo | None) -> datetime:
    if value.tzinfo is None:
        return value  # floating: the same wall time wherever you are
    return value.astimezone(tz).replace(tzinfo=None)


def _pieces(start, end, tz: tzinfo | None) -> list[tuple[date, int, int, bool]]:
    """(day, start minute, end minute, all day) for each day the event is on."""
    if not isinstance(start, datetime):  # a date: all day, the end not included
        last = end if not isinstance(end, datetime) else end.date()
        count = max(1, (last - start).days)
        return [(start + timedelta(days=i), 0, 24 * 60, True) for i in range(count)]
    s = _local(start, tz)
    e = _local(end, tz) if isinstance(end, datetime) else s
    e = max(e, s)
    if e - s >= timedelta(days=1):
        last = (e - timedelta(microseconds=1)).date()
        return [(s.date() + timedelta(days=i), 0, 24 * 60, True) for i in range((last - s.date()).days + 1)]
    minutes = lambda t: t.hour * 60 + t.minute  # noqa: E731
    if e.date() == s.date():
        return [(s.date(), minutes(s), minutes(e), False)]
    if minutes(e) == 0:  # ends at midnight
        return [(s.date(), minutes(s), 24 * 60, False)]
    return [(s.date(), minutes(s), 24 * 60, False), (e.date(), 0, minutes(e), False)]
