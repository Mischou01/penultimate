"""Your year in ink: a look back at a year of writing, read off the page files.

Every stroke already carries the moment it was drawn (``Stroke.created_at``)
and each point its offset into the stroke, so the whole recap is computable
retroactively from what is on disk. Nothing is logged to make it possible and
nothing leaves the machine.

The pass reads the live ``.page`` JSON directly, never the loaded model: a
notebook's pages are lazy stubs, and walking their strokes would pull every one
into memory. ``.history`` is no help either — it keeps a week. This module has
no Qt in it, so it runs on a pool thread and is tested without a window.

A year is a year, not a folder: the scan covers every notebook on the recent
list, and a notebook that cannot be reached is reported rather than quietly
left out of the totals.
"""

from __future__ import annotations

import json
import math
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from operator import sub
from pathlib import Path
from typing import Callable

from ..io import sync
from ..io.file_io import _is_section_dir
from ..model.page import MM_TO_PX
from .text_search import html_to_text

#: A pause longer than this ends a sitting.
SITTING_GAP_S = 10 * 60
#: A single pen-down longer than this is a broken timestamp, not a stroke.
MAX_STROKE_S = 15 * 60
#: Stored black and white are the default pen, which follows the theme — one
#: ink, not two colours.
INK = "ink"
_DEFAULT_INK = {"#000000", "#ffffff"}


@dataclass(frozen=True)
class Source:
    """A notebook folder to read, and the name to call it by."""

    path: str
    name: str


@dataclass
class Coverage:
    name: str
    path: str
    reachable: bool


@dataclass(frozen=True)
class PageRef:
    """Enough to name a page and find it again for a thumbnail."""

    title: str
    notebook: str
    file: str
    workspace: str


@dataclass(frozen=True)
class Moment:
    """A superlative: how much, when, and on which page."""

    amount: float
    when: datetime
    page: PageRef | None = None


@dataclass(frozen=True)
class InkStroke:
    """One stroke to draw again: when it began after the first, and its points
    as (x, y, seconds into the stroke)."""

    start: float
    colour: str
    width: float
    points: tuple[tuple[float, float, float], ...]
    highlighter: bool = False


@dataclass
class YearStats:
    year: int
    strokes: int = 0
    distance_mm: float = 0.0
    pen_down_s: float = 0.0
    pages_inked: int = 0
    #: (notebook name, mm), largest first.
    by_notebook: list[tuple[str, float]] = field(default_factory=list)
    #: mm of ink per day of the year, index 0 is 1 January.
    daily_mm: list[float] = field(default_factory=list)
    #: seconds of pen-down time per hour of the day.
    hourly_s: list[float] = field(default_factory=lambda: [0.0] * 24)
    #: strokes per hour — what the hour strip falls back to for ink that was
    #: written before points carried their own timing.
    hourly_strokes: list[int] = field(default_factory=lambda: [0] * 24)
    active_days: int = 0
    longest_streak: int = 0
    busiest_day: date | None = None
    busiest_hour: int | None = None
    latest_stroke: datetime | None = None
    first_stroke: Moment | None = None
    #: (colour or INK, share of pen distance), largest first.
    colours: list[tuple[str, float]] = field(default_factory=list)
    pen_strokes: int = 0
    highlighter_strokes: int = 0
    mean_pressure: float | None = None
    mean_width: float | None = None
    shapes: list[tuple[str, int]] = field(default_factory=list)
    longest_stroke: Moment | None = None
    longest_sitting: Moment | None = None
    #: amount is the number of separate days the page got ink.
    most_returned: Moment | None = None
    busiest_month: int | None = None
    #: The page with the most ink each month, None for a month without any.
    month_pages: list[PageRef | None] = field(default_factory=lambda: [None] * 12)
    pages_made: int = 0
    sections_made: int = 0
    words_typed: int = 0
    equations: int = 0
    tags_used: int = 0
    pdf_pages_annotated: int = 0
    #: Pages that got ink, per month.
    month_pages_inked: list[int] = field(default_factory=lambda: [0] * 12)
    #: The first sitting on the year's first page, stroke by stroke.
    first_ink: list[InkStroke] = field(default_factory=list)

    @property
    def shapes_snapped(self) -> int:
        return sum(count for _shape, count in self.shapes)

    @property
    def pen_share(self) -> float:
        total = self.pen_strokes + self.highlighter_strokes
        return self.pen_strokes / total if total else 1.0


