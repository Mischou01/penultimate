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
#: A run taller than this is a drawing, not writing.
_TALL_REJECT = 3.0
#: A lone stroke narrower than this is a doodle. Cursive words are often one
#: continuous stroke, so stroke *count* may not be the test — width is.
_LONE_ASPECT = 1.5

#: Padding around a line before it is drawn, as a fraction of its height.
_PAD = 0.25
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
    items = [(s, s.bounding_rect()) for s in strokes if is_writing_candidate(s)]
    if not items:
        return []

    heights = [rect[3] for _s, rect in items if rect[3] > 0.0]
    h_med = statistics.median(heights) if heights else 0.0
    if h_med <= 0.0:
        return []

    body = [it for it in items if it[1][3] >= _MARK_HEIGHT * h_med]
    marks = [it for it in items if it[1][3] < _MARK_HEIGHT * h_med]
    if not body:
        # A page of dots is not a page of writing.
        return []

    bands = _band(body, h_med)
    _attach_marks(bands, marks, h_med)

    lines: list[InkLine] = []
    for band in bands:
        lines.extend(_split_band(band, h_med))
    return [line for line in lines if _looks_like_writing(line)]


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


def _centre_y(rect: tuple[float, float, float, float]) -> float:
    return rect[1] + rect[3] / 2.0


class _Band:
    """A row of strokes being accumulated, and the centre it is tracking."""

    __slots__ = ("items", "_sum_cy")

    def __init__(self, item) -> None:
        self.items = [item]
        self._sum_cy = _centre_y(item[1])

    @property
    def centre_y(self) -> float:
        return self._sum_cy / len(self.items)

    def add(self, item) -> None:
        self.items.append(item)
        self._sum_cy += _centre_y(item[1])


def _band(body: list, h_med: float) -> list[_Band]:
    """Sweep top to bottom, opening a new row where the writing steps down.

    A band tracks the *mean* centre of what it holds rather than its outer
    span: a single long descender would otherwise stretch the span until the
    next line down fell inside it and the two merged.
    """
    bands: list[_Band] = []
    for item in sorted(body, key=lambda it: _centre_y(it[1])):
        rect = item[1]
        current = bands[-1] if bands else None
        if current is not None and _joins(current, rect, h_med):
            current.add(item)
        else:
            bands.append(_Band(item))
    return bands


def _joins(band: _Band, rect: tuple[float, float, float, float], h_med: float) -> bool:
    """Whether a stroke belongs to the band being built."""
    if abs(_centre_y(rect) - band.centre_y) <= _BAND_TOLERANCE * h_med:
        return True
    # A capital, a bracket or an integral sign is taller than its neighbours and
    # its centre drifts, so give anything that genuinely straddles the row a
    # second chance on overlap.
    top = min(r[1] for _s, r in band.items)
    bottom = max(r[1] + r[3] for _s, r in band.items)
    overlap = min(bottom, rect[1] + rect[3]) - max(top, rect[1])
    return rect[3] > 0 and overlap >= 0.5 * rect[3]


def _attach_marks(bands: list[_Band], marks: list, h_med: float) -> None:
    """Give every dot and bar to the line it belongs to, or throw it away."""
    if not bands:
        return
    for item in marks:
        cy = _centre_y(item[1])
        nearest = min(bands, key=lambda b: abs(cy - b.centre_y))
        if abs(cy - nearest.centre_y) <= _MARK_REACH * h_med:
            nearest.items.append(item)


# ── Splitting and rejecting ──────────────────────────────────────────


def _split_band(band: _Band, h_med: float) -> list[InkLine]:
    """Cut a row wherever the pen jumped far enough to have left the sentence."""
    ordered = sorted(band.items, key=lambda it: it[1][0])
    runs: list[list] = []
    cursor = None
    for item in ordered:
        rect = item[1]
        if cursor is None or rect[0] - cursor > _GAP_SPLIT * h_med:
            runs.append([item])
        else:
            runs[-1].append(item)
        cursor = max(cursor if cursor is not None else rect[0], rect[0] + rect[2])
    return [_line_from(run, h_med) for run in runs]


def _line_from(run: list, h_med: float) -> InkLine:
    left = min(r[0] for _s, r in run)
    top = min(r[1] for _s, r in run)
    right = max(r[0] + r[2] for _s, r in run)
    bottom = max(r[1] + r[3] for _s, r in run)
    return InkLine(
        stroke_uids=tuple(s.uid for s, _r in run),
        rect=(left, top, right - left, bottom - top),
        nominal_height=h_med,
    )


def _looks_like_writing(line: InkLine) -> bool:
    """Keep noise out of the index rather than asking the model about it."""
    _x, _y, w, h = line.rect
    if w <= 0 or h <= 0:
        return False
    if h > _TALL_REJECT * line.nominal_height:
        return False  # a diagram, or two lines that should not have merged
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
