"""Plain-text search across a notebook's pages.

Kept free of Qt/UI dependencies so the matching and snippet logic stays simple
and testable; the panel in ``ui/search_panel.py`` renders the results.

Handwriting is searched too, when it has been read — but this module never goes
looking for it. The caller passes an *ink* lookup (``page uid -> recognised
lines``), the same way it already passes pages it has loaded itself, and
everything about where that index lives stays in ``io/ink_index.py``.

Ink is matched on a folded form: case, punctuation and runs of whitespace are
thrown away on both sides, because a recogniser that reads "Chapter 3 : linear
maps ." should still be found by "chapter 3: linear maps". When nothing on a
page matches exactly, ink is tried again allowing a few edits, because the
recogniser is wrong sometimes and a word it half-read should not take the page
out of the results. Typed text is matched exactly as it always was — it is not
a guess, and loosening it would change results nobody asked to have changed.

PDFs are searched the same way ink is, through a *pdf* lookup (``media item ->
its page's words``, see ``core/pdf_words.py``), and matched exactly like typed
text. Lines and hyphens broken at their end are put back together first. The
Android app matches by the same rules (``format/search/Search.kt``).
"""

from __future__ import annotations

import html as _html
import re
import unicodedata
from dataclasses import dataclass
from functools import partial
from typing import Iterable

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


def fold(text: str) -> tuple[str, list[int]]:
    """Letters and digits, lower-cased — and where each one came from.

    Case, punctuation *and* spacing all go. The first two are obvious: a
    recogniser that reads "Chapter 3 : linear maps ." should still be found by
    "chapter 3: linear maps".

    Spacing is the less obvious one, and it was measured rather than guessed.
    Where a model goes wrong on a line it has otherwise read correctly, the
    commonest thing it drops is the gap between two words — "linear maps" comes
    back as "linearmaps". Keeping spaces significant means that line is
    unfindable by the phrase that is actually written on it, which is a much
    worse failure than the false positives ignoring them can invent ("no tes"
    matching "notes"). Search is allowed to be generous; this is where it is.

    Accents go too, and ß becomes ss. The recogniser drops an umlaut's dots
    more often than any other mark, and "für" must still find the "fur" it
    read.

    Returns the folded string alongside, for each of its characters, the index
    it came from in *text*, so a hit can still be highlighted on the real words
    rather than on an approximation of them.
    """
    folded: list[str] = []
    origins: list[int] = []
    for index, char in enumerate(text):
        if not char.isalnum():
            continue
        if char.isascii():
            folded.append(char.lower())
            origins.append(index)
            continue
        for part in unicodedata.normalize("NFKD", char.casefold()):
            if part.isalnum():
                folded.append(part)
                origins.append(index)
    return "".join(folded), origins


#: Nothing shorter than this is ever matched approximately. At four letters
#: half the dictionary is one edit from the other half, and a search that
#: answers "cat" with every page saying "cut" is worse than one that misses.
_FUZZY_MIN_LENGTH = 5

#: One allowed edit per this many folded characters, so "eigenvalues" tolerates
#: two — about what a recogniser gets wrong on a line it has otherwise read.
_FUZZY_CHARS_PER_ERROR = 5

#: However long the query, this is as loose as it gets. Past three edits the
#: matches stop being the phrase and start being its neighbourhood.
_FUZZY_MAX_ERRORS = 3