@dataclass
class Recap:
    years: dict[int, YearStats]
    notebooks: list[Coverage]
    signature: tuple = ()

    def years_with_ink(self) -> list[int]:
        return sorted(year for year, stats in self.years.items() if stats.strokes)

    def default_year(self, today: date | None = None) -> int | None:
        """The year worth showing first: last year while January lasts."""
        years = self.years_with_ink()
        if not years:
            return None
        today = today or date.today()
        if today.month == 1 and today.year - 1 in years:
            return today.year - 1
        if today.year in years:
            return today.year
        return years[-1]

    def reachable(self) -> list[Coverage]:
        return [n for n in self.notebooks if n.reachable]

    def unreachable(self) -> list[Coverage]:
        return [n for n in self.notebooks if not n.reachable]


SEASON_FROM_DECEMBER = 1
#: The recap wears its snow and ribbon until Twelfth Night.
FESTIVE_TO_JANUARY = 6


def season_year(today: date) -> int | None:
    """The year being looked back on from 1 December to the end of January, else None."""
    if today.month == 12 and today.day >= SEASON_FROM_DECEMBER:
        return today.year
    if today.month == 1:
        return today.year - 1
    return None


def mood(year: int, today: date) -> str:
    """How the recap of *year* dresses on *today*: "festive" in December and the
    first days of January, "so_far" for a year still under way, else "plain"."""
    if year >= today.year:
        return "festive" if today.month == 12 else "so_far"
    if year == today.year - 1 and today.month == 1 and today.day <= FESTIVE_TO_JANUARY:
        return "festive"
    return "plain"


#: "Later" puts the offer off this many days, and this many Laters end it.
OFFER_LATER_DAYS = 3
OFFER_MAX_LATERS = 3


def offer_year_due(today: date, offered_year: int, snoozed_until: date | None = None) -> int | None:
    """The season's year to offer a recap of, or None: once seen it is not
    offered again, and a Later keeps it away until *snoozed_until*."""
    year = season_year(today)
    if year is None or offered_year >= year:
        return None
    if snoozed_until is not None and today < snoozed_until:
        return None
    return year


# ── reading ──────────────────────────────────────────────────────────


def _notebook_files(workspace: Path) -> tuple[list[Path], list[Path]]:
    """(section dirs, page files) — the newest copy of each page uid.

    ``load_workspace`` rules, cut down: dot-directories and ``assets`` are not
    sections, sync conflict copies are not pages, and a page found in two
    directories counts once.
    """
    sections = [
        child
        for child in sorted(workspace.iterdir(), key=lambda entry: entry.name)
        if _is_section_dir(child)
    ]
    newest: dict[str, tuple[int, Path]] = {}
    for section_dir in sections:
        for page_file in sync.page_files(section_dir):
            stamp = sync.file_stamp(page_file)
            if stamp is None:
                continue
            held = newest.get(page_file.stem)
            if held is None or stamp[0] >= held[0]:
                newest[page_file.stem] = (stamp[0], page_file)
    return sections, [page_file for _mtime, page_file in newest.values()]


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _year_of(timestamp: object) -> int | None:
    try:
        value = float(timestamp)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if value <= 0:  # legacy files: "unknown", never 1970
        return None
    try:
        return datetime.fromtimestamp(value).year
    except (OverflowError, OSError, ValueError):
        return None


