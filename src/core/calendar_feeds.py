"""Keeps other calendars' events at hand for the Start page.

The list is this computer's, in ``app_data_dir()/calendars``, and the open
notebook carries a copy (io/calendars): the two are merged whenever a notebook
opens, the copy changes (a sync brought one) or the list does. Each feed is
fetched on a background thread when the Start page opens and every half hour
after, asking only for what changed since the copy kept in
``app_data_dir()/calendars``, and read from that copy when offline. The sync
settings hold for feeds too: by hand only means on opening the Start page or
Refresh now, and Wi-Fi only waits on a metered line.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from ..io import calendars as cal_io
from ..io.calendars import Calendars, OutsideEvent
from ..io.file_io import _atomic_write_json
from .platform_paths import app_data_dir
from .preferences import add_to_pref_set, get_pref, get_pref_set, set_pref

STALE_S = 30 * 60
_WATCH_MS = 30_000
# Python runs one thread at a time: started at once, the reading still held up
# the window's first frame.
_READ_AFTER_MS = 250


def cache_dir() -> Path:
    path = app_data_dir() / "calendars"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _entry(name: str, label: str = ""):
    from .ai.providers import Provider  # lazily: the window imports no AI code

    return Provider(name, label or "Calendar link", "ical", "")


def saved_link(account: cal_io.Account) -> str:
    from .ai import secrets

    return secrets.get_key(_entry(account.secret_name))


def _read_meta(uid: str) -> dict:
    try:
        return json.loads((cache_dir() / f"{uid}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _notebook_id(path: Path) -> tuple[str, str]:
    """A notebook's uid and title, from its workspace.json."""
    try:
        data = json.loads((path / "workspace.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "", ""
    return str(data.get("uid") or ""), str(data.get("title") or path.name)


class CalendarFeeds(QObject):
    changed = Signal()  # events to show, or the list, are different
    _fetched = Signal(object)  # {account uid: (parsed calendar | None, meta)} from the thread
    _read = Signal(object, object, object)  # the kept copies, from another; see _read_copies

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._root: Path | None = None
        self._notebook = ""  # the open notebook's uid
        self._list = cal_io.load(cache_dir())
        self._saved = self._list.to_dict()  # as this computer's file holds it
        self._stamp: tuple[int, int] | None = None
        self._parsed: dict[str, object] = {}  # account uid → icalendar.Calendar
        self._meta: dict[str, dict] = {}
        self._days: dict[tuple[str, date], dict[date, list[OutsideEvent]]] = {}  # (calendar, monday)
        self._running = False
        self._again = False
        self._unread: list[cal_io.Account] = []  # asked for, their copies not read yet
        self._fetched.connect(self._on_fetched)
        self._read.connect(self._on_read)
        self._timer = QTimer(self)
        self._timer.setInterval(STALE_S * 1000)
        self._timer.timeout.connect(lambda: self.refresh("timer"))
        self._watch = QTimer(self)
        self._watch.setInterval(_WATCH_MS)
        self._watch.timeout.connect(self._check_file)
        set_pref("calendar_cache_dir", str(cache_dir()))
        self._load_cached()

    # ── The list, and the open notebook's copy ───────────────────────

    def set_workspace(self, path: Path | str | None) -> None:
        path = Path(path) if path else None
        if path == self._root:
            return
        self._root = path
        self._days = {}
        self._notebook, title = _notebook_id(path) if path else ("", "")
        self._settle(title)
        if path is None:
            self._timer.stop()
            self._watch.stop()
        else:
            self._load_cached()
            self._timer.start()
            self._watch.start()
        self.changed.emit()

    def _file_stamp(self) -> tuple[int, int] | None:
        if self._root is None:
            return None
        try:
            st = cal_io.path_for(self._root).stat()
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size)

    def _settle(self, title: str | None = None) -> None:
        """This computer's list and the notebook's copy made one, both written
        where they differ from it. *title* names the notebook in the list."""
        here = self._list.to_dict()
        copy = cal_io.load(self._root).to_dict() if self._root else None
        merged = Calendars.from_dict(cal_io.combine(here, copy) if copy else here)
        if self._notebook and title is not None:
            merged.met(self._notebook, title)
        self._list = merged
        out = merged.to_dict()
        try:
            if out != self._saved:
                cal_io.save(cache_dir(), merged)
                self._saved = out
            # A notebook gets a copy once there is something to carry.
            if self._root and out != copy and (merged.accounts or merged.removed or cal_io.path_for(self._root).exists()):
                cal_io.save(self._root, merged)
        except OSError as exc:
            print(f"Calendar list not saved: {exc}")
        self._stamp = self._file_stamp()

    def _check_file(self) -> None:
        """A sync brought a new copy: take it up, and fetch what's new on it."""
        if self._file_stamp() == self._stamp:
            return
        known = {a.uid for a in self._list.accounts}
        self._settle()
        self._days = {}
        self._load_cached()
        if any(a.uid not in known for a in self._list.accounts):
            self.refresh("timer")
        self.changed.emit()

    def _save_list(self) -> None:
        self._settle()

    def calendars(self) -> Calendars:
        return self._list

    def notebook(self) -> str:
        """The open notebook's uid."""
        return self._notebook

    def notebooks(self) -> list[tuple[str, str]]:
        """Every notebook the list has been in, as (uid, title), the open one first."""
        known = sorted(self._list.notebooks.items(), key=lambda kv: str(kv[1].get("title") or "").casefold())
        return sorted(((uid, str(n.get("title") or "Untitled")) for uid, n in known), key=lambda n: n[0] != self._notebook)

    # ── What Settings changes ────────────────────────────────────────

    def add_ical(self, link: str, name: str = "", *, allow_file: bool = False) -> cal_io.Account | None:
        """A new iCal calendar, its link kept on this computer. None when there
        was nowhere safe to keep the link: ask, and call again with *allow_file*."""
        cal_io.http_url(link)  # raises FeedError for a non-address
        account = self._list.add_ical(name.strip() or "Calendar")
        self._meta[account.uid] = {"named": bool(name.strip())}
        if not self.set_link(account, link, allow_file=allow_file):
            self._list.accounts.remove(account)  # never saved: no removal to record
            return None
        self._save_list()
        self.changed.emit()
        return account

    def set_link(self, account: cal_io.Account, link: str, *, allow_file: bool = False) -> bool:
        from .ai import secrets

        if link:
            cal_io.http_url(link)
        if not secrets.set_key(_entry(account.secret_name), link, allow_file=allow_file):
            return False
        if link:
            add_to_pref_set("calendar_secrets", account.secret_name)
            self.refresh(only=account.uid)
        return True

    def has_link(self, account: cal_io.Account) -> bool:
        return bool(saved_link(account))

    def rename(self, calendar_uid: str, name: str) -> None:
        if name.strip():
            self._list.change(calendar_uid, name=name.strip())
            self._after_change()

    def recolour(self, calendar_uid: str, colour: str) -> None:
        self._list.change(calendar_uid, colour=colour)
        self._after_change()

    def show_in(self, calendar_uid: str, notebooks: tuple[str, ...]) -> None:
        """Limit a calendar to some notebooks; none is all of them."""
        self._list.change(calendar_uid, notebooks=tuple(notebooks))
        self._after_change()

    def remove(self, account_uid: str) -> None:
        account = next((a for a in self._list.accounts if a.uid == account_uid), None)
        if account is None:
            return
        self._list.remove_account(account_uid)
        self._save_list()
        self.forget_here(account)
        self._after_change()

    def forget_here(self, account: cal_io.Account) -> None:
        """This computer's side of an account: its link and its copy."""
        from .ai import secrets

        secrets.set_key(_entry(account.secret_name), "")
        set_pref("calendar_secrets", ",".join(sorted(get_pref_set("calendar_secrets") - {account.secret_name})))
        for suffix in (".ics", ".json"):
            (cache_dir() / f"{account.uid}{suffix}").unlink(missing_ok=True)
        self._parsed.pop(account.uid, None)
        self._meta.pop(account.uid, None)

    def visible(self, calendar_uid: str) -> bool:
        return calendar_uid not in get_pref_set("calendars_hidden")

    def set_visible(self, calendar_uid: str, shown: bool) -> None:
        hidden = get_pref_set("calendars_hidden")
        hidden = hidden - {calendar_uid} if shown else hidden | {calendar_uid}
        set_pref("calendars_hidden", ",".join(sorted(hidden)))
        self.changed.emit()

    def status(self, account: cal_io.Account) -> str:
        """One line for Settings: when it was last refreshed, or what went wrong."""
        meta = self._meta.get(account.uid) or {}
        if not self.has_link(account):
            return "Added on another device. Paste its link to show it here."
        if meta.get("error"):
            return f"Couldn't refresh: {meta['error']}"
        checked = meta.get("checked")
        if not checked:
            return "Refreshing…" if self._running else "Not refreshed yet."
        when = datetime.fromtimestamp(checked)
        day = "today" if when.date() == date.today() else f"on {when:%-d %b}"
        return f"Refreshed {day} at {when:%H:%M}."

    def _after_change(self) -> None:
        self._save_list()
        self._days = {}
        self.changed.emit()

    # ── Fetching ─────────────────────────────────────────────────────

    def _load_cached(self) -> None:
        """What is known of the copies kept here. The copies themselves are
        read when first shown (_read_soon), so a launch doesn't wait on them."""
        for account in self._list.accounts:
            if account.uid not in self._meta:
                self._meta[account.uid] = _read_meta(account.uid)

    def _read_soon(self, account: cal_io.Account) -> None:
        """Read *account*'s kept copy on a thread, once the window is up: a
        year of lessons takes a fifth of a second, and the launch waited."""
        if any(a.uid == account.uid for a in self._unread):
            return
        self._unread.append(account)
        if len(self._unread) == 1:
            QTimer.singleShot(_READ_AFTER_MS, self, self._start_reading)

    def _start_reading(self) -> None:
        threading.Thread(
            target=self._read_copies, args=(list(self._unread), cache_dir(), self._days), daemon=True
        ).start()

    def _read_copies(self, accounts: list[cal_io.Account], folder: Path, held: dict) -> None:
        today = date.today()
        monday = today - timedelta(days=today.weekday())
        parsed: dict[str, object] = {}
        days = {}
        for account in accounts:
            try:
                parsed[account.uid] = cal_io.parse((folder / f"{account.uid}.ics").read_bytes())
            except (OSError, ValueError):
                parsed[account.uid] = None
            for calendar in account.calendars:
                days[calendar.uid, monday] = self._expand(parsed[account.uid], calendar, monday)
        try:
            self._read.emit(parsed, days, held)
        except RuntimeError:
            pass  # closed meanwhile

    def _on_read(self, parsed: dict, days: dict, held: dict) -> None:
        self._unread = [a for a in self._unread if a.uid not in parsed]
        fresh = {uid for uid in parsed if uid not in self._parsed}  # not fetched anew meanwhile
        for uid in fresh:
            self._parsed[uid] = parsed[uid]
        # Every change to the list starts _days over: this week's events are
        # only right for the one they were worked out for.
        if held is self._days and len(fresh) == len(parsed):
            self._days.update(days)
        if self._unread:
            self._start_reading()
        self.changed.emit()

    def held(self, why: str) -> bool:
        """Whether a refresh for *why* waits. "manual" never does; "open" (the
        Start page coming up) waits only for Wi-Fi; "timer" also by hand only."""
        from .cloud_sync_controller import metered, sync_mode

        if why == "manual":
            return False
        if why == "timer" and sync_mode() == "hand":
            return True
        return bool(get_pref("cloud_sync_wifi_only")) and metered()

    def refresh(self, why: str = "manual", *, only: str = "") -> None:
        """Fetch the feeds on a thread. Only Refresh now fetches one checked in
        the last half hour again."""
        if self.held(why):
            return
        stale_only = why != "manual"
        if self._running:
            self._again = True
            return
        jobs = []
        now = time.time()
        for account in self._list.accounts:
            if account.kind != "ical" or (only and account.uid != only):
                continue
            meta = self._meta.get(account.uid) or {}
            if stale_only and now - float(meta.get("checked") or 0) < STALE_S and not meta.get("error"):
                continue
            link = saved_link(account)
            if link:
                jobs.append((account.uid, link, dict(meta)))
        if not jobs:
            return
        self._running = True
        self.changed.emit()  # "Refreshing…"
        threading.Thread(target=self._run, args=(jobs, cache_dir()), daemon=True).start()

    def _run(self, jobs: list, folder: Path) -> None:
        results = {}
        for uid, link, meta in jobs:
            meta = {k: v for k, v in meta.items() if k != "error"}
            parsed = None
            try:
                got = cal_io.fetch(link, etag=meta.get("etag", ""), modified=meta.get("modified", ""))
                if got.data is not None:
                    parsed = cal_io.parse(got.data)
                    (folder / f"{uid}.ics").write_bytes(got.data)
                    meta.update(etag=got.etag, modified=got.modified)
                meta["checked"] = time.time()
            except cal_io.FeedError as exc:
                meta["error"] = str(exc)
            except ValueError:
                meta["error"] = "What's at the link isn't a calendar (an iCal file)."
            except Exception as exc:  # noqa: BLE001 - nothing may escape the thread
                meta["error"] = str(exc)[:120]
            try:
                _atomic_write_json(folder / f"{uid}.json", meta)
            except OSError:
                pass
            results[uid] = (parsed, meta)
        try:
            self._fetched.emit(results)
        except RuntimeError:
            pass  # closed meanwhile

    def _on_fetched(self, results: dict) -> None:
        self._running = False
        for uid, (parsed, meta) in results.items():
            if not any(a.uid == uid for a in self._list.accounts):
                continue  # removed while it was being fetched
            named = (self._meta.get(uid) or {}).get("named", True)
            self._meta[uid] = meta
            if parsed is not None:
                self._parsed[uid] = parsed
                feed = cal_io.feed_name(parsed)
                account = next(a for a in self._list.accounts if a.uid == uid)
                if not named and feed:
                    # Added without a name: the feed's own is better than "Calendar".
                    self._list.change(account.calendars[0].uid, name=feed)
                    self._save_list()
        self._days = {}
        self.changed.emit()
        if self._again:
            self._again = False
            self.refresh("timer")

    # ── For the schedule ─────────────────────────────────────────────

    def _week(self, account: cal_io.Account, calendar: cal_io.Calendar, monday: date) -> dict:
        key = (calendar.uid, monday)
        days = self._days.get(key)
        if days is None:
            if account.uid not in self._parsed:
                self._read_soon(account)
                return {}
            days = self._days[key] = self._expand(self._parsed[account.uid], calendar, monday)
        return days

    @staticmethod
    def _expand(parsed, calendar: cal_io.Calendar, monday: date) -> dict:
        try:
            return cal_io.expand(parsed, monday, monday + timedelta(days=7), calendar=calendar) if parsed else {}
        except Exception as exc:  # noqa: BLE001 - a feed the library chokes on shows nothing
            print(f"Calendar {calendar.name!r} not read: {exc}")
            return {}

    def events_on(self, day: date) -> list[OutsideEvent]:
        """The shown calendars' events on *day*, all-day ones included."""
        monday = day - timedelta(days=day.weekday())
        hidden = get_pref_set("calendars_hidden")
        out = []
        for account, calendar in self._list.all():
            if calendar.uid not in hidden and self._list.shows_in(calendar, self._notebook):
                out += self._week(account, calendar, monday).get(day, [])
        return out
