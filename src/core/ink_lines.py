"""Handwriting on a page, cut into lines and drawn for a recogniser.

Every OCR pipeline's hardest problem is finding the text. Ours does not have
one. A page is not pixels here, it is strokes, and a stroke already knows where
the pen went down and came up. Banding those by height and then cutting each
band on its horizontal gaps recovers lines more reliably than a detection model
would — which is the whole reason handwriting search costs one small model
rather than two.

Nothing in this module loads a model or touches the disk: it is geometry and a
QPainter. It is also where most of the recognition quality is decided. A line
handed over with its neighbour's descenders in it, or with half a diagram
attached, comes back as nonsense no matter how good the recogniser is.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from typing import Sequence

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from ..model.stroke import Stroke
from .stroke_item import _stroke_paths

# Every threshold below is a multiple of the page's own median stroke height, so
# the same numbers hold for a note written large and one written small, and at
# any zoom. They were chosen against handwriting, not tuned against a corpus:
# treat them as the first thing to move when a page segments badly.

#: How far a stroke's centre may sit from a band's before it starts a new line.
_BAND_TOLERANCE = 0.6
#: Below this, a stroke is a mark — an i-dot, a t-bar, an accent, a full stop.
#: Marks never start a line; they join the nearest one or are dropped.
_MARK_HEIGHT = 0.35
#: …and this is how far a mark may reach for its line. An i-dot floats above
#: the centre, a full stop sits below it, and both must still find their words.
_MARK_REACH = 1.2
#: A horizontal gap this wide ends the line. Past it is another column, a
#: margin note or a diagram, and running the two together produces gibberish.
_GAP_SPLIT = 2.5
#: A run taller than this is two lines that touched, or a drawing. It is cut
#: along the gaps between its lines first, and only what is still this tall
#: after that is thrown away.
_TALL_REJECT = 3.0
#: Inside a run that came out too tall, two groups of strokes whose cores sit
#: twice this far apart on average are two lines. Lines written close together
#: are still this far apart; the parts of one tall drawing are not.
_LINE_GAP = 0.5
#: A stroke this many times the page's letter height, in a line that came out
#: too tall, is an integral sign, a big bracket or a drawing: set aside so the
#: formula written beside it can still be read.
_TOWER = 2.0
#: Most of a line's strokes have their cores within this many letter heights
#: of each other; a drawing's are spread further.
_DRAWING_SPREAD = 1.5
#: Ink length over (width + height). Letters and cursive words stay under ~2.5;
#: shading, hatching and scribbled-out words run to 5 and beyond.
_SCRIBBLE_DENSITY = 4.0
#: A lone stroke narrower than this is a doodle. Cursive words are often one
#: continuous stroke, so stroke *count* may not be the test — width is.
_LONE_ASPECT = 1.5

#: Padding around a line before it is drawn, as a fraction of its height.
_PAD = 0.25
#: How far above and below the line's middle is drawn, in its letters' height.
#: A long descender or a tall capital would otherwise set the crop, and the
#: rest of the line would reach the model as a thin strip it cannot read.
_REACH = 1.3
#: What a line is scaled to before the recogniser's own resize gets it.
_TARGET_H = 64
#: A very wide line would otherwise allocate an absurd image.
_MAX_W = 2048
#: Ink weight, relative to the writing's height. Drawn flat rather than at the
#: stroke's own width so that a fine liner and a fat marker reach the model
#: looking alike.
_INK_WEIGHT = 0.09


@dataclass(frozen=True)
class InkLine:
    """One run of handwriting: which strokes, and where it sits."""

    stroke_uids: tuple[str, ...]
    #: (x, y, w, h) in whatever space the strokes were given in.
    rect: tuple[float, float, float, float]
    #: The page's median stroke height. Carried so drawing does not have to
    #: re-derive the scale from a single line, where a stray descender would
    #: throw it off.
    nominal_height: float
    #: Where the line's letters mostly sit, and how tall they are: the
    #: window it is drawn through. 0 = not known; the whole rect is drawn.
    core_y: float = 0.0
    body_height: float = 0.0


def is_writing_candidate(stroke: Stroke) -> bool:
    """Whether *stroke* is plausibly part of a word.

    The highlighter marks up writing rather than being it, and a stroke with a
    ``shape`` was straightened into an arrow, a box or a pair of axes by
    hold-to-snap — geometry the user drew deliberately, and never a letter.
    """
    return stroke.tool == "pen" and stroke.shape is None and not stroke.is_empty()


def segment(strokes: Sequence[Stroke]) -> list[InkLine]:
    """Group *strokes* into lines of handwriting, in reading order.

    Coordinates come back in the space they went in. Ink parented to a media
    card is stored in that card's space, so callers must segment each parent's
    ink separately rather than passing one flat list.
    """
    items = [_Item(s) for s in strokes if is_writing_candidate(s)]
    if not items:
        return []

    heights = [it.rect[3] for it in items if it.rect[3] > 0.0]
    h_med = statistics.median(heights) if heights else 0.0
    if h_med <= 0.0:
        return []

    items = [it for it in items if not _is_scribble(it, h_med)]
    body = [it for it in items if it.rect[3] >= _MARK_HEIGHT * h_med]
    marks = [it for it in items if it.rect[3] < _MARK_HEIGHT * h_med]
    if not body:
        # A page of dots is not a page of writing.
        return []

    bands = _band(body, h_med)
    _attach_marks(bands, marks, h_med)

    lines: list[InkLine] = []
    for band in bands:
        for run in _split_band(band.items, h_med):
            for part in _split_tall(run, h_med):
                part = _without_towers(part, h_med)
                if part and not _is_drawing(part, h_med):
                    lines.append(_line_from(part, h_med))
    lines = [line for line in lines if _looks_like_writing(line)]
    # Cutting a merged run apart can put a lower line's left half ahead of the
    # upper line's right half; reading order is by row, then along it.
    return sorted(lines, key=lambda line: (round(line.rect[1] / h_med), line.rect[0]))


def rasterise(strokes: Sequence[Stroke], line: InkLine) -> QImage:
    """Draw *line* as flat black ink on white, ready for the recogniser.

    Colour, pen width and pressure are all normalised away. The model was
    trained on scanned pages, and dropping those three means a recolour or a
    width change never invalidates an index entry either.
    """
    by_uid = {s.uid: s for s in strokes}
    members = [by_uid[uid] for uid in line.stroke_uids if uid in by_uid]
    x, y, w, h = line.rect
    pad = _PAD * max(h, line.nominal_height)
    x, y, w, h = x - pad, y - pad, w + 2 * pad, h + 2 * pad
    if line.body_height > 0.0:
        top = max(y, line.core_y - _REACH * line.body_height)
        bottom = min(y + h, line.core_y + _REACH * line.body_height)
        y, h = top, bottom - top

    scale = _TARGET_H / h if h > 0 else 1.0
    if w > 0 and w * scale > _MAX_W:
        scale = _MAX_W / w
    px_w = max(1, round(w * scale))
    px_h = max(1, round(h * scale))

    image = QImage(px_w, px_h, QImage.Format.Format_Grayscale8)
    image.fill(255)
    if not members:
        return image

    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(0, 0, 0))
    painter.scale(scale, scale)
    painter.translate(-x, -y)

    width = max(line.nominal_height * _INK_WEIGHT, 0.8)
    for stroke in members:
        _draw_stroke(painter, stroke, width)
    painter.end()
    return image


# ── Banding ──────────────────────────────────────────────────────────


class _Item:
    """A stroke, its box, and the height its ink mostly sits at.

    The core is the median of the stroke's points, not its box's middle: a "g"
    or a "y" has most of its ink on the line and a tail below it, and a box
    centre follows the tail halfway into the next line down.
    """

    __slots__ = ("stroke", "rect", "core")

    def __init__(self, stroke: Stroke) -> None:
        self.stroke = stroke
        self.rect = stroke.bounding_rect()
        self.core = statistics.median(p.y for p in stroke.points)


def _is_scribble(item: _Item, h_med: float) -> bool:
    """Shading, hatching, a crossed-out word: lots of ink in a small box."""
    _x, _y, w, h = item.rect
    if h < _MARK_HEIGHT * h_med:
        return False
    points = item.stroke.points
    length = sum(math.hypot(b.x - a.x, b.y - a.y) for a, b in zip(points, points[1:]))
    return length > _SCRIBBLE_DENSITY * (w + h)


class _Band:
    """A row of strokes being accumulated, and the core it is tracking."""

    __slots__ = ("items", "_sum_core")

    def __init__(self, item: _Item) -> None:
        self.items = [item]
        self._sum_core = item.core

    @property
    def centre_y(self) -> float:
        return self._sum_core / len(self.items)

    def add(self, item: _Item) -> None:
        self.items.append(item)
        self._sum_core += item.core


def _band(body: list[_Item], h_med: float) -> list[_Band]:
    """Sweep top to bottom, opening a new row where the writing steps down.

    A band tracks the *mean* core of what it holds rather than its outer
    span: a single long descender would otherwise stretch the span until the
    next line down fell inside it and the two merged.
    """
    bands: list[_Band] = []
    for item in sorted(body, key=lambda it: it.core):
        # Not only the newest row: a "g" sits lower than its word, and another
        # row may have opened in between — beside it, or a stray mark below.
        nearby = []
        for band in reversed(bands):
            if item.core - band.centre_y > _TALL_REJECT * h_med:
                break
            if _joins(band, item, h_med):
                nearby.append(band)
        if nearby:
            min(nearby, key=lambda band: abs(item.core - band.centre_y)).add(item)
        else:
            bands.append(_Band(item))
    return _merge_split_rows(bands, h_med)


def _merge_split_rows(bands: list[_Band], h_med: float) -> list[_Band]:
    """Rejoin a piece of a row the sweep opened a second row for.

    A row's middle moves as it fills, so a letter at the edge of the tolerance
    can start a second row at nearly the same height. Measured against the
    first row's strokes *beside* it, not the row's average, which a word
    further along at a slightly different height has pulled away.
    """
    merged: list[_Band] = []
    for band in sorted(bands, key=lambda b: len(b.items), reverse=True):
        for other in merged:
            local = _local_centre(other, band, h_med)
            if local is not None and abs(local - band.centre_y) <= _BAND_TOLERANCE * h_med:
                for item in band.items:
                    other.add(item)
                break
        else:
            merged.append(band)
    return merged


def _local_centre(band: _Band, piece: _Band, h_med: float) -> float | None:
    """The mean core of *band*'s strokes overlapping *piece* side to side."""
    left = min(it.rect[0] for it in piece.items) - h_med
    right = max(it.rect[0] + it.rect[2] for it in piece.items) + h_med
    cores = [it.core for it in band.items if it.rect[0] < right and left < it.rect[0] + it.rect[2]]
    return statistics.fmean(cores) if cores else None