def error_budget(folded_needle: str) -> int:
    """How many edits a folded query is allowed to be wrong by. 0 = exact."""
    if len(folded_needle) < _FUZZY_MIN_LENGTH:
        return 0
    return min(_FUZZY_MAX_ERRORS, len(folded_needle) // _FUZZY_CHARS_PER_ERROR)


def _might_match(haystack: str, needle: str, max_errors: int) -> bool:
    """A cheap "no" ahead of the expensive "yes".

    Pigeonhole: cut the needle into ``max_errors + 1`` pieces and an occurrence
    within that many edits has to leave at least one of them untouched, because
    each edit can only spoil one piece. Runs at C speed over every line in the
    notebook so the quadratic matcher below only ever sees the few that could
    possibly match.
    """
    pieces = max_errors + 1
    size = len(needle) // pieces
    return any(
        needle[at : at + size] in haystack
        for at in range(0, size * pieces, size)
    )


def approximate_find(
    haystack: str, needle: str, max_errors: int
) -> tuple[int, int, int] | None:
    """Where *haystack* comes within *max_errors* edits of *needle*.

    Returns the half-open span and the edits it took, or ``None``. The span is
    what makes this worth its cost over a yes/no answer: the hit still has to be
    highlighted on the words the recogniser actually produced.
    """
    if max_errors <= 0 or not needle or not haystack:
        return None
    # A line shorter than the query minus its allowance cannot hold it, and
    # most handwritten lines are short.
    if len(haystack) + max_errors < len(needle):
        return None
    if not _might_match(haystack, needle, max_errors):
        return None

    # Levenshtein with a free start — row 0 costs nothing anywhere — carrying
    # each cell's start alongside its distance so the winning end can say where
    # it began.
    length = len(haystack)
    distances = [0] * (length + 1)
    starts = list(range(length + 1))
    for depth, wanted in enumerate(needle, start=1):
        next_distances = [depth]
        next_starts = [0]
        for at, got in enumerate(haystack, start=1):
            best = distances[at - 1] + (wanted != got)
            start = starts[at - 1]
            dropped = distances[at] + 1  # the recogniser missed a character
            if dropped < best:
                best, start = dropped, starts[at]
            added = next_distances[at - 1] + 1  # or invented one
            if added < best:
                best, start = added, next_starts[at - 1]
            next_distances.append(best)
            next_starts.append(start)
        distances, starts = next_distances, next_starts

    end = min(range(length + 1), key=lambda at: (distances[at], at))
    if distances[end] > max_errors:
        return None
    return starts[end], end, distances[end]


_PDF_HYPHEN = "\ufffe"  # what pdfium has where a line's end broke a word


def _flat_pdf(raw: str) -> tuple[str, list[int]]:
    """A PDF page's characters on one line, and where each came from."""
    out: list[str] = []
    origins: list[int] = []
    gap = -1
    joining = False
    for at, char in enumerate(raw):
        if char == _PDF_HYPHEN:
            joining, gap = True, -1
        elif char.isspace():
            if not joining and gap < 0:
                gap = at
        elif char != "\ufffc":
            if gap >= 0 and out:
                out.append(" ")
                origins.append(gap)
            gap, joining = -1, False
            out.append(char)
            origins.append(at)
    return "".join(out), origins


def pdf_to_text(raw: str) -> str:
    """The text of a PDF page as it is searched and shown in a result."""
    return _flat_pdf(raw)[0]


def find_in_pdf(raw: str, query: str) -> tuple[int, int] | None:
    """Where *query* first is in a page's own characters, as (start, end)."""
    needle = query.strip().lower()
    text, origins = _flat_pdf(raw)
    at = _lower(text).find(needle) if needle else -1
    return None if at == -1 else (origins[at], origins[at + len(needle) - 1] + 1)


def _lower(text: str) -> str:
    """Lower case without changing the length: places in it are places in *text*."""
    low = text.lower()
    if len(low) == len(text):
        return low
    return "".join(c.lower() if len(c.lower()) == 1 else c for c in text)


@dataclass(frozen=True)
class SearchHit:
    """One page that matches the query (first occurrence, with a count)."""

    section_uid: str
    section_title: str
    page_uid: str
    page_title: str
    text_box_uid: str  # "" when the match is not in a text box
    snippet: str
    snippet_match_start: int
    snippet_match_len: int
    match_count: int
    #: "text" for a text box or a page title, "ink" for recognised handwriting,
    #: "pdf" for the text of a PDF.
    kind: str = "text"
    #: Where the handwriting sits on the page, for an ink hit. Scene units.
    ink_rect: tuple[float, float, float, float] | None = None
    #: True when this page was only found by letting the recogniser be wrong.
    approximate: bool = False
    #: The PDF card the match is on.
    media_uid: str = ""


def _make_snippet(text: str, start: int, length: int, radius: int = 36) -> tuple[str, int]:
    lo = max(0, start - radius)
    hi = min(len(text), start + length + radius)
    prefix = "… " if lo > 0 else ""
    suffix = " …" if hi < len(text) else ""
    snippet = prefix + text[lo:hi] + suffix
    return snippet, len(prefix) + (start - lo)


def _search_ink(lines, folded_needle: str, max_errors: int = 0):
    """First matching handwritten line and the total across the page.

    Returns ``(line, start, length, count)`` in the *original* recognised text's
    coordinates, or ``(None, 0, 0, count)``. With *max_errors* above zero the
    query is matched approximately, and a line then counts once however many
    near-misses it holds — a guess is worth surfacing, but not worth counting up
    as if it were a certainty.
    """
    first = None
    total = 0
    entries = []
    for line in lines:
        text = str(line.get("text") or "")
        if not text:
            continue
        folded, origins = fold(text)
        entries.append((line, folded, origins))
        if max_errors:
            span = approximate_find(folded, folded_needle, max_errors)
            if span is None:
                continue
            total += 1
            if first is None:
                first = _in_text(line, origins, span[0], span[1])
            continue
        idx = folded.find(folded_needle)
        if idx == -1:
            continue
        if first is None:
            first = _in_text(line, origins, idx, idx + len(folded_needle))
        while idx != -1:
            total += 1
            idx = folded.find(folded_needle, idx + len(folded_needle))
    # A phrase that runs on to the next line. The index keeps lines in reading
    # order, so a line and the one after it are where a sentence wraps.
    for (line, folded, origins), (_next, after, _o) in zip(entries, entries[1:]):
        joined = folded + after
        if max_errors:
            span = approximate_find(joined, folded_needle, max_errors)
        else:
            idx = joined.find(folded_needle, max(0, len(folded) - len(folded_needle) + 1))
            span = (idx, idx + len(folded_needle)) if idx != -1 else None
        if span is None or not span[0] < len(folded) < span[1]:
            continue  # wholly on one line, and counted there already
        total += 1
        if first is None:
            first = _in_text(line, origins, span[0], len(folded))
    if first is None:
        return None, 0, 0, total
    return first[0], first[1], first[2], total


def _in_text(line, origins: list[int], start: int, end: int):
    """A span of folded characters, put back on the words it was folded from."""
    first = origins[start]
    last = origins[min(end, len(origins)) - 1]
    return line, first, last - first + 1


def _ink_rect(line) -> tuple[float, float, float, float] | None:
    rect = line.get("rect")
    if not rect or len(rect) < 4:
        return None
    try:
        return (float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3]))
    except (TypeError, ValueError):
        return None


