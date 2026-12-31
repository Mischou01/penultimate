"""Hints: one short card, at most once a launch, about a feature you have not
used, at a moment when it would have helped.

Two ways in. A "slow way" hint follows an action done the long way round and
is queued the moment it happens (six undos in a burst, undo with nothing left).
A count hint waits for the notebook or a running count to reach a point
(five pages for search, 300 pen strokes for shape snapping). Either way it is
*shown* only at a pause: a page switch, or two seconds after the pen lifts,
and never while a menu, panel, dialog or text box is open. Counts that span
launches live in core.feature_use; the rest is this session's.

Slow-way triggers were kept only where the slow action is common and cheap to
spot. Anything that would need a tight time window or guesswork about the ink
became a count, so it actually arrives.
"""

from __future__ import annotations

import datetime
import json
import re
import time
from collections import deque
from collections.abc import Callable

from PySide6.QtCore import QObject, QRect, QRectF, QTimer
from PySide6.QtWidgets import QApplication, QWidget

from ..core import feature_use
from ..core.preferences import add_to_pref_set, get_pref, get_pref_set, set_pref
from ..core.theme import Theme
from .guide_cards import HintCard
from .guide_content import HINTS, Hint, default_key, hint, spelled

FIRST_HINT_SESSION = 2  # never on the very first launch
PAUSE_MS = 2000
SNOOZE_DAYS = 7

# The slow way
UNDO_BURST, UNDO_BURST_S = 6, 10.0
EMPTY_UNDOS = 2  # in one launch
MENU_OPENS = 8  # ≡ opened, across launches
INSERTED_IMAGES = 3  # through the insert button's file dialog
DUPLICATED_PAGES = 3
PAGE_SWAPS = 6  # back and forth between the same two pages, in one launch
# Counts
PEN_STROKES = 300
ERASER_DRAGS = 20
TOOL_SWITCHES = 150
PAGES_FOR_SEARCH = 5
LINKS_FOR_GRAPH = 5
CHARS_FOR_SPELLCHECK = 180
PDF_PAGE_OPENS = 3
TOP_SECTIONS = 8
WRITING_DAYS = 3
LAUNCH_HINTS = {3: "plotter", 5: "present"}

_LINK = re.compile(r"\[\[(.*?)\]\]")
_TAG = re.compile(r"(?<![\w&])#(\w+)")
_MARKUP = re.compile(r"<[^>]+>")
# Maths typed as plain text: x^2, a^(n), sqrt(…), 3/4 standing alone.
_PLAIN_MATHS = re.compile(r"\b\w\^[\w(]|\bsqrt\(|(?<![\d/.])\d+/\d+(?![\d/.])")
# Text lined up in columns: a tab, or three spaces, between words.
_COLUMN_GAP = re.compile(r"\S(\t+| {3,})\S")


def looks_like_maths(text: str) -> bool:
    return len(_PLAIN_MATHS.findall(text)) >= 2


def looks_like_columns(text: str) -> bool:
    lined = [line for line in text.splitlines() if _COLUMN_GAP.search(line)]
    return len(lined) >= 3


# ── Reading the notebook ─────────────────────────────────────────────


def _visible_sections(notebook) -> list:
    return [s for s in notebook.sections if not s.hidden]


def count_pages(notebook) -> int:
    return sum(len(section.pages) for section in _visible_sections(notebook))


def _loaded_pages(notebook):
    """Only pages already in memory: a hint is not worth reading the rest of
    the notebook off disk for, and an under-count only delays it."""
    for section in _visible_sections(notebook):
        for page in section.pages:
            if page.is_loaded:
                yield page


def count_connections(notebook) -> int:
    total = 0
    for page in _loaded_pages(notebook):
        total += len(page.tags) + len(page.links)
        for box in page.text_boxes:
            content = _MARKUP.sub("", box.html or "")
            total += len(_LINK.findall(content)) + len(_TAG.findall(content))
    return total


def longest_text_run(notebook) -> int:
    longest = 0
    for page in _loaded_pages(notebook):
        for box in page.text_boxes:
            longest = max(longest, len(_MARKUP.sub("", box.html or "").strip()))
    return longest


def has_number_table(notebook) -> bool:
    for page in _loaded_pages(notebook):
        for box in page.text_boxes:
            html = box.html or ""
            if "<table" in html and re.search(r"<td[^>]*>(?:<[^>]+>)*\s*-?\d", html):
                return True
    return False


def top_level_sections(notebook) -> int:
    return sum(
        1 for s in _visible_sections(notebook) if not getattr(s, "parent_uid", "")
    )


def writing_days(notebook) -> int:
    days = set()
    for section in _visible_sections(notebook):
        for page in section.pages:
            for stamp in (page.created_at, page.modified_at):
                if stamp:
                    days.add(datetime.date.fromtimestamp(stamp))
    return len(days)


def _today() -> int:
    return datetime.date.today().toordinal()


# ── The engine ───────────────────────────────────────────────────────