def _joins(band: _Band, item: _Item, h_med: float) -> bool:
    """Whether a stroke belongs to the band being built."""
    if abs(item.core - band.centre_y) <= _BAND_TOLERANCE * h_med:
        return True
    # A capital, a bracket or an integral sign is taller than its neighbours and
    # its core drifts, so anything that reaches across the row's middle gets a
    # second chance. The middle, not the row's full span: written close
    # together, the next line's ascenders reach into this one's descenders.
    top, height = item.rect[1], item.rect[3]
    return top <= band.centre_y <= top + height and height <= _TALL_REJECT * h_med


def _attach_marks(bands: list[_Band], marks: list[_Item], h_med: float) -> None:
    """Give every dot and bar to the line it belongs to, or throw it away."""
    if not bands:
        return
    for item in marks:
        nearest = min(bands, key=lambda b: abs(item.core - b.centre_y))
        if abs(item.core - nearest.centre_y) <= _MARK_REACH * h_med:
            nearest.items.append(item)


# ── Splitting and rejecting ──────────────────────────────────────────


def _split_band(items: list[_Item], h_med: float) -> list[list[_Item]]:
    """Cut a row wherever the pen jumped far enough to have left the sentence."""
    ordered = sorted(items, key=lambda it: it.rect[0])
    runs: list[list[_Item]] = []
    cursor = None
    for item in ordered:
        rect = item.rect
        if cursor is None or rect[0] - cursor > _GAP_SPLIT * h_med:
            runs.append([item])
        else:
            runs[-1].append(item)
        cursor = max(cursor if cursor is not None else rect[0], rect[0] + rect[2])
    return runs


