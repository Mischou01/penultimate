"""What a text box draws over its words: checkboxes, a checklist's progress,
the rule beside a quote and the guides of a nested list.

All of it is drawing only. The document keeps its ``☐``/``☑`` glyphs and its
indents, so the file, the phone (which lays text out exactly as Qt does) and
every reader of the text stay as they were; the glyph itself is drawn
transparent by the box's highlighter (``spell_checker``) and a box is painted
in its place.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QPainter,
    QPainterPath,
    QPen,
    QTextBlock,
    QTextCursor,
    QTextDocument,
)

from ..io.templates import FILL_IN
from .accent import accent
from .text_links import Link, links_in

OPEN, DONE = "☐", "☑"
CHECK_GLYPHS = (OPEN, DONE)

# Done items fade but stay readable (≈3.5:1 on either paper).
DONE_INK = {False: QColor("#8a8678"), True: QColor("#8f8b80")}
_BOX_EDGE = {False: QColor("#94907f"), True: QColor("#8f8b80")}
_TRACK = {False: QColor("#ebe6da"), True: QColor("#3d3c37")}
_MUTED = {False: QColor("#716f66"), True: QColor("#a9a59a")}
_GUIDE = {False: QColor("#e2dccd"), True: QColor("#45443e")}
_TAG_FILL = {False: QColor(169, 119, 42, 34), True: QColor(214, 164, 68, 36)}
_LONE_LINK_ROOM = 30.0
_QUOTE_RULE = {False: QColor("#d9d3c4"), True: QColor("#55534b")}

# The progress bar on the line above a checklist, in ems of that line.
_BAR_EM = 3.6
_BAR_GAP_EM = 0.75
# From a checklist line's start to its words: the box and a gap.
CHECK_ROOM_EM = 1.2
# What a page link's brackets are widened or narrowed to: the chip's icon, and
# the space after its title.
CHIP_LEAD_EM = 0.95
CHIP_TAIL_EM = 0.3
_CHIP_OUT_EM = 0.08  # how far a chip reaches past its text
_TAG_CHIP = re.compile(r"(?<![\w/#&])#\w+")


def muted_ink(dark: bool) -> QColor:
    return DONE_INK[dark]


def check_state(block: QTextBlock) -> str | None:
    """``OPEN``/``DONE`` for a checklist line, else None."""
    if not block.isValid():
        return None
    # One character, not the whole line: it runs over every block painted.
    first = block.document().characterAt(block.position())
    return first if first in CHECK_GLYPHS else None


def words_at(doc: QTextDocument, block: QTextBlock) -> int:
    """Where in a checklist line its words start: the space after the glyph is
    often deleted, or was never typed."""
    return 2 if doc.characterAt(block.position() + 1) in (" ", "\u00a0") else 1


@dataclass
class _Check:
    rect: QRectF
    done: bool


@dataclass
class _Progress:
    done: int
    total: int
    bar: QRectF
    label_at: QPointF
    font: QFont
    reach: float = 0.0  # the width the document needs for it

    @property
    def rect(self) -> QRectF:
        label = QFontMetricsF(self.font).horizontalAdvance(self.label) + 2.0
        return QRectF(
            self.bar.left() - 1.0,
            self.bar.center().y() - self.font.pixelSize(),
            self.label_at.x() + label - self.bar.left() + 2.0,
            self.font.pixelSize() * 2.0,
        )

    @property
    def label(self) -> str:
        return f"{self.done}/{self.total}"


@dataclass
class Decor:
    checks: list[_Check] = field(default_factory=list)
    progress: list[_Progress] = field(default_factory=list)
    quotes: list[QRectF] = field(default_factory=list)
    guides: list[QRectF] = field(default_factory=list)

    def rects(self) -> list[QRectF]:
        """Everything this decor paints, for repainting it when it changes."""
        return (
            [c.rect.adjusted(-1, -1, 1, 1) for c in self.checks]
            + [p.rect for p in self.progress]
            + [q.adjusted(-1, 0, 1, 0) for q in self.quotes + self.guides]
        )

    def signature(self) -> tuple:
        return (
            tuple((c.rect.getRect(), c.done) for c in self.checks),
            tuple((p.rect.getRect(), p.done, p.total) for p in self.progress),
            tuple(q.getRect() for q in self.quotes + self.guides),
        )


def font_at(doc: QTextDocument, position: int) -> QFont:
    cursor = QTextCursor(doc)
    cursor.setPosition(max(0, min(position, doc.characterCount() - 1)))
    return cursor.charFormat().font().resolve(doc.defaultFont())


def _metrics(doc: QTextDocument, font: QFont) -> QFontMetricsF:
    device = doc.documentLayout().paintDevice()
    return QFontMetricsF(font, device) if device is not None else QFontMetricsF(font)


def _check_rect(doc: QTextDocument, block: QTextBlock) -> QRectF | None:
    layout = block.layout()
    if layout is None or layout.lineCount() == 0:
        return None
    line = layout.lineAt(0)
    origin = doc.documentLayout().blockBoundingRect(block).topLeft()
    # Sized from the words after the glyph, so a box matches its own text.
    fm = _metrics(doc, font_at(doc, block.position() + min(2, max(1, block.length() - 1))))
    em = fm.height() / 1.2
    side = max(7.0, round(fm.capHeight() + fm.xHeight() * 0.45))
    # The glyph is narrower than the box: it ends a gap short of the words and
    # may reach into the document margin, but never past the box's edge.
    words = origin.x() + line.cursorToX(words_at(doc, block))[0]
    right = words - em * 0.34
    left = max(origin.x() - doc.documentMargin() + 1.0, right - side)
    side = right - left
    baseline = origin.y() + line.y() + line.ascent()
    middle = baseline - fm.capHeight() / 2.0
    return QRectF(left, middle - side / 2.0, side, side)


def _heading_above(block: QTextBlock) -> QTextBlock | None:
    """The line a checklist is titled by: plain, non-empty, right above it."""
    above = block.previous()
    if not above.isValid() or not above.text().strip():
        return None
    if check_state(above) or above.textList() is not None:
        return None
    cursor = QTextCursor(above)
    if cursor.currentTable() is not None:
        return None
    return above


def _progress_for(
    doc: QTextDocument, run: list[QTextBlock], dark: bool, room: float | None = None
) -> _Progress | None:
    """The bar and count after the title over *run*, if the line has room
    (*room* overrides the document's width)."""
    heading = _heading_above(run[0])
    if heading is None:
        return None
    layout = heading.layout()
    if layout is None or layout.lineCount() == 0:
        return None
    done = sum(1 for b in run if check_state(b) == DONE)
    total = len(run)
    line = layout.lineAt(layout.lineCount() - 1)
    origin = doc.documentLayout().blockBoundingRect(heading).topLeft()
    end = origin.x() + line.x() + line.naturalTextWidth()
    body = font_at(doc, run[0].position() + min(2, max(1, run[0].length() - 1)))
    fm = _metrics(doc, body)
    em = fm.height() / 1.2
    label_font = QFont(body)
    label_font.setPixelSize(max(8, round(em * 0.78)))
    label_fm = _metrics(doc, label_font)
    bar_w = round(em * _BAR_EM)
    bar_h = max(3.0, round(em * 0.24))
    gap = em * _BAR_GAP_EM
    label_w = label_fm.horizontalAdvance(f"{total}/{total}")
    reach = end + gap + bar_w + em * 0.5 + label_w + doc.documentMargin()
    if room is None:
        room = doc.textWidth() if doc.textWidth() > 0 else doc.idealWidth()
    if reach > room:
        return None
    baseline = origin.y() + line.y() + line.ascent()
    axis = baseline - fm.xHeight() / 2.0
    bar = QRectF(end + gap, axis - bar_h / 2.0, bar_w, bar_h)
    label_at = QPointF(bar.right() + em * 0.45, baseline)
    return _Progress(done, total, bar, label_at, label_font, reach)


def progress_reach(doc: QTextDocument) -> float:
    """How wide the document must be for every checklist's bar to fit, for a
    box that sizes itself to its text. 0 with no checklist under a title."""
    reach = 0.0
    run: list[QTextBlock] = []
    block = doc.begin()
    while True:
        if block.isValid() and check_state(block) is not None:
            run.append(block)
        else:
            if len(run) >= 2:
                progress = _progress_for(doc, run, False, room=float("inf"))
                if progress is not None:
                    reach = max(reach, progress.reach)
            run = []
            if not block.isValid():
                return reach
        block = block.next()


def _context_start(doc: QTextDocument, y: float) -> QTextBlock:
    """The first block to look at for what is drawn from *y* down: back from
    the block there to the start of its checklist or list, and its title."""
    position = doc.documentLayout().hitTest(QPointF(0.0, y), Qt.HitTestAccuracy.FuzzyHit)
    block = doc.findBlock(max(0, position))
    if not block.isValid():
        return doc.begin()
    while block.previous().isValid() and (
        check_state(block.previous()) or block.previous().textList() is not None
        or block.previous().blockFormat().leftMargin() > 0
    ):
        block = block.previous()
    return block.previous() if block.previous().isValid() else block


def build(doc: QTextDocument, dark: bool, within: QRectF | None = None) -> Decor:
    """Where the checkboxes, progress bars, guides and quote rules go — those
    that reach into *within*, when given: a paint draws only what it shows,
    which keeps a keystroke in a long note from measuring the whole of it."""
    decor = Decor()
    run: list[QTextBlock] = []
    quote: QRectF | None = None
    list_first: QTextBlock | None = None
    layout = doc.documentLayout()
    block = doc.begin() if within is None else _context_start(doc, within.top())

    def shows(top: float, bottom: float) -> bool:
        return within is None or (bottom >= within.top() - 1 and top <= within.bottom() + 1)

    def close_run() -> None:
        if len(run) >= 2:
            heading = run[0].previous()
            box = layout.blockBoundingRect(heading) if heading.isValid() else None
            if box is not None and shows(box.top(), box.bottom()):
                progress = _progress_for(doc, run, dark)
                if progress is not None:
                    decor.progress.append(progress)
        run.clear()

    while block.isValid():
        box = layout.blockBoundingRect(block)
        if within is not None and box.top() > within.bottom() + 1 and not run and list_first is None:
            break
        visible = shows(box.top(), box.bottom())
        state = check_state(block)
        if state is not None:
            if visible:
                rect = _check_rect(doc, block)
                if rect is not None:
                    decor.checks.append(_Check(rect, state == DONE))
            run.append(block)
        else:
            close_run()
        fmt = block.blockFormat()
        if fmt.leftMargin() > 0 and block.textList() is None and block.length() > 1:
            x = box.left() + fmt.leftMargin() * 0.45
            if quote is not None and abs(quote.bottom() - box.top()) < 1.0:
                quote.setBottom(box.bottom())
            else:
                quote = QRectF(x, box.top(), 0.0, box.height())
                decor.quotes.append(quote)
        else:
            quote = None
        if block.textList() is not None:
            if list_first is None:
                list_first = block
            if not block.next().isValid() or block.next().textList() is None:
                top = layout.blockBoundingRect(list_first).top()
                if shows(top, box.bottom()):
                    decor.guides.extend(_guides(doc, list_first, block))
                list_first = None
        block = block.next()
    close_run()
    for rule in decor.quotes:
        rule.adjust(0, 2, 0, -2)
    return decor


def _runs(doc: QTextDocument, block: QTextBlock, start: int, end: int) -> list[QRectF]:
    """Where the characters from *start* to *end* of a block are, line by line."""
    layout = block.layout()
    origin = doc.documentLayout().blockBoundingRect(block).topLeft()
    fm = _metrics(doc, font_at(doc, block.position() + min(end, start + 3)))
    found: list[QRectF] = []
    for index in range(layout.lineCount() if layout is not None else 0):
        line = layout.lineAt(index)
        first, last = line.textStart(), line.textStart() + line.textLength()
        if last <= start or first >= end:
            continue
        left = line.cursorToX(max(start, first))[0]
        right = line.cursorToX(min(end, last))[0]
        baseline = origin.y() + line.y() + line.ascent()
        found.append(
            QRectF(
                origin.x() + left, baseline - fm.ascent(), right - left,
                fm.ascent() + fm.descent(),
            )
        )
    return found


def _blocks_within(doc: QTextDocument, within: QRectF | None) -> Iterator[QTextBlock]:
    layout = doc.documentLayout()
    block = doc.begin()
    if within is not None:
        at = layout.hitTest(QPointF(0.0, within.top()), Qt.HitTestAccuracy.FuzzyHit)
        block = doc.findBlock(max(0, at))
        if block.previous().isValid():
            block = block.previous()
    while block.isValid():
        if within is not None and layout.blockBoundingRect(block).top() > within.bottom() + 1:
            return
        yield block
        block = block.next()


def link_rects(doc: QTextDocument, link: Link) -> list[QRectF]:
    """The chip of *link*: one rect, or one a line where it wraps."""
    block = doc.findBlock(link.start)
    base = block.position()
    rects = _runs(doc, block, link.start - base, link.end - base)
    return [r.adjusted(-r.height() * _CHIP_OUT_EM, 0, r.height() * _CHIP_OUT_EM, 0) for r in rects]


def paint_chips(
    painter: QPainter,
    doc: QTextDocument,
    dark: bool,
    exposed: QRectF | None,
    hovered_at: int = -1,
) -> None:
    """The chips page links and tags sit on. Painted before the words."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    for block in _blocks_within(doc, exposed):
        text = block.text()
        links = links_in(block)
        for link in links:
            fill = QColor(accent("border"))
            fill.setAlpha((74 if link.start == hovered_at else 46) if dark else
                          (58 if link.start == hovered_at else 34))
            for index, rect in enumerate(link_rects(doc, link)):
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(fill)
                radius = rect.height() * 0.28
                painter.drawRoundedRect(rect, radius, radius)
                if index == 0:
                    _paint_page_icon(painter, rect)
        base = block.position()
        if "{{" in text:
            painter.setPen(Qt.PenStyle.NoPen)
            fill = QColor(accent("border"))
            fill.setAlpha(46 if dark else 34)
            painter.setBrush(fill)
            for match in FILL_IN.finditer(text):
                for rect in _runs(doc, block, match.start(), match.end()):
                    painter.drawRoundedRect(rect, rect.height() * 0.28, rect.height() * 0.28)
        if "#" not in text:
            continue
        for match in _TAG_CHIP.finditer(text):
            if any(link.start - base <= match.start() < link.end - base for link in links):
                continue
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_TAG_FILL[dark])
            for rect in _runs(doc, block, match.start(), match.end()):
                grown = rect.adjusted(-3.0, 0, 3.0, 0)
                painter.drawRoundedRect(grown, rect.height() * 0.28, rect.height() * 0.28)
    painter.restore()


def _paint_page_icon(painter: QPainter, chip: QRectF) -> None:
    """A sheet with a folded corner, at the start of *chip*."""
    em = chip.height() / 1.2
    height = em * 0.6
    width = height * 0.78
    left = chip.left() + em * 0.3
    top = chip.center().y() - height / 2.0
    fold = width * 0.42
    path = QPainterPath(QPointF(left, top))
    path.lineTo(left + width - fold, top)
    path.lineTo(left + width, top + fold)
    path.lineTo(left + width, top + height)
    path.lineTo(left, top + height)
    path.closeSubpath()
    path.moveTo(left + width - fold, top)
    path.lineTo(left + width - fold, top + fold)
    path.lineTo(left + width, top + fold)
    pen = QPen(QColor(accent("border")), max(0.9, em * 0.07))
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)


def lone_link_reach(doc: QTextDocument) -> float:
    """The width a box needs so that a link alone on its line leaves room beside
    it: the place to click to select or edit the box."""
    reach = 0.0
    block = doc.begin()
    while block.isValid():
        links = links_in(block)
        if links and links[0].start == block.position():
            if not block.text()[links[-1].end - block.position():].strip():
                right = max((r.right() for r in link_rects(doc, links[-1])), default=0.0)
                reach = max(reach, right + _LONE_LINK_ROOM)
        block = block.next()
    return reach


def title_of(block: QTextBlock) -> QTextBlock | None:
    """The title line whose progress bar counts *block*'s checklist."""
    if not block.isValid() or not check_state(block):
        return None
    while check_state(block.previous()):
        block = block.previous()
    return _heading_above(block)


def tick_path(rect: QRectF) -> QPainterPath:
    """A tick filling *rect*, a square: the checklist's and every tick box's."""
    s = rect.width()
    path = QPainterPath(QPointF(rect.left() + s * 0.24, rect.top() + s * 0.53))
    path.lineTo(rect.left() + s * 0.43, rect.top() + s * 0.71)
    path.lineTo(rect.left() + s * 0.77, rect.top() + s * 0.32)
    return path


def paint(painter: QPainter, decor: Decor, dark: bool, exposed: QRectF | None) -> None:
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    fill = QColor(accent("border"))
    for rule in decor.quotes:
        if exposed is not None and not rule.adjusted(-2, 0, 2, 0).intersects(exposed):
            continue
        pen = QPen(_QUOTE_RULE[dark], 2.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(rule.topLeft(), rule.bottomLeft())
    painter.setPen(QPen(_GUIDE[dark], 1.0))
    for guide in decor.guides:
        if exposed is None or guide.adjusted(-1, 0, 1, 0).intersects(exposed):
            painter.drawLine(guide.topLeft(), guide.bottomLeft())
    for check in decor.checks:
        rect = check.rect
        if exposed is not None and not rect.intersects(exposed):
            continue
        radius = rect.width() * 0.26
        if check.done:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            painter.drawRoundedRect(rect, radius, radius)
            pen = QPen(QColor("#fffaf6"), max(1.2, rect.width() * 0.12))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(tick_path(rect))
        else:
            width = max(1.0, rect.width() * 0.095)
            painter.setPen(QPen(_BOX_EDGE[dark], width))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            inset = width / 2.0
            painter.drawRoundedRect(rect.adjusted(inset, inset, -inset, -inset), radius, radius)
    for progress in decor.progress:
        if exposed is not None and not progress.rect.intersects(exposed):
            continue
        bar = progress.bar
        r = bar.height() / 2.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_TRACK[dark])
        painter.drawRoundedRect(bar, r, r)
        if progress.done:
            filled = QRectF(bar)
            filled.setWidth(max(bar.height(), bar.width() * progress.done / progress.total))
            painter.setBrush(fill)
            painter.drawRoundedRect(filled, r, r)
        painter.setPen(_MUTED[dark])
        painter.setFont(progress.font)
        painter.drawText(progress.label_at, progress.label)
    painter.restore()


def _guides(doc: QTextDocument, first: QTextBlock, last: QTextBlock) -> list[QRectF]:
    """Hairlines down a nested list: one under each parent's marker, the
    length of its children. Zero-width rects, x being the line."""
    layout = doc.documentLayout()
    indent = doc.indentWidth()
    left = layout.blockBoundingRect(first).left()
    # Qt sets a bullet a space left of its text, a third of a line wide.
    fm = _metrics(doc, font_at(doc, first.position() + 1))
    back = fm.horizontalAdvance(" ") + fm.lineSpacing() / 6.0
    open_spans: dict[int, tuple[float, float]] = {}
    spans: list[tuple[int, float, float]] = []
    walker = first
    while True:
        depth = walker.textList().format().indent()
        box = layout.blockBoundingRect(walker)
        for level in list(open_spans):
            if level >= depth:
                spans.append((level, *open_spans.pop(level)))
        for level in range(1, depth):
            top, _ = open_spans.get(level, (box.top(), box.bottom()))
            open_spans[level] = (top, box.bottom())
        if walker == last:
            break
        walker = walker.next()
    spans.extend((level, top, bottom) for level, (top, bottom) in open_spans.items())
    return [
        QRectF(round(left + level * indent - back) + 0.5, top + 3.0, 0.0, bottom - top - 6.0)
        for level, top, bottom in spans
    ]
