"""Your year in ink, on screen: a short story told one fact at a time.

Not the presentation engine — a dimming scrim and a stage, both children of
the main window, so a pen tap on the stage can never reach the canvas as ink
(see ui/tour_overlay.py).

Every beat is painted in one 960 × 600 design space and scaled to the stage,
so the layout is the same at any window size and a saved picture is the same
picture. The story keeps its own palette rather than the app theme: it is a
thing to look at, like a poster, and its colours are part of what it says.
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRegion,
)
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..core import motion
from ..core.glass_popup import css_radius
from ..core.island import paint_shadow
from ..core.recap import (
    INK,
    InkStroke,
    PageRef,
    Recap,
    YearStats,
    distance_comparison,
    distance_guesses,
    format_count,
    format_distance,
    format_duration,
    mood,
    month_name,
    season_year,
    short_date,
    time_of_day,
    words_comparison,
    writer_type,
)
from ..core.theme import Theme
from ..model.page import MM_TO_PX

W, H = 960.0, 600.0
_ASSETS = Path(__file__).resolve().parent.parent / "assets"
_DISPLAY = "Bricolage Grotesque"
_BODY = ["Inter", "Adwaita Sans", "Segoe UI", "sans-serif"]

CHARCOAL, CREAM, INK_C = "#24221F", "#F4EFE6", "#2A2622"
MUTED, SOFT, FAINT = "#5A524A", "#CFC6B8", "#9A9088"
CLAY_DEEP, CLAY, PEACH, BLUSH = "#B4532F", "#C96442", "#E58A62", "#FBE9DF"
MUSTARD, PLUM, LILAC, SAGE, SAGE_INK = "#E3B04B", "#4E3044", "#E9DCE4", "#8A9A78", "#1F2419"
BERRY, BOW, SNOWBANK = "#A7313A", "#C8434D", "#FBF8F2"
LIGHTS = ("#E3B04B", "#D8545C", "#8FBF8F")

BEAT_S = 5.5  # how long a beat stays when the story plays itself
SETTLE_S = 4.2  # by then every beat has finished arriving


# ── type ─────────────────────────────────────────────────────────────


def _register_display() -> None:
    if _DISPLAY not in QFontDatabase.families():
        QFontDatabase.addApplicationFont(str(_ASSETS / "BricolageGrotesque.ttf"))


def _display(px: float, tracking: float = -0.03) -> QFont:
    font = QFont(_DISPLAY)
    font.setPixelSize(max(1, round(px)))
    font.setWeight(QFont.Weight.ExtraBold)
    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, px * tracking)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    font.setVariableAxis(QFont.Tag("opsz"), float(min(96.0, max(12.0, px))))
    return font


def _body(px: float, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    font = QFont()
    font.setFamilies(_BODY)
    font.setPixelSize(max(1, round(px)))
    font.setWeight(weight)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return font


def _fit(font_for: Callable[[float], QFont], px: float, text: str, width: float) -> QFont:
    """The largest size up to *px* at which *text* fits on one line of *width*."""
    font = font_for(px)
    advance = QFontMetricsF(font).horizontalAdvance(text)
    if advance > width:
        font = font_for(px * width / advance * 0.98)
    return font


# ── easing ───────────────────────────────────────────────────────────


def _clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if v < lo else hi if v > hi else v


def _out_back(u: float, s: float = 1.3) -> float:
    u -= 1.0
    return u * u * ((s + 1) * u + s) + 1.0


def _out_cubic(u: float) -> float:
    return 1.0 - (1.0 - u) ** 3


def _in_out(u: float) -> float:
    return 4 * u ** 3 if u < 0.5 else 1 - (-2 * u + 2) ** 3 / 2


def _rise(t: float, delay: float = 0.0, dur: float = 0.7) -> tuple[float, float]:
    """(opacity, y offset) of something sliding up into place."""
    u = _clamp((t - delay) / dur)
    return _clamp(u * 1.6), 28.0 * (1.0 - _out_back(u, 1.2))


def _pop(t: float, delay: float = 0.0, dur: float = 0.8) -> tuple[float, float]:
    """(opacity, scale) of something springing into place."""
    u = _clamp((t - delay) / dur)
    return _clamp(u * 1.5), 0.6 + 0.4 * _out_back(u, 2.2)


def _draw_frac(t: float, delay: float, dur: float) -> float:
    return _in_out(_clamp((t - delay) / dur))


# ── drawing ──────────────────────────────────────────────────────────

_SVG_TOKEN = re.compile(r"[MLCSQZmlcsqz]|-?\d*\.?\d+(?:e-?\d+)?")


def _svg(d: str) -> QPainterPath:
    """A path from SVG path data — absolute M, L, C, S, Q and Z are enough here."""
    tokens = _SVG_TOKEN.findall(d)
    path = QPainterPath()
    i, command = 0, "M"
    last_ctrl: QPointF | None = None

    def num() -> float:
        nonlocal i
        i += 1
        return float(tokens[i - 1])

    while i < len(tokens):
        if tokens[i].isalpha():
            command = tokens[i]
            i += 1
            if command in "Zz":
                path.closeSubpath()
                continue
        if command == "M":
            path.moveTo(num(), num())
            command = "L"
        elif command == "L":
            path.lineTo(num(), num())
        elif command == "C":
            c1, c2, end = QPointF(num(), num()), QPointF(num(), num()), QPointF(num(), num())
            path.cubicTo(c1, c2, end)
            last_ctrl = c2
            continue
        elif command == "S":
            here = path.currentPosition()
            c1 = here * 2 - last_ctrl if last_ctrl is not None else here
            c2, end = QPointF(num(), num()), QPointF(num(), num())
            path.cubicTo(c1, c2, end)
            last_ctrl = c2
            continue
        elif command == "Q":
            c, end = QPointF(num(), num()), QPointF(num(), num())
            path.quadTo(c, end)
        last_ctrl = None
    return path


def _ink(p: QPainter, path: QPainterPath, colour: str | QColor, width: float, frac: float = 1.0) -> None:
    """*path* drawn as far as *frac* of its length, with round ends."""
    if frac <= 0:
        return
    pen = QPen(QColor(colour), width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    if frac < 1:
        # Dash units are pen widths: one dash as long as the drawn part.
        total = path.length() / width
        pen.setDashPattern([max(0.001, total * frac), total + 4])
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(path)


def _line(p: QPainter, text: str, font: QFont, colour: str, rect: QRectF, *,
          align: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignLeft, opacity: float = 1.0,
          dy: float = 0.0, scale: float = 1.0) -> None:
    """One line of *text* centred vertically in *rect*."""
    if opacity <= 0:
        return
    metrics = QFontMetricsF(font)
    advance = metrics.horizontalAdvance(text)
    if align & Qt.AlignmentFlag.AlignHCenter:
        x = rect.center().x() - advance / 2
    elif align & Qt.AlignmentFlag.AlignRight:
        x = rect.right() - advance
    else:
        x = rect.left()
    base = rect.top() + (rect.height() - metrics.ascent() - metrics.descent()) / 2 + metrics.ascent()
    p.save()
    p.setOpacity(p.opacity() * opacity)
    if scale != 1.0:
        centre = QPointF(x + advance / 2, rect.center().y())
        p.translate(centre)
        p.scale(scale, scale)
        p.translate(-centre)
    p.translate(0, dy)
    p.setFont(font)
    p.setPen(QColor(colour))
    p.drawText(QPointF(x, base), text)
    p.restore()


def _runs(p: QPainter, runs: list[tuple[str, str]], font: QFont, rect: QRectF, *,
          opacity: float = 1.0, dy: float = 0.0) -> None:
    """A line in several colours, left-aligned."""
    if opacity <= 0:
        return
    metrics = QFontMetricsF(font)
    x = rect.left()
    base = rect.top() + (rect.height() - metrics.ascent() - metrics.descent()) / 2 + metrics.ascent()
    p.save()
    p.setOpacity(p.opacity() * opacity)
    p.translate(0, dy)
    p.setFont(font)
    for text, colour in runs:
        p.setPen(QColor(colour))
        p.drawText(QPointF(x, base), text)
        x += metrics.horizontalAdvance(text)
    p.restore()


_WRAP = Qt.TextFlag.TextWordWrap


def _wrapped_h(text: str, font: QFont, width: float) -> float:
    return QFontMetricsF(font).boundingRect(QRectF(0, 0, width, 10_000), int(_WRAP), text).height()


def _para(p: QPainter, text: str, font: QFont, colour: str, rect: QRectF, *,
          align: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignLeft, opacity: float = 1.0, dy: float = 0.0) -> None:
    if opacity <= 0 or not text:
        return
    p.save()
    p.setOpacity(p.opacity() * opacity)
    p.translate(0, dy)
    p.setFont(font)
    p.setPen(QColor(colour))
    p.drawText(rect, int(align | Qt.AlignmentFlag.AlignTop) | int(_WRAP), text)
    p.restore()


def _stack(heights: list[float], gaps: list[float], centre: float = H / 2 + 6) -> list[float]:
    """Tops for blocks of *heights* with *gaps* between, centred on *centre*."""
    total = sum(heights) + sum(gaps)
    y = centre - total / 2
    tops = []
    for index, h in enumerate(heights):
        tops.append(y)
        y += h + (gaps[index] if index < len(gaps) else 0)
    return tops


def _pill(p: QPainter, rect: QRectF, fill: str | QColor) -> None:
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(fill))
    p.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)


def _with_alpha(colour: str, alpha: float) -> QColor:
    c = QColor(colour)
    c.setAlphaF(alpha)
    return c


# ── words ────────────────────────────────────────────────────────────


def _distance(mm: float) -> str:
    number, unit = format_distance(mm)
    return f"{number} {unit}"


def _join(names: list[str]) -> str:
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def _plural(word: str, count: int) -> str:
    if count == 1:
        return word
    return word + ("es" if word.endswith(("s", "x", "ch", "sh")) else "s")


def _quoted(title: str, limit: int = 38) -> str:
    title = title if len(title) <= limit else title[: limit - 1].rstrip() + "…"
    return f"“{title}”"


def coverage_text(recap: Recap) -> str:
    """Which notebooks the figures came from, and which could not be read."""
    reached = [n.name for n in recap.reachable()]
    missing = [n.name for n in recap.unreachable()]
    if not missing:
        return f"From {_join(reached)}." if reached else ""
    verb = "was" if len(missing) == 1 else "were"
    return (
        f"From {len(reached)} of {len(recap.notebooks)} notebooks — "
        f"{_join(missing)} {verb} not reachable."
    )


def _colour_names() -> dict[str, str]:
    from .toolbar import ToolBar

    return {colour.lower(): name for name, colour in ToolBar.COLOR_CHOICES}


def _colour_word(hex_colour: str) -> str:
    """A plain name for a colour the toolbar has no name for."""
    c = QColor(hex_colour)
    hue, sat, light = c.hslHueF(), c.hslSaturationF(), c.lightnessF()
    if sat < 0.15 or hue < 0:
        return "Black" if light < 0.2 else "White" if light > 0.9 else "Grey"
    degrees = hue * 360
    if 15 <= degrees < 45 and light < 0.35:
        return "Brown"
    for limit, name in ((15, "Red"), (45, "Orange"), (68, "Yellow"), (165, "Green"),
                        (195, "Teal"), (255, "Blue"), (290, "Purple"), (345, "Pink")):
        if degrees < limit:
            return name
    return "Red"


def _longest_run(daily: list[float]) -> tuple[int, int] | None:
    """Day indices (first, last) of the longest run of days with ink."""
    best: tuple[int, int] | None = None
    start = None
    for index, mm in enumerate(daily + [0.0]):
        if mm > 0 and start is None:
            start = index
        elif mm <= 0 and start is not None:
            if best is None or index - 1 - start > best[1] - best[0]:
                best = (start, index - 1)
            start = None
    return best


# ── the story ────────────────────────────────────────────────────────


@dataclass
class _Beat:
    uid: str
    bg: str
    light: bool  # a light ground: dark text and dark chrome
    paint: Callable[[QPainter, float], None]
    waits: bool = False  # does not move on by itself


@dataclass
class _Tile:
    value: str
    label: str


class RecapStory(QWidget):
    """The stage: one beat at a time, a progress bar along the top."""

    close_requested = Signal()
    save_requested = Signal()
    year_requested = Signal(int)
    step_changed = Signal(str)  # the beat's uid

    PAD = 24  # room for the shadow around the stage
    RADIUS = 22.0
    BACK_ZONE = 0.3  # the left part of the stage that steps back

    _KEYS = {
        Qt.Key.Key_Escape, Qt.Key.Key_Left, Qt.Key.Key_Right,
        Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space,
    }

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        _register_display()
        self.setObjectName("recapStory")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self._dark = False
        self._beats: list[_Beat] = []
        self._index = 0
        self._years: list[int] = []
        self._year: int | None = None
        self._stats: YearStats | None = None
        self._mood = "plain"
        self._today = date.today()
        self._hits: list[tuple[QRectF, Callable[[], None]]] = []
        self._playing = motion.factor() > 0
        self._anim_t0 = time.monotonic()
        self._run_acc = 0.0
        self._run_since = time.monotonic()
        self._guess: int | None = None
        self._guess_at = 0.0
        self._loading = (0, 0)
        self._message = ("", "")
        self._coverage = ""
        self._month_thumb: QPixmap | None = None
        self._thumb_at = 0.0
        self._snow = None
        self._clock = QTimer(self)
        self._clock.setTimerType(Qt.TimerType.PreciseTimer)
        self._clock.setInterval(16)
        self._clock.timeout.connect(self._tick)

    # ── geometry ─────────────────────────────────────────────────────
    def stage_rect(self) -> QRectF:
        return QRectF(self.rect()).adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)

    def set_stage(self, stage: QRect) -> None:
        self.setGeometry(stage.adjusted(-self.PAD, -self.PAD, self.PAD, self.PAD))

    def _scale(self) -> float:
        return self.stage_rect().width() / W

    def _to_design(self, pos: QPointF) -> QPointF:
        stage = self.stage_rect()
        return (pos - stage.topLeft()) / self._scale()

    # ── content ──────────────────────────────────────────────────────
    def set_dark(self, dark: bool) -> None:
        self._dark = dark
        self.update()

    def _set_beats(self, beats: list[_Beat], index: int = 0, *, animate: bool = True) -> None:
        self._beats = beats
        self.go(index, animate=animate)

    def show_loading(self, done: int = 0, total: int = 0) -> None:
        self._loading = (done, total)
        if self.current_uid() != "loading":
            self._set_mood("plain")
            self._set_years([], None)
            self._set_beats([_Beat("loading", CHARCOAL, False, self._paint_loading, waits=True)])
        self.update()

    def show_message(self, title: str, body: str, *, years: list[int] | None = None,
                     year: int | None = None) -> None:
        self._message = (title, body)
        self._set_mood("plain")
        self._set_years(years or [], year)
        self._set_beats([_Beat("message", CHARCOAL, False, self._paint_message, waits=True)])

    def show_year(self, recap: Recap, year: int, *, index: int = 0, animate: bool = True,
                  today: date | None = None) -> None:
        stats = recap.years[year]
        self._stats, self._year = stats, year
        self._coverage = coverage_text(recap)
        self._month_thumb = None
        self._guess = None
        self._today = today or date.today()
        self._set_mood(mood(year, self._today))
        self._set_years(recap.years_with_ink(), year)
        self._prepare(stats)
        beats = [_Beat("intro", CHARCOAL, False, self._paint_intro)]
        if stats.first_ink:
            beats.append(_Beat("first", CREAM, True, self._paint_first))
        beats.append(_Beat("guess", MUSTARD, True, self._paint_guess, waits=True))
        beats.append(_Beat("distance", CLAY_DEEP, False, self._paint_distance))
        if self._inks:
            beats.append(_Beat("ink", CREAM, True, self._paint_ink))
        beats.append(_Beat("days", CHARCOAL, False, self._paint_days))
        if self._made:
            beats.append(_Beat("made", MUSTARD, True, self._paint_made))
        if stats.busiest_hour is not None:
            beats.append(_Beat("hours", PLUM, False, self._paint_hours))
        if stats.busiest_month is not None:
            beats.append(_Beat("month", SAGE, True, self._paint_month))
        beats.append(_Beat("writer", CLAY_DEEP, False, self._paint_writer))
        beats.append(_Beat("summary", CHARCOAL, False, self._paint_summary, waits=True))
        self._set_beats(beats, index, animate=animate)

    def set_month_thumb(self, pixmap: QPixmap | None) -> None:
        if pixmap is not None and not pixmap.isNull():
            self._month_thumb = pixmap
            self._thumb_at = self._anim_time()
            self.update()

    def _set_mood(self, value: str) -> None:
        self._mood = value
        festive = value == "festive"
        if festive and self._snow is None:
            from .snow import Snowfall

            self._snow = Snowfall(self, per_10k=0.75, max_r=3.0, pace=0.8, seed=12)
            self._snow.resize(W, H)
            self._snow.frame.connect(self.update)
        elif not festive and self._snow is not None:
            self._snow.deleteLater()
            self._snow = None

    def is_festive(self) -> bool:
        return self._snow is not None

    def _set_years(self, years: list[int], year: int | None) -> None:
        self._years, self._year = years, year

    def step_year(self, delta: int) -> None:
        if self._year not in self._years:
            return
        position = self._years.index(self._year) + delta
        if 0 <= position < len(self._years):
            self.year_requested.emit(self._years[position])

    def _prepare(self, stats: YearStats) -> None:
        """Everything the beats say, worked out once per year shown."""
        names = _colour_names()
        colours = list(stats.colours)
        if len(colours) > 4:
            colours = colours[:3] + [("others", sum(share for _c, share in colours[3:]))]
        self._inks: list[tuple[str, str, float]] = []
        for colour, share in colours:
            if colour == INK:
                self._inks.append(("Ink", INK_C, share))
            elif colour == "others":
                self._inks.append(("Others", "#A39A8E", share))
            else:
                self._inks.append((names.get(colour) or _colour_word(colour), colour, share))

        made = [
            (stats.pages_made, "page"), (stats.sections_made, "section"), (stats.words_typed, "word"),
        ]
        self._made = [
            (count, _plural(word, count) + (" typed" if word == "word" else ""))
            for count, word in made if count
        ]
        self._writer = writer_type(stats)
        self._replay = self._schedule_replay(stats.first_ink)

        tiles = [_Tile(_distance(stats.distance_mm), "of ink"),
                 _Tile(format_count(stats.active_days), "days written on")]
        if stats.longest_streak > 1:
            tiles.append(_Tile(f"{stats.longest_streak} days", "longest streak"))
        if stats.busiest_hour is not None:
            tiles.append(_Tile(f"{stats.busiest_hour:02d}:00", "busiest hour"))
        if stats.busiest_month is not None:
            tiles.append(_Tile(month_name(stats.busiest_month), "busiest month"))
        for count, label in self._made:
            tiles.append(_Tile(format_count(count), label.replace("pages", "pages made")
                               .replace("sections", "sections made")))
        if stats.shapes_snapped:
            tiles.append(_Tile(format_count(stats.shapes_snapped), "shapes snapped"))
        tiles.append(_Tile(format_count(stats.strokes), _plural("stroke", stats.strokes)))
        self._tiles = tiles[:8]

    @staticmethod
    def _schedule_replay(ink: list[InkStroke]) -> list[tuple[float, float, InkStroke]]:
        """(begin, end, stroke) on a clock of a few seconds: each stroke at its
        own pace, the pauses between them cut short."""
        out = []
        cursor, prev_end = 0.0, None
        for stroke in ink:
            span = stroke.points[-1][2] - stroke.points[0][2]
            pause = 0.0 if prev_end is None else min(max(stroke.start - prev_end, 0.0), 0.25)
            begin = cursor + pause
            end = begin + _clamp(span, 0.05, 2.0)
            out.append((begin, end, stroke))
            cursor, prev_end = end, stroke.start + span
        total = cursor
        if total > 3.4:
            k = 3.4 / total
            out = [(b * k, e * k, s) for b, e, s in out]
        return out

    # ── stepping ─────────────────────────────────────────────────────
    def card_uids(self) -> list[str]:
        return [beat.uid for beat in self._beats]

    def current_uid(self) -> str:
        return self._beats[self._index].uid if self._beats else ""

    def is_playing(self) -> bool:
        return self._playing

    def go(self, index: int, *, animate: bool = True) -> None:
        if not self._beats:
            return
        self._index = max(0, min(index, len(self._beats) - 1))
        now = time.monotonic()
        self._anim_t0 = now if animate else now - 1000.0
        self._run_acc, self._run_since = 0.0, now
        if self.current_uid() == "guess":
            self._guess = None
        self._sync_clock()
        self.update()
        self.step_changed.emit(self.current_uid())

    def advance(self) -> None:
        if self._index >= len(self._beats) - 1:
            self.close_requested.emit()
        else:
            self.go(self._index + 1)

    def back(self) -> None:
        if self._index > 0:
            self.go(self._index - 1)

    def restart(self) -> None:
        self._playing = motion.factor() > 0
        self.go(0)

    def set_playing(self, playing: bool) -> None:
        if playing == self._playing:
            return
        now = time.monotonic()
        if self._playing:
            self._run_acc += now - self._run_since
        self._run_since = now
        self._playing = playing
        self._sync_clock()
        self.update()

    def pick_guess(self, index: int) -> None:
        if self.current_uid() != "guess" or self._guess is not None:
            return
        self._guess = index
        self._guess_at = time.monotonic()
        self._sync_clock()
        self.update()

    def finish_animations(self) -> None:
        self._anim_t0 = time.monotonic() - 1000.0
        self.update()

    # ── clock ────────────────────────────────────────────────────────
    def _anim_time(self) -> float:
        factor = motion.factor()
        if factor <= 0:
            return 1000.0
        return (time.monotonic() - self._anim_t0) / factor

    def _run_time(self) -> float:
        extra = time.monotonic() - self._run_since if self._playing else 0.0
        return self._run_acc + extra

    def _needs_frames(self) -> bool:
        if not self.isVisible() or not self._beats:
            return False
        beat = self._beats[self._index]
        if self._anim_time() < SETTLE_S:
            return True
        if self._guess is not None and beat.uid == "guess":
            return True
        return self._playing and not beat.waits

    def _sync_clock(self) -> None:
        # Once a beat has arrived only the progress bar moves: no need for 60 fps.
        self._clock.setInterval(16 if self._anim_time() < SETTLE_S else 50)
        if self._needs_frames():
            if not self._clock.isActive():
                self._clock.start()
        else:
            self._clock.stop()

    def _tick(self) -> None:
        if self._beats:
            beat = self._beats[self._index]
            if beat.uid == "guess" and self._guess is not None and time.monotonic() - self._guess_at > 1.3:
                self.advance()
                return
            if self._playing and not beat.waits and self._run_time() >= BEAT_S:
                self.advance()
                return
        self.update()
        self._sync_clock()

    def showEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().showEvent(event)
        QTimer.singleShot(0, self._sync_clock)

    def hideEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().hideEvent(event)
        self._clock.stop()

    # ── input ────────────────────────────────────────────────────────
    def event(self, event) -> bool:  # noqa: D401 (Qt override)
        # The arrows and Enter are ours while the story is up, not a shortcut's.
        if event.type() == QEvent.Type.ShortcutOverride and event.key() in self._KEYS:
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if self.handle_key(event.key()):
            event.accept()
            return
        super().keyPressEvent(event)

    def handle_key(self, key: int) -> bool:
        stepping = self.current_uid() not in ("loading", "message")
        if key == Qt.Key.Key_Escape:
            self.close_requested.emit()
        elif key in (Qt.Key.Key_Right, Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            if stepping:
                self.advance()
        elif key == Qt.Key.Key_Left:
            self.back()
        else:
            return False
        return True

    def _hit_at(self, pos: QPointF) -> Callable[[], None] | None:
        for rect, action in reversed(self._hits):
            if rect.contains(pos):
                return action
        return None

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        event.accept()
        if not self.stage_rect().contains(event.position()):
            return
        pos = self._to_design(event.position())
        action = self._hit_at(pos)
        if action is not None:
            action()
        elif self.current_uid() not in ("loading", "message", "summary"):
            if pos.x() < W * self.BACK_ZONE:
                self.back()
            else:
                self.advance()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        inside = self.stage_rect().contains(event.position())
        hit = inside and self._hit_at(self._to_design(event.position())) is not None
        self.setCursor(Qt.CursorShape.PointingHandCursor if hit else Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)

    # ── painting ─────────────────────────────────────────────────────
    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        if not self._beats:
            return
        stage = self.stage_rect()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        paint_shadow(p, stage, self.RADIUS, True)
        clip = QPainterPath()
        clip.addRoundedRect(stage, self.RADIUS, self.RADIUS)
        p.setClipPath(clip)
        p.translate(stage.topLeft())
        s = self._scale()
        p.scale(s, s)
        beat = self._beats[self._index]
        p.fillRect(QRectF(0, 0, W, H), QColor(beat.bg))
        self._hits = []
        t = self._anim_time()
        beat.paint(p, t)
        if self._snow is not None:
            self._paint_snow(p, beat.light)
        self._paint_chrome(p, beat)

    def _paint_snow(self, p: QPainter, light: bool) -> None:
        rim = QColor(60, 50, 40, 80) if light else None
        self._snow.paint(p, QColor(255, 255, 255), 0.95, rim=rim)
        bank = _svg("M0 572 C 90 556, 160 580, 260 568 S 420 554, 520 570 S 700 584, 800 566 "
                    "S 920 558, 960 568 L 960 600 L 0 600 Z")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_with_alpha(SNOWBANK, 0.92))
        p.drawPath(bank)

    def _chip(self, p: QPainter, rect: QRectF, text: str, colour: str, action, *, enabled: bool = True) -> None:
        _pill(p, rect, QColor(128, 120, 110, 77))
        _line(p, text, _body(13, QFont.Weight.DemiBold), colour, rect,
              align=Qt.AlignmentFlag.AlignHCenter, opacity=1.0 if enabled else 0.35)
        if enabled:
            self._hits.append((rect, action))

    def _paint_chrome(self, p: QPainter, beat: _Beat) -> None:
        text = INK_C if beat.light else CREAM
        right = W - 24
        close = QRectF(right - 32, 8, 32, 32)
        _pill(p, close, QColor(128, 120, 110, 77))
        pen = QPen(QColor(text), 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        c = close.center()
        p.drawLine(c + QPointF(-5, -5), c + QPointF(5, 5))
        p.drawLine(c + QPointF(-5, 5), c + QPointF(5, -5))
        self._hits.append((close, self.close_requested.emit))
        right = close.left() - 8

        stepping = beat.uid not in ("loading", "message")
        if stepping:
            label = "Pause" if self._playing else "Play"
            chip = QRectF(right - 64, 8, 64, 32)
            self._chip(p, chip, label, text, lambda: self.set_playing(not self._playing))
            right = chip.left() - 8
        if len(self._years) > 1 and self._year in self._years:
            position = self._years.index(self._year)
            year_rect = QRectF(right - 104, 8, 104, 32)
            _pill(p, year_rect, QColor(128, 120, 110, 77))
            _line(p, str(self._year), _body(13, QFont.Weight.DemiBold), text, year_rect,
                  align=Qt.AlignmentFlag.AlignHCenter)
            prev_rect = QRectF(year_rect.left(), 8, 30, 32)
            next_rect = QRectF(year_rect.right() - 30, 8, 30, 32)
            for rect, glyph, ok, delta in ((prev_rect, "‹", position > 0, -1),
                                           (next_rect, "›", position < len(self._years) - 1, 1)):
                _line(p, glyph, _body(17, QFont.Weight.DemiBold), text, rect,
                      align=Qt.AlignmentFlag.AlignHCenter, opacity=1.0 if ok else 0.3)
                if ok:
                    self._hits.append((rect, lambda d=delta: self.step_year(d)))
            right = year_rect.left() - 8

        if not stepping:
            return
        count = len(self._beats)
        x0, x1, gap = 24.0, right - 6, 6.0
        seg = (x1 - x0 - gap * (count - 1)) / count
        run = _clamp(self._run_time() / BEAT_S) if self._playing and not beat.waits else 0.0
        festive = self._mood == "festive"
        for i in range(count):
            rect = QRectF(x0 + i * (seg + gap), 22, seg, 4)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(128, 120, 110, 90))
            p.drawRoundedRect(rect, 2, 2)
            fill = 1.0 if i < self._index else (max(run, 0.08) if i == self._index else 0.0)
            if fill <= 0:
                continue
            colour = QColor(LIGHTS[i % 3] if festive else text)
            if festive:
                p.setBrush(_with_alpha(colour.name(), 0.35))
                p.drawRoundedRect(rect.adjusted(-2, -3, 2, 3), 5, 5)
            p.setBrush(colour)
            p.drawRoundedRect(QRectF(rect.left(), rect.top(), rect.width() * fill, 4), 2, 2)

    # ── the beats ────────────────────────────────────────────────────
    _SQUIGGLE = ("M20 90 C 60 20, 100 20, 110 80 S 150 130, 180 70 S 230 10, 250 70 S 290 120, 320 60 "
                 "C 340 30, 360 40, 370 80 S 420 120, 440 60 S 480 40, 500 70")

    def _paint_loading(self, p: QPainter, t: float) -> None:
        done, total = self._loading
        _line(p, "Reading your year…", _display(44), CREAM, QRectF(0, 210, W, 60),
              align=Qt.AlignmentFlag.AlignHCenter)
        path = _svg(self._SQUIGGLE)
        p.save()
        p.translate(220, 260)
        _ink(p, path, "#3A3733", 6)
        _ink(p, path, CLAY, 6, done / total if total else 0.04)
        p.restore()
        caption = f"{format_count(done)} of {format_count(total)} pages" if total else "Finding your notebooks"
        _line(p, caption, _body(16), SOFT, QRectF(0, 410, W, 24), align=Qt.AlignmentFlag.AlignHCenter)

    def _paint_message(self, p: QPainter, t: float) -> None:
        title, body = self._message
        title_font, body_font = _display(44), _body(18)
        title_h = _wrapped_h(title, title_font, 720)
        body_h = _wrapped_h(body, body_font, 640)
        top, body_top = _stack([title_h, body_h], [18])
        o, dy = _rise(t)
        _para(p, title, title_font, CREAM, QRectF(120, top, 720, title_h),
              align=Qt.AlignmentFlag.AlignHCenter, opacity=o, dy=dy)
        o, dy = _rise(t, 0.2)
        _para(p, body, body_font, SOFT, QRectF(160, body_top, 640, body_h),
              align=Qt.AlignmentFlag.AlignHCenter, opacity=o, dy=dy)

    def _paint_intro(self, p: QPainter, t: float) -> None:
        year = str(self._year)
        festive, so_far = self._mood == "festive", self._mood == "so_far"
        if festive:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_with_alpha(MUSTARD, 0.16))
            for y in range(14, int(H), 28):
                for x in range(14, int(W), 28):
                    p.drawEllipse(QPointF(x, y), 2.2, 2.2)

        if so_far:
            title = f"{year}, so far"
            sub = (f"It’s only {month_name(self._today.month)}. The year isn’t finished, "
                   "but nobody said you can’t peek.")
        else:
            title = year
            sub = "Your year in ink, wrapped up for the holidays." if festive else "Your year in ink"
        title_font = _fit(_display, 120 if so_far else 132, title, 880)
        sub_font = _body(22)
        sub_h = _wrapped_h(sub, sub_font, 640)
        squiggle_top, title_top, sub_top = _stack([140, 136, sub_h], [8, 8])

        path = _svg(self._SQUIGGLE)
        p.save()
        p.translate(220, squiggle_top)
        if so_far:
            dots = QPen(QColor("#6E655B"), 5)
            dots.setCapStyle(Qt.PenCapStyle.RoundCap)
            dots.setDashPattern([0.01, 2.6])
            p.setPen(dots)
            p.drawPath(path)
            _ink(p, path, CLAY, 7, 0.54 * _draw_frac(t, 0, 1.8))
        else:
            _ink(p, path, MUSTARD if festive else CLAY, 7, _draw_frac(t, 1.0 if festive else 0.0, 2.4))
        p.restore()

        late = 1.5 if festive else 1.2
        o, dy = _rise(t, late)
        _line(p, title, title_font, CREAM, QRectF(0, title_top, W, 136),
              align=Qt.AlignmentFlag.AlignHCenter, opacity=o, dy=dy)
        o, dy = _rise(t, late + 0.4)
        _para(p, sub, sub_font, SOFT, QRectF(160, sub_top, 640, sub_h),
              align=Qt.AlignmentFlag.AlignHCenter, opacity=o, dy=dy)
        if festive:
            self._paint_ribbon(p, t)

    def _paint_ribbon(self, p: QPainter, t: float) -> None:
        """The present comes undone: the bow first, then the ribbon slides off."""
        across = _in_out(_clamp((t - 0.7) / 0.7))
        down = _in_out(_clamp((t - 0.75) / 0.7))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(BERRY))
        half_w, half_h = W / 2, H / 2
        if across < 1:
            p.drawRect(QRectF(-across * half_w * 1.02, 270, half_w, 60))
            p.drawRect(QRectF(half_w + across * half_w * 1.02, 270, half_w, 60))
        if down < 1:
            p.drawRect(QRectF(450, -down * half_h * 1.02, 60, half_h))
            p.drawRect(QRectF(450, half_h + down * half_h * 1.02, 60, half_h))
        u = _clamp((t - 0.3) / 0.7)
        if u >= 1:
            return
        if u < 0.3:
            scale, turn, alpha = 1 + 0.5 * u, -20 * u, 1.0
        else:
            k = (u - 0.3) / 0.7
            scale, turn, alpha = 1.15 * (1 - k * k), -6 + 46 * k, 1 - k
        p.save()
        p.setOpacity(alpha)
        p.translate(480, 296)
        p.rotate(turn)
        p.scale(scale, scale)
        p.translate(-95, -60)
        tails = QPen(QColor(BOW), 12)
        tails.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(tails)
        p.drawLine(QPointF(86, 72), QPointF(64, 116))
        p.drawLine(QPointF(104, 72), QPointF(126, 116))
        loops = _svg("M95 60 C 60 10, 10 14, 18 52 C 24 84, 70 76, 95 60 Z "
                     "M95 60 C 130 10, 180 14, 172 52 C 166 84, 120 76, 95 60 Z")
        edge = QPen(QColor(MUSTARD), 4)
        edge.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(edge)
        p.setBrush(QColor(BOW))
        p.drawPath(loops)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(MUSTARD))
        p.drawEllipse(QPointF(95, 60), 15, 15)
        p.restore()

    def _paint_first(self, p: QPainter, t: float) -> None:
        stats = self._stats
        when = stats.first_stroke.when
        moment = f"{when.day} {month_name(when.month)}, {when:%H:%M}"
        title = stats.first_stroke.page.title if stats.first_stroke.page else ""
        if len(stats.first_ink) == 1:
            caption = f"Your first stroke of the year, in {_quoted(title)}, drawn again the way you drew it."
        else:
            caption = f"The first lines of your year, in {_quoted(title)}, drawn again the way you wrote them."
        cap_font = _body(18)
        cap_h = _wrapped_h(caption, cap_font, 768)
        label_top, date_top, ink_top, cap_top = _stack([26, 76, 190, cap_h], [16, 18, 18])
        o, dy = _rise(t)
        _line(p, "It started on", _body(20), MUTED, QRectF(96, label_top, 768, 26), opacity=o, dy=dy)
        o, dy = _rise(t, 0.25)
        _line(p, moment, _fit(_display, 72, moment, 768), INK_C, QRectF(96, date_top, 768, 76),
              opacity=o, dy=dy)
        self._paint_replay(p, QRectF(96, ink_top, 768, 190), t - 0.7)
        o, dy = _rise(t, 2.6)
        _para(p, caption, cap_font, MUTED, QRectF(96, cap_top, 768, cap_h), opacity=o, dy=dy)

    def _paint_replay(self, p: QPainter, box: QRectF, t: float) -> None:
        if t <= 0 or not self._replay:
            return
        xs = [pt[0] for _b, _e, s in self._replay for pt in s.points]
        ys = [pt[1] for _b, _e, s in self._replay for pt in s.points]
        left, top = min(xs), min(ys)
        span_w, span_h = max(max(xs) - left, 1.0), max(max(ys) - top, 1.0)
        k = min(box.width() / span_w, box.height() / span_h, 3.0)
        ox = box.left()
        oy = box.top() + (box.height() - span_h * k) / 2
        for begin, end, stroke in self._replay:
            if t <= begin:
                break
            frac = _clamp((t - begin) / max(end - begin, 1e-3))
            points = stroke.points
            t_first, t_last = points[0][2], points[-1][2]
            cut = t_first + (t_last - t_first) * frac
            path = QPainterPath(QPointF(ox + (points[0][0] - left) * k, oy + (points[0][1] - top) * k))
            for x, y, pt in points[1:]:
                if pt > cut and frac < 1:
                    break
                path.lineTo(ox + (x - left) * k, oy + (y - top) * k)
            if len(points) == 1:
                path.lineTo(path.currentPosition() + QPointF(0.01, 0))
            colour = QColor(INK_C if stroke.colour == INK else stroke.colour)
            width = _clamp(stroke.width * k, 1.6, 9.0)
            if stroke.highlighter:
                colour.setAlphaF(0.45)
                width = _clamp(stroke.width * k, 6.0, 24.0)
            _ink(p, path, colour, width)

    def _paint_guess(self, p: QPainter, t: float) -> None:
        stats = self._stats
        guesses, right = distance_guesses(stats.distance_mm, stats.year)
        question = ("How far did your pen travel this year, so far?" if self._mood == "so_far"
                    else "How far did your pen travel this year?")
        q_font = _display(54, -0.02)
        q_h = _wrapped_h(question, q_font, 720)
        q_top, chips_top, note_top = _stack([q_h, 48, 24], [36, 30])
        o, dy = _rise(t)
        _para(p, question, q_font, CHARCOAL, QRectF(120, q_top, 720, q_h),
              align=Qt.AlignmentFlag.AlignHCenter, opacity=o, dy=dy)
        font = _body(17, QFont.Weight.DemiBold)
        metrics = QFontMetricsF(font)
        labels = [_distance(mm) for mm in guesses]
        widths = [metrics.horizontalAdvance(label) + 52 for label in labels]
        x = (W - sum(widths) - 16 * (len(widths) - 1)) / 2
        o, dy = _rise(t, 0.3)
        picked = self._guess
        for index, (label, width) in enumerate(zip(labels, widths)):
            rect = QRectF(x, chips_top + dy, width, 48)
            bg, fg = CREAM, CHARCOAL
            if picked is not None and index == right:
                bg, fg = CHARCOAL, CREAM
            elif picked == index:
                bg, fg = "#8A3A1E", CREAM
            p.save()
            p.setOpacity(o)
            _pill(p, rect, bg)
            _line(p, label, font, fg, rect, align=Qt.AlignmentFlag.AlignHCenter)
            p.restore()
            if picked is None:
                self._hits.append((rect, lambda i=index: self.pick_guess(i)))
            x += width + 16
        if picked is not None:
            note = "Spot on." if picked == right else f"Not quite. It was {labels[right]}."
            _line(p, note, _body(17), CHARCOAL, QRectF(0, note_top, W, 24),
                  align=Qt.AlignmentFlag.AlignHCenter)

    def _paint_distance(self, p: QPainter, t: float) -> None:
        stats = self._stats
        big = _distance(stats.distance_mm)
        sub = f"of ink, across {format_count(stats.strokes)} {_plural('stroke', stats.strokes)}."
        note = distance_comparison(stats.distance_mm)
        if not note and stats.pen_down_s >= 60:
            note = f"{format_duration(stats.pen_down_s)} with the pen down."
        big_top, sub_top, line_top, note_top = _stack([172, 34, 120, 24], [6, 6, 6])
        o, scale = _pop(t)
        _line(p, big, _fit(lambda px: _display(px, -0.042), 190, big, 768), CREAM,
              QRectF(96, big_top, 768, 172), opacity=o, scale=scale)
        o, dy = _rise(t, 0.4)
        _line(p, sub, _body(26, QFont.Weight.Medium), CREAM, QRectF(96, sub_top, 768, 34), opacity=o, dy=dy)
        p.save()
        p.translate(0, line_top)
        _ink(p, _svg("M0 60 C 120 10, 200 110, 320 60 S 520 10, 640 60 S 840 110, 960 50"),
             CREAM, 6, _draw_frac(t, 0.6, 2.4))
        p.restore()
        o, dy = _rise(t, 2.4)
        _line(p, note, _body(18), BLUSH, QRectF(96, note_top, 768, 24), opacity=o, dy=dy)

    def _paint_ink(self, p: QPainter, t: float) -> None:
        stats = self._stats
        names = [name.lower() for name, _c, _s in self._inks]
        if len(self._inks) == 1:
            headline = f"All of it in {names[0]}."
        else:
            headline = f"Mostly {names[0]}, then {names[1]}."
        headline = headline[0].upper() + headline[1:]
        rows = len(self._inks)
        has_width = stats.mean_width is not None
        tops = _stack([26, 60, rows * 36 + (rows - 1) * 10, 26 if has_width or stats.highlighter_strokes else 0],
                      [14, 28, 22])
        o, dy = _rise(t)
        _line(p, "What you wrote with", _body(20), MUTED, QRectF(72, tops[0], 816, 26), opacity=o, dy=dy)
        o, dy = _rise(t, 0.15)
        _line(p, headline, _fit(_display, 56, headline, 816), INK_C, QRectF(72, tops[1], 816, 60),
              opacity=o, dy=dy)
        top_share = self._inks[0][2] or 1.0
        for i, (name, colour, share) in enumerate(self._inks):
            y = tops[2] + i * 46
            delay = 0.4 + i * 0.22
            w = max(24.0, share / top_share * 520)
            path = QPainterPath(QPointF(88, y + 18))
            path.cubicTo(88 + w * 0.3, y + 8, 88 + w * 0.6, y + 28, 88 + w, y + 16)
            _ink(p, path, colour, 20, _in_out(_clamp((t - delay) / 1.0)))
            o, dy = _rise(t, delay)
            pct = f"{share * 100:.0f}%" if share >= 0.01 else "<1%"
            pct_font = _display(26, -0.01)
            pct_w = QFontMetricsF(pct_font).horizontalAdvance(pct)
            _line(p, pct, pct_font, INK_C, QRectF(648, y, 80, 36), opacity=o, dy=dy)
            _line(p, name, _body(18), MUTED, QRectF(648 + pct_w + 10, y + 2, 200, 36), opacity=o, dy=dy)
        o, dy = _rise(t, 1.4)
        if o <= 0:
            return
        x = 72.0
        y = tops[3] + dy
        p.save()
        p.setOpacity(o)
        font = _body(18)
        metrics = QFontMetricsF(font)
        if has_width:
            sample = QPainterPath(QPointF(x + 4, y + 17))
            sample.cubicTo(x + 30, y + 9, x + 60, y + 21, x + 92, y + 13)
            _ink(p, sample, INK_C, _clamp(stats.mean_width, 1.5, 10.0))
            text = f"Your usual line is {stats.mean_width / MM_TO_PX:.1f} mm wide."
            _line(p, text, font, INK_C, QRectF(x + 110, y, 400, 26))
            x += 110 + metrics.horizontalAdvance(text) + 40
        if stats.highlighter_strokes:
            pen = f"Pen {stats.pen_share * 100:.0f}% · "
            _line(p, pen, font, INK_C, QRectF(x, y, 300, 26))
            x += metrics.horizontalAdvance(pen)
            word = "Highlighter"
            word_w = metrics.horizontalAdvance(word)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_with_alpha(MUSTARD, 0.55))
            p.drawRoundedRect(QRectF(x - 4, y + 1, word_w + 8, 24), 3, 3)
            _line(p, word, font, INK_C, QRectF(x, y, 200, 26))
            _line(p, f" {(1 - stats.pen_share) * 100:.0f}%", font, INK_C, QRectF(x + word_w, y, 100, 26))
        p.restore()

    def _paint_days(self, p: QPainter, t: float) -> None:
        stats = self._stats
        days = stats.active_days
        start = date(stats.year, 1, 1)
        run = _longest_run(stats.daily_mm)
        if run is not None and run[1] > run[0]:
            first = date.fromordinal(start.toordinal() + run[0])
            last = date.fromordinal(start.toordinal() + run[1])
            span = f"from {first.day} to {short_date(last)}" if first.month == last.month else \
                f"from {short_date(first)} to {short_date(last)}"
            sentence = f"Your longest streak: {run[1] - run[0] + 1} days in a row, {span}."
        elif stats.busiest_day is not None:
            sentence = f"Your busiest day was {short_date(stats.busiest_day)}."
        else:
            sentence = ""
        lead = start.weekday()
        weeks = (lead + len(stats.daily_mm) + 6) // 7
        step = min(15.0, 816 / weeks)
        cell = step - 3
        head_top, grid_top, sent_top = _stack([68, step * 7, 26], [28, 28])
        o, dy = _rise(t)
        _runs(p, [("You wrote on ", CREAM), (f"{days} {_plural('day', days)}", PEACH), (".", CREAM)],
              _display(64), QRectF(72, head_top, 816, 68), opacity=o, dy=dy)
        inked = sorted(v for v in stats.daily_mm if v > 0)
        cuts = [inked[int(len(inked) * q)] for q in (1 / 3, 2 / 3)] if inked else []
        shades = ("#3A3733", "#7A3E27", CLAY_DEEP, PEACH)
        future_from = (self._today - start).days + 1
        p.setPen(Qt.PenStyle.NoPen)
        for index, value in enumerate(stats.daily_mm):
            column, row = divmod(index + lead, 7)
            jitter = ((index * 7919) % 97) / 97 * 0.06
            u = _clamp((t - column * 0.018 - jitter) / 0.3)
            if u <= 0:
                continue
            level = 0 if value <= 0 else 1 + sum(value > cut for cut in cuts)
            colour = QColor(shades[level])
            colour.setAlphaF(u * (0.35 if index >= future_from else 1.0))
            size = cell * (0.2 + 0.8 * _out_cubic(u))
            cx, cy = 72 + column * step + cell / 2, grid_top + row * step + cell / 2
            p.setBrush(colour)
            p.drawRoundedRect(QRectF(cx - size / 2, cy - size / 2, size, size), 3, 3)
        o, dy = _rise(t, 1.8)
        _line(p, sentence, _body(20), SOFT, QRectF(72, sent_top, 816, 26), opacity=o, dy=dy)

    def _paint_made(self, p: QPainter, t: float) -> None:
        stats = self._stats
        note = words_comparison(stats.words_typed)
        if not note and stats.equations:
            note = f"And {format_count(stats.equations)} {_plural('equation', stats.equations)}."
        ease = _out_cubic(_clamp((t - 0.3) / 1.4))
        finals = [format_count(count) for count, _label in self._made]
        font = _display(112, -0.035)
        metrics = QFontMetricsF(font)
        widths = [max(metrics.horizontalAdvance(text), 60) for text in finals]
        gap = 72.0
        if sum(widths) + gap * (len(widths) - 1) > 816:
            k = 816 / (sum(widths) + gap * (len(widths) - 1))
            font, widths, gap = _display(112 * k, -0.035), [w * k for w in widths], gap * k
        label_top, numbers_top, words_top, note_top = _stack([26, 112, 26, 26], [18, 4, 26])
        o, dy = _rise(t)
        _line(p, "Besides the ink, you made", _body(20), CHARCOAL, QRectF(72, label_top, 816, 26),
              opacity=o, dy=dy)
        x = 72.0
        for index, ((count, label), width) in enumerate(zip(self._made, widths)):
            o, dy = _rise(t, 0.1 * (index + 1))
            _line(p, format_count(round(count * ease)), font, CHARCOAL,
                  QRectF(x, numbers_top, width + 40, 112), opacity=o, dy=dy)
            _line(p, label, _body(20, QFont.Weight.Medium), CHARCOAL,
                  QRectF(x, words_top, width + 80, 26), opacity=o, dy=dy)
            x += width + gap
        o, dy = _rise(t, 1.6)
        _line(p, note, _body(20), CHARCOAL, QRectF(72, note_top, 816, 26), opacity=o, dy=dy)

    def _paint_hours(self, p: QPainter, t: float) -> None:
        stats = self._stats
        heading = {
            "night": "Most of it after dark.",
            "morning": "Mostly in the morning.",
            "afternoon": "Mostly in the afternoon.",
            "evening": "Mostly in the evening.",
        }[time_of_day(stats)]
        sentence = f"Your busiest hour was {stats.busiest_hour:02d}:00."
        late = stats.latest_stroke
        if late is not None and late.hour != stats.busiest_hour and (late.hour < 5 or late.hour >= 23):
            sentence += f" The latest stroke landed at {late:%H:%M} on {short_date(late)}."
        head_top, bars_top, sent_top = _stack([68, 190, 26], [26, 26])
        o, dy = _rise(t)
        _line(p, heading, _display(64), CREAM, QRectF(72, head_top, 816, 68), opacity=o, dy=dy)
        values = stats.hourly_s if any(stats.hourly_s) else stats.hourly_strokes
        peak = max(values) or 1
        bar_w = (816 - 23 * 8) / 24
        floor = bars_top + 170
        p.setPen(Qt.PenStyle.NoPen)
        for hour, value in enumerate(values):
            u = _clamp((t - hour * 0.04) / 0.6)
            share = value / peak
            h = (8 + 156 * share) * _out_back(u, 1.2) if u > 0 else 0
            x = 72 + hour * (bar_w + 8)
            if hour == stats.busiest_hour:
                colour = MUSTARD
            elif share >= 0.5:
                colour = "#D9A7C6"
            else:
                colour = "#9C7290"
            if h > 0:
                path = QPainterPath()
                path.addRoundedRect(QRectF(x, floor - h, bar_w, h), 6, 6)
                path.addRect(QRectF(x, floor - min(h, 4), bar_w, min(h, 4)))
                p.setBrush(QColor(colour))
                p.drawPath(path.simplified())
            if hour % 6 == 0:
                _line(p, f"{hour:02d}", _body(11), LILAC, QRectF(x - 10, floor + 6, bar_w + 20, 14),
                      align=Qt.AlignmentFlag.AlignHCenter)
        o, dy = _rise(t, 1.6)
        sent_font = _body(20)
        _para(p, sentence, sent_font, LILAC, QRectF(72, sent_top, 816, _wrapped_h(sentence, sent_font, 816)),
              opacity=o, dy=dy)

    def _paint_month(self, p: QPainter, t: float) -> None:
        stats = self._stats
        month = stats.busiest_month
        pages = stats.month_pages_inked[month - 1]
        sentence = (f"{pages} {_plural('page', pages)} got ink that month. "
                    "This is the one that got the most.")
        sent_font = _body(18)
        sent_h = _wrapped_h(sentence, sent_font, 340)
        label_top, name_top, sent_top = _stack([26, 104, sent_h], [14, 14])
        o, dy = _rise(t)
        _line(p, "Your busiest month", _body(20), SAGE_INK, QRectF(72, label_top, 440, 26), opacity=o, dy=dy)
        name = month_name(month)
        o, dy = _rise(t, 0.2)
        _line(p, name, _fit(lambda px: _display(px, -0.04), 104, name, 450), SAGE_INK,
              QRectF(72, name_top, 450, 104), opacity=o, dy=dy)
        o, dy = _rise(t, 0.5)
        _para(p, sentence, sent_font, SAGE_INK, QRectF(72, sent_top, 340, sent_h), opacity=o, dy=dy)

        card = QRectF(588, 105, 300, 390)
        ref = stats.month_pages[month - 1]
        for index, (fill, turn) in enumerate((("#E7E0D2", -7.0), ("#EFE9DD", 4.0), ("#FBF8F2", 0.0))):
            u = _out_cubic(_clamp((t - 0.15 * index) / 0.6))
            if u <= 0:
                continue
            p.save()
            p.setOpacity(u)
            p.translate(card.center() + QPointF(120 * (1 - u), 40 * (1 - u)))
            p.rotate(turn + 14 * (1 - u))
            p.translate(-card.center())
            if index == 2:
                paint_shadow(p, card, 10, False)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(fill))
            p.drawRoundedRect(card, 10, 10)
            if index == 2:
                _line(p, ref.title if ref else "", _body(15, QFont.Weight.DemiBold), INK_C,
                      QRectF(card.left() + 22, card.top() + 16, 256, 24))
                if self._month_thumb is not None:
                    area = QRectF(card.left() + 22, card.top() + 50, 256, 318)
                    size = self._month_thumb.deviceIndependentSize()
                    k = min(area.width() / size.width(), area.height() / size.height())
                    target = QRectF(area.left(), area.top(), size.width() * k, size.height() * k)
                    p.setOpacity(u * _clamp((t - self._thumb_at) / 0.4 + (1 if t > 900 else 0)))
                    p.drawPixmap(target, self._month_thumb, QRectF(self._month_thumb.rect()))
            p.restore()

    def _paint_writer(self, p: QPainter, t: float) -> None:
        writer = self._writer
        reason_font = _body(19)
        reason_h = _wrapped_h(writer.reason, reason_font, 560)
        label_top, icon_top, name_top, reason_top = _stack([26, 84, 100, reason_h], [16, 16, 16])
        o, dy = _rise(t)
        _line(p, "Your kind of writer", _body(20), BLUSH, QRectF(0, label_top, W, 26),
              align=Qt.AlignmentFlag.AlignHCenter, opacity=o, dy=dy)
        o, scale = _pop(t, 0.2)
        if o > 0:
            p.save()
            p.setOpacity(o)
            p.translate(480, icon_top + 42)
            p.scale(scale * 3.5, scale * 3.5)
            p.translate(-12, -12)
            _ink(p, self._writer_icon(writer.uid), CREAM, 1.6)
            p.restore()
        o, scale = _pop(t, 0.4)
        _line(p, writer.name, _fit(_display, 96, writer.name, 816), CREAM, QRectF(0, name_top, W, 100),
              align=Qt.AlignmentFlag.AlignHCenter, opacity=o, scale=scale)
        o, dy = _rise(t, 0.9)
        _para(p, writer.reason, reason_font, BLUSH, QRectF(200, reason_top, 560, reason_h),
              align=Qt.AlignmentFlag.AlignHCenter, opacity=o, dy=dy)

    @staticmethod
    def _writer_icon(uid: str) -> QPainterPath:
        """A 24 × 24 line drawing for each kind of writer."""
        if uid == "night":
            return _svg("M20 14.5 C 18.5 18.5, 14 21, 9.5 20 C 4.5 19, 2 14, 3.5 9.5 "
                        "C 4.5 6.5, 7 4.5, 9.5 4 C 7.5 9, 10 15, 15 16 C 17 16.4, 18.6 15.6, 20 14.5 Z")
        if uid == "morning":
            path = QPainterPath()
            path.addEllipse(QPointF(12, 12), 4.5, 4.5)
            for k in range(8):
                a = math.radians(45 * k)
                path.moveTo(12 + 7 * math.cos(a), 12 + 7 * math.sin(a))
                path.lineTo(12 + 9.5 * math.cos(a), 12 + 9.5 * math.sin(a))
            return path
        if uid == "shapes":
            path = QPainterPath()
            path.addRect(QRectF(3, 12, 8, 8))
            path.addEllipse(QPointF(17, 16), 4, 4)
            path.addPath(_svg("M12 3 L 17 10 L 7 10 Z"))
            return path
        if uid == "colours":
            path = _svg("M12 3 C 6.5 3, 3 7, 3 12 C 3 17, 7 21, 12 21 C 13.5 21, 14 19.5, 13.5 18.5 "
                        "C 13 17, 14 16, 15.5 16 L 17 16 C 19.5 16, 21 14, 21 11.5 C 21 6.8, 17 3, 12 3 Z")
            for x, y in ((8, 9), (12, 7), (16, 9.5), (7.5, 13.5)):
                path.addEllipse(QPointF(x, y), 1.1, 1.1)
            return path
        if uid == "annotator":
            return _svg("M4 20 L 9 20 M 9 20 L 7 16 L 15 4 L 20 7.5 L 12 19.5 Z M 13.5 6.5 L 18.5 10")
        if uid == "streak":
            return _svg("M12 21 C 7.5 21, 5 18, 5 14.5 C 5 10.5, 8 9, 9 5.5 C 11 7, 11.5 9, 11 11 "
                        "C 13 10, 14 7.5, 13.5 3 C 17.5 6, 19 10, 19 14 C 19 18, 16.5 21, 12 21 Z")
        return _svg("M3 15 C 6 6, 9 5, 11 11 C 13 17, 15.5 17, 17 10 C 18 6, 20 6, 21 9")

    # ── the last beat: the year on one card ──────────────────────────
    def _closing(self) -> tuple[str, str]:
        if self._mood == "so_far":
            return "Your year, so far.", "Come back in December for the rest of it."
        return "That was your year.", "Happy holidays." if self._mood == "festive" else ""

    def paint_tag(self, p: QPainter, card: QRectF) -> None:
        """The year on one card: what Save as image saves."""
        stats = self._stats
        festive = self._mood == "festive"
        if festive:
            string = QPainterPath(QPointF(card.center().x(), card.top() + 12))
            string.cubicTo(card.center().x() - 12, card.top() - 4, card.center().x() + 12,
                           card.top() - 16, card.center().x(), card.top() - 36)
            _ink(p, string, MUSTARD, 2.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(CREAM))
        p.drawRoundedRect(card, 22, 22)
        if festive:
            p.setPen(QPen(QColor(MUSTARD), 2.5))
            p.setBrush(QColor(CHARCOAL))
            p.drawEllipse(QPointF(card.center().x(), card.top() + 12), 7, 7)
        inner = card.adjusted(28, 28, -28, -28)
        _line(p, str(stats.year), _display(34, -0.01), INK_C, QRectF(inner.left(), inner.top(), 160, 42))
        _line(p, "so far, in ink" if self._mood == "so_far" else "in ink", _body(13), MUTED,
              QRectF(inner.left(), inner.top() + 6, inner.width(), 42), align=Qt.AlignmentFlag.AlignRight)
        strip = QRectF(inner.left(), inner.top() + 58, inner.width(), 10)
        clip = QPainterPath()
        clip.addRoundedRect(strip, 5, 5)
        p.save()
        p.setClipPath(clip, Qt.ClipOperation.IntersectClip)
        x = strip.left()
        total = sum(share for _n, _c, share in self._inks) or 1.0
        p.setPen(Qt.PenStyle.NoPen)
        for _name, colour, share in self._inks or [("Ink", INK_C, 1.0)]:
            w = strip.width() * share / total
            p.setBrush(QColor(colour))
            p.drawRect(QRectF(x, strip.top(), w + 0.5, strip.height()))
            x += w
        p.restore()
        col_w = (inner.width() - 12) / 2
        for index, tile in enumerate(self._tiles):
            row, column = divmod(index, 2)
            x = inner.left() + column * (col_w + 12)
            y = strip.bottom() + 20 + row * 65
            _line(p, tile.value, _fit(lambda px: _display(px, -0.01), 28, tile.value, col_w), INK_C,
                  QRectF(x, y, col_w, 32))
            _line(p, tile.label, _body(13), MUTED, QRectF(x, y + 33, col_w, 16))
        _line(p, self._writer.name, _body(15, QFont.Weight.DemiBold), CLAY_DEEP,
              QRectF(inner.left(), inner.bottom() - 20, inner.width(), 20))

    def _paint_summary(self, p: QPainter, t: float) -> None:
        card = QRectF(161, 80, 330, 470)
        o, scale = _pop(t)
        if o > 0:
            p.save()
            p.setOpacity(o)
            p.translate(card.center())
            p.scale(scale, scale)
            p.translate(-card.center())
            paint_shadow(p, card, 22, True)
            self.paint_tag(p, card)
            p.restore()
        closing, sub = self._closing()
        head_font, sub_font, cov_font = _display(40, -0.02), _body(17), _body(13)
        head_h = _wrapped_h(closing, head_font, 260)
        sub_h = _wrapped_h(sub, sub_font, 260) if sub else 0
        cov_h = _wrapped_h(self._coverage, cov_font, 260) if self._coverage else 0
        heights = [head_h, sub_h, 48, 48, cov_h]
        tops = _stack(heights, [10 if sub else 0, 18, 12, 14 if cov_h else 0], centre=card.center().y())
        o, dy = _rise(t, 0.4)
        if o <= 0:
            return
        x = card.right() + 48
        _para(p, closing, head_font, CREAM, QRectF(x, tops[0], 260, head_h), opacity=o, dy=dy)
        if sub:
            _para(p, sub, sub_font, SOFT, QRectF(x, tops[1], 260, sub_h), opacity=o, dy=dy)
        for top, label, fill, fg, action in ((tops[2], "Save as image", CLAY, "#FFFFFF", self.save_requested.emit),
                                             (tops[3], "Watch again", "#3A3733", CREAM, self.restart)):
            rect = QRectF(x, top + dy, 260, 48)
            p.save()
            p.setOpacity(o)
            _pill(p, rect, fill)
            _line(p, label, _body(17, QFont.Weight.DemiBold), fg, rect, align=Qt.AlignmentFlag.AlignHCenter)
            p.restore()
            self._hits.append((rect, action))
        if cov_h:
            _para(p, self._coverage, cov_font, FAINT, QRectF(x, tops[4], 260, cov_h), opacity=o, dy=dy)

    def capture(self) -> QPixmap:
        """The year's card on the story's dark ground, for saving."""
        if self._stats is None:
            pixmap = QPixmap(self.size())
            pixmap.fill(QColor(CHARCOAL))
            self.render(pixmap)
            return pixmap
        scale = 2.0
        margin = 48.0
        size = QSize(int((330 + 2 * margin) * scale), int((470 + 2 * margin + 20) * scale))
        pixmap = QPixmap(size)
        pixmap.fill(QColor(CHARCOAL))
        p = QPainter(pixmap)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.scale(scale, scale)
        self.paint_tag(p, QRectF(margin, margin + 20, 330, 470))
        p.end()
        return pixmap


class _Scrim(QWidget):
    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.dark = False
        self.snow = None  # a Snowfall at the turn of the year
        self.hole = QRect()  # the stage: opaque, so snow there is never seen

    def let_it_snow(self, on: bool) -> None:
        if on and self.snow is None:
            from .snow import Snowfall

            self.snow = Snowfall(self, per_10k=0.9)
            self.snow.resize(self.width(), self.height())
            self.snow.frame.connect(self._on_snow_frame)
        elif not on and self.snow is not None:
            self.snow.deleteLater()
            self.snow = None
        self.update()

    def _snow_region(self) -> QRegion:
        region = QRegion(self.rect())
        return region - QRegion(self.hole) if not self.hole.isEmpty() else region

    def _on_snow_frame(self) -> None:
        self.update(self._snow_region())

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(event)
        if self.snow is not None:
            self.snow.resize(self.width(), self.height())

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        shade = QColor(0, 0, 0, 175) if self.dark else QColor(24, 22, 18, 150)
        p = QPainter(self)
        p.fillRect(self.rect(), shade)
        if self.snow is not None:
            # Never into the stage: it is not repainted per frame, so a flake
            # in its round corners would stay there.
            p.setClipRegion(self._snow_region())
            self.snow.paint(p, QColor(255, 255, 255), 0.85 if self.dark else 1.0)

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        event.accept()
        self.clicked.emit()


def render_thumbnail(scene, ref: PageRef, size: QSize, dark: bool, dpr: float, then) -> None:
    """A small picture of the top of a page, handed to *then* (None if there
    is none). PDF pages render off the GUI thread, so the picture can come a
    few event-loop turns later."""
    from ..core.page_export import page_thumbnail

    try:
        page_thumbnail(scene, ref.file, ref.workspace, size, dark, dpr, then=then)
    except (OSError, ValueError, KeyError, TypeError):
        then(None)  # moved or rewritten since the scan; the card keeps its frame


class RecapOverlay(QObject):
    """Owns the scrim and the story over *host*."""

    closed = Signal()
    save_requested = Signal()
    year_requested = Signal(int)

    MARGIN = 20
    MAX_W = 1120
    THUMB = QSize(256, 318)

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self._host = host
        self._dark = False
        self._recap: Recap | None = None
        self._year: int | None = None
        self._thumb_scene = None
        # Kept for the sitting: a reopened recap shows it without drawing again.
        self._thumbs: dict[tuple, QPixmap | None] = {}

        self._scrim = _Scrim(host)
        self._scrim.hide()
        self._scrim.clicked.connect(self.close)
        self._card = RecapStory(host)
        self._card.hide()
        self._card.close_requested.connect(self.close)
        self._card.save_requested.connect(self.save_requested)
        self._card.year_requested.connect(self.year_requested)

    @property
    def card(self) -> RecapStory:
        return self._card

    @property
    def year(self) -> int | None:
        return self._year

    def is_open(self) -> bool:
        return self._card.isVisible()

    def set_theme(self, theme: Theme) -> None:
        self._dark = theme.dark
        self._scrim.dark = theme.dark
        self._scrim.update()
        self._card.set_dark(theme.dark)

    def open(self) -> None:
        if not self.is_open():
            self._scrim.let_it_snow(season_year(date.today()) is not None)
            self._scrim.setGeometry(self._host.rect())
            self._scrim.show()
            self._scrim.raise_()
            self._card.show()
            self._card.raise_()
        self.relayout()
        self._card.setFocus(Qt.FocusReason.OtherFocusReason)

    def show_loading(self, done: int = 0, total: int = 0) -> None:
        self._card.show_loading(done, total)

    def show_message(self, title: str, body: str) -> None:
        self._recap = None
        self._card.show_message(title, body)

    def show_recap(self, recap: Recap, year: int | None) -> None:
        self._recap, self._year = recap, year
        if year is None or year not in recap.years or not recap.years[year].strokes:
            years = recap.years_with_ink()
            reached = coverage_text(recap)
            if not recap.reachable():
                body = "None of your notebooks could be reached. " + reached
            elif years:
                body = "Pick another year at the top."
            else:
                body = "Every stroke is dated the moment it is written, so this fills in by itself as you write. " + reached
            label = f"No ink in {year} yet" if year else "No ink yet"
            self._card.show_message(label, body, years=years, year=year)
            return
        self._card.show_year(recap, year)
        self._render_month_page(recap.years[year])

    def close(self) -> None:
        if not self.is_open():
            return
        self._scrim.hide()
        self._card.hide()
        if self._thumb_scene is not None:
            self._thumb_scene.deleteLater()
            self._thumb_scene = None
        self.closed.emit()

    def capture(self) -> QPixmap:
        return self._card.capture()

    def handle_key(self, key: int) -> bool:
        return self.is_open() and self._card.handle_key(key)

    def relayout(self) -> None:
        if not self.is_open():
            return
        host = self._host.rect()
        self._scrim.setGeometry(host)
        width = min(self.MAX_W, host.width() - 2 * self.MARGIN, (host.height() - 2 * self.MARGIN) * W / H)
        width = max(480, int(width))
        height = int(width * H / W)
        stage = QRect((host.width() - width) // 2, max(self.MARGIN, (host.height() - height) // 2), width, height)
        self._card.set_stage(stage)
        self._scrim.hole = stage

    # ── the busiest month's page ─────────────────────────────────────
    def _render_month_page(self, stats: YearStats) -> None:
        if stats.busiest_month is None:
            return
        ref = stats.month_pages[stats.busiest_month - 1]
        if ref is None:
            return
        try:
            stamp = Path(ref.file).stat().st_mtime_ns
        except OSError:
            stamp = None
        dpr = self._host.devicePixelRatioF() * 1.5
        key = (ref.file, stamp, dpr)
        if key in self._thumbs:
            self._card.set_month_thumb(self._thumbs[key])
            return
        if self._thumb_scene is None:
            from ..core.page_export import build_export_scene

            self._thumb_scene = build_export_scene(dark=False, include_header=False)
        scene = self._thumb_scene
        year = stats.year

        def landed(pixmap: QPixmap | None) -> None:
            if scene is not self._thumb_scene or not self.is_open() or self._year != year:
                return  # closed, or another year, while a PDF rendered
            if stamp is not None:
                self._thumbs[key] = pixmap
            self._card.set_month_thumb(pixmap)

        try:
            render_thumbnail(scene, ref, self.THUMB, False, dpr, landed)
        except Exception as exc:  # noqa: BLE001 - a thumbnail is never worth a crash
            print(f"Year in ink thumbnail failed: {exc}")


# ── the December notification ────────────────────────────────────────


class RecapOffer(QWidget):
    """A small snowy card in the corner, once a season."""

    accepted = Signal()
    declined = Signal()

    PAD = 16
    WIDTH = 340
    PINE = "#23382E"

    def __init__(self, parent: QWidget, year: int, today: date | None = None) -> None:
        super().__init__(parent)
        _register_display()
        self.year = year
        today = today or date.today()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFixedWidth(self.WIDTH + 2 * self.PAD)

        root = QVBoxLayout(self)
        root.setContentsMargins(self.PAD + 20, self.PAD + 18, self.PAD + 20, self.PAD + 30)
        root.setSpacing(6)
        eyebrow = QLabel("Year in ink", self)
        eyebrow.setObjectName("offerEyebrow")
        eyebrow.setIndent(24)
        root.addWidget(eyebrow)
        title = QLabel(f"Your {year} is ready", self)
        title.setObjectName("offerTitle")
        title.setFont(_display(28, -0.02))
        root.addWidget(title)
        when = "this year" if year == today.year else f"in {year}"
        body = QLabel(f"A few short screens about what you wrote {when}.", self)
        body.setObjectName("offerBody")
        body.setWordWrap(True)
        root.addWidget(body)
        root.addSpacing(8)
        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self.look = QPushButton("Take a look", self)
        self.look.setObjectName("offerLook")
        self.later = QPushButton("Later", self)
        self.later.setObjectName("offerLater")
        for button in (self.look, self.later):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setMinimumHeight(40)
            buttons.addWidget(button)
        buttons.addStretch()
        root.addLayout(buttons)
        self.look.clicked.connect(self.accepted)
        self.later.clicked.connect(self.declined)
        self.setStyleSheet(f"""
            QLabel {{ background: transparent; color: {CREAM}; }}
            QLabel#offerEyebrow {{ color: {MUSTARD}; font-size: 13px; font-weight: 600; }}
            QLabel#offerBody {{ color: #D6E0D8; font-size: 14px; }}
            QPushButton {{ border: none; border-radius: {css_radius(20)}px; padding: 0 18px; font-size: 14px; font-weight: 600; }}
            QPushButton#offerLook {{ background: {MUSTARD}; color: {CHARCOAL}; }}
            QPushButton#offerLook:hover {{ background: #EDC067; }}
            QPushButton#offerLater {{ background: rgba(244,239,230,30); color: {CREAM}; }}
            QPushButton#offerLater:hover {{ background: rgba(244,239,230,55); }}
        """)

        from .snow import Snowfall

        self.snow = Snowfall(self, per_10k=2.4, max_r=2.4, pace=0.5, seed=5)
        self.snow.frame.connect(self.update)
        self._slide = QVariantAnimation(self)
        motion.timed(self._slide, 700)
        self._slide.setEasingCurve(QEasingCurve(QEasingCurve.Type.OutBack))
        self._slide.valueChanged.connect(self._on_slide)
        self._rest = QPointF()

    def set_theme(self, theme: Theme) -> None:
        self._dark = theme.dark
        self.update()

    def card_rect(self) -> QRectF:
        return QRectF(self.rect()).adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(event)
        card = self.card_rect()
        self.snow.resize(card.width(), card.height())

    def place(self, host: QRect, margin: int = 16) -> None:
        self.adjustSize()
        x = host.width() - self.width() + self.PAD - margin
        y = host.height() - self.height() + self.PAD - margin
        self._rest = QPointF(x, y)
        self.move(x, y)

    def play_in(self) -> None:
        self._slide.setStartValue(46.0)
        self._slide.setEndValue(0.0)
        self._slide.start()

    def _on_slide(self, value) -> None:
        self.move(int(self._rest.x()), int(self._rest.y() + float(value)))

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        card = self.card_rect()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint_shadow(p, card, 18, True)
        shape = QPainterPath()
        shape.addRoundedRect(card, 18, 18)
        p.fillPath(shape, QColor(self.PINE))
        p.setClipPath(shape)
        p.save()
        p.translate(card.topLeft())
        self.snow.paint(p, QColor(255, 255, 255), 0.9)
        w, h = card.width(), card.height()
        drift = QPainterPath(QPointF(0, h - 10))
        drift.cubicTo(w * 0.12, h - 20, w * 0.24, h - 6, w * 0.38, h - 13)
        drift.cubicTo(w * 0.52, h - 20, w * 0.64, h - 8, w * 0.76, h - 11)
        drift.cubicTo(w * 0.88, h - 14, w * 0.95, h - 8, w, h - 14)
        drift.lineTo(w, h)
        drift.lineTo(0, h)
        drift.closeSubpath()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_with_alpha(SNOWBANK, 0.9))
        p.drawPath(drift)
        p.restore()
        # The eyebrow's snowflake.
        centre = QPointF(card.left() + 28, card.top() + 27)
        pen = QPen(QColor(MUSTARD), 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        for k in range(3):
            a = math.radians(90 + 60 * k)
            d = QPointF(7 * math.cos(a), 7 * math.sin(a))
            p.drawLine(centre - d, centre + d)