class _Year:
    """Running totals for one year while the files are read."""

    def __init__(self, year: int) -> None:
        self.year = year
        self.stats = YearStats(year=year)
        self.stats.daily_mm = [0.0] * (date(year + 1, 1, 1) - date(year, 1, 1)).days
        self.by_notebook: Counter[str] = Counter()
        self.pages_inked: set[str] = set()
        self.colours: Counter[str] = Counter()
        self.pressure_sum = 0.0
        self.pressure_n = 0
        self.width_sum = 0.0
        self.shapes: Counter[str] = Counter()
        self.spans: list[tuple[float, float]] = []
        self.page_days: dict[str, set[int]] = defaultdict(set)
        self.page_mm_by_month: list[Counter[str]] = [Counter() for _ in range(12)]
        self.refs: dict[str, PageRef] = {}
        self.latest_key = -1
        self.tags: set[str] = set()
        self.pdfs: set[str] = set()


def _stroke_length_px(points: list) -> float:
    """Raises on a malformed point — even a lone one — before anything counts it."""
    xs = [float(p[0]) for p in points]
    ys = [float(p[1]) for p in points]
    return sum(map(math.hypot, map(sub, xs[1:], xs), map(sub, ys[1:], ys)))


class _Scan:
    def __init__(self) -> None:
        self.years: dict[int, _Year] = {}

    def year(self, year: int) -> _Year:
        acc = self.years.get(year)
        if acc is None:
            acc = self.years[year] = _Year(year)
        return acc

    def section(self, meta: dict | None) -> None:
        if not meta or meta.get("hidden"):
            return
        year = _year_of(meta.get("created_at"))
        if year is not None:
            self.year(year).stats.sections_made += 1

    def page(self, data: dict, ref: PageRef) -> None:
        key = f"{ref.workspace}\0{data.get('uid') or ref.file}"
        created_year = _year_of(data.get("created_at"))
        # Both dates the same: nobody has edited it since, as with an example page.
        if created_year is not None and data.get("created_at") != data.get("modified_at"):
            self.year(created_year).stats.pages_made += 1

        for box in data.get("text_boxes") or []:
            if not isinstance(box, dict):
                continue
            box_year = _year_of(box.get("created_at"))
            if box_year is None:
                continue
            acc = self.year(box_year)
            acc.stats.words_typed += len(html_to_text(str(box.get("html") or "")).split())
            equations = box.get("equations")
            if isinstance(equations, dict):
                acc.stats.equations += len(equations)

        pdfs = [
            m for m in data.get("media_items") or []
            if isinstance(m, dict) and m.get("kind") == "pdf"
        ]
        tags = [t for t in data.get("tags") or [] if isinstance(t, str)]
        years_touched: set[int] = set()
        if created_year is not None:
            years_touched.add(created_year)

        for stroke in data.get("strokes") or []:
            if not isinstance(stroke, dict):
                continue
            try:
                year = self._stroke(stroke, key, ref, pdfs)
            except (TypeError, ValueError, IndexError, KeyError):
                continue  # one malformed stroke must not cost the page
            if year is not None:
                years_touched.add(year)

        for year in years_touched:
            self.year(year).tags.update(tags)

    def _stroke(self, stroke: dict, key: str, ref: PageRef, pdfs: list) -> int | None:
        points = stroke.get("points") or []
        if not points:
            return None
        created = float(stroke.get("created_at") or 0.0)
        if created <= 0:
            return None
        when = datetime.fromtimestamp(created)
        mm = _stroke_length_px(points) / MM_TO_PX
        acc = self.year(when.year)
        stats = acc.stats

        duration = 0.0
        if len(points[0]) >= 4 and len(points[-1]) >= 4:
            duration = float(points[-1][3]) - float(points[0][3])
            if not 0.0 <= duration <= MAX_STROKE_S:
                duration = 0.0

        stats.strokes += 1
        stats.distance_mm += mm
        stats.pen_down_s += duration
        stats.daily_mm[when.timetuple().tm_yday - 1] += mm
        stats.hourly_s[when.hour] += duration
        stats.hourly_strokes[when.hour] += 1
        acc.by_notebook[ref.notebook] += mm
        acc.pages_inked.add(key)
        acc.page_days[key].add(when.timetuple().tm_yday)
        acc.page_mm_by_month[when.month - 1][key] += mm
        acc.refs.setdefault(key, ref)
        acc.spans.append((created, created + duration))

        # Minutes past 05:00, so 03:41 counts as later than 23:10.
        late = (when.hour * 60 + when.minute - 300) % 1440
        if late > acc.latest_key:
            acc.latest_key = late
            stats.latest_stroke = when
        if stats.first_stroke is None or when < stats.first_stroke.when:
            stats.first_stroke = Moment(0.0, when, ref)
        if stats.longest_stroke is None or mm > stats.longest_stroke.amount:
            stats.longest_stroke = Moment(mm, when, ref)

        if stroke.get("tool") == "highlighter":
            stats.highlighter_strokes += 1
        else:
            stats.pen_strokes += 1
            colour = str(stroke.get("color") or "#000000").lower()
            acc.colours[INK if colour in _DEFAULT_INK else colour] += mm
            acc.width_sum += float(stroke.get("base_width") or 0.0)
            pressures = [float(p[2]) for p in points if len(p) >= 3]
            # A mouse writes every point at exactly 1.0: no pressure to speak of.
            if pressures and any(p != 1.0 for p in pressures):
                acc.pressure_sum += sum(pressures)
                acc.pressure_n += len(pressures)
        shape = stroke.get("shape")
        if shape:
            acc.shapes[str(shape)] += 1

        if pdfs:
            x, y = float(points[0][0]), float(points[0][1])
            for media in pdfs:
                mx, my = float(media.get("x", 0.0)), float(media.get("y", 0.0))
                mw, mh = float(media.get("width", 0.0)), float(media.get("height", 0.0))
                if mx <= x <= mx + mw and my <= y <= my + mh:
                    acc.pdfs.add(f"{key}\0{media.get('uid')}")
        return when.year

    def finish(self) -> dict[int, YearStats]:
        return {year: _finish(acc) for year, acc in sorted(self.years.items())}


