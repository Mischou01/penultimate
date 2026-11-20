"""Continue a run of numbers typed into a table: 0, 10, 20 → 30, 40, 50.

Qt-free. A run is at least :data:`MIN_RUN` cells holding a number with the
same text around it ("Week 1", "10 %", "2,5 cm"), stepping by a constant
difference or, failing that, a constant ratio. Two values are not enough:
any two numbers have a difference, and "3 | 5" is far more often just data.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction

MIN_RUN = 3
MAX_FILL = 500
# A ratio that would need more decimals than this (1, 3, 9 ÷ … ) is not offered.
_MAX_PLACES = 6
_MINUS = "−"

_CELL = re.compile(r"^(\D*?)([-−]?)(\d+)(?:([.,])(\d+))?(\D*)$")


@dataclass(frozen=True)
class _Value:
    prefix: str
    suffix: str
    value: Fraction
    places: int
    separator: str  # "." or ","; "" when the number is whole
    minus: str  # how a minus sign was typed
    width: int  # digits before the point when zero-padded ("07"), else 0


def _parse(text: str) -> _Value | None:
    match = _CELL.match(text.strip())
    if match is None:
        return None
    prefix, sign, whole, separator, fraction, suffix = match.groups()
    fraction = fraction or ""
    value = Fraction(int(whole + fraction), 10 ** len(fraction))
    return _Value(
        prefix=prefix,
        suffix=suffix,
        value=-value if sign else value,
        places=len(fraction),
        separator=separator or "",
        minus=sign or "-",
        width=len(whole) if len(whole) > 1 and whole.startswith("0") else 0,
    )


def _places_needed(value: Fraction) -> int | None:
    for places in range(_MAX_PLACES + 1):
        if (value * 10**places).denominator == 1:
            return places
    return None


def _format(value: Fraction, places: int, like: _Value, separator: str) -> str:
    scaled = abs(value) * 10**places
    digits = str(round(scaled)).rjust(places + 1, "0")
    whole, fraction = digits[: len(digits) - places], digits[len(digits) - places :]
    whole = whole.rjust(like.width, "0")
    number = f"{whole}{separator}{fraction}" if places else whole
    sign = like.minus if value < 0 else ""
    return f"{like.prefix}{sign}{number}{like.suffix}"


def continue_run(cells: list[str], count: int) -> list[str] | None:
    """The next *count* texts after *cells*, or None when they are no run.

    *cells* are read backwards from the last: the run is the longest tail that
    shares its prefix and suffix, so a header such as "x" above it is fine.
    """
    if count <= 0:
        return None
    run: list[_Value] = []
    for text in reversed(cells):
        parsed = _parse(text)
        if parsed is None or (
            run and (parsed.prefix, parsed.suffix) != (run[0].prefix, run[0].suffix)
        ):
            break
        run.insert(0, parsed)
    if len(run) < MIN_RUN:
        return None

    values = [v.value for v in run]
    last = run[-1]
    separator = next((v.separator for v in run if v.separator), ".")
    count = min(count, MAX_FILL)

    step = values[1] - values[0]
    if step and all(b - a == step for a, b in zip(values, values[1:])):
        places = max(v.places for v in run)
        # "1.0, 1.5, 2.0" keeps its decimals; "1.5, 2, 2.5" was typed bare.
        fixed = all(v.places == places for v in run)
        out = []
        for i in range(1, count + 1):
            value = values[-1] + step * i
            shown = places if fixed else (_places_needed(value) or 0)
            out.append(_format(value, shown, last, separator))
        return out

    if 0 in values:
        return None
    ratio = values[1] / values[0]
    if ratio == 1 or any(b / a != ratio for a, b in zip(values, values[1:])):
        return None
    out = []
    for i in range(1, count + 1):
        value = values[-1] * ratio**i
        places = _places_needed(value)
        if places is None:
            return None
        out.append(_format(value, max(places, last.places), last, separator))
    return out


# ── Plotting a table ────────────────────────────────────────────────


@dataclass(frozen=True)
class Series:
    name: str
    xs: tuple[float, ...]
    ys: tuple[float, ...]


@dataclass(frozen=True)
class TableData:
    x_name: str
    series: tuple[Series, ...]


MAX_SERIES = 5


def _number(text: str) -> float | None:
    parsed = _parse(text)
    return None if parsed is None else float(parsed.value)


def plot_data(grid: list[list[str]]) -> TableData | None:
    """The table's numbers as x and y series, or None when there is nothing
    to plot.

    A table wider than it is tall holds its series in rows ("x | 0 | 1 | 2").
    A first line with words over numbers is the header. The first column of
    numbers is x and each further one a series; a lone column is plotted
    against its row number.
    """
    if not grid or not grid[0]:
        return None
    if len(grid[0]) > len(grid):
        grid = [list(line) for line in zip(*grid)]
    columns = [list(line) for line in zip(*grid)]

    def numeric(cells: list[str]) -> bool:
        filled = [c for c in cells if c.strip()]
        found = sum(_number(c) is not None for c in filled)
        return found >= 2 and found * 2 >= len(filled)

    header = any(
        column[0].strip() and _number(column[0]) is None and numeric(column[1:])
        for column in columns
    )
    names = [c[0].strip() if header else "" for c in columns]
    body = [c[1:] if header else c for c in columns]
    picked = [i for i, cells in enumerate(body) if numeric(cells)]
    if not picked:
        return None

    if len(picked) == 1:
        x_index, y_indices = None, picked
    else:
        x_index, y_indices = picked[0], picked[1 : 1 + MAX_SERIES]
    series = []
    for i in y_indices:
        xs, ys = [], []
        for row, text in enumerate(body[i]):
            x = row + 1.0 if x_index is None else _number(body[x_index][row])
            y = _number(text)
            if x is not None and y is not None:
                xs.append(x)
                ys.append(y)
        if len(xs) >= 2:
            series.append(Series(names[i] or f"Column {i + 1}", tuple(xs), tuple(ys)))
    if not series:
        return None
    x_name = "Row" if x_index is None else (names[x_index] or "x")
    return TableData(x_name, tuple(series))


def best_fit(xs: tuple[float, ...], ys: tuple[float, ...]) -> tuple[float, float, float] | None:
    """Least-squares slope, intercept and R² of y against x."""
    n = len(xs)
    if n < 2:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    intercept = my - slope * mx
    syy = sum((y - my) ** 2 for y in ys)
    residual = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys))
    r2 = 1.0 if syy == 0 else 1.0 - residual / syy
    return slope, intercept, r2
