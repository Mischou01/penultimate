"""An answer on screen: Markdown, equations drawn by the app's own math engine,
and citations as numbered notes that lead back to where the notes say it.

A model cites as ``[p2: "the quoted words"]`` (or a bare ``[p2]``). Each
distinct source-and-quote becomes a superscript number in the text, and a
list under the answer says which item it was and what it said; clicking
either opens the page on that passage.

Qt's Markdown reader does the prose. Maths is lifted out first — Markdown
would eat the underscores and asterisks in it — and put back as images drawn
by core/math_layout, the renderer the canvas uses, so an equation in an answer
looks like one in the notes. LaTeX the parser cannot take stays as its source,
set in italics, rather than vanishing.
"""

from __future__ import annotations

import math
import re

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QImage,
    QPalette,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextFormat,
    QTextImageFormat,
)
from PySide6.QtWidgets import QFrame, QSizePolicy, QTextBrowser, QWidget

from ...core.math_layout import render_to_image
from ...core.math_model import from_latex

_FENCE = re.compile(r"(```.*?```)", re.DOTALL)
_MATH = re.compile(
    r"\$\$(?P<d1>.+?)\$\$"
    r"|\\\[(?P<d2>.+?)\\\]"
    r"|\\\((?P<i1>.+?)\\\)"
    r"|(?<![\\$\w])\$(?!\s)(?P<i2>[^$\n]+?)(?<!\s)\$(?!\d)",
    re.DOTALL,
)
# The space before a citation goes with it: a note number sits on the word.
_CITE = re.compile(
    r"[ \t]*\[(p\d+(?:\s*,\s*p\d+)*)"
    r"(?:\s*[:—–]\s*[\"“„«]([^\]\n]*?)[\"”“»]?)?\]"
)
_TOKEN = "QXMATH{}Q"
_TOKEN_RE = re.compile(r"QXMATH(\d+)Q")

_cache: dict[tuple, QImage | None] = {}


def _math_image(source: str, font: QFont, ink: QColor, dpr: float, display: bool) -> QImage | None:
    key = (source, font.pointSizeF(), font.pixelSize(), ink.rgba(), dpr, display)
    if key in _cache:
        return _cache[key]
    image = None
    try:
        tree = from_latex(source.strip())
        scaled = QFont(font)
        factor = dpr * (1.12 if display else 1.05)
        # A style sheet sizes the font in pixels, which leaves no point size.
        if font.pointSizeF() > 0:
            scaled.setPointSizeF(font.pointSizeF() * factor)
        else:
            scaled.setPixelSize(max(1, round(font.pixelSize() * factor)))
        image = render_to_image(tree, scaled, ink, padding=2.0 * dpr)
        image.setDevicePixelRatio(dpr)
    except Exception:
        image = None
    if len(_cache) > 400:
        _cache.clear()
    _cache[key] = image
    return image


def _prepare(text: str) -> tuple[str, list[tuple[str, bool]], list[tuple[str, str]]]:
    """Markdown with the maths swapped for tokens and citations for numbered
    links, the maths, and the notes those numbers stand for: (tag, quote)."""
    maths: list[tuple[str, bool]] = []
    notes: list[tuple[str, str]] = []

    def lift(match: re.Match) -> str:
        display = bool(match.group("d1") or match.group("d2"))
        source = next(g for g in match.group("d1", "d2", "i1", "i2") if g is not None)
        maths.append((source, display))
        token = _TOKEN.format(len(maths) - 1)
        return f"\n\n{token}\n\n" if display else token

    # Bracketed, so a note after an equation can't read as its exponent.
    def cite(match: re.Match) -> str:
        tags = [t.strip() for t in match.group(1).split(",")]
        # Maths was lifted out first; a quote shows it as its source.
        quote = _TOKEN_RE.sub(lambda m: f"${maths[int(m.group(1))][0]}$", (match.group(2) or "").strip())
        links = []
        for index, tag in enumerate(tags):
            # A quote belongs to the item named right before it.
            note = (tag, quote if index == len(tags) - 1 else "")
            if note not in notes:
                notes.append(note)
            number = notes.index(note) + 1
            links.append(f"[\\[{number}\\]](cite:{number})")
        return "".join(links)

    parts = _FENCE.split(text)
    for i in range(0, len(parts), 2):
        parts[i] = _CITE.sub(cite, _MATH.sub(lift, parts[i]))
    return "".join(parts), maths, notes