def _finish(acc: _Year) -> YearStats:  # noqa: C901
    stats = acc.stats
    stats.pages_inked = len(acc.pages_inked)
    stats.by_notebook = [(name, mm) for name, mm in acc.by_notebook.most_common() if mm > 0]
    stats.tags_used = len(acc.tags)
    stats.pdf_pages_annotated = len(acc.pdfs)
    stats.shapes = acc.shapes.most_common()

    ink_total = sum(acc.colours.values())
    if ink_total > 0:
        stats.colours = [(c, mm / ink_total) for c, mm in acc.colours.most_common(8)]
    if stats.pen_strokes:
        stats.mean_width = acc.width_sum / stats.pen_strokes
    if acc.pressure_n:
        stats.mean_pressure = acc.pressure_sum / acc.pressure_n

    start = date(acc.year, 1, 1)
    run = best = 0
    for day_index, mm in enumerate(stats.daily_mm):
        if mm > 0:
            stats.active_days += 1
            run += 1
            best = max(best, run)
        else:
            run = 0
    stats.longest_streak = best
    if stats.active_days:
        busiest = max(range(len(stats.daily_mm)), key=stats.daily_mm.__getitem__)
        stats.busiest_day = date.fromordinal(start.toordinal() + busiest)
    hours = stats.hourly_s if any(stats.hourly_s) else stats.hourly_strokes
    if any(hours):
        stats.busiest_hour = max(range(24), key=hours.__getitem__)

    if acc.spans:
        acc.spans.sort()
        best_span: tuple[float, float] | None = None
        begin, end = acc.spans[0]
        for s_begin, s_end in acc.spans[1:] + [(math.inf, math.inf)]:
            if s_begin - end <= SITTING_GAP_S:
                end = max(end, s_end)
                continue
            if best_span is None or end - begin > best_span[1] - best_span[0]:
                best_span = (begin, end)
            begin, end = s_begin, s_end
        if best_span is not None and best_span[1] > best_span[0]:
            stats.longest_sitting = Moment(
                best_span[1] - best_span[0], datetime.fromtimestamp(best_span[0])
            )

    if acc.page_days:
        key = max(acc.page_days, key=lambda k: len(acc.page_days[k]))
        days = len(acc.page_days[key])
        if days >= 2:
            first = min(acc.page_days[key])
            stats.most_returned = Moment(
                float(days),
                datetime.combine(date.fromordinal(start.toordinal() + first - 1), datetime.min.time()),
                acc.refs[key],
            )

    stats.month_pages_inked = [len(c) for c in acc.page_mm_by_month]
    month_mm = [sum(c.values()) for c in acc.page_mm_by_month]
    if any(month_mm):
        stats.busiest_month = max(range(12), key=month_mm.__getitem__) + 1
    for month, counter in enumerate(acc.page_mm_by_month):
        if counter:
            stats.month_pages[month] = acc.refs[counter.most_common(1)[0][0]]
    return stats


