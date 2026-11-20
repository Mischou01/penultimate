"""Deciding when a tip has earned the interruption.

A relevance tip waits until the notebook reaches the state where its feature
starts paying off. The thresholds are deliberately low: how much material
someone keeps before they want search back is not ours to assume, and a tip
that arrives too early is a smaller failure than one that never arrives.

Nothing here runs on a hot path — the host evaluates at a pause (a page
switch, a launch), never mid-stroke.
"""

from __future__ import annotations

import re

from ..core.preferences import get_pref_set
from .tour_content import RELEVANCE_TIPS, Tip, session_tip_for

PAGES_FOR_SEARCH = 5
LINKS_FOR_GRAPH = 5
CHARS_FOR_SPELLCHECK = 180

FIRST_TIP_SESSION = 2  # never on the very first launch

_LINK = re.compile(r"\[\[(.*?)\]\]")
_TAG = re.compile(r"#(\w+)")
_MARKUP = re.compile(r"<[^>]+>")


def _visible_sections(notebook) -> list:
    # Daily notes live in a hidden section; it is storage, not material.
    return [s for s in notebook.sections if not s.hidden]


def count_pages(notebook) -> int:
    return sum(len(section.pages) for section in _visible_sections(notebook))


def _loaded_pages(notebook):
    """Only pages already in memory.

    Pages load lazily, and a tip is not worth reading the rest of the
    workspace off disk for — an under-count just delays the nudge.
    """
    for section in _visible_sections(notebook):
        for page in section.pages:
            if page.is_loaded:
                yield page


def count_connections(notebook) -> int:
    """Wikilinks and tags — roughly the graph view's non-hierarchy edges."""
    total = 0
    for page in _loaded_pages(notebook):
        total += len(page.tags)
        total += len(page.links)
        for box in page.text_boxes:
            content = _MARKUP.sub("", box.html or "")
            total += len(_LINK.findall(content))
            total += len(_TAG.findall(content))
    return total


def longest_text_run(notebook) -> int:
    """Characters in the wordiest text box on any loaded page."""
    longest = 0
    for page in _loaded_pages(notebook):
        for box in page.text_boxes:
            text = _MARKUP.sub("", box.html or "").strip()
            longest = max(longest, len(text))
    return longest


def has_table(notebook) -> bool:
    return any(
        "<table" in (box.html or "")
        for page in _loaded_pages(notebook)
        for box in page.text_boxes
    )


def next_tip(notebook, session: int) -> Tip | None:
    """The one tip worth showing right now, or None.

    Relevance beats recency: if the notebook has just crossed a threshold, that
    tip is more use than whichever one the session counter had queued up.
    """
    if session < FIRST_TIP_SESSION or notebook is None:
        return None
    seen = get_pref_set("tips_seen")

    candidates: list[Tip] = []
    if count_pages(notebook) >= PAGES_FOR_SEARCH:
        candidates.append(RELEVANCE_TIPS["search"])
    if count_connections(notebook) >= LINKS_FOR_GRAPH:
        candidates.append(RELEVANCE_TIPS["graph"])
    if has_table(notebook):
        candidates.append(RELEVANCE_TIPS["tables"])
    if longest_text_run(notebook) >= CHARS_FOR_SPELLCHECK:
        candidates.append(RELEVANCE_TIPS["spellcheck"])

    session_tip = session_tip_for(session)
    if session_tip is not None:
        candidates.append(session_tip)

    return next((tip for tip in candidates if tip.uid not in seen), None)
