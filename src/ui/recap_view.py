"""Your year in ink, on screen: a handful of cards stepped through over the app.

The tour's shape rather than the presentation engine's — a dimming scrim and a
glass card, both children of the main window, so a pen tap on "Next" can never
reach the canvas as ink (see ui/tour_overlay.py).

The figures are painted rather than assembled from stock widgets, because the
pictures *are* the feature: a calendar of the year shaded by ink, the hours of
the day, the real pen colours. Each figure grows in as its card arrives.
"""

from __future__ import annotations

import html
from pathlib import Path
from dataclasses import dataclass
from datetime import date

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
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap, QRegion
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core import motion
from ..core.emoji_font import font_stack_css
from ..core.glass_popup import css_color, css_radius, paint_glass, radius_for
from ..core.island import paint_shadow
from ..core.recap import (
    INK,
    PageRef,
    Recap,
    YearStats,
    distance_comparison,
    format_count,
    format_distance,
    format_duration,
    month_name,
    season_year,
    short_date,
)
from ..core.theme import Theme, build
from .tour_overlay import TourTip

_SANS = "'Segoe UI', 'Inter', sans-serif"
_MONO = "'JetBrains Mono', 'DejaVu Sans Mono', 'Menlo', 'Consolas', monospace"
_MONO_FAMILIES = ["JetBrains Mono", "DejaVu Sans Mono", "Menlo", "Consolas", "monospace"]


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    return QColor.fromRgbF(
        a.redF() + (b.redF() - a.redF()) * t,
        a.greenF() + (b.greenF() - a.greenF()) * t,
        a.blueF() + (b.blueF() - a.blueF()) * t,
    )


class Tokens:
    """The card's colours, derived once from the app theme."""

    def __init__(self, theme: Theme) -> None:
        dark = self.dark = theme.dark
        self.bg = QColor(theme.card)
        self.text = QColor(theme.text)
        self.muted = QColor(theme.muted)
        self.accent = QColor(theme.accent)
        self.line = QColor(theme.border)
        self.faint = _mix(self.muted, self.bg, 0.35)
        empty = _mix(self.line, self.bg, 0.3)
        # One hue, five steps: the calendar's shading is ink, not a heat scale.
        self.ramp = [empty] + [_mix(empty, self.accent, t) for t in (0.3, 0.55, 0.8, 1.0)]
        self.ink = QColor("#ffffff" if dark else "#000000")

    def strong(self, text: str) -> str:
        return f'<span style="color:{self.text.name()}; font-weight:600">{text}</span>'

    def figure(self, text: str) -> str:
        return (
            f'<span style="color:{self.text.name()}; font-weight:600; '
            f'font-family:{_MONO}">{text}</span>'
        )


def _mono(px: float, weight: QFont.Weight = QFont.Weight.DemiBold) -> QFont:
    font = QFont()
    font.setFamilies(_MONO_FAMILIES)
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setPixelSize(max(1, round(px)))
    font.setWeight(weight)
    return font


