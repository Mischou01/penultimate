"""Getting from one place in a notebook to another.

Fourth of the shared controllers, and the smallest: links and tags on a page,
the chips under its title, and the question "where does this take me?".

The seam here is a little different from the ones before it. Navigation always
*ends* in the shell — selecting a sidebar row, opening a browser, opening the
link graph — and those are three different gestures on a phone and a desktop.
So this half does not navigate. It answers with a :class:`Destination` and the
shell decides how to get there, which is why the desktop's sidebar and a
mobile drawer can share every line of the resolution below.

:class:`Candidate` lives here rather than in the popup that shows it: what a
page can be connected to is a fact about the notebook, and the compact shell
will draw the same list a different way.

Nothing here imports a widget.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import NamedTuple


@dataclass(frozen=True)
class Candidate:
    """Something the current page can connect to."""

    kind: str  # "page" | "section" | "tag"
    value: str  # uid, or the tag name
    label: str
    note: str  # the dim right-hand column ("section", a parent title, …)


class LinkPages(NamedTuple):
    """What a canvas has to ask about the notebook to write links in text."""

    choices: Callable[[str, str | None], list[Candidate]]  # query, current page uid
    title_of: Callable[[str], str]
    uid_of: Callable[[str], str]
    make: Callable[[str], str] | None = None  # adds a page, answers its uid


class Destination(Enum):
    """What a link or tag on a page turns out to point at."""

    #: Nothing there — a link to a page that has since been deleted. The shell
    #: stays where it is; a dead link is not worth a dialog.
    NOWHERE = "nowhere"
    PAGE = "page"
    #: A section with nothing in it yet, so there is no page to open.
    SECTION = "section"
    URL = "url"
    #: A tag, which has no single home. The desktop opens the link graph.
    TAG = "tag"


@dataclass(frozen=True)
class Target:
    destination: Destination
    section_uid: str = ""
    page_uid: str = ""
    url: str = ""
    tag: str = ""

    @property
    def location(self) -> tuple[str, str] | None:
        """The pair a sidebar selects by, or None if this is not a page."""
        if self.destination is not Destination.PAGE:
            return None
        return self.section_uid, self.page_uid


NOWHERE = Target(Destination.NOWHERE)


class NavigationController:
    """Where the links and tags on a page lead."""

    def __init__(self, workspace) -> None:
        self._workspace = workspace

    @property
    def _notebook(self):
        return self._workspace.notebook

    # ── Following a link ─────────────────────────────────────────────

    def resolve(self, nav_type: str, target: str) -> Target:
        """Where a click on the canvas wants to go.

        *nav_type* is what the scene emits: a uid for something the user
        picked out of the connections list, a bare title for a link typed by
        hand, "tag", or "url".
        """
        if nav_type == "url":
            return Target(Destination.URL, url=target)
        if nav_type == "tag":
            return Target(Destination.TAG, tag=target)
        if nav_type == "page_uid":
            location = self._workspace.locate_page(target)
            if location is None:
                return NOWHERE
            return Target(Destination.PAGE, *location)
        if nav_type == "section_uid":
            return self._enter_section(target)
        if nav_type == "page":
            return self._page_by_title(target)
        return NOWHERE

    def _enter_section(self, section_uid: str) -> Target:
        """A section opens at its first page, or at itself if it has none."""
        section = self._workspace.find_section(section_uid)
        if section is None:
            return NOWHERE
        if section.pages:
            return Target(Destination.PAGE, section.uid, section.pages[0].uid)
        return Target(Destination.SECTION, section_uid=section.uid)

    def _page_by_title(self, title: str) -> Target:
        """A link typed by hand rather than picked, so it names a title.

        Titles are not unique and nothing stops two sections having a "Notes";
        first match wins, which is the same answer the user would get from the
        suggestions list that offered it.
        """
        wanted = title.strip()
        for section, page in self._workspace.pages():
            if page.title.strip() == wanted:
                return Target(Destination.PAGE, section.uid, page.uid)
        return NOWHERE

    # ── The chips under the page title ───────────────────────────────

    def connection_title(self, kind: str, uid: str) -> str:
        """Title for a linked page or section, or "" once the target is gone.

        An empty string is how the row shows a link whose other end was
        deleted — it is still on the page, and still removable.
        """
        if kind == "section":
            section = self._workspace.find_section(uid)
            return section.title if section is not None else ""
        for _, page in self._workspace.pages():
            if page.uid == uid:
                return page.title
        return ""

    def candidates(self, current_page_uid: str | None = None) -> list[Candidate]:
        """Everything the current page could be connected to.

        Hidden sections are left out: daily notes are somewhere you end up, not
        somewhere you link to on purpose. So is the current page — a page
        linking to itself is noise.
        """
        if self._notebook is None:
            return []
        candidates: list[Candidate] = []
        tags: set[str] = set()
        for section in self._notebook.sections:
            if section.hidden:
                continue
            count = len(section.pages)
            candidates.append(
                Candidate(
                    "section",
                    section.uid,
                    section.title,
                    f"{count} page{'s' if count != 1 else ''}",
                )
            )
            for page in section.pages:
                if page.uid != current_page_uid:
                    candidates.append(
                        Candidate("page", page.uid, page.title, section.title)
                    )
                tags.update(tag for tag in page.tags if tag)
        candidates.extend(
            Candidate("tag", tag, f"#{tag}", "tag") for tag in sorted(tags)
        )
        return candidates

    # ── Typing a link rather than picking one ────────────────────────

    def link_choices(
        self, query: str, current_page_uid: str | None = None, limit: int = 7
    ) -> list[Candidate]:
        """The pages to offer for what has been typed after an @.

        Contains rather than starts-with, because half-remembering the middle
        of a title is the normal case. The ones that do start with it come
        first; with nothing typed yet, the ones last worked on do.
        """
        if self._notebook is None:
            return []
        needle = query.strip().lower()
        found = [
            (section, page)
            for section, page in self._workspace.pages()
            if page.uid != current_page_uid
            and not section.hidden
            and page.title.strip()
            and needle in page.title.lower()
        ]
        if needle:
            found.sort(
                key=lambda pair: (
                    not pair[1].title.lower().startswith(needle), pair[1].title.lower()
                )
            )
        else:
            found.sort(key=lambda pair: pair[1].modified_at, reverse=True)
        return [
            Candidate("page", page.uid, page.title, section.title)
            for section, page in found[:limit]
        ]

    def link_pages(self) -> LinkPages:
        return LinkPages(
            self.link_choices,
            lambda uid: self.connection_title("page", uid),
            self.uid_for_title,
        )

    def uid_for_title(self, title: str) -> str:
        """The page a hand-typed ``[[Title]]`` names, or ""."""
        return self._page_by_title(title).page_uid

    # ── Somewhere to put something ───────────────────────────────────

    def page_choices(self) -> list[tuple[str, str, str]]:
        """Every page as (label, section_uid, page_uid), for a "which page?".

        Graph and plotter windows are not pages, so they never appear here.
        """
        return [
            (f"{section.title} / {page.title}", section.uid, page.uid)
            for section, page in self._workspace.pages()
        ]
