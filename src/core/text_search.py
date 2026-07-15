"""Plain-text search across a notebook's pages.

Kept free of Qt/UI dependencies so the matching and snippet logic stays simple
and testable; the panel in ``ui/search_panel.py`` renders the results.
"""

from __future__ import annotations

import html as _html
import re
from dataclasses import dataclass

# Qt's toHtml() prefixes a <head><style>…</style></head> block; its CSS text
# would otherwise survive tag-stripping and pollute both snippets and counts.
_DROP_RE = re.compile(r"(?is)<(style|script|head)\b[^>]*>.*?</\1>")
_TAG_RE = re.compile(r"<[^>]+>")
# Tags that imply a visual break get turned into a space so adjacent words in
# the snippet don't get glued together (e.g. "</p><p>").
_BREAK_RE = re.compile(r"(?i)<\s*(?:br|/p|/div|/h[1-6]|/li|/tr)\s*/?>")
_WS_RE = re.compile(r"\s+")


def html_to_text(html: str) -> str:
    """Strip a TextBox's stored HTML down to plain, searchable text."""
    if not html:
        return ""
    text = _DROP_RE.sub(" ", html)
    text = _BREAK_RE.sub(" ", text)
    text = _TAG_RE.sub("", text)
    text = _html.unescape(text)
    text = text.replace("￼", "")  # equation/object replacement markers
    return _WS_RE.sub(" ", text).strip()


@dataclass(frozen=True)
class SearchHit:
    """One page that matches the query (first occurrence, with a count)."""

    section_uid: str
    section_title: str
    page_uid: str
    page_title: str
    text_box_uid: str  # "" when the match is only in the page title
    snippet: str
    snippet_match_start: int
    snippet_match_len: int
    match_count: int


def _make_snippet(text: str, start: int, length: int, radius: int = 36) -> tuple[str, int]:
    lo = max(0, start - radius)
    hi = min(len(text), start + length + radius)
    prefix = "… " if lo > 0 else ""
    suffix = " …" if hi < len(text) else ""
    snippet = prefix + text[lo:hi] + suffix
    return snippet, len(prefix) + (start - lo)


def _search_page(section, page, needle: str) -> SearchHit | None:
    first: tuple[str, str, int, int] | None = None  # text, tb_uid, start, len
    total = 0
    for tb in page.text_boxes:
        text = html_to_text(tb.html)
        low = text.lower()
        idx = low.find(needle)
        if idx == -1:
            continue
        if first is None:
            first = (text, tb.uid, idx, len(needle))
        while idx != -1:
            total += 1
            idx = low.find(needle, idx + len(needle))

    if first is not None:
        text, tb_uid, start, length = first
        snippet, m_start = _make_snippet(text, start, length)
        return SearchHit(
            section_uid=section.uid,
            section_title=section.title,
            page_uid=page.uid,
            page_title=page.title,
            text_box_uid=tb_uid,
            snippet=snippet,
            snippet_match_start=m_start,
            snippet_match_len=length,
            match_count=total,
        )

    # Title-only match: still worth surfacing, just nothing to scroll to.
    title_low = page.title.lower()
    t_idx = title_low.find(needle)
    if t_idx != -1:
        return SearchHit(
            section_uid=section.uid,
            section_title=section.title,
            page_uid=page.uid,
            page_title=page.title,
            text_box_uid="",
            snippet=page.title,
            snippet_match_start=t_idx,
            snippet_match_len=len(needle),
            match_count=0,
        )
    return None


def search_notebook(sections, query: str, *, limit: int = 60) -> list[SearchHit]:
    """Return at most *limit* page hits for *query*, in notebook order."""
    needle = query.strip().lower()
    if not needle:
        return []
    hits: list[SearchHit] = []
    for section in sections:
        for page in section.pages:
            hit = _search_page(section, page, needle)
            if hit is not None:
                hits.append(hit)
                if len(hits) >= limit:
                    return hits
    return hits
