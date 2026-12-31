"""Links to pages written inside a text box.

A link is an html anchor holding the page's uid, and its text is still
``[[Title]]``: ``<a href="page:uid">[[Title]]</a>``. The uid is what it leads
to, so a rename cannot break it. The brackets keep it a link to everything that
only knows the text: search, an older version, and the phone.

Typed by hand, or written by an assistant, ``[[Title]]`` has no uid yet;
:func:`settle` gives it one when the page it names is there. Qt-free.
"""

from __future__ import annotations

import html as _html
import re
from collections.abc import Callable

SCHEME = "page:"

_ANCHOR = re.compile(r'(?is)(<a\b[^>]*?\bhref="page:([^"]+)"[^>]*>)(.*?)(</a>)')
_TYPED = re.compile(r"\[\[([^\[\]<>\n]+)\]\]")
_WRITTEN = re.compile(r"\[\[([^<>]*)\]\]")
_TAG = re.compile(r"<[^>]+>")


def linked_uids(html: str, uid_of: Callable[[str], str]) -> list[str]:
    """The pages *html* links to; *uid_of* finds the page a typed title names."""
    if "[[" not in html:
        return []
    found = [match.group(2) for match in _ANCHOR.finditer(html)]
    rest = _TAG.sub("", _ANCHOR.sub("", html))
    for title in _TYPED.findall(rest):
        uid = uid_of(_html.unescape(title).strip())
        if uid:
            found.append(uid)
    return found


def settle(
    html: str, title_of: Callable[[str], str], uid_of: Callable[[str], str]
) -> str:
    """*html* with every link holding its page's uid and showing its title now.

    A typed link that names no page, and a link to a page that is gone, are
    left as they are written.
    """
    if "[[" not in html:
        return html

    def typed(match: re.Match) -> str:
        uid = uid_of(_html.unescape(match.group(1)).strip())
        return f'<a href="{SCHEME}{uid}">{match.group(0)}</a>' if uid else match.group(0)

    def renamed(match: re.Match) -> str:
        opening, uid, inside, closing = match.groups()
        title = title_of(uid)
        if title:
            shown = f"[[{_html.escape(title, quote=False)}]]"
            inside = _WRITTEN.sub(lambda _m: shown, inside, count=1)
        return opening + inside + closing

    out: list[str] = []
    at = 0
    for match in _ANCHOR.finditer(html):
        out += [_TYPED.sub(typed, html[at : match.start()]), renamed(match)]
        at = match.end()
    out.append(_TYPED.sub(typed, html[at:]))
    return "".join(out)


def for_reading(html: str, href_of: Callable[[str], str]) -> str:
    """*html* for a published page: a link without its brackets, leading to
    ``href_of(uid)``, or plain words where that is empty."""

    def rewrite(match: re.Match) -> str:
        inside = _WRITTEN.sub(lambda m: m.group(1), match.group(3), count=1)
        href = href_of(match.group(2))
        return f'<a href="{_html.escape(href)}">{inside}</a>' if href else inside

    return _ANCHOR.sub(rewrite, html)