def _search_exact(
    texts: Iterable[tuple[str, str]], needle: str
) -> tuple[tuple[str, str, int] | None, int]:
    """The first of *texts*, ``(uid, text)`` pairs, with *needle* in it, as
    ``(uid, text, start)``, and how often it is in all of them."""
    first = None
    total = 0
    for uid, text in texts:
        low = _lower(text)
        idx = low.find(needle)
        if idx != -1 and first is None:
            first = (uid, text, idx)
        while idx != -1:
            total += 1
            idx = low.find(needle, idx + len(needle))
    return first, total


def _search_page(section, page, needle: str, lines=(), pdf=None) -> SearchHit | None:
    box, total = _search_exact(
        ((tb.uid, tb.plain_text()) for tb in page.text_boxes), needle
    )
    card = None
    if pdf is not None:
        card, in_pdfs = _search_exact(
            ((m.uid, pdf(m)) for m in page.media_items if m.kind == "pdf"), needle
        )
        total += in_pdfs

    ink_line = None
    ink_start = ink_len = 0
    approximate = False
    folded_needle = fold(needle)[0] if lines else ""
    if folded_needle:
        ink_line, ink_start, ink_len, ink_total = _search_ink(lines, folded_needle)
        total += ink_total
        # Only once the page has nothing certain to offer: a page that
        # matches exactly is not improved by also listing what it nearly
        # says, and the counts stay honest that way.
        if box is None and card is None and ink_line is None:
            ink_line, ink_start, ink_len, ink_total = _search_ink(
                lines, folded_needle, error_budget(folded_needle)
            )
            total += ink_total
            approximate = ink_line is not None

    hit = partial(
        SearchHit,
        section_uid=section.uid,
        section_title=section.title,
        page_uid=page.uid,
        page_title=page.title,
        match_count=total,
    )
    # Typed text wins the *location* when a page has several: it is what the
    # user wrote, word for word. Then their handwriting, then what a PDF says.
    # The count holds them all.
    if box is not None:
        uid, text, start = box
        snippet, m_start = _make_snippet(text, start, len(needle))
        return hit(
            text_box_uid=uid,
            snippet=snippet,
            snippet_match_start=m_start,
            snippet_match_len=len(needle),
        )
    if ink_line is not None:
        text = str(ink_line.get("text") or "")
        snippet, m_start = _make_snippet(text, ink_start, ink_len)
        return hit(
            text_box_uid="",
            snippet=snippet,
            snippet_match_start=m_start,
            snippet_match_len=ink_len,
            kind="ink",
            ink_rect=_ink_rect(ink_line),
            approximate=approximate,
        )
    if card is not None:
        uid, text, start = card
        snippet, m_start = _make_snippet(text, start, len(needle))
        return hit(
            text_box_uid="",
            snippet=snippet,
            snippet_match_start=m_start,
            snippet_match_len=len(needle),
            kind="pdf",
            media_uid=uid,
        )

    # Title-only match: still worth surfacing, just nothing to scroll to.
    t_idx = page.title.lower().find(needle)
    if t_idx == -1:
        return None
    return hit(
        text_box_uid="",
        snippet=page.title,
        snippet_match_start=t_idx,
        snippet_match_len=len(needle),
    )


def search_notebook(
    sections, query: str, *, limit: int = 60, ink=None, pdf=None
) -> list[SearchHit]:
    """Return at most *limit* page hits for *query*, in notebook order.

    *ink*, when given, is called with a page uid and returns that page's
    recognised handwriting — the line dictionaries ``io.ink_index`` stores. It
    is a callable rather than a path so this module keeps knowing nothing about
    the disk, and so a caller with no index (the MCP server) simply omits it.
    *pdf* is the same for PDFs: called with a media item, it returns the words of
    the PDF page that shows.
    """
    needle = query.strip().lower()
    if not needle:
        return []
    hits: list[SearchHit] = []
    for section in sections:
        for page in section.pages:
            lines = ()
            if ink is not None:
                try:
                    lines = ink(page.uid) or ()
                except Exception:
                    lines = ()
            hit = _search_page(section, page, needle, lines, pdf)
            if hit is not None:
                hits.append(hit)
                if len(hits) >= limit:
                    break
        if len(hits) >= limit:
            break
    # Stable, so notebook order survives inside each half: what the notebook
    # certainly says first, then what it might.
    hits.sort(key=lambda hit: hit.approximate)
    return hits
