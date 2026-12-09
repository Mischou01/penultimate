"""Top-level Notebook model.

A notebook is the main document — a collection of sections/pages.
Saved as a .note bundle (zip file).
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Self

from .page import Page
from .section import Section


@dataclass
class Notebook:
    """A notebook document."""

    uid: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    title: str = "New Notebook"
    sections: list[Section] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    modified_at: float = field(default_factory=time.time)

    def __post_init__(self) -> None:
        # Set by the UI to be notified of every mutation (for the save-status
        # indicator). Not a dataclass field, so it never gets serialized.
        self._dirty_callback = None
        # What each of the workspace's metadata files held when we last read or
        # wrote it, keyed by section uid (and _WORKSPACE_META for the notebook's
        # own), plus the folder that was true of. Bookkeeping for the merge in
        # src/io/sync.py, and like the page stamps beside it, never serialized.
        self._disk_meta: dict[str, dict] = {}
        self._disk_meta_root: str | None = None

    def set_dirty_callback(self, callback) -> None:
        """Register a no-arg callable invoked whenever the notebook changes."""
        self._dirty_callback = callback

    # ── Synced-folder bookkeeping ────────────────────────────────────
    def metadata_baseline(self, root: str, key: str) -> dict | None:
        """What one metadata file held when we last looked, or None.

        Scoped to the folder it was read from: a Save As writes this notebook
        into a different one, where what we remember of the old says nothing.
        """
        if root != self._disk_meta_root:
            return None
        return self._disk_meta.get(key)

    def remember_metadata(self, root: str, key: str, payload: dict) -> None:
        if root != self._disk_meta_root:
            self._disk_meta_root = root
            self._disk_meta = {}
        self._disk_meta[key] = dict(payload)

    def add_section(self, section: Section | None = None) -> Section:
        section = section or Section(title=f"Section {len(self.sections) + 1}")
        self.sections.append(section)
        self.touch()
        return section

    def add_page(
        self, page: Page | None = None, section_uid: str | None = None
    ) -> Page:
        page = page or Page()

        section = None
        if section_uid is not None:
            section = self.find_section(section_uid)
            if section is None:
                raise ValueError(f"Section not found: {section_uid}")
        if section is None:
            if not self.sections:
                section = self.add_section(Section(title="Section 1"))
            else:
                section = self.sections[0]

        section.add_page(page)
        self.touch()
        return page

    def find_section(self, section_uid: str) -> Section | None:
        for section in self.sections:
            if section.uid == section_uid:
                return section
        return None

    def find_page(self, section_uid: str, page_uid: str) -> Page | None:
        section = self.find_section(section_uid)
        if section is None:
            return None

        for page in section.pages:
            if page.uid == page_uid:
                return page
        return None

    def remove_page(self, section_uid: str, page_uid: str) -> bool:
        section = self.find_section(section_uid)
        if section is None:
            return False
        removed = section.remove_page(page_uid)
        if removed:
            self.touch()
        return removed

    # ── Section nesting ──────────────────────────────────────────────
    # `sections` stays a flat list in display order — depth-first, a parent
    # immediately followed by its children — and `parent_uid` says which row is
    # whose. Everything that finds, saves or deletes a section keeps working on
    # the flat list; only the sidebar reads the shape back out.

    def child_sections(self, parent_uid: str | None) -> list[Section]:
        """The sections directly inside *parent_uid*, in notebook order."""
        return [s for s in self.sections if s.parent_uid == parent_uid]

    def section_subtree(self, section_uid: str) -> list[Section]:
        """*section_uid* and everything under it, parents before children."""
        by_parent: dict[str | None, list[Section]] = {}
        for section in self.sections:
            by_parent.setdefault(section.parent_uid, []).append(section)

        root = self.find_section(section_uid)
        if root is None:
            return []
        out: list[Section] = []
        seen: set[str] = set()

        def walk(section: Section) -> None:
            if section.uid in seen:
                return
            seen.add(section.uid)
            out.append(section)
            for child in by_parent.get(section.uid, []):
                walk(child)

        walk(root)
        return out

    def template_for_section(self, section_uid: str) -> str:
        """The template uid new pages in *section_uid* start from, or "".

        A section with no choice of its own follows its parent; "none" stops
        that, so a subsection can opt back out into plain pages.
        """
        section = self.find_section(section_uid)
        seen: set[str] = set()
        while section is not None and section.uid not in seen:
            seen.add(section.uid)
            if section.default_template:
                return "" if section.default_template == "none" else section.default_template
            section = self.find_section(section.parent_uid) if section.parent_uid else None
        return ""

    def can_reparent_section(
        self, section_uid: str, parent_uid: str | None
    ) -> bool:
        """False for the moves that would eat the section: into itself or its own."""
        if parent_uid is None:
            return True
        if parent_uid == section_uid:
            return False
        return not any(s.uid == parent_uid for s in self.section_subtree(section_uid))

    def set_section_parent(self, section_uid: str, parent_uid: str | None) -> bool:
        """Nest *section_uid* under *parent_uid* (None = top level).

        The subtree travels with it and lands last inside its new parent, so
        the flat list stays in the order the sidebar draws it.
        """
        section = self.find_section(section_uid)
        if section is None or section.parent_uid == parent_uid:
            return False
        return self.move_section(section_uid, parent_uid)

    def move_section(
        self,
        section_uid: str,
        parent_uid: str | None,
        before_uid: str | None = None,
    ) -> bool:
        """Put *section_uid* inside *parent_uid*, just ahead of *before_uid*.

        *before_uid* is one of the parent's own subsections; without one the
        section goes last. The subtree travels with it. False if nothing moved.
        """
        section = self.find_section(section_uid)
        if section is None or not self.can_reparent_section(section_uid, parent_uid):
            return False

        moving = self.section_subtree(section_uid)
        moving_uids = {s.uid for s in moving}
        rest = [s for s in self.sections if s.uid not in moving_uids]

        index = next(
            (
                i
                for i, s in enumerate(rest)
                if s.uid == before_uid and s.parent_uid == parent_uid
            ),
            None,
        )
        if index is None and parent_uid is None:
            index = len(rest)
        elif index is None:
            # Past everything already inside the parent, not just past the
            # parent's own row: a new subsection joins the end of the list it
            # is joining, the way a new section joins the end of the notebook.
            index = next(
                (i for i, s in enumerate(rest) if s.uid == parent_uid), len(rest) - 1
            )
            inside = {parent_uid}
            while index + 1 < len(rest) and rest[index + 1].parent_uid in inside:
                index += 1
                inside.add(rest[index].uid)
            index += 1

        reordered = rest[:index] + moving + rest[index:]
        if section.parent_uid == parent_uid and all(
            a is b for a, b in zip(reordered, self.sections)
        ):
            return False
        section.parent_uid = parent_uid
        self.sections = reordered
        section.touch()
        self.touch()
        return True

    def normalize_section_parents(self) -> bool:
        """Cut any parent pointer that does not lead to a top-level section.

        A parent that is not there any more, or a cycle two devices merged into
        being, would hide a whole branch of the notebook from the sidebar. Both
        resolve the same way: the orphan comes back to the top level.

        The link is cut where it is broken, never at the section the walk began
        from, so what stays nested does not depend on section order: with B's
        parent gone, C under B stays under B. A cycle has no broken link, so
        its member first in section order is the one that comes back.
        """
        by_uid = {s.uid: s for s in self.sections}
        order = {s.uid: index for index, s in enumerate(self.sections)}
        changed = False
        for section in self.sections:
            path = [section.uid]
            while parent_uid := by_uid[path[-1]].parent_uid:
                if parent_uid not in by_uid:
                    by_uid[path[-1]].parent_uid = None
                elif parent_uid in path:
                    cycle = path[path.index(parent_uid):]
                    by_uid[min(cycle, key=order.__getitem__)].parent_uid = None
                else:
                    path.append(parent_uid)
                    continue
                changed = True
                break
        return changed

    def remove_section(self, section_uid: str) -> bool:
        for index, section in enumerate(self.sections):
            if section.uid != section_uid:
                continue
            self.sections.pop(index)
            self.touch()
            return True
        return False

    def remove_section_tree(self, section_uid: str) -> list[Section]:
        """Remove a section and everything nested inside it. Outermost first."""
        doomed = self.section_subtree(section_uid)
        if not doomed:
            return []
        doomed_uids = {s.uid for s in doomed}
        self.sections = [s for s in self.sections if s.uid not in doomed_uids]
        self.touch()
        return doomed

    def duplicate_page(self, section_uid: str, page_uid: str) -> Page | None:
        section = self.find_section(section_uid)
        page = self.find_page(section_uid, page_uid)
        if section is None or page is None:
            return None

        duplicate = Page.from_dict(page.to_dict())
        duplicate.notebook_dir = page.notebook_dir
        duplicate.uid = uuid.uuid4().hex[:12]
        duplicate.title = f"{page.title} Copy"
        duplicate.created_at = duplicate.modified_at = time.time()
        section.pages.append(duplicate)
        section.touch()
        self.touch()
        return duplicate

    def move_page_to_section(
        self, page_uid: str, target_section_uid: str, index: int = -1
    ) -> tuple[str, str] | None:
        """Move a page to *target_section_uid*, ahead of the page now at *index*.

        *index* counts the target's pages as they stand before the move; -1
        (or past the end) puts it last.
        """
        target_section = self.find_section(target_section_uid)
        if target_section is None:
            return None

        source_section: Section | None = None
        page_index = -1
        for section in self.sections:
            for i, page in enumerate(section.pages):
                if page.uid == page_uid:
                    source_section = section
                    page_index = i
                    break
            if source_section is not None:
                break

        if source_section is None or page_index < 0:
            return None
        if index < 0 or index > len(target_section.pages):
            index = len(target_section.pages)
        if source_section is target_section:
            if index in (page_index, page_index + 1):
                return source_section.uid, page_uid
            if index > page_index:
                index -= 1

        page = source_section.pages.pop(page_index)
        target_section.pages.insert(index, page)
        source_section.touch()
        target_section.touch()
        self.touch()
        return target_section.uid, page.uid

    def empty_section_uids(self) -> list[str]:
        """Sections holding neither a page nor a subsection.

        A page-less section that still has subsections under it is not empty —
        it is a folder, and sweeping it away would orphan everything in it.
        """
        parents = {s.parent_uid for s in self.sections if s.parent_uid}
        return [
            section.uid
            for section in self.sections
            if not section.pages and section.uid not in parents
        ]

    def remove_empty_sections(self) -> list[str]:
        removed_uids = self.empty_section_uids()
        if not removed_uids:
            return []
        doomed = set(removed_uids)
        self.sections = [s for s in self.sections if s.uid not in doomed]
        self.touch()
        return removed_uids

    def touch(self) -> None:
        self.modified_at = time.time()
        if self._dirty_callback is not None:
            self._dirty_callback()

    def load_page_content(
        self, section_uid: str, page_uid: str, workspace_path: str | object
    ) -> None:
        section = self.find_section(section_uid)
        if section is not None:
            section.load_page_content(page_uid, workspace_path)

    # ── Save gating ──────────────────────────────────────────────────
    def checkpoint_token(self) -> tuple:
        """Fingerprint of exactly what a metadata checkpoint writes.

        ``save_workspace_metadata_checkpoint`` persists workspace.json and one
        section.json per section, and nothing else. This mirrors those payloads
        field for field, so an unchanged token means the checkpoint would write
        byte-identical files — which is why autosave can skip it outright.
        """
        return (
            self.uid,
            self.title,
            self.created_at,
            self.modified_at,
            tuple(
                (
                    section.uid,
                    section.title,
                    section.created_at,
                    section.modified_at,
                    section.hidden,
                    section.parent_uid,
                    section.default_template,
                    tuple(page.uid for page in section.pages),
                )
                for section in self.sections
            ),
        )

    # ── Serialization ────────────────────────────────────────────────
    def to_dict(self) -> dict:
        return {
            "version": 3,
            "uid": self.uid,
            "title": self.title,
            "created_at": self.created_at,
            "modified_at": self.modified_at,
            "sections": [s.to_dict() for s in self.sections],
        }

    @classmethod
    def from_dict(cls, d: dict) -> Self:
        nb = cls(
            uid=d["uid"],
            title=d.get("title", "Untitled"),
            created_at=d.get("created_at", 0.0),
            modified_at=d.get("modified_at", 0.0),
        )

        version = d.get("version", 1)
        if version >= 2 and "sections" in d:
            nb.sections = [Section.from_dict(sd) for sd in d.get("sections", [])]
            return nb

        pages = [Page.from_dict(pd) for pd in d.get("pages", [])]
        if pages:
            section = Section(title="Section 1")
            section.pages = pages
            section.touch()
            nb.sections = [section]

        return nb
