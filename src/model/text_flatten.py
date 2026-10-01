"""A text box's words as a person reads them, with where in the html each came from.

Shared by the MCP server, which edits text a quoted run at a time, and the AI
Studio, which reads pages to a model. Qt-free: both run where there is no
scene, and the server runs with no Qt at all.
"""

from __future__ import annotations

import html as _html
import re
from typing import NamedTuple

# What Qt writes a paragraph, a heading and a list item as — text lives inside
# one of these and nowhere else, so they are what a box is read, and edited,
# through. A nested list is a whole <ul> *inside* the item above it, which is
# why an open tag ends the block before it as surely as a close tag does: the
# outer item's words stop where its nested list starts.
_BLOCK_TAGS = frozenset({"p", "h1", "h2", "h3", "h4", "h5", "h6", "li"})
_NEST_TAGS = frozenset({"ul", "ol", "table"})
_TAG_RE = re.compile(r"(?s)<(/?)([a-zA-Z][a-zA-Z0-9]*)[^>]*>")
_ENTITY_RE = re.compile(r"&(?:#\d+|#x[0-9a-fA-F]+|[a-zA-Z]+);")
class Block(NamedTuple):
    """One paragraph, heading or list item, in the text and in the html."""

    start: int
    end: int
    html_start: int
    html_end: int
    tag: str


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


def flatten(html: str) -> Flat:
    """Read a box: its blocks as lines, each character keeping its html span."""
    body, offset = _body_of(html)
    chars: list[str] = []
    spans: list[tuple[int, int]] = []
    blocks: list[Block] = []
    started: tuple[str, int, int] | None = None  # tag, first character, html start

    def emit(text: str, span: tuple[int, int]) -> None:
        chars.extend(text)
        spans.extend([span] * len(text))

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
        while len(chars) > first and chars[-1].isspace():
            chars.pop()
            spans.pop()
        blocks.append(Block(first, len(chars), html_start, at, tag))
        started = None

    index = 0
    while index < len(body):
        char = body[index]
        if char == "<":
            tag = _TAG_RE.match(body, index)
            if tag is None:
                index += 1
                continue
            name, closing = tag.group(2).lower(), bool(tag.group(1))
            if name in _BLOCK_TAGS or (name in _NEST_TAGS and not closing):
                close(offset + (tag.end() if closing else tag.start()))
                if name in _BLOCK_TAGS and not closing:
                    if blocks:
                        # One break between blocks — as _paragraphs writes them.
                        emit("\n", (offset + blocks[-1].html_end, offset + tag.start()))
                    started = (name, len(chars), offset + tag.start())
            elif name == "br" and started is not None:
                emit("\n", (offset + tag.start(), offset + tag.end()))
            index = tag.end()
            continue
        if started is None:
            index += 1  # the whitespace between two blocks is not words
            continue
        entity = _ENTITY_RE.match(body, index) if char == "&" else None
        if entity is not None:
            emit(_html.unescape(entity.group()), (offset + index, offset + entity.end()))
            index = entity.end()
            continue
        emit(char, (offset + index, offset + index + 1))
        index += 1
    close(offset + len(body))
    return Flat("".join(chars), spans, blocks)
