"""A text box's words as a person reads them, with where in the html each came from.

Shared by the MCP server, which edits text a quoted run at a time, and the AI
Studio, which reads pages to a model. Qt-free: both run where there is no
scene, and the server runs with no Qt at all.
"""

from __future__ import annotations

import html as _html
import re
from typing import NamedTuple

# What Qt writes a paragraph, a heading and a list item as. Any tag that is not
# inline ends the block before it: a nested list is a whole <ul> *inside* the
# item above it, and the outer item's words stop where that starts. Words in
# none of these, as in a template's bare table cells, are a block of their own.
_BLOCK_TAGS = frozenset({"p", "h1", "h2", "h3", "h4", "h5", "h6", "li"})
_CELL_TAGS = frozenset({"td", "th"})
_VOID_TAGS = frozenset({"br", "img", "hr", "col", "wbr", "meta", "link", "input"})
_INLINE_TAGS = frozenset(
    "a abbr b big br cite code del em font i img ins kbd mark q s samp small span"
    " strike strong sub sup tt u var wbr".split()
)
_TAG_RE = re.compile(r"(?s)<(/?)([a-zA-Z][a-zA-Z0-9]*)[^>]*>")
_UNREAD_RE = re.compile(r"(?is)<!--.*?-->|<![^>]*>|<(style|script|title)\b.*?</\1\s*>")
_ENTITY_RE = re.compile(r"&(?:#\d+|#x[0-9a-fA-F]+|[a-zA-Z]+);")
_EQUATION_RE = re.compile(r"""(?i)\bsrc=["']eqn:([^"']+)["']""")


class Block(NamedTuple):
    """One paragraph, heading or list item, in the text and in the html.
    *tag* is "" for words that are in none of them."""

    start: int
    end: int
    html_start: int
    html_end: int
    tag: str


class Cell(NamedTuple):
    """What is between a table cell's tags, as a span of the html."""

    start: int
    end: int


class Table(NamedTuple):
    start: int
    end: int
    rows: list[list[Cell]]


class Flat(NamedTuple):
    """A box's words, and where in its html each character was written.

    The idiom is ``core.text_search.fold``'s: the text a person reads, plus the
    html span every character of it came from. That map is what lets an edit
    put new words where old ones were without going near an html parser —
    everything it does not touch stays spelled exactly as Qt spelled it.

    ``TextBox.plain_text`` cannot stand in for this. It is search text, and
    collapses every paragraph break into a space, so nothing read through it
    could say which paragraph a run of words was in.
    """

    text: str
    spans: list[tuple[int, int]]
    blocks: list[Block]


def _body_of(html: str) -> tuple[str, int]:
    """What holds a box's words, and where it starts.

    A box holds either a whole Qt document — head, stylesheet and all — or the
    bare fragment this module composes. Only a body's contents are text.
    """
    lower = html.lower()
    opening = lower.find("<body")
    start = html.find(">", opening) if opening != -1 else -1
    if start == -1:
        return html, 0
    end = lower.rfind("</body>")
    body = html[start + 1 : end] if end != -1 else html[start + 1 :]
    return body, start + 1


def _latex(model: dict | None) -> str:
    """An equation as $LaTeX$, or a marker where its model cannot be read: a
    gap would look like nothing had been written there."""
    from ..core.math_model import MathNode

    try:
        source = MathNode.from_dict(model).to_latex().strip() if model else ""
    except Exception:
        source = ""
    return f"${source}$" if source else "[equation]"


def _equation(tag: str, equations: dict[str, dict] | None) -> str:
    """What an <img> reads as: LaTeX if it is an equation, else nothing."""
    match = _EQUATION_RE.search(tag) if equations is not None else None
    return _latex(equations.get(match.group(1))) if match else ""