def _listing(
    sources: list[Source],
) -> tuple[list[Coverage], list[tuple[Source, list[Path], list[Path]]], tuple]:
    coverage: list[Coverage] = []
    work: list[tuple[Source, list[Path], list[Path]]] = []
    signature: list = []
    for source in sources:
        root = Path(source.path)
        try:
            reachable = (root / "workspace.json").is_file()
            sections, pages = _notebook_files(root) if reachable else ([], [])
        except OSError:  # unplugged mid-listing
            reachable, sections, pages = False, [], []
        coverage.append(Coverage(source.name, source.path, reachable))
        work.append((source, sections, pages))
        signature.append((source.path, reachable))
        signature.extend((str(p), sync.file_stamp(p)) for p in pages)
        signature.extend(
            (str(s), sync.file_stamp(s / "section.json")) for s in sections
        )
    return coverage, work, tuple(signature)


def scan(
    sources: list[Source],
    *,
    progress: Callable[[int, int], None] | None = None,
    previous: Recap | None = None,
    pause: float = 0.0,
) -> Recap:
    """Read every page of every notebook in *sources* into per-year totals.

    *previous* is handed back untouched when not one file has changed since it
    was made — opening the recap twice in a sitting should not read the year
    twice. *pause* seconds after each page hand the GIL back, for a scan on a
    thread beside a window that is animating.
    """
    coverage, work, signature = _listing(sources)
    if previous is not None and previous.signature == signature:
        return previous

    total = sum(len(pages) for _source, _sections, pages in work)
    done = 0
    state = _Scan()
    step = max(1, total // 50)
    for source, sections, pages in work:
        for section_dir in sections:
            state.section(_read_json(section_dir / "section.json"))
        for page_file in pages:
            data = _read_json(page_file)
            done += 1
            if data is not None:
                ref = PageRef(
                    title=str(data.get("title") or "Untitled"),
                    notebook=source.name,
                    file=str(page_file),
                    workspace=source.path,
                )
                state.page(data, ref)
            if progress is not None and (done % step == 0 or done == total):
                progress(done, total)
            if pause:
                time.sleep(pause)

    years = state.finish()
    for stats in years.values():
        stats.first_ink = _first_ink(stats)
    return Recap(years=years, notebooks=coverage, signature=signature)


def year_has_ink(sources: list[Source], year: int, *, pause: float = 0.0) -> bool:
    """Whether any page in *sources* holds a stroke from *year* — all the
    offer needs to know. Newest pages first and stopping at the first hit, so
    a year that has ink usually costs one file, not the whole year's scan."""
    floor = datetime(year, 1, 1).timestamp()
    pages: list[tuple[float, Path]] = []
    for source in sources:
        root = Path(source.path)
        try:
            if not (root / "workspace.json").is_file():
                continue
            for page in _notebook_files(root)[1]:
                mtime = page.stat().st_mtime
                if mtime >= floor:  # untouched since before the year: no ink from it
                    pages.append((mtime, page))
        except OSError:
            continue
    pages.sort(reverse=True)
    for _mtime, page in pages:
        data = _read_json(page)
        for stroke in (data or {}).get("strokes") or []:
            if isinstance(stroke, dict) and _year_of(stroke.get("created_at")) == year:
                return True
        if pause:
            time.sleep(pause)
    return False


_FIRST_INK_MAX = 400


def _first_ink(stats: YearStats) -> list[InkStroke]:
    """The strokes of the year's first sitting on its first page, read again
    from that one file: the scan keeps no points, and only this page needs them."""
    first = stats.first_stroke
    if first is None or first.page is None:
        return []
    data = _read_json(Path(first.page.file))
    if data is None:
        return []
    t0 = first.when.timestamp()
    dated = []
    for stroke in data.get("strokes") or []:
        try:
            created = float(stroke.get("created_at") or 0.0)
        except (AttributeError, TypeError, ValueError):
            continue
        if created >= t0 - 0.001 and datetime.fromtimestamp(created).year == stats.year:
            dated.append((created, stroke))
    dated.sort(key=lambda pair: pair[0])
    ink: list[InkStroke] = []
    end = t0
    for created, stroke in dated:
        if created - end > SITTING_GAP_S or len(ink) >= _FIRST_INK_MAX:
            break
        try:
            raw = stroke.get("points") or []
            points = tuple(
                (float(p[0]), float(p[1]), float(p[3]) if len(p) >= 4 else i * 0.012)
                for i, p in enumerate(raw)
            )
        except (TypeError, ValueError, IndexError):
            continue
        if not points:
            continue
        duration = min(max(points[-1][2] - points[0][2], 0.0), MAX_STROKE_S)
        colour = str(stroke.get("color") or "#000000").lower()
        ink.append(InkStroke(
            start=created - t0,
            colour=INK if colour in _DEFAULT_INK else colour,
            width=float(stroke.get("base_width") or 2.0),
            points=points,
            highlighter=stroke.get("tool") == "highlighter",
        ))
        end = max(end, created + duration)
    return ink


# ── words for numbers ────────────────────────────────────────────────


def format_distance(mm: float) -> tuple[str, str]:
    """(number, unit) at the scale a person would say it."""
    if mm < 1000.0:
        cm = mm / 10.0
        return (f"{cm:.1f}" if cm < 10 else f"{cm:.0f}"), "cm"
    if mm < 1_000_000.0:
        m = mm / 1000.0
        return (f"{m:.1f}" if m < 10 else f"{m:.0f}"), "m"
    return f"{mm / 1_000_000.0:.2f}", "km"


def format_duration(seconds: float) -> str:
    minutes = int(round(seconds / 60.0))
    if minutes < 1:
        return "under a minute"
    hours, minutes = divmod(minutes, 60)
    if not hours:
        return f"{minutes} min"
    return f"{hours} h {minutes:02d} min" if minutes else f"{hours} h"


def format_count(value: int) -> str:
    return f"{value:,}"


# Lengths people can picture, in mm.
_YARDSTICKS: list[tuple[float, str, str, str]] = [
    (297.0, "sheet of A4", "sheets of A4", "Laid end to end"),
    (50_000.0, "Olympic pool", "Olympic pools", "Laid end to end"),
    (105_000.0, "football pitch", "football pitches", "Laid end to end"),
    (330_000.0, "Eiffel Tower", "Eiffel Towers", "Stood on end"),
    (42_195_000.0, "marathon", "marathons", "Laid end to end"),
]


def distance_comparison(mm: float) -> str:
    """One sentence that makes a distance picturable, or "" if it is too short."""
    chosen = None
    for yardstick in _YARDSTICKS:
        if mm >= yardstick[0] * 1.5:
            chosen = yardstick
    if chosen is None:
        return ""
    length, _one, many, lead = chosen
    ratio = mm / length
    amount = f"{ratio:.1f}" if ratio < 10 else format_count(int(round(ratio)))
    return f"{lead}, that is {amount} {many}."


def distance_guesses(mm: float, year: int) -> tuple[list[float], int]:
    """Three answers to "how far did your pen travel?", smallest first, and
    which one is true. Where the truth sits changes from year to year."""
    spread = [(1.0, 3.5, 12.0), (0.2, 1.0, 4.0), (1 / 12, 0.25, 1.0)][year % 3]
    return [mm * k for k in spread], spread.index(1.0)


def words_comparison(words: int) -> str:
    """Typed words as something a person can picture, or "" for a handful."""
    if words < 500:
        return ""
    if words >= 60_000:
        novels = words / 80_000
        return f"About {novels:.1f} novels’ worth of words." if novels >= 1.05 else "About a novel’s worth of words."
    return f"About as many words as a {max(2, round(words / 250))}-page story."


def time_of_day(stats: YearStats) -> str | None:
    """When the year was mostly written: night, morning, afternoon or evening."""
    if stats.busiest_hour is None:
        return None
    hour = stats.busiest_hour
    if hour >= 21 or hour < 5:
        return "night"
    if hour < 12:
        return "morning"
    if hour < 17:
        return "afternoon"
    return "evening"


@dataclass(frozen=True)
class WriterType:
    uid: str
    name: str
    reason: str


def _share(values: list, hours: tuple[int, ...]) -> float:
    total = sum(values)
    return sum(values[h] for h in hours) / total if total else 0.0


def writer_type(stats: YearStats) -> WriterType:
    """A name for how this year was written, and the fact it rests on."""
    hours = stats.hourly_s if any(stats.hourly_s) else stats.hourly_strokes
    night = _share(hours, (21, 22, 23, 0, 1, 2, 3))
    morning = _share(hours, (5, 6, 7, 8, 9))
    snapped = stats.shapes_snapped
    marks = stats.pen_strokes + stats.highlighter_strokes
    highlight = stats.highlighter_strokes / marks if marks else 0.0
    if night >= 0.4:
        found = WriterType("night", "Night Scribbler", f"{night:.0%} of your ink landed between 21:00 and 04:00.")
    elif morning >= 0.35:
        found = WriterType("morning", "Early Bird", f"{morning:.0%} of your ink landed before 10:00.")
    elif snapped >= 50 and snapped >= 0.03 * stats.strokes:
        return WriterType("shapes", "Shape Maker", f"You held still for {format_count(snapped)} clean shapes.")
    elif len(stats.colours) >= 4 and stats.colours[0][1] <= 0.6:
        found = WriterType(
            "colours", "Colourist",
            f"{len(stats.colours)} colours, and none of them more than {stats.colours[0][1]:.0%} of the ink.",
        )
    elif stats.pdf_pages_annotated >= 20 or highlight >= 0.2:
        reason = (
            f"You wrote on {format_count(stats.pdf_pages_annotated)} PDF pages."
            if stats.pdf_pages_annotated >= 20
            else f"{highlight:.0%} of your strokes were highlighter."
        )
        found = WriterType("annotator", "Annotator", reason)
    elif stats.longest_streak >= 21:
        found = WriterType("streak", "Daily Writer", f"You wrote {stats.longest_streak} days in a row.")
    else:
        found = WriterType(
            "steady", "Steady Hand",
            f"{format_count(stats.strokes)} strokes over {format_count(stats.active_days)} days.",
        )
    if snapped >= 10:
        return WriterType(found.uid, found.name, f"{found.reason} And you snapped {format_count(snapped)} shapes clean.")
    return found


def month_name(month: int) -> str:
    return date(2000, month, 1).strftime("%B")


def short_date(day: date | datetime) -> str:
    return f"{day.day} {day.strftime('%b')}"