def _split_tall(run: list[_Item], h_med: float) -> list[list[_Item]]:
    """Lines that touched, cut apart again between their cores.

    A run only gets this tall when lines written close together merged — or
    when it is a drawing. The cut goes where the strokes' cores divide most
    cleanly into an upper and a lower group (fractions and exponents between
    two lines leave no empty gap to find), and repeats while a half is still
    too tall. A drawing has no such division and comes back whole.
    """
    if _height(run) <= _TALL_REJECT * h_med:
        return [run]
    body = sorted(
        (it for it in run if it.rect[3] >= _MARK_HEIGHT * h_med), key=lambda it: it.core
    )
    cut = _best_cut([it.core for it in body])
    if cut is None:
        return [run]
    upper, lower = body[:cut], body[cut:]
    if statistics.fmean(it.core for it in lower) - statistics.fmean(
        it.core for it in upper
    ) < _LINE_GAP * 2 * h_med:
        return [run]  # no two lines here, only one tall thing
    border = (upper[-1].core + lower[0].core) / 2.0
    for item in run:
        if item.rect[3] < _MARK_HEIGHT * h_med:
            (upper if item.core < border else lower).append(item)
    return [
        part
        for half in (upper, lower)
        for row in _split_band(half, h_med)
        for part in _split_tall(row, h_med)
    ]


