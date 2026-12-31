"""Page links in a text box while it is open: finding them, keeping the caret
out of them, writing them, and the ``@`` that asks for one.

What a link is in the file is :mod:`..model.page_links`; how it is drawn is
:mod:`text_decor` and the box's highlighter.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, NamedTuple

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import (
    QTextBlock,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextFormat,
)

from ..model.page_links import SCHEME

if TYPE_CHECKING:
    from .text_box_item import TextBoxItem

# "@" where a word could start, or the "[[" links used to need, and what has
# been typed since.
_ASKED = re.compile(r"(?:(?<![\w@.])@(?=\S|$)|\[\[)([^\[\]@]{0,40})$")
_CLOSED = re.compile(r"\[\[([^\[\]]+)\]\]$")
_LOOK = (
    QTextFormat.Property.ForegroundBrush,
    QTextFormat.Property.FontUnderline,
    QTextFormat.Property.TextUnderlineStyle,
)
_ANCHOR = (
    QTextFormat.Property.IsAnchor,
    QTextFormat.Property.AnchorHref,
    QTextFormat.Property.AnchorName,
)


class Link(NamedTuple):
    start: int  # in the document, brackets included
    end: int
    uid: str


def _uid_of(fmt: QTextCharFormat) -> str:
    href = fmt.anchorHref() if fmt.isAnchor() else ""
    return href[len(SCHEME):] if href.startswith(SCHEME) else ""


def links_in(block: QTextBlock) -> list[Link]:
    text = block.text()
    if "[[" not in text:
        return []
    base = block.position()
    runs: list[Link] = []
    fragments = block.begin()
    while not fragments.atEnd():
        fragment = fragments.fragment()
        fragments += 1
        uid = _uid_of(fragment.charFormat())
        if not uid:
            continue
        start, end = fragment.position(), fragment.position() + fragment.length()
        # Half a link in bold is two fragments.
        if runs and runs[-1].end == start and runs[-1].uid == uid:
            start = runs.pop().start
        runs.append(Link(start, end, uid))
    return [
        run
        for run in runs
        if text.startswith("[[", run.start - base) and text.endswith("]]", 0, run.end - base)
    ]


def link_at(doc: QTextDocument, position: int) -> Link | None:
    """The link the character at *position* belongs to."""
    if position < 0:
        return None
    for link in links_in(doc.findBlock(position)):
        if link.start <= position < link.end:
            return link
    return None


def link_under(item: TextBoxItem, point: QPointF) -> Link | None:
    """The link drawn at *point*, in the item's coordinates."""
    doc = item.document()
    hit = doc.documentLayout().hitTest(point, Qt.HitTestAccuracy.ExactHit)
    return link_at(doc, hit)


def forget_imported_look(doc: QTextDocument) -> None:
    """Qt's html reader makes every anchor blue and underlined, and would then
    save that as the note's own formatting."""
    cursor = QTextCursor(doc)
    block = doc.begin()
    while block.isValid():
        for link in links_in(block):
            at = link.start
            while at < link.end:
                cursor.setPosition(at + 1)
                fmt = cursor.charFormat()
                until = at + 1
                while until < link.end:
                    cursor.setPosition(until + 1)
                    if cursor.charFormat() != fmt:
                        break
                    until += 1
                for prop in _LOOK:
                    fmt.clearProperty(prop)
                cursor.setPosition(at)
                cursor.setPosition(until, QTextCursor.MoveMode.KeepAnchor)
                cursor.setCharFormat(fmt)
                at = until
        block = block.next()


def _outside(fmt: QTextCharFormat) -> QTextCharFormat:
    plain = QTextCharFormat(fmt)
    for prop in _ANCHOR:
        plain.clearProperty(prop)
    return plain