def render_markdown(
    doc: QTextDocument,
    text: str,
    *,
    ink: QColor,
    link: QColor | None = None,
    dpr: float = 1.0,
    labels: dict[str, str] | None = None,
) -> list[tuple[str, str]]:
    """Fill *doc*; returns the citation notes, numbered from 1."""
    prepared, maths, notes = _prepare(text)
    doc.setMarkdown(prepared, QTextDocument.MarkdownFeature.MarkdownDialectGitHub)
    if link is not None:
        _paint_links(doc, link)
    _render_maths(doc, maths, ink, dpr)
    if notes:
        _append_notes(doc, notes, labels or {}, ink, link or ink)
    return notes


def _append_notes(
    doc: QTextDocument, notes: list[tuple[str, str]], labels: dict[str, str], ink: QColor, link: QColor
) -> None:
    """The numbered sources under the answer, each a link to its passage."""
    cursor = QTextCursor(doc)
    cursor.movePosition(QTextCursor.MoveOperation.End)
    muted = QColor(ink)
    muted.setAlphaF(0.72)
    size = doc.defaultFont().pixelSize()
    for number, (tag, quote) in enumerate(notes, 1):
        block = QTextBlockFormat()
        block.setTopMargin(10 if number == 1 else 2)
        block.setLeftMargin(0)
        block.setIndent(0)
        cursor.insertBlock(block, QTextCharFormat())
        fmt = QTextCharFormat()
        fmt.setAnchor(True)
        fmt.setAnchorHref(f"cite:{number}")
        if size > 0:
            fmt.setProperty(QTextFormat.Property.FontPixelSize, max(9, size - 2))
        num = QTextCharFormat(fmt)
        num.setForeground(link)
        num.setFontWeight(QFont.Weight.DemiBold)
        cursor.insertText(f"[{number}]  ", num)
        name = QTextCharFormat(fmt)
        name.setForeground(ink)
        name.setFontWeight(QFont.Weight.DemiBold)
        cursor.insertText(labels.get(tag) or tag, name)
        if quote:
            said = QTextCharFormat(fmt)
            said.setForeground(muted)
            said.setFontItalic(True)
            cursor.insertText(f"  “{quote}”", said)


def _render_maths(doc: QTextDocument, maths: list[tuple[str, bool]], ink: QColor, dpr: float) -> None:
    if not maths:
        return
    font = doc.defaultFont()
    for index, (source, display) in enumerate(maths):
        token = _TOKEN.format(index)
        cursor = doc.find(token)
        if cursor.isNull():
            continue
        image = _math_image(source, font, ink, dpr, display)
        if image is None:
            fmt = QTextCharFormat(cursor.charFormat())
            fmt.setFontItalic(True)
            cursor.insertText(source.strip(), fmt)
        else:
            name = f"math:{index}:{hash((source, display, ink.rgba(), dpr))}"
            doc.addResource(QTextDocument.ResourceType.ImageResource, QUrl(name), image)
            fmt = QTextImageFormat()
            fmt.setName(name)
            fmt.setWidth(image.width() / dpr)
            fmt.setHeight(image.height() / dpr)
            fmt.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignMiddle)
            cursor.insertImage(fmt)
        if display:
            block = cursor.blockFormat()
            block.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            cursor.setBlockFormat(block)