def _best_cut(values: list[float]) -> int | None:
    """Where sorted *values* split into two groups of the least spread (Otsu)."""
    n = len(values)
    if n < 2:
        return None
    total = sum(values)
    best, best_score, left = None, -1.0, 0.0
    for i in range(1, n):
        left += values[i - 1]
        mean_a, mean_b = left / i, (total - left) / (n - i)
        score = i * (n - i) * (mean_b - mean_a) ** 2
        if score > best_score:
            best, best_score = i, score
    return best


def _without_towers(run: list[_Item], h_med: float) -> list[_Item]:
    """A line still too tall, less the strokes towering over the rest of it."""
    if _height(run) <= _TALL_REJECT * h_med:
        return run
    return [it for it in run if it.rect[3] <= _TOWER * h_med]


def _is_drawing(run: list[_Item], h_med: float) -> bool:
    """Strokes scattered up and down rather than lined up along one row.

    Not the run's height: a line with a fraction or an exponent in it is tall,
    but its letters still sit along one row, and that is what writing looks like.
    """
    cores = sorted(it.core for it in run if it.rect[3] >= _MARK_HEIGHT * h_med)
    if len(cores) < 4:
        return _height(run) > _TALL_REJECT * h_med
    low, high = cores[len(cores) // 10], cores[-1 - len(cores) // 10]
    return high - low > _DRAWING_SPREAD * h_med


def _height(run: list[_Item]) -> float:
    return max(it.rect[1] + it.rect[3] for it in run) - min(it.rect[1] for it in run)


def _line_from(run: list[_Item], h_med: float) -> InkLine:
    left = min(it.rect[0] for it in run)
    top = min(it.rect[1] for it in run)
    right = max(it.rect[0] + it.rect[2] for it in run)
    bottom = max(it.rect[1] + it.rect[3] for it in run)
    body = [it for it in run if it.rect[3] >= _MARK_HEIGHT * h_med] or run
    return InkLine(
        stroke_uids=tuple(it.stroke.uid for it in run),
        rect=(left, top, right - left, bottom - top),
        nominal_height=h_med,
        core_y=statistics.median(it.core for it in body),
        body_height=statistics.median(it.rect[3] for it in body),
    )


def _looks_like_writing(line: InkLine) -> bool:
    """Keep noise out of the index rather than asking the model about it."""
    _x, _y, w, h = line.rect
    if w <= 0 or h <= 0:
        return False
    if len(line.stroke_uids) < 2 and w < _LONE_ASPECT * h:
        return False  # a doodle; a one-stroke cursive word is far wider than tall
    return w >= 0.5 * line.nominal_height


# ── Drawing ──────────────────────────────────────────────────────────


def _draw_stroke(painter: QPainter, stroke: Stroke, width: float) -> None:
    points = stroke.points
    if len(points) == 1:
        point = points[0]
        painter.drawEllipse(QPointF(point.x, point.y), width / 2.0, width / 2.0)
        return
    qpts = [QPointF(p.x, p.y) for p in points]
    # Flat pressure: the recogniser saw scanned ink of even weight, and a light
    # tail thinned by pressure can vanish entirely once the line is scaled down.
    poly, _center = _stroke_paths(qpts, [1.0] * len(qpts), width, smooth=True)
    painter.drawPath(poly)