def flatten(html: str, equations: dict[str, dict] | None = None) -> Flat:
    """Read a box: its blocks as lines, each character keeping its html span.

    Given the box's *equations*, each is read as $LaTeX$, every character of
    it standing for the whole tag. Without them an equation reads as nothing.
    """
    body, offset = _body_of(html)
    chars: list[str] = []
    spans: list[tuple[int, int]] = []
    blocks: list[Block] = []
    started: tuple[str, int, int] | None = None  # tag, first character, html start
    edge = offset  # where the last tag that is not inline ended

    def emit(text: str, span: tuple[int, int]) -> None:
        nonlocal started
        if started is None:
            if not text.strip():
                return  # the whitespace between two blocks is not words
            open_block("", edge)
        chars.extend(text)
        spans.extend([span] * len(text))

    def open_block(tag: str, at: int) -> None:
        nonlocal started
        if blocks:
            # One break between blocks — as _paragraphs writes them.
            chars.append("\n")
            spans.append((blocks[-1].html_end, at))
        started = (tag, len(chars), at)

    def close(at: int) -> None:
        """End the open block, less the whitespace Qt wrote around its markup.

        The newline in front of a nested list sits *inside* the item holding
        it, and the <br /> that keeps an empty paragraph visible is the
        paragraph rather than a line in it. Both trim away here.
        """
        nonlocal started
        if started is None:
            return
        tag, first, html_start = started
        keep = first + len("".join(chars[first:]).rstrip())
        del chars[keep:], spans[keep:]
        blocks.append(Block(first, len(chars), html_start, at, tag))
        started = None

    def read_tag(tag: re.Match) -> None:
        nonlocal edge
        name, closing = tag.group(2).lower(), bool(tag.group(1))
        span = (offset + tag.start(), offset + tag.end())
        if name == "br":
            emit("\n", span)
        elif name == "img":
            emit(_equation(tag.group(), equations), span)
        elif name not in _INLINE_TAGS:
            own = closing and started is not None and started[0] == name
            close(span[1] if own else span[0])
            edge = span[1]
            if name in _BLOCK_TAGS and not closing:
                open_block(name, span[0])

    index = 0
    while index < len(body):
        char = body[index]
        if char == "<":
            markup = _UNREAD_RE.match(body, index) or _TAG_RE.match(body, index)
            if markup is not None and markup.re is _TAG_RE:
                read_tag(markup)
            index = markup.end() if markup is not None else index + 1
            continue
        entity = _ENTITY_RE.match(body, index) if char == "&" else None
        end = entity.end() if entity is not None else index + 1
        emit(_html.unescape(body[index:end]), (offset + index, offset + end))
        index = end
    close(offset + len(body))
    return Flat("".join(chars), spans, blocks)


def loose_tags(html: str) -> str:
    """The tags in a piece of html whose other half is outside it."""
    opened: list[re.Match] = []
    loose: list[re.Match] = []
    for tag in _TAG_RE.finditer(html):
        name = tag.group(2).lower()
        if name in _VOID_TAGS or tag.group().endswith("/>"):
            continue
        if not tag.group(1):
            opened.append(tag)
        elif opened and opened[-1].group(2).lower() == name:
            opened.pop()
        else:
            loose.append(tag)
    return "".join(tag.group() for tag in sorted(loose + opened, key=re.Match.start))


def tables(html: str) -> list[Table]:
    """The tables in a box, in the order they open, blank cells included."""
    body, offset = _body_of(html)
    found: list[Table] = []
    inside: list[int] = []  # the open tables, as indexes into found
    opened: list[int] = []  # where the open cells' contents start
    for tag in _TAG_RE.finditer(body):
        name, closing = tag.group(2).lower(), bool(tag.group(1))
        if name == "table" and not closing:
            inside.append(len(found))
            found.append(Table(offset + tag.start(), offset + len(body), []))
        elif not inside:
            continue
        elif name == "table":
            index = inside.pop()
            found[index] = found[index]._replace(end=offset + tag.end())
        elif name == "tr" and not closing:
            found[inside[-1]].rows.append([])
        elif name in _CELL_TAGS and not closing:
            opened.append(offset + tag.end())
        elif name in _CELL_TAGS and opened and found[inside[-1]].rows:
            found[inside[-1]].rows[-1].append(Cell(opened.pop(), offset + tag.start()))
    return found


def cell_text(flat: Flat, cell: Cell) -> str:
    """The words in one cell of the box *flat* was read from."""
    return "\n".join(
        flat.text[block.start : block.end]
        for block in flat.blocks
        if cell.start <= block.html_start and block.html_end <= cell.end
    ).strip()