def keep_caret_out(item: TextBoxItem, came_from: int | None = None) -> None:
    """A link is one thing to the caret: it stops before or after, and what is
    typed beside it is not part of it."""
    cursor = item.textCursor()
    doc = item.document()

    def beside(position: int, forward: bool | None) -> int:
        link = link_at(doc, position)
        if link is None or position == link.start:
            return position
        if forward is None:
            forward = position - link.start > link.end - position
        return link.end if forward else link.start

    if cursor.hasSelection():
        low, high = cursor.selectionStart(), cursor.selectionEnd()
        first, last = beside(low, False), beside(high, True)
        if (first, last) != (low, high):
            backwards = cursor.position() < cursor.anchor()
            cursor.setPosition(last if backwards else first)
            cursor.setPosition(
                first if backwards else last, QTextCursor.MoveMode.KeepAnchor
            )
            item.setTextCursor(cursor)
        return
    position = cursor.position()
    forward = None if came_from is None else position > came_from
    settled = beside(position, forward)
    if settled != position:
        cursor.setPosition(settled)
        item.setTextCursor(cursor)
    if _uid_of(cursor.charFormat()):
        cursor.setCharFormat(_outside(cursor.charFormat()))
        item.setTextCursor(cursor)


def select_link_beside_caret(item: TextBoxItem, *, back: bool, word: bool) -> None:
    """Before Backspace (*back*) or Delete: a link the key would eat into is
    selected, so it goes whole."""
    cursor = item.textCursor()
    if cursor.hasSelection():
        return
    here = cursor.position()
    move = QTextCursor.MoveOperation
    probe = QTextCursor(cursor)
    if back:
        probe.movePosition(move.PreviousWord if word else move.PreviousCharacter)
        link = link_at(item.document(), probe.position())
        until = link.start if link is not None else here
    else:
        probe.movePosition(move.NextWord if word else move.NextCharacter)
        link = link_at(item.document(), probe.position() - 1)
        until = link.end if link is not None else here
    if link is None or until == here:
        return
    cursor.setPosition(until, QTextCursor.MoveMode.KeepAnchor)
    item.setTextCursor(cursor)


def asked_for(item: TextBoxItem) -> tuple[int, str] | None:
    """Where the caret's ``@`` is and what follows it, if it is asking for a page."""
    cursor = item.textCursor()
    if cursor.hasSelection():
        return None
    before = cursor.block().text()[: cursor.positionInBlock()]
    match = _ASKED.search(before)
    if match is None:
        return None
    return cursor.block().position() + match.start(), match.group(1)


def just_closed(item: TextBoxItem) -> tuple[int, str] | None:
    """Where a ``[[Title]]`` typed out by hand starts, and its title, when the
    caret is right behind it."""
    cursor = item.textCursor()
    before = cursor.block().text()[: cursor.positionInBlock()]
    match = _CLOSED.search(before)
    if match is None or cursor.hasSelection():
        return None
    start = cursor.block().position() + match.start()
    return None if link_at(item.document(), start) else (start, match.group(1))


def write_link(
    item: TextBoxItem, start: int, uid: str, title: str, *, space: bool = True
) -> None:
    """Replace what was typed from *start* to the caret with a link."""
    cursor = item.textCursor()
    end = cursor.position()
    after = item.document().characterAt(end)
    cursor.setPosition(start)
    cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
    plain = _outside(cursor.charFormat())
    fmt = QTextCharFormat(plain)
    fmt.setAnchor(True)
    fmt.setAnchorHref(SCHEME + uid)
    cursor.beginEditBlock()
    cursor.insertText(f"[[{title}]]", fmt)
    if space and after not in (" ", "\u00a0", ".", ",", ";", ":", "!", "?", ")"):
        cursor.insertText(" ", plain)
    cursor.endEditBlock()
    cursor.setCharFormat(plain)
    item.setTextCursor(cursor)


def remove_link(item: TextBoxItem, link: Link) -> None:
    """The link gives way to its title as plain words."""
    cursor = QTextCursor(item.document())
    cursor.setPosition(link.start)
    cursor.setPosition(link.end, QTextCursor.MoveMode.KeepAnchor)
    words = cursor.selectedText()[2:-2]
    cursor.insertText(words, _outside(cursor.charFormat()))
