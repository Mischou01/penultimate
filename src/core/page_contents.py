"""What a page holds and what it is connected to: files, web links, page links.

The lists behind the Files & links panel (``ui/contents_panel.py``) and the
count on the chip that opens it. Nothing here needs a widget, and only
:func:`file_bytes` touches the disk.
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from ..model import page_links
from ..model.media_item import MediaItem
from ..model.page import Page
from ..model.section import Section
from .spell_checker import iter_url_spans, normalize_url

LINKED_FROM = "Linked from"
_CONTEXT = 48  # characters of the text before a web link that its row shows

# What a copy handed to another app may be called. The name comes out of the
# notebook, which may have come from someone else: "photo.exe" must not be
# written, let alone opened.
_SUFFIXES = {
    "image": frozenset(
        {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".svg", ".tif", ".tiff"}
    ),
    "pdf": frozenset({".pdf"}),
}
_UNSAFE_IN_NAMES = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@dataclass(frozen=True)
class Entry:
    """One row: *uid* is what it leads to, read according to *kind*."""

    kind: str  # "pdf" | "image" | "web" | "page" | "section"
    uid: str  # the media item, text box, page or section
    name: str
    detail: str = ""
    url: str = ""  # web only: the link as it is written on the page


@dataclass(frozen=True)
class Group:
    title: str
    entries: tuple[Entry, ...]


def collect(page: Page, pages: Iterable[tuple[Section, Page]]) -> list[Group]:
    """Everything on *page* and linked to it, leaving out the empty groups.

    Pages that are not loaded have no text yet, so a ``[[link]]`` typed on one
    of them is missing until it is; links from its chip row are always there.
    """
    pages = list(pages)
    groups = [
        Group("Files", tuple(_files(page))),
        Group("Web links", tuple(_web_links(page))),
        Group("Links to", tuple(_links_to(page, pages))),
        Group(LINKED_FROM, tuple(_linked_from(page, pages))),
    ]
    return [group for group in groups if group.entries]


def count(groups: Iterable[Group]) -> int:
    return sum(len(group.entries) for group in groups)


# ── Files ────────────────────────────────────────────────────────────


def _files(page: Page) -> Iterable[Entry]:
    """One entry per picture and per PDF, however many of its pages are placed."""
    seen: set[str] = set()
    for media in sorted(page.media_items, key=lambda m: (m.y, m.x)):
        if media.tikz_source:
            continue  # drawn from source: there is no original
        if media.kind == "pdf":
            key = _pdf_key(media)
            if key in seen:
                continue
            seen.add(key)
            total = max(1, media.pdf_page_count)
            detail = "1 page" if total == 1 else f"{total} pages"
            yield Entry("pdf", media.uid, media.source_name or "PDF", detail)
        else:
            yield Entry("image", media.uid, media.source_name or "Image", _added(media))


def _pdf_key(media: MediaItem) -> str:
    return (
        media.pdf_source_uid
        or media.asset_sha256
        or media.asset_path
        or media.source_path
        or media.uid
    )


def _added(media: MediaItem) -> str:
    if media.created_at <= 0:
        return ""
    stamp = time.localtime(media.created_at)
    return f"Added {stamp.tm_mday} {time.strftime('%b %Y', stamp)}"


def file_name(media: MediaItem) -> str:
    """A name a copy of *media* can safely be written under."""
    allowed = _SUFFIXES["pdf" if media.kind == "pdf" else "image"]
    suffixes = [
        PureWindowsPath(path).suffix.lower()
        for path in (media.asset_path, media.source_name)
        if path
    ]
    fallback = ".pdf" if media.kind == "pdf" else ".png"
    suffix = next((s for s in suffixes if s in allowed), fallback)
    stem = _UNSAFE_IN_NAMES.sub("_", PureWindowsPath(media.source_name or "").stem)
    stem = stem.strip(" .")[:120]
    return (stem or ("document" if media.kind == "pdf" else "image")) + suffix


def file_bytes(media: MediaItem, workspace: str | Path | None) -> bytes | None:
    """The file as it was inserted, or None if this device does not have it."""
    if media.asset_bytes:
        return media.asset_bytes
    candidates = []
    if workspace and media.asset_path:
        candidates.append(Path(workspace) / media.asset_path)
    if media.source_path:
        candidates.append(Path(media.source_path))
    for path in candidates:
        try:
            if path.is_file():
                return path.read_bytes()
        except OSError:
            continue
    return None


# ── Web links ────────────────────────────────────────────────────────


def _web_links(page: Page) -> Iterable[Entry]:
    seen: set[str] = set()
    for box in sorted(page.text_boxes, key=lambda b: (b.y, b.x)):
        text = box.plain_text()
        since = 0
        for start, end, url in iter_url_spans(text):
            lead, since = text[since:start], end
            target = normalize_url(url)
            if target in seen:
                continue
            seen.add(target)
            name = re.sub(r"(?i)^https?://(www\.)?|^www\.", "", url).rstrip("/")
            yield Entry("web", box.uid, name or url, _before(lead), url)


def _before(lead: str) -> str:
    """The words leading up to a link, cut at a space."""
    lead = lead.strip(" .,;")
    if len(lead) <= _CONTEXT:
        return lead
    tail = lead[-_CONTEXT:]
    return "… " + (tail.split(" ", 1)[-1] if " " in tail else tail)


# ── Page links ───────────────────────────────────────────────────────


def _links_in_text(page: Page, by_title: dict[str, tuple[Section, Page]]) -> list[str]:
    """The uids of the pages linked from *page*'s text boxes."""

    def uid_of(title: str) -> str:
        return by_title[title][1].uid if title in by_title else ""

    return [
        uid
        for box in page.text_boxes
        for uid in page_links.linked_uids(box.html, uid_of)
    ]


def _by_title(pages: list[tuple[Section, Page]]) -> dict[str, tuple[Section, Page]]:
    """First page wins, as it does when a typed link is followed."""
    found: dict[str, tuple[Section, Page]] = {}
    for section, page in pages:
        found.setdefault(page.title.strip(), (section, page))
    return found


def _page_entry(section: Section, page: Page) -> Entry:
    return Entry("page", page.uid, page.title or "Untitled", section.title)


def _links_to(page: Page, pages: list[tuple[Section, Page]]) -> Iterable[Entry]:
    by_uid = {other.uid: (section, other) for section, other in pages}
    sections = {section.uid: section for section, _ in pages}
    by_title = _by_title(pages)
    seen = {page.uid}
    for link in page.links:
        if link.uid in seen:
            continue
        if link.kind == "section" and link.uid in sections:
            seen.add(link.uid)
            yield Entry("section", link.uid, sections[link.uid].title, "Section")
        elif link.kind == "page" and link.uid in by_uid:
            seen.add(link.uid)
            yield _page_entry(*by_uid[link.uid])
    for uid in _links_in_text(page, by_title):
        if uid in by_uid and uid not in seen:
            seen.add(uid)
            yield _page_entry(*by_uid[uid])


def _linked_from(page: Page, pages: list[tuple[Section, Page]]) -> Iterable[Entry]:
    by_title = _by_title(pages)
    for section, other in pages:
        if other.uid == page.uid:
            continue
        if any(
            link.kind == "page" and link.uid == page.uid for link in other.links
        ) or page.uid in _links_in_text(other, by_title):
            yield _page_entry(section, other)
