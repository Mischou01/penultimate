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

    def remove_section(self, section_uid: str) -> bool:
        for index, section in enumerate(self.sections):
            if section.uid != section_uid:
                continue
            self.sections.pop(index)
            self.touch()
            return True
        return False

    def duplicate_page(self, section_uid: str, page_uid: str) -> Page | None:
        section = self.find_section(section_uid)
        page = self.find_page(section_uid, page_uid)
        if section is None or page is None:
            return None

        duplicate = Page.from_dict(page.to_dict())
        duplicate.uid = uuid.uuid4().hex[:12]
        duplicate.title = f"{page.title} Copy"
        section.pages.append(duplicate)
        section.touch()
        self.touch()
        return duplicate

    def move_page_to_section(
        self, page_uid: str, target_section_uid: str
    ) -> tuple[str, str] | None:
        target_section = self.find_section(target_section_uid)
        if target_section is None:
            return None

        source_section: Section | None = None
        page_index = -1
        for section in self.sections:
            for index, page in enumerate(section.pages):
                if page.uid == page_uid:
                    source_section = section
                    page_index = index
                    break
            if source_section is not None:
                break

        if source_section is None or page_index < 0:
            return None
        if source_section.uid == target_section_uid:
            return source_section.uid, page_uid

        page = source_section.pages.pop(page_index)
        target_section.pages.append(page)
        source_section.touch()
        target_section.touch()
        self.touch()
        return target_section.uid, page.uid

    def remove_empty_sections(self) -> list[str]:
        removed_uids = [section.uid for section in self.sections if not section.pages]
        if not removed_uids:
            return []
        self.sections = [section for section in self.sections if section.pages]
        self.touch()
        return removed_uids

    def touch(self) -> None:
        self.modified_at = time.time()
        callback = getattr(self, "_dirty_callback", None)
        if callback is not None:
            callback()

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