def _paint_links(doc: QTextDocument, link: QColor) -> None:
    """Qt's Markdown reader colours links from the app palette; use the accent."""
    block = doc.begin()
    while block.isValid():
        it = block.begin()
        while not it.atEnd():
            fragment = it.fragment()
            if fragment.isValid() and fragment.charFormat().isAnchor():
                cursor = QTextCursor(doc)
                cursor.setPosition(fragment.position())
                cursor.setPosition(fragment.position() + fragment.length(), QTextCursor.MoveMode.KeepAnchor)
                fmt = QTextCharFormat()
                fmt.setForeground(link)
                fmt.setFontUnderline(False)
                fmt.setFontWeight(QFont.Weight.DemiBold)
                if fragment.charFormat().anchorHref().startswith("cite:"):
                    fmt.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignSuperScript)
                cursor.mergeCharFormat(fmt)
            it += 1
        block = block.next()


class AnswerView(QTextBrowser):
    """Read-only Markdown that is exactly as tall as what it holds."""

    cite_clicked = Signal(str, str)  # tag, quote

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("studioAnswer")
        self.setOpenLinks(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.viewport().setAutoFillBackground(False)
        self.document().setDocumentMargin(2)
        self.anchorClicked.connect(self._on_anchor)
        self._text = ""
        self._ink = QColor("#3d3929")
        self._link = QColor("#c96442")
        self._labels: dict[str, str] = {}
        self._notes: list[tuple[str, str]] = []
        self.viewport().setMouseTracking(True)

    def set_labels(self, labels: dict[str, str]) -> None:
        """What each tag is called, for the list of sources: {"p1": "Lecture 3 · p.4"}."""
        self._labels = dict(labels)

    def set_ink(self, ink: QColor, link: QColor) -> None:
        self._ink = QColor(ink)
        self._link = QColor(link)
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Text, ink)
        palette.setColor(QPalette.ColorRole.Link, link)
        palette.setColor(QPalette.ColorRole.LinkVisited, link)
        self.setPalette(palette)
        if self._text:
            self.set_markdown(self._text)

    def set_markdown(self, text: str) -> None:
        self._text = text
        self._notes = render_markdown(
            self.document(),
            text,
            ink=self._ink,
            link=self._link,
            dpr=self.devicePixelRatioF(),
            labels=self._labels,
        )
        self._fit()

    def markdown(self) -> str:
        return self._text

    def _fit(self) -> None:
        self.document().setTextWidth(max(10, self.viewport().width()))
        height = math.ceil(self.document().size().height()) + 2
        if self.height() != height:
            self.setFixedHeight(height)

    def resizeEvent(self, e) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(e)
        self._fit()

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt override)
        return QSize(200, self.height())

    def wheelEvent(self, e) -> None:  # noqa: N802 (Qt override)
        e.ignore()  # the transcript scrolls, not the answer inside it

    def _note(self, href: str) -> tuple[str, str] | None:
        number = href.removeprefix("cite:")
        if not href.startswith("cite:") or not number.isdigit():
            return None
        index = int(number) - 1
        return self._notes[index] if 0 <= index < len(self._notes) else None

    def mouseMoveEvent(self, e) -> None:  # noqa: N802 (Qt override)
        super().mouseMoveEvent(e)
        # The app's tooltips read the widget's own tip, so a number says what
        # it cites by setting it as the pointer passes over.
        note = self._note(self.anchorAt(e.position().toPoint()))
        tip = ""
        if note is not None:
            tag, quote = note
            tip = (self._labels.get(tag) or tag) + (f"\n“{quote}”" if quote else "")
        if self.viewport().toolTip() != tip:
            self.viewport().setToolTip(tip)

    def _on_anchor(self, url: QUrl) -> None:
        if url.scheme() == "cite":
            note = self._note(url.toString())
            if note is not None:
                self.cite_clicked.emit(*note)
        elif url.scheme() in ("http", "https", "mailto"):
            QDesktopServices.openUrl(url)


def plain_math(text: str) -> str:
    """The answer with citations stripped, for the clipboard."""
    return _CITE.sub("", text).replace("  ", " ")