def _sans(px: float, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    font = QFont()
    font.setPixelSize(max(1, round(px)))
    font.setWeight(weight)
    return font


def _distance(mm: float) -> str:
    number, unit = format_distance(mm)
    return f"{number} {unit}"


def _quote(title: str) -> str:
    return f"“{html.escape(title)}”"


def _join(names: list[str]) -> str:
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def _plural(word: str, count: int) -> str:
    if count == 1:
        return word
    return word + ("es" if word.endswith(("s", "x", "ch", "sh")) else "s")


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


def hand_sentence(stats: YearStats) -> str:
    parts: list[str] = []
    if stats.mean_width is not None:
        width = stats.mean_width
        nib = "a fine" if width < 2.0 else "a bold" if width > 4.5 else "a medium"
        if stats.mean_pressure is not None:
            p = stats.mean_pressure
            touch = "a light" if p < 0.45 else "a firm" if p > 0.7 else "a steady"
            parts.append(f"You write with {touch} hand and {nib} nib.")
        else:
            parts.append(f"You write with {nib} nib.")
    snapped = stats.shapes_snapped
    if snapped:
        shape = stats.shapes[0][0].replace("_", " ")
        times = "once" if snapped == 1 else f"{format_count(snapped)} times"
        mostly = f" — mostly {_plural(shape, 2)}" if len(stats.shapes) > 1 else ""
        parts.append(f"You held still for a clean shape {times}{mostly}.")
    return " ".join(parts)


# ── figures ──────────────────────────────────────────────────────────


class _Figure(QWidget):
    """Something drawn with QPainter that grows in as its card arrives."""

    def __init__(self, tokens: Tokens, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tokens = tokens
        self.reveal = 1.0

    def set_reveal(self, t: float) -> None:
        self.reveal = t
        self.update()


class _Hero(_Figure):
    """The distance, counting up to itself."""

    def __init__(self, tokens: Tokens, mm: float, parent: QWidget | None = None) -> None:
        super().__init__(tokens, parent)
        self._mm = mm
        self.setFixedHeight(82)

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        number, unit = format_distance(self._mm * self.reveal)
        _final, final_unit = format_distance(self._mm)
        if unit != final_unit:  # never flicker "cm" on the way to "km"
            number, unit = format_distance(self._mm)
            number = "0" if self.reveal < 0.02 else number
        big, small = _mono(66), _mono(26, QFont.Weight.Medium)
        big_w = QFontMetrics(big).horizontalAdvance(number)
        small_w = QFontMetrics(small).horizontalAdvance(unit)
        gap = 8
        x = (self.width() - big_w - gap - small_w) / 2
        baseline = self.height() - 14
        p.setFont(big)
        p.setPen(self.tokens.text)
        p.drawText(QPointF(x, baseline), number)
        p.setFont(small)
        p.setPen(self.tokens.muted)
        p.drawText(QPointF(x + big_w + gap, baseline), unit)


class _Squiggle(_Figure):
    """A line of ink drawn across under the hero figure."""

    def __init__(self, tokens: Tokens, parent: QWidget | None = None) -> None:
        super().__init__(tokens, parent)
        self.setFixedHeight(20)

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        if self.reveal <= 0:
            return
        w = min(self.width() - 8.0, 290.0)
        s = w / 280.0
        x0 = (self.width() - w) / 2
        path = QPainterPath(QPointF(x0 + 4 * s, 13.5))
        path.cubicTo(x0 + 40 * s, 8.5, x0 + 78 * s, 15.0, x0 + 116 * s, 10.5)
        path.cubicTo(x0 + 154 * s, 6.0, x0 + 192 * s, 14.5, x0 + 231 * s, 9.5)
        path.cubicTo(x0 + 246 * s, 7.5, x0 + 261 * s, 8.0, x0 + 276 * s, 10.5)
        width = 3.2
        pen = QPen(self.tokens.accent, width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        # Dash units are pen widths: one dash as long as the revealed length.
        total = path.length() / width
        pen.setDashPattern([max(0.001, total * self.reveal), total + 4])
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(pen)
        p.drawPath(path)


class _NotebookSplit(_Figure):
    """The year's distance, split by the notebook it went into."""

    def __init__(self, tokens: Tokens, parts: list[tuple[str, float]], parent=None) -> None:
        super().__init__(tokens, parent)
        self._parts = parts
        self.setFixedHeight(40)

    def _colour(self, index: int) -> QColor:
        return _mix(self.tokens.accent, self.tokens.line, min(0.85, index * 0.3))

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        total = sum(mm for _name, mm in self._parts) or 1.0
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        x, width = 0.0, float(self.width())
        for index, (_name, mm) in enumerate(self._parts):
            seg = width * mm / total * self.reveal
            p.setBrush(self._colour(index))
            p.drawRoundedRect(QRectF(x, 2, max(0.0, seg - 2), 8), 3, 3)
            x += seg
        p.setFont(_sans(12))
        metrics = QFontMetrics(p.font())
        x = 0.0
        for index, (name, mm) in enumerate(self._parts):
            label = f"{name} {_distance(mm)}"
            need = 14 + metrics.horizontalAdvance(label) + 16
            if x + need > self.width():
                p.setPen(self.tokens.faint)
                p.drawText(QPointF(x, 33), f"+{len(self._parts) - index} more")
                break
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self._colour(index))
            p.drawEllipse(QRectF(x, 24, 8, 8))
            p.setPen(self.tokens.muted)
            p.drawText(QPointF(x + 14, 33), label)
            x += need


class _Calendar(_Figure):
    """The year, one square a day, Monday at the top, shaded by ink."""

    TOP = 16.0
    LEGEND = 24.0

    def __init__(self, tokens: Tokens, stats: YearStats, parent=None) -> None:
        super().__init__(tokens, parent)
        self.setMouseTracking(True)
        self.setFixedHeight(132)
        self._start = date(stats.year, 1, 1)
        self._values = stats.daily_mm
        self._lead = self._start.weekday()
        self._weeks = (self._lead + len(self._values) + 6) // 7
        inked = sorted(v for v in self._values if v > 0)
        # Quartiles of the days that had ink: a year of short notes still
        # shows its shape instead of one dark day and 300 pale ones.
        self._cuts = [inked[int(len(inked) * q)] for q in (0.25, 0.5, 0.75)] if inked else []

    def level(self, value: float) -> int:
        if value <= 0:
            return 0
        return 1 + sum(value > cut for cut in self._cuts)

    def _grid(self) -> tuple[float, float, float]:
        rows_h = self.height() - self.TOP - self.LEGEND
        step = min(self.width() / self._weeks, rows_h / 7)
        x0 = (self.width() - step * self._weeks) / 2
        return x0, step, max(1.5, step * 0.2)

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        x0, step, gap = self._grid()
        cell = step - gap
        tokens = self.tokens

        p.setFont(_mono(10, QFont.Weight.Normal))
        p.setPen(tokens.muted)
        for month in range(1, 13):
            first = date(self._start.year, month, 1)
            column = ((first - self._start).days + self._lead) // 7
            p.drawText(QPointF(x0 + column * step, self.TOP - 5), first.strftime("%b"))

        # The year sweeps in from January, a few weeks feathered at the edge.
        front = self.reveal * (self._weeks + 6)
        p.setPen(Qt.PenStyle.NoPen)
        radius = max(1.0, cell * 0.22)
        # Days still to come this year are not days without ink.
        future_from = (date.today() - self._start).days + 1
        for index, value in enumerate(self._values):
            column, row = divmod(index + self._lead, 7)
            fade = max(0.0, min(1.0, (front - column) / 6))
            if fade <= 0:
                continue
            colour = QColor(tokens.ramp[self.level(value)])
            colour.setAlphaF(fade * (0.35 if index >= future_from else 1.0))
            p.setBrush(colour)
            p.drawRoundedRect(
                QRectF(x0 + column * step, self.TOP + row * step, cell, cell), radius, radius
            )

        y = self.height() - 8
        p.setFont(_mono(10, QFont.Weight.Normal))
        p.setPen(tokens.muted)
        p.drawText(QPointF(x0, y), "ink per day")
        right = x0 + self._weeks * step - gap
        more_w = QFontMetrics(p.font()).horizontalAdvance("More")
        p.drawText(QPointF(right - more_w, y), "More")
        x = right - more_w - 6 - 5 * (cell + 3)
        for colour in tokens.ramp:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(colour)
            p.drawRoundedRect(QRectF(x, y - cell + 1, cell, cell), radius, radius)
            x += cell + 3
        p.setPen(tokens.muted)
        less_w = QFontMetrics(p.font()).horizontalAdvance("Less")
        p.drawText(QPointF(right - more_w - 12 - 5 * (cell + 3) - less_w, y), "Less")

    def day_at(self, pos: QPointF) -> date | None:
        x0, step, _gap = self._grid()
        column = int((pos.x() - x0) // step)
        row = int((pos.y() - self.TOP) // step)
        if not (0 <= row < 7 and 0 <= column < self._weeks):
            return None
        index = column * 7 + row - self._lead
        if not 0 <= index < len(self._values):
            return None
        return date.fromordinal(self._start.toordinal() + index)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        day = self.day_at(event.position())
        tip = ""
        if day is not None:
            mm = self._values[day.timetuple().tm_yday - 1]
            tip = f"{short_date(day)} · {_distance(mm) if mm > 0 else 'no ink'}"
        if tip != self.toolTip():
            self.setToolTip(tip)
        super().mouseMoveEvent(event)


class _Hours(_Figure):
    """When in the day the pen was down."""

    BARS = 50.0

    def __init__(self, tokens: Tokens, stats: YearStats, parent=None) -> None:
        super().__init__(tokens, parent)
        self._values = stats.hourly_s if any(stats.hourly_s) else stats.hourly_strokes
        self.setFixedHeight(int(self.BARS) + 20)

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        peak = max(self._values) or 1
        gap = 3.0
        bar_w = (self.width() - 23 * gap) / 24
        p.setPen(Qt.PenStyle.NoPen)
        for hour, value in enumerate(self._values):
            share = value / peak
            h = max(2.0, self.BARS * share * self.reveal)
            x = hour * (bar_w + gap)
            p.setBrush(self.tokens.accent if share >= 0.18 else self.tokens.ramp[1])
            path = QPainterPath()
            path.addRoundedRect(QRectF(x, self.BARS - h, bar_w, h), 2.5, 2.5)
            path.addRect(QRectF(x, self.BARS - min(h, 3.0), bar_w, min(h, 3.0)))
            p.drawPath(path.simplified())
        p.setFont(_mono(10, QFont.Weight.Normal))
        p.setPen(self.tokens.faint)
        metrics = QFontMetrics(p.font())
        for hour in (0, 6, 12, 18, 23):
            label = f"{hour:02d}"
            centre = hour * (bar_w + gap) + bar_w / 2
            x = min(max(0.0, centre - metrics.horizontalAdvance(label) / 2),
                    self.width() - metrics.horizontalAdvance(label))
            p.drawText(QPointF(x, self.height() - 4), label)


def _colour_names() -> dict[str, str]:
    from .toolbar import ToolBar

    return {colour.lower(): name for name, colour in ToolBar.COLOR_CHOICES}


class _Swatches(_Figure):
    """The pen colours of the year, wearing the colours themselves."""

    ROW = 30.0

    def __init__(self, tokens: Tokens, colours: list[tuple[str, float]], parent=None) -> None:
        super().__init__(tokens, parent)
        names = _colour_names()
        self._chips = [
            ("Ink" if c == INK else names.get(c, c.upper()), c, share) for c, share in colours
        ]
        self._name_font, self._pct_font = _sans(12), _mono(11.5, QFont.Weight.Medium)
        self.setFixedHeight(int(self.ROW))

    @staticmethod
    def _pct(share: float) -> str:
        return f"{share * 100:.0f}%" if share >= 0.01 else "<1%"

    def _placed(self, width: int) -> list[tuple[QRectF, int]]:
        name_m, pct_m = QFontMetrics(self._name_font), QFontMetrics(self._pct_font)
        placed: list[tuple[QRectF, int]] = []
        x = y = 0.0
        for index, (name, _colour, share) in enumerate(self._chips):
            w = 6 + 16 + 7 + name_m.horizontalAdvance(name) + 6 + pct_m.horizontalAdvance(self._pct(share)) + 12
            if x and x + w > width:
                x, y = 0.0, y + self.ROW + 8
            placed.append((QRectF(x, y, w, self.ROW), index))
            x += w + 7
        return placed

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        placed = self._placed(self.width())
        # As many rows as the chips need at this width, and not a row more.
        self.setFixedHeight(int(max((r.bottom() for r, _i in placed), default=self.ROW)))
        super().resizeEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        name_font, pct_font = self._name_font, self._pct_font
        name_m, pct_m = QFontMetrics(name_font), QFontMetrics(pct_font)
        for chip, index in self._placed(self.width()):
            name, colour, share = self._chips[index]
            pct = self._pct(share)
            x, y, w = chip.x(), chip.y(), chip.width()
            alpha = max(0.0, min(1.0, self.reveal * len(self._chips) - index))
            p.setOpacity(alpha)
            chip = QRectF(x, y, w, self.ROW)
            p.setPen(QPen(self.tokens.line, 1))
            p.setBrush(_mix(self.tokens.bg, self.tokens.line, 0.15))
            p.drawRoundedRect(chip.adjusted(0.5, 0.5, -0.5, -0.5), self.ROW / 2, self.ROW / 2)
            dot = QRectF(x + 6, y + (self.ROW - 16) / 2, 16, 16)
            fill = self.tokens.ink if colour == INK else QColor(colour)
            p.setBrush(fill)
            ring = QColor(self.tokens.text)
            ring.setAlphaF(0.25)
            p.setPen(QPen(ring, 1))
            p.drawEllipse(dot)
            p.setFont(name_font)
            p.setPen(self.tokens.muted)
            tx = dot.right() + 7
            p.drawText(QPointF(tx, y + self.ROW / 2 + name_m.ascent() / 2 - 1), name)
            p.setFont(pct_font)
            p.setPen(self.tokens.text)
            p.drawText(
                QPointF(tx + name_m.horizontalAdvance(name) + 6, y + self.ROW / 2 + pct_m.ascent() / 2 - 1),
                pct,
            )
        p.setOpacity(1.0)


class _Split(_Figure):
    """Pen against highlighter."""

    def __init__(self, tokens: Tokens, stats: YearStats, parent=None) -> None:
        super().__init__(tokens, parent)
        self._pen = stats.pen_share
        self.setFixedHeight(34)

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = float(self.width())
        pen_w = w * self._pen * self.reveal
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.tokens.ramp[2])
        p.drawRoundedRect(QRectF(0, 0, w, 10), 3, 3)
        p.setBrush(self.tokens.accent)
        p.drawRoundedRect(QRectF(0, 0, max(0.0, pen_w - 1), 10), 3, 3)
        p.setFont(_sans(12))
        left = f"Pen {self._pen * 100:.0f}%"
        right = f"Highlighter {(1 - self._pen) * 100:.0f}%"
        p.setPen(self.tokens.muted)
        p.drawText(QPointF(0, 30), left)
        p.drawText(QPointF(w - QFontMetrics(p.font()).horizontalAdvance(right), 30), right)


class _Thumbnails(_Figure):
    """The busiest page of each month, as it looks."""

    COLUMNS = 6
    GAP = 10.0
    LABELS = 30.0

    def __init__(self, tokens: Tokens, months: list[PageRef | None], parent=None) -> None:
        super().__init__(tokens, parent)
        self.setMouseTracking(True)
        self._months = months
        self._pixmaps: dict[int, QPixmap] = {}
        self.setFixedHeight(214)

    def thumb_size(self) -> QSize:
        w = (self.width() - (self.COLUMNS - 1) * self.GAP) / self.COLUMNS
        h = (self.height() - self.GAP) / 2 - self.LABELS
        h = min(h, w * 0.75)
        return QSize(max(1, int(w)), max(1, int(h)))

    def set_pixmap(self, month: int, pixmap: QPixmap | None) -> None:
        if pixmap is not None:
            self._pixmaps[month] = pixmap
            self.update()

    def _cell(self, month: int) -> QRectF:
        size = self.thumb_size()
        row, column = divmod(month, self.COLUMNS)
        x = column * (size.width() + self.GAP)
        y = row * (size.height() + self.LABELS + self.GAP)
        return QRectF(x, y, size.width(), size.height())

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        tokens = self.tokens
        month_font, title_font = _mono(9.5, QFont.Weight.Medium), _sans(11)
        for month, ref in enumerate(self._months):
            rect = self._cell(month)
            p.setOpacity(max(0.0, min(1.0, self.reveal * 12 - month)))
            p.setPen(QPen(tokens.line, 1, Qt.PenStyle.SolidLine if ref else Qt.PenStyle.DashLine))
            p.setBrush(_mix(tokens.bg, QColor("#ffffff" if not tokens.dark else "#000000"), 0.35) if ref else Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 5, 5)
            pixmap = self._pixmaps.get(month)
            if pixmap is not None:
                clip = QPainterPath()
                clip.addRoundedRect(rect.adjusted(1, 1, -1, -1), 4, 4)
                p.save()
                p.setClipPath(clip)
                p.drawPixmap(rect.toRect(), pixmap)
                p.restore()
            p.setFont(month_font)
            p.setPen(tokens.faint)
            p.drawText(QPointF(rect.left(), rect.bottom() + 13), month_name(month + 1)[:3].upper())
            p.setFont(title_font)
            p.setPen(tokens.text if ref else tokens.faint)
            title = ref.title if ref else "—"
            elided = QFontMetrics(title_font).elidedText(
                title, Qt.TextElideMode.ElideRight, int(rect.width())
            )
            p.drawText(QPointF(rect.left(), rect.bottom() + 27), elided)
        p.setOpacity(1.0)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        tip = ""
        for month, ref in enumerate(self._months):
            if ref is not None and self._cell(month).adjusted(0, 0, 0, self.LABELS).contains(event.position()):
                tip = f"{ref.title} — {ref.notebook}"
                break
        if tip != self.toolTip():
            self.setToolTip(tip)
        super().mouseMoveEvent(event)


class _Glyph(_Figure):
    def __init__(self, tokens: Tokens, kind: str, parent=None) -> None:
        super().__init__(tokens, parent)
        self._kind = kind
        self.setFixedSize(18, 18)

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(self.tokens.accent, 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        path = QPainterPath()
        if self._kind == "stroke":
            path.moveTo(2.5, 11.5)
            path.cubicTo(5, 5, 8, 3.5, 10, 8)
            path.cubicTo(12, 12.5, 14, 11, 15.5, 6)
        elif self._kind == "ring":
            path.addEllipse(QRectF(3, 3, 12, 12))
            path.moveTo(9, 6)
            path.lineTo(9, 9)
            path.lineTo(11, 10.5)
        elif self._kind == "return":
            path.moveTo(3, 14)
            path.lineTo(14, 3.5)
            path.moveTo(8, 3.5)
            path.lineTo(14, 3.5)
            path.lineTo(14, 9.5)
        elif self._kind == "sun":
            path.addEllipse(QRectF(5.5, 5.5, 7, 7))
            for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
                path.moveTo(9 + dx * 6, 9 + dy * 6)
                path.lineTo(9 + dx * 8, 9 + dy * 8)
        elif self._kind == "moon":
            path.moveTo(12.5, 3.5)
            path.cubicTo(6, 3.5, 4, 11, 8, 14)
            path.cubicTo(10.5, 15.5, 14, 14.5, 15, 12)
            path.cubicTo(10.5, 12.5, 8.5, 7, 12.5, 3.5)
        else:
            path.addRect(QRectF(3.5, 7, 3, 7.5))
            path.addRect(QRectF(7.5, 3.5, 3, 11))
            path.addRect(QRectF(11.5, 9, 3, 5.5))
        p.drawPath(path)


class _Sheet(_Figure):
    """Label on the left, figure on the right, a hairline under each row."""

    ROW = 34.0

    def __init__(self, tokens: Tokens, rows: list[tuple[str, str]], parent=None) -> None:
        super().__init__(tokens, parent)
        self._rows = rows
        self.setFixedHeight(int(self.ROW * ((len(rows) + 1) // 2)))

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        columns = 2
        gap = 34.0
        col_w = (self.width() - gap) / columns
        per_column = (len(self._rows) + 1) // 2
        label_font, value_font = _sans(13), _mono(14, QFont.Weight.DemiBold)
        for index, (label, value) in enumerate(self._rows):
            column, row = divmod(index, per_column)
            x = column * (col_w + gap)
            y = row * self.ROW
            p.setOpacity(max(0.0, min(1.0, self.reveal * len(self._rows) - index)))
            p.setFont(label_font)
            p.setPen(self.tokens.muted)
            p.drawText(QRectF(x, y, col_w, self.ROW - 1), Qt.AlignmentFlag.AlignVCenter, label)
            p.setFont(value_font)
            p.setPen(self.tokens.text)
            p.drawText(
                QRectF(x, y, col_w, self.ROW - 1),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                value,
            )
            p.setPen(QPen(self.tokens.line, 1))
            p.drawLine(QPointF(x, y + self.ROW - 0.5), QPointF(x + col_w, y + self.ROW - 0.5))
        p.setOpacity(1.0)


class _Progress(_Figure):
    def __init__(self, tokens: Tokens, parent=None) -> None:
        super().__init__(tokens, parent)
        self.fraction = 0.0
        self.setFixedHeight(6)
        self.setMaximumWidth(280)

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.tokens.ramp[0])
        p.drawRoundedRect(QRectF(self.rect()), 3, 3)
        p.setBrush(self.tokens.accent)
        p.drawRoundedRect(QRectF(0, 0, self.width() * self.fraction, self.height()), 3, 3)


class _Dots(_Figure):
    def __init__(self, tokens: Tokens, parent=None) -> None:
        super().__init__(tokens, parent)
        self.count = 0
        self.current = 0
        self.setFixedHeight(12)

    def set_state(self, count: int, current: int) -> None:
        self.count, self.current = count, current
        self.setFixedWidth(max(1, count * 12))
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        for index in range(self.count):
            p.setBrush(self.tokens.accent if index == self.current else self.tokens.line)
            p.drawEllipse(QRectF(index * 12 + 3, 3, 6, 6))


# ── the card ─────────────────────────────────────────────────────────


@dataclass
class _Card:
    uid: str
    title: str
    widget: QWidget
    figures: list[_Figure]


class RecapCard(QWidget):
    """The glass card: a header with the year, the step's figures, the footer."""

    close_requested = Signal()
    save_requested = Signal()
    year_requested = Signal(int)
    step_changed = Signal(str)  # the card's uid

    CARD_W = 660
    PAD = 14
    RADIUS = 18.0
    REVEAL_MS = 1100
    FADE_MS = 170

    _KEYS = {
        Qt.Key.Key_Escape, Qt.Key.Key_Left, Qt.Key.Key_Right,
        Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space,
    }

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("recapCard")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.tokens = Tokens(build(dark=False))
        self._applied_sheet = ""
        self._cards: list[_Card] = []
        self._index = 0
        self._years: list[int] = []
        self._year: int | None = None
        self._thumbnails: _Thumbnails | None = None
        self._progress: _Progress | None = None
        self._progress_label: QLabel | None = None
        self._build_ui()

        self._reveal = QVariantAnimation(self)
        motion.timed(self._reveal, self.REVEAL_MS)
        self._reveal.setStartValue(0.0)
        self._reveal.setEndValue(1.0)
        self._reveal.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._reveal.valueChanged.connect(self._apply_reveal)

        self._fade_effect = QGraphicsOpacityEffect(self._stack)
        self._fade_effect.setEnabled(False)
        self._stack.setGraphicsEffect(self._fade_effect)
        self._fade = QVariantAnimation(self)
        motion.timed(self._fade, self.FADE_MS)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.valueChanged.connect(lambda v: self._fade_effect.setOpacity(float(v)))
        self._fade.finished.connect(lambda: self._fade_effect.setEnabled(False))
        self.set_theme(build(dark=False))

    def _build_ui(self) -> None:
        inset = self.PAD + 22
        root = QVBoxLayout(self)
        root.setContentsMargins(inset, inset - 4, inset, inset - 6)
        root.setSpacing(14)

        header = QHBoxLayout()
        header.setSpacing(4)
        self._title = QLabel(self)
        self._title.setObjectName("recapTitle")
        header.addWidget(self._title)
        header.addStretch()
        self._prev_year = self._icon_button("‹", "The year before")
        self._prev_year.clicked.connect(lambda: self._step_year(-1))
        header.addWidget(self._prev_year)
        self._year_label = QLabel(self)
        self._year_label.setObjectName("recapYear")
        header.addWidget(self._year_label)
        self._next_year = self._icon_button("›", "The year after")
        self._next_year.clicked.connect(lambda: self._step_year(1))
        header.addWidget(self._next_year)
        header.addSpacing(10)
        self._counter = QLabel(self)
        self._counter.setObjectName("recapCounter")
        header.addWidget(self._counter)
        header.addSpacing(6)
        self._close = self._icon_button("✕", "Close (Esc)")
        self._close.clicked.connect(self.close_requested.emit)
        header.addWidget(self._close)
        root.addLayout(header)

        self._stack = QStackedWidget(self)
        root.addWidget(self._stack, stretch=1)

        rule = QFrame(self)
        rule.setObjectName("recapRule")
        rule.setFixedHeight(1)
        root.addWidget(rule)

        footer = QHBoxLayout()
        footer.setSpacing(6)
        self._dots = _Dots(self.tokens, self)
        footer.addWidget(self._dots)
        footer.addSpacing(10)
        self._privacy = QLabel("Worked out on this device — nothing left it.", self)
        self._privacy.setObjectName("recapPrivacy")
        self._privacy.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        footer.addWidget(self._privacy, stretch=1)
        self._save = self._button("Save image", "recapGhost")
        self._save.setToolTip("Save this card as a picture — the only way any of it leaves")
        self._save.clicked.connect(self.save_requested.emit)
        footer.addWidget(self._save)
        self._back = self._button("Back", "recapGhost")
        self._back.clicked.connect(self.back)
        footer.addWidget(self._back)
        self._next = self._button("Next", "recapPrimary")
        self._next.clicked.connect(self.advance)
        footer.addWidget(self._next)
        root.addLayout(footer)
        self._chrome = [
            self._save, self._back, self._next, self._close,
            self._prev_year, self._next_year, self._counter,
        ]

    def _icon_button(self, text: str, tip: str) -> QToolButton:
        button = QToolButton(self)
        button.setObjectName("recapIcon")
        button.setText(text)
        button.setToolTip(tip)
        button.setFixedSize(26, 26)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._retain(button)
        return button

    def _button(self, text: str, name: str) -> QPushButton:
        button = QPushButton(text, self)
        button.setObjectName(name)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._retain(button)
        return button

    @staticmethod
    def _retain(widget: QWidget) -> None:
        policy = widget.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        widget.setSizePolicy(policy)

    # ── geometry ─────────────────────────────────────────────────────
    def card_geometry(self) -> QRect:
        return self.geometry().adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)

    def move_card(self, x: int, y: int) -> None:
        self.move(int(x) - self.PAD, int(y) - self.PAD)

    def set_card_width(self, width: int) -> None:
        self.setFixedWidth(int(width) + 2 * self.PAD)

    # ── theme ────────────────────────────────────────────────────────
    def set_theme(self, theme: Theme) -> None:
        self.tokens = Tokens(theme)
        self._dots.tokens = self.tokens
        t = self.tokens
        ghost_hover = css_color(theme.hover_fill)
        sans, mono, r = font_stack_css(_SANS), font_stack_css(_MONO), css_radius
        sheet = f"""
            QWidget#recapCard {{ background: transparent; }}
            QStackedWidget, QStackedWidget > QWidget {{ background: transparent; }}
            QLabel {{ background: transparent; color: {t.text.name()}; font-family: {sans}; }}
            QLabel#recapTitle {{ font-size: 15px; font-weight: 600; }}
            QLabel#recapYear {{ font-family: {mono}; font-size: 12px; font-weight: 600; }}
            QLabel#recapCounter, QLabel#recapPrivacy, QLabel#recapFaint {{
                font-family: {mono}; font-size: 11px; color: {t.faint.name()};
            }}
            QLabel#recapEyebrow {{
                font-family: {mono}; font-size: 12px; letter-spacing: 3px; color: {t.muted.name()};
            }}
            QLabel#recapHeadline {{ font-size: 19px; font-weight: 600; }}
            QLabel#recapBody {{ font-size: 14px; color: {t.muted.name()}; }}
            QLabel#recapNote {{ font-size: 13px; color: {t.muted.name()}; }}
            QLabel#recapStatValue {{ font-family: {mono}; font-size: 21px; font-weight: 600; }}
            QLabel#recapStatKey {{ font-size: 12px; color: {t.muted.name()}; }}
            QFrame#recapRule {{ background: {t.line.name()}; border: none; }}
            QToolButton#recapIcon {{
                background: transparent; border: none; border-radius: {r(7)}px;
                color: {t.muted.name()}; font-size: 15px;
            }}
            QToolButton#recapIcon:hover {{ background: {ghost_hover}; color: {t.text.name()}; }}
            QToolButton#recapIcon:disabled {{ color: {t.line.name()}; }}
            QPushButton {{
                font-family: {sans}; font-size: 12px; border-radius: {r(9)}px; padding: 7px 13px;
            }}
            QPushButton#recapGhost {{ background: transparent; border: none; color: {t.muted.name()}; }}
            QPushButton#recapGhost:hover {{ background: {ghost_hover}; color: {t.text.name()}; }}
            QPushButton#recapPrimary {{
                background: {t.accent.name()}; border: none; color: #ffffff;
                font-weight: 600; padding: 7px 18px;
            }}
        """
        # A stylesheet set on a shown widget rewrites its palette, and that
        # palette change asks for a restyle: only ever apply a new one.
        if sheet != self._applied_sheet:
            self._applied_sheet = sheet
            self.setStyleSheet(sheet)
        for card in self._cards:
            for figure in card.figures:
                figure.tokens = t
                figure.update()
        self.update()

    # ── content ──────────────────────────────────────────────────────
    def _clear(self) -> None:
        self._reveal.stop()
        while self._stack.count():
            widget = self._stack.widget(0)
            self._stack.removeWidget(widget)
            widget.deleteLater()
        self._cards = []
        self._thumbnails = None
        self._progress = None
        self._progress_label = None

    def _page(self) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget(self._stack)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(12)
        return page, layout

    def _label(self, parent: QWidget, text: str, name: str, *, centre: bool = False) -> QLabel:
        label = QLabel(text, parent)
        label.setObjectName(name)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.RichText)
        if centre:
            label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        return label

    def _stats_row(self, parent: QWidget, items: list[tuple[str, str]]) -> QWidget:
        row = QWidget(parent)
        grid = QGridLayout(row)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(0)
        for column, (value, key) in enumerate(items):
            value_label = QLabel(value, row)
            value_label.setObjectName("recapStatValue")
            key_label = QLabel(key, row)
            key_label.setObjectName("recapStatKey")
            grid.addWidget(value_label, 0, column)
            grid.addWidget(key_label, 1, column)
            grid.setColumnStretch(column, 1)
        return row

    def _set_cards(self, cards: list[_Card], index: int = 0, *, animate: bool = True) -> None:
        for card in cards:
            # Centred: every card is as tall as the tallest, and a short one
            # hanging from the header leaves a hole above the footer.
            card.widget.layout().insertStretch(0)
            card.widget.layout().addStretch()
            self._stack.addWidget(card.widget)
        self._cards = cards
        self.go(min(index, len(cards) - 1), animate=animate)

    def _chrome_for(self, *, stepping: bool) -> None:
        self._save.setVisible(stepping)
        self._back.setVisible(stepping)
        self._next.setVisible(stepping)
        self._dots.setVisible(stepping)
        self._counter.setVisible(stepping)

    def show_loading(self, done: int = 0, total: int = 0) -> None:
        if self._progress is None:
            self._clear()
            page, layout = self._page()
            layout.addWidget(self._label(page, "Reading your year…", "recapHeadline", centre=True))
            self._progress = _Progress(self.tokens, page)
            layout.addWidget(self._progress, alignment=Qt.AlignmentFlag.AlignHCenter)
            self._progress_label = self._label(page, "", "recapFaint", centre=True)
            layout.addWidget(self._progress_label)
            self._set_cards([_Card("loading", "Your year in ink", page, [self._progress])])
            self._chrome_for(stepping=False)
            self._set_years([], None)
        self._progress.setMinimumWidth(240)
        self._progress.fraction = done / total if total else 0.0
        self._progress.update()
        self._progress_label.setText(
            f"{format_count(done)} of {format_count(total)} pages" if total else "Finding your notebooks"
        )

    def show_message(self, title: str, body: str, *, years: list[int] | None = None,
                     year: int | None = None) -> None:
        self._clear()
        page, layout = self._page()
        layout.addWidget(self._label(page, html.escape(title), "recapHeadline", centre=True))
        layout.addWidget(self._label(page, body, "recapBody", centre=True))
        self._set_cards([_Card("message", "Your year in ink", page, [])])
        self._chrome_for(stepping=False)
        self._set_years(years or [], year)

    def show_year(self, recap: Recap, year: int, *, index: int = 0, animate: bool = True) -> None:
        self._clear()
        stats = recap.years[year]
        cards = [self._opening(recap, stats), self._day_by_day(stats)]
        if sum(1 for ref in stats.month_pages if ref is not None) >= 3:
            cards.append(self._twelve_pages(stats))
        cards += [self._hand(stats), self._superlatives(stats), self._written(recap, stats)]
        self._chrome_for(stepping=True)
        self._set_years(recap.years_with_ink(), year)
        self._set_cards(cards, index, animate=animate)

    def _set_years(self, years: list[int], year: int | None) -> None:
        self._years, self._year = years, year
        self._year_label.setText(str(year) if year else "")
        position = years.index(year) if year in years else -1
        self._prev_year.setVisible(len(years) > 1)
        self._next_year.setVisible(len(years) > 1)
        self._prev_year.setEnabled(position > 0)
        self._next_year.setEnabled(0 <= position < len(years) - 1)

    def _step_year(self, delta: int) -> None:
        if self._year not in self._years:
            return
        position = self._years.index(self._year) + delta
        if 0 <= position < len(self._years):
            self.year_requested.emit(self._years[position])

    # ── the six cards ────────────────────────────────────────────────
    def _opening(self, recap: Recap, stats: YearStats) -> _Card:
        t = self.tokens
        page, layout = self._page()
        layout.setSpacing(4)
        layout.addWidget(self._label(page, str(stats.year), "recapEyebrow", centre=True))
        hero = _Hero(t, stats.distance_mm, page)
        layout.addWidget(hero)
        squiggle = _Squiggle(t, page)
        layout.addWidget(squiggle)
        pages = format_count(stats.pages_inked)
        sub = (
            f"of pen travel, across {t.figure(pages)} {_plural('page', stats.pages_inked)} "
            f"and {t.figure(format_count(stats.strokes))} {_plural('stroke', stats.strokes)}"
        )
        if stats.pen_down_s >= 60:
            sub += f" — {t.figure(format_duration(stats.pen_down_s))} with the nib down."
        else:
            sub += "."
        layout.addSpacing(6)
        layout.addWidget(self._label(page, sub, "recapBody", centre=True))
        figures: list[_Figure] = [hero, squiggle]
        comparison = distance_comparison(stats.distance_mm)
        if comparison:
            layout.addWidget(self._label(page, comparison, "recapNote", centre=True))
        if len(stats.by_notebook) > 1:
            layout.addSpacing(14)
            split = _NotebookSplit(t, stats.by_notebook, page)
            layout.addWidget(split)
            figures.append(split)
        coverage = coverage_text(recap)
        if coverage:
            layout.addSpacing(8)
            layout.addWidget(self._label(page, html.escape(coverage), "recapFaint", centre=True))
        return _Card("opening", "Your year in ink", page, figures)

    def _day_by_day(self, stats: YearStats) -> _Card:
        t = self.tokens
        page, layout = self._page()
        calendar = _Calendar(t, stats, page)
        layout.addWidget(calendar)
        streak = f"{stats.longest_streak} {_plural('day', stats.longest_streak)}"
        layout.addWidget(self._stats_row(page, [
            (format_count(stats.active_days), "days with ink"),
            (streak, "longest streak"),
            (short_date(stats.busiest_day) if stats.busiest_day else "—", "busiest day"),
        ]))
        layout.addSpacing(4)
        hours = _Hours(t, stats, page)
        layout.addWidget(hours)
        sentence = ""
        if stats.busiest_hour is not None:
            sentence = f"You write most around {t.figure(f'{stats.busiest_hour:02d}:00')}"
            late = stats.latest_stroke
            if late is not None and late.hour != stats.busiest_hour:
                sentence += (
                    f" — and your latest stroke landed at {t.figure(late.strftime('%H:%M'))}"
                    f" on {short_date(late)}."
                )
            else:
                sentence += "."
        if sentence:
            layout.addWidget(self._label(page, sentence, "recapNote"))
        return _Card("days", "Day by day", page, [calendar, hours])

    def _twelve_pages(self, stats: YearStats) -> _Card:
        page, layout = self._page()
        thumbnails = _Thumbnails(self.tokens, stats.month_pages, page)
        layout.addWidget(thumbnails)
        layout.addWidget(self._label(page, "The page you put the most ink on, each month.", "recapNote"))
        self._thumbnails = thumbnails
        return _Card("pages", "Twelve pages", page, [thumbnails])

    def _hand(self, stats: YearStats) -> _Card:
        t = self.tokens
        page, layout = self._page()
        figures: list[_Figure] = []
        if stats.colours:
            swatches = _Swatches(t, stats.colours, page)
            layout.addWidget(swatches)
            figures.append(swatches)
        if stats.highlighter_strokes:
            split = _Split(t, stats, page)
            layout.addWidget(split)
            figures.append(split)
        layout.addWidget(self._stats_row(page, [
            (f"{stats.mean_pressure:.2f}" if stats.mean_pressure is not None else "—", "mean pressure"),
            (f"{stats.mean_width:.1f} px" if stats.mean_width is not None else "—", "mean width"),
            (format_count(stats.shapes_snapped), "shapes snapped"),
        ]))
        sentence = hand_sentence(stats)
        if stats.mean_pressure is None and stats.pen_strokes:
            sentence += " No pressure was recorded — a mouse or a stylus without it."
        if sentence:
            layout.addWidget(self._label(page, html.escape(sentence), "recapNote"))
        return _Card("hand", "Your hand", page, figures)

    def _superlatives(self, stats: YearStats) -> _Card:
        t = self.tokens
        page, layout = self._page()
        layout.setSpacing(14)
        rows: list[tuple[str, str]] = []
        if stats.longest_stroke is not None:
            moment = stats.longest_stroke
            rows.append(("stroke", (
                f"Longest single stroke: {t.figure(_distance(moment.amount))} — "
                f"{short_date(moment.when)}, in {_quote(moment.page.title)}."
            )))
        if stats.longest_sitting is not None:
            moment = stats.longest_sitting
            rows.append(("ring", (
                f"Longest unbroken sitting: {t.figure(format_duration(moment.amount))} "
                f"on {short_date(moment.when)}."
            )))
        if stats.most_returned is not None:
            moment = stats.most_returned
            rows.append(("return", (
                f"You came back to {_quote(moment.page.title)} on "
                f"{t.figure(str(int(moment.amount)))} separate days."
            )))
        if stats.first_stroke is not None:
            moment = stats.first_stroke
            rows.append(("sun", (
                f"The year's first stroke: {short_date(moment.when)} at "
                f"{t.figure(moment.when.strftime('%H:%M'))}, in {_quote(moment.page.title)}."
            )))
        if stats.busiest_month is not None:
            rows.append(("month", f"Your busiest month was {t.strong(month_name(stats.busiest_month))}."))
        if stats.latest_stroke is not None and stats.latest_stroke.hour < 5:
            rows.append(("moon", (
                f"Night owl: ink at {t.figure(stats.latest_stroke.strftime('%H:%M'))} "
                f"on {short_date(stats.latest_stroke)}."
            )))
        figures: list[_Figure] = []
        for kind, text in rows:
            row = QHBoxLayout()
            row.setSpacing(12)
            glyph = _Glyph(t, kind, page)
            row.addWidget(glyph, alignment=Qt.AlignmentFlag.AlignTop)
            label = self._label(page, text, "recapBody")
            row.addWidget(label, stretch=1)
            layout.addLayout(row)
            figures.append(glyph)
        return _Card("superlatives", "Superlatives", page, figures)

    def _written(self, recap: Recap, stats: YearStats) -> _Card:
        page, layout = self._page()
        sheet = _Sheet(self.tokens, [
            ("Pages made", format_count(stats.pages_made)),
            ("Sections made", format_count(stats.sections_made)),
            ("Words typed", format_count(stats.words_typed)),
            ("Equations written", format_count(stats.equations)),
            ("Tags used", format_count(stats.tags_used)),
            ("PDF pages annotated", format_count(stats.pdf_pages_annotated)),
        ], page)
        layout.addWidget(sheet)
        layout.addSpacing(6)
        layout.addWidget(self._label(
            page,
            "Every figure here was worked out on this device from your own files. "
            "Nothing was sent anywhere.",
            "recapNote",
        ))
        coverage = coverage_text(recap)
        if coverage:
            layout.addWidget(self._label(page, html.escape(coverage), "recapFaint"))
        return _Card("written", "The written year", page, [sheet])

    # ── stepping ─────────────────────────────────────────────────────
    def card_uids(self) -> list[str]:
        return [card.uid for card in self._cards]

    def current_uid(self) -> str:
        return self._cards[self._index].uid if self._cards else ""

    def thumbnails(self) -> _Thumbnails | None:
        return self._thumbnails

    def go(self, index: int, *, animate: bool = True) -> None:
        if not self._cards:
            return
        index = max(0, min(index, len(self._cards) - 1))
        self._index = index
        card = self._cards[index]
        self._stack.setCurrentWidget(card.widget)
        self._title.setText(card.title)
        last = index == len(self._cards) - 1
        self._counter.setText(f"{index + 1} / {len(self._cards)}")
        self._dots.set_state(len(self._cards), index)
        self._back.setEnabled(index > 0)
        self._back.setVisible(self._next.isVisible() and index > 0)
        self._next.setText("Done" if last else "Next")
        if animate:
            self._fade_effect.setOpacity(0.0)
            self._fade_effect.setEnabled(True)
            self._fade.start()
            self._reveal.stop()
            self._apply_reveal(0.0)
            self._reveal.start()
        else:
            # A transition still running from an earlier step would keep
            # writing its half-way values over this card.
            self.finish_animations()
        self.step_changed.emit(card.uid)

    def advance(self) -> None:
        if self._index >= len(self._cards) - 1:
            self.close_requested.emit()
        else:
            self.go(self._index + 1)

    def back(self) -> None:
        if self._index > 0:
            self.go(self._index - 1)

    def finish_animations(self) -> None:
        self._reveal.stop()
        self._fade.stop()
        self._fade_effect.setEnabled(False)
        self._apply_reveal(1.0)

    def _apply_reveal(self, value) -> None:
        if self._cards:
            for figure in self._cards[self._index].figures:
                figure.set_reveal(float(value))

    def capture(self) -> QPixmap:
        """The card as it stands, without the buttons — for saving."""
        self.finish_animations()
        shown = [w for w in self._chrome if w.isVisible()]
        for widget in shown:
            widget.hide()
        try:
            rect = self.rect().adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)
            return self.grab(rect)
        finally:
            for widget in shown:
                widget.show()

    # ── input ────────────────────────────────────────────────────────
    def event(self, event) -> bool:  # noqa: D401 (Qt override)
        # The arrows and Enter are ours while the card is up, not a shortcut's.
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
        if key == Qt.Key.Key_Escape:
            self.close_requested.emit()
        elif key in (Qt.Key.Key_Right, Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            if self._next.isVisible():
                self.advance()
        elif key == Qt.Key.Key_Left:
            self.back()
        else:
            return False
        return True

    # ── painting ─────────────────────────────────────────────────────
    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        rect = QRectF(self.rect().adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD))
        p = QPainter(self)
        paint_shadow(p, rect, self.RADIUS, self.tokens.dark)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Opaque under the glass, as on the tour card: it sits on a dimmed
        # window, and at glass alpha the app would read straight through.
        base = QPainterPath()
        corner = radius_for(self.RADIUS)
        base.addRoundedRect(rect, corner, corner)
        p.fillPath(base, self.tokens.bg)
        tint = QColor(self.tokens.bg)
        tint.setAlpha(212 if self.tokens.dark else 205)
        paint_glass(p, rect.adjusted(0.5, 0.5, -0.5, -0.5), self.RADIUS, None, tint, self.tokens.dark)


class _Scrim(QWidget):
    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.dark = False
        self.snow = None  # a Snowfall at the turn of the year
        self.hole = QRect()  # the card's body: opaque, so snow there is never seen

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
        shade = QColor(0, 0, 0, 165) if self.dark else QColor(24, 22, 18, 140)
        p = QPainter(self)
        p.fillRect(self.rect(), shade)
        if self.snow is not None:
            # Never into the card's rect: it is not repainted per frame, so a
            # flake in its round corners would stay there.
            p.setClipRegion(self._snow_region())
            self.snow.paint(p, QColor(255, 255, 255), 0.85 if self.dark else 1.0)

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        event.accept()
        self.clicked.emit()


def render_thumbnail(scene, ref: PageRef, size: QSize, dark: bool, dpr: float) -> QPixmap | None:
    """A small picture of the top of a page; the card writes its title under it."""
    from ..core.page_export import page_thumbnail

    try:
        return page_thumbnail(scene, ref.file, ref.workspace, size, dark, dpr)
    except (OSError, ValueError, KeyError, TypeError):
        return None  # moved or rewritten since the scan; the card keeps its frame


class RecapOverlay(QObject):
    """Owns the scrim and the card over *host*, like the tour controller."""

    closed = Signal()
    save_requested = Signal()
    year_requested = Signal(int)

    MARGIN = 16

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self._host = host
        self._dark = False
        self._recap: Recap | None = None
        self._year: int | None = None
        self._queue: list[tuple[int, PageRef]] = []
        self._thumb_scene = None
        # Kept for the sitting: a reopened recap shows them without drawing again.
        self._thumbs: dict[tuple, QPixmap | None] = {}

        self._scrim = _Scrim(host)
        self._scrim.hide()
        self._scrim.clicked.connect(self.close)
        self._card = RecapCard(host)
        self._card.hide()
        self._card.close_requested.connect(self.close)
        self._card.save_requested.connect(self.save_requested)
        self._card.year_requested.connect(self.year_requested)
        self._card.step_changed.connect(self._on_step)

    @property
    def card(self) -> RecapCard:
        return self._card

    @property
    def year(self) -> int | None:
        return self._year

    def is_open(self) -> bool:
        return self._card.isVisible()

    def set_theme(self, theme: Theme) -> None:
        dark = theme.dark
        changed = dark != self._dark
        self._dark = dark
        self._scrim.dark = dark
        self._scrim.update()
        self._card.set_theme(theme)
        if changed and self._recap is not None and self._year in self._recap.years:
            # Rich-text figures carry their colour in the markup: rebuild.
            index = self._card.card_uids().index(self._card.current_uid())
            self._card.show_year(self._recap, self._year, index=index, animate=False)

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
        self.relayout()

    def show_message(self, title: str, body: str) -> None:
        self._recap = None
        self._card.show_message(title, body)
        self.relayout()

    def show_recap(self, recap: Recap, year: int | None) -> None:
        self._recap, self._year = recap, year
        self._queue = []
        if year is None or year not in recap.years or not recap.years[year].strokes:
            years = recap.years_with_ink()
            reached = coverage_text(recap)
            if not recap.reachable():
                body = "None of your notebooks could be reached. " + html.escape(reached)
            elif years:
                body = "Pick another year above."
            else:
                body = (
                    "Every stroke is dated the moment it is written, so the recap "
                    "fills in by itself as you write. " + html.escape(reached)
                )
            label = f"No ink in {year} yet" if year else "No ink yet"
            self._card.show_message(label, body, years=years, year=year)
        else:
            self._card.show_year(recap, year)
        self.relayout()

    def close(self) -> None:
        if not self.is_open():
            return
        self._queue = []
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
        width = min(self._card.CARD_W, host.width() - 2 * self.MARGIN)
        self._card.set_card_width(max(320, width))
        self._card.adjustSize()
        height = min(self._card.sizeHint().height(), host.height() - 2 * self.MARGIN + 2 * self._card.PAD)
        self._card.resize(self._card.width(), max(200, height))
        size = self._card.card_geometry().size()
        x = max(self.MARGIN, (host.width() - size.width()) // 2)
        y = max(self.MARGIN, (host.height() - size.height()) // 2)
        self._card.move_card(x, y)
        self._scrim.hole = self._card.card_geometry()

    # ── thumbnails, one per event-loop turn ──────────────────────────
    def _on_step(self, uid: str) -> None:
        thumbnails = self._card.thumbnails()
        if uid != "pages" or thumbnails is None or self._recap is None or self._year is None:
            return
        if getattr(thumbnails, "_queued", False):
            return
        thumbnails._queued = True
        stats = self._recap.years[self._year]
        self._queue = [(m, ref) for m, ref in enumerate(stats.month_pages) if ref is not None]
        QTimer.singleShot(0, self._render_next)

    def _render_next(self) -> None:
        thumbnails = self._card.thumbnails()
        if not self._queue or thumbnails is None or not self.is_open():
            return
        month, ref = self._queue.pop(0)
        try:
            stamp = Path(ref.file).stat().st_mtime_ns
        except OSError:
            stamp = None
        dpr = self._host.devicePixelRatioF()
        key = (ref.file, stamp, self._dark, thumbnails.thumb_size().width(), thumbnails.thumb_size().height(), dpr)
        if key in self._thumbs:
            thumbnails.set_pixmap(month, self._thumbs[key])
            self._render_next()  # nothing drawn, so nothing to wait a turn for
            return
        if self._thumb_scene is None:
            from ..core.page_export import build_export_scene

            self._thumb_scene = build_export_scene(dark=self._dark, include_header=False)
        try:
            pixmap = render_thumbnail(self._thumb_scene, ref, thumbnails.thumb_size(), self._dark, dpr)
        except Exception as exc:  # noqa: BLE001 - a thumbnail is never worth a crash
            print(f"Year in ink thumbnail failed: {exc}")
            pixmap = None
        if stamp is not None:
            self._thumbs[key] = pixmap
        thumbnails.set_pixmap(month, pixmap)
        if self._queue:
            QTimer.singleShot(0, self._render_next)


class RecapOffer(TourTip):
    """The once-a-year nudge, in the tour tip's material."""

    def __init__(self, parent: QWidget, year: int) -> None:
        super().__init__(parent)
        self.year = year
        self._skip_all_btn.setText("Not now")
        self._next_btn.setText(f"Show my {year}")
        self.set_tip(
            f"Your {year} in ink",
            "A look back at a year of your writing — how far your pen travelled, "
            "the days you wrote, your colours. Worked out on this computer; "
            "nothing is sent anywhere. It stays on your Start page until the "
            "end of January.",
        )

    @property
    def accepted(self):
        return self.dismissed

    @property
    def declined(self):
        return self.disable_tips

    def place(self, host: QRect, margin: int = 16) -> None:
        self.adjustSize()
        size = self.card_geometry().size()
        self.move_card(host.width() - size.width() - margin, host.height() - size.height() - margin)