class HintEngine(QObject):
    """Counts what it is told, picks the hint worth showing, shows it at a pause."""

    def __init__(
        self,
        host: QWidget,
        *,
        resolve: Callable[[str], QWidget | tuple | QRect | None],
        busy: Callable[[], bool],
        notebook: Callable[[], object],
        try_it: Callable[[str], None],
        session: int,
        binding: Callable[[str], str] = default_key,
    ) -> None:
        super().__init__(host)
        self._host = host
        self._resolve_key = resolve
        self._busy = busy
        self._notebook = notebook
        self._try_it = try_it
        self._session = session
        self._binding = binding
        self._shown = False
        self._queued: str | None = None  # a slow-way hint, waiting for a pause
        self._current: Hint | None = None
        self._undos: deque[float] = deque(maxlen=UNDO_BURST)
        self._empty_undos = 0
        self._last_pages: deque[str] = deque(maxlen=3)
        self._swaps: dict[frozenset, int] = {}
        self._pen_seen = False
        self._card: HintCard | None = None
        self._theme: Theme | None = None
        self._pause = QTimer(self)
        self._pause.setSingleShot(True)
        self._pause.setInterval(PAUSE_MS)
        self._pause.timeout.connect(self.at_pause)
        self._stop = feature_use.listen(self._on_event)
        host.destroyed.connect(lambda: self._stop())

    def set_theme(self, theme: Theme) -> None:
        self._theme = theme
        if self._card is not None:
            self._card.set_theme(theme)

    # ── What happened ────────────────────────────────────────────────

    def _on_event(self, event: str, value: object) -> None:
        handler = getattr(self, f"_on_{event}", None)
        if handler is not None:
            handler(value)

    def _queue(self, uid: str) -> None:
        if self._queued is None and self._eligible(hint(uid)):
            self._queued = uid

    def _on_used(self, uid: object) -> None:
        current = self._current
        if current is not None and current.feature == uid and self._card is not None:
            # Done what it said: it has served its purpose.
            add_to_pref_set("hints_seen", current.uid)
            self._card.fade_out()
            self._current = None

    def _on_undo(self, had_steps: object) -> None:
        if not had_steps:
            self._empty_undos += 1
            if self._empty_undos >= EMPTY_UNDOS:
                self._queue("page_history")
            return
        now = time.monotonic()
        self._undos.append(now)
        if len(self._undos) == UNDO_BURST and now - self._undos[0] <= UNDO_BURST_S:
            self._queue("undo_steps")

    def _on_menu_opened(self, _value: object) -> None:
        if feature_use.bump("menu_opens") >= MENU_OPENS:
            self._queue("command_palette")

    def _on_image_inserted(self, _value: object) -> None:
        if feature_use.bump("inserted_images") >= INSERTED_IMAGES:
            self._queue("paste_image")

    def _on_page_duplicated(self, _value: object) -> None:
        if feature_use.bump("duplicated_pages") >= DUPLICATED_PAGES:
            self._queue("templates")

    def _on_page_shown(self, uid: object) -> None:
        pages = self._last_pages
        if pages and pages[-1] == uid:
            return
        pages.append(str(uid))
        if len(pages) == 3 and pages[0] == pages[2]:
            pair = frozenset((pages[0], pages[1]))
            self._swaps[pair] = self._swaps.get(pair, 0) + 1
            if self._swaps[pair] >= PAGE_SWAPS:
                self._queue("split_view")
        self.at_pause()

    def _on_pdf_page_opened(self, _value: object) -> None:
        feature_use.bump("pdf_page_opens")

    def _on_text_done(self, text: object) -> None:
        text = str(text or "")
        if looks_like_maths(text):
            self._queue("equations")
        elif looks_like_columns(text):
            self._queue("tables")

    def _on_stroke(self, _value: object) -> None:
        feature_use.bump("pen_strokes")
        self._pause.start()

    def _on_erased(self, _value: object) -> None:
        feature_use.bump("eraser_drags")
        self._pause.start()

    def _on_tool_switched(self, _value: object) -> None:
        feature_use.bump("tool_switches")

    def _on_pen_input(self, _value: object) -> None:
        self._pen_seen = True

    def _on_second_screen(self, _value: object) -> None:
        self._queue("second_screen")

    # ── Choosing ─────────────────────────────────────────────────────

    def _eligible(self, h: Hint | None) -> bool:
        if h is None or feature_use.is_used(h.feature):
            return False
        if h.uid in get_pref_set("hints_seen"):
            return False
        until = _snoozed().get(h.uid)
        return until is None or _today() >= until

    def _counted(self) -> list[str]:
        """Count hints whose point has been reached, in the order they matter."""
        notebook = self._notebook()
        due: list[str] = []
        if feature_use.count("pen_strokes") >= PEN_STROKES:
            due.append("shape_snap")
        if feature_use.count("eraser_drags") >= ERASER_DRAGS:
            due.append("partial_eraser")
        if feature_use.count("tool_switches") >= TOOL_SWITCHES:
            due.append("tool_order")
        if feature_use.count("pdf_page_opens") >= PDF_PAGE_OPENS:
            due.append("pdf_text")
        if self._pen_seen:
            due.append("pen_buttons")
        if self._session >= FIRST_HINT_SESSION:
            due.append("sidebar")
        if notebook is not None:
            if count_pages(notebook) >= PAGES_FOR_SEARCH:
                due.append("search")
            if count_connections(notebook) >= LINKS_FOR_GRAPH:
                due.append("graph_view")
            if has_number_table(notebook):
                due.append("table_numbers")
            if longest_text_run(notebook) >= CHARS_FOR_SPELLCHECK:
                due.append("spellcheck")
            if top_level_sections(notebook) >= TOP_SECTIONS:
                due.append("nest_sections")
            if writing_days(notebook) >= WRITING_DAYS:
                due.append("todos")
        return due

    def next_hint(self) -> Hint | None:
        """The one hint worth showing now: slow way first, then counts, then
        the launch-count ones, which only fill a quiet launch."""
        if self._session < FIRST_HINT_SESSION or not get_pref("hints_enabled"):
            return None
        if self._queued is not None:
            queued = hint(self._queued)
            if self._eligible(queued):
                return queued
            self._queued = None
        for uid in self._counted():
            h = hint(uid)
            if self._eligible(h):
                return h
        launch = LAUNCH_HINTS.get(self._session)
        if launch is not None and self._eligible(hint(launch)):
            return hint(launch)
        return None

    # ── Showing ──────────────────────────────────────────────────────

    def at_pause(self) -> None:
        """A moment when a hint can't interrupt: show one if one is due."""
        if self._shown or self._busy():
            return
        if QApplication.activePopupWidget() is not None or QApplication.activeModalWidget() is not None:
            return
        chosen = self.next_hint()
        if chosen is not None:
            self.show(chosen)

    def show(self, h: Hint) -> None:
        self._shown = True
        self._queued = None
        self._current = h
        if self._card is None:
            self._card = HintCard(self._host)
            if self._theme is not None:
                self._card.set_theme(self._theme)
            self._card.got_it.connect(self._on_got_it)
            self._card.try_it.connect(self._on_try_it)
            self._card.no_more.connect(self._on_no_more)
            self._card.ignored.connect(self._on_ignored)
        self._card.set_hint(
            h.title, spelled(h.body, self._binding), h.why, can_try=True, action=h.action)
        self.relayout()
        self._card.fade_in()

    def relayout(self) -> None:
        card, h = self._card, self._current
        if card is None or h is None:
            return
        size = card.card_size()
        host = self._host.rect()
        pad = 16
        anchor = self._anchor_rect(h.target)
        if anchor is None:
            x = host.width() - size.width() - pad
            y = host.height() - size.height() - pad
        else:
            x = anchor.center().x() - size.width() / 2
            y = anchor.bottom() + 10
            if y + size.height() > host.height() - pad:
                y = anchor.top() - size.height() - 10
        x = min(max(pad, x), host.width() - size.width() - pad)
        y = min(max(pad, y), host.height() - size.height() - pad)
        card.move_card(round(x), round(y))

    def _anchor_rect(self, key: str | None) -> QRectF | None:
        if not key:
            return None
        try:
            target = self._resolve_key(key)
        except RuntimeError:  # deleted on the C++ side
            return None
        if callable(target):
            target = target()
        widgets = target if isinstance(target, (tuple, list)) else (target,)
        united = QRectF()
        for widget in widgets:
            if isinstance(widget, QWidget) and widget.isVisible():
                rect = QRectF(QRect(widget.mapTo(self._host, widget.rect().topLeft()), widget.size()))
                united = rect if united.isNull() else united.united(rect)
            elif isinstance(widget, QRect):
                united = QRectF(widget)
        return None if united.isNull() else united

    def _finish(self, *, seen: bool) -> None:
        if self._current is not None and seen:
            add_to_pref_set("hints_seen", self._current.uid)
        if self._card is not None:
            self._card.fade_out()
        self._current = None

    def _on_got_it(self) -> None:
        self._finish(seen=True)

    def _on_try_it(self) -> None:
        current = self._current
        self._finish(seen=True)
        if current is not None:
            self._try_it(current.feature)

    def _on_no_more(self) -> None:
        set_pref("hints_enabled", False)
        self._finish(seen=False)

    def _on_ignored(self) -> None:
        """Faded unanswered: it may come back once, a week later."""
        current = self._current
        self._current = None
        if current is None:
            return
        snoozed = _snoozed()
        if current.uid in snoozed:
            add_to_pref_set("hints_seen", current.uid)
            snoozed.pop(current.uid)
        else:
            snoozed[current.uid] = _today() + SNOOZE_DAYS
        set_pref("hints_snoozed", json.dumps(snoozed))

    def dismiss(self) -> None:
        """Put a showing hint away without counting it as answered."""
        if self._card is not None and self._card.isVisible():
            self._card.fade_out()
        self._current = None


def _snoozed() -> dict[str, int]:
    try:
        loaded = json.loads(str(get_pref("hints_snoozed")))
    except ValueError:
        return {}
    return {str(k): int(v) for k, v in loaded.items()} if isinstance(loaded, dict) else {}


__all__ = ["HINTS", "HintEngine"]
