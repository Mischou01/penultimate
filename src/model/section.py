"""Data model for a notebook section."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Self

from .page import Page


@dataclass
class Section:
    """A section groups related pages inside a notebook."""

    uid: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    title: str = "Untitled Section"
    pages: list[Page] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    modified_at: float = field(default_factory=time.time)
    hidden: bool = False  # storage-only sections (e.g. daily notes) kept out of the sidebar
    # The section this one sits inside, or None for a top-level one. Nesting is
    # this pointer and nothing else: sections stay one flat list in the notebook
    # and one flat row of directories on disk, so a subsection is found, saved,
    # renamed and deleted by exactly the code that already did those things.
    parent_uid: str | None = None
    # The template new pages here start from: a template uid, "none" for plain
    # pages, or "" to follow the parent section (see Notebook.template_for_section).
    default_template: str = ""

    def add_page(self, page: Page | None = None) -> Page:
        page = page or Page()
        self.pages.append(page)
        self.touch()
        return page

    def remove_page(self, page_uid: str) -> bool:
        for index, page in enumerate(self.pages):
            if page.uid != page_uid:
                continue
            self.pages.pop(index)
            self.touch()
            return True
        return False

    def touch(self) -> None:
        self.modified_at = time.time()

    def load_page_content(self, page_uid: str, workspace_path: str | object) -> None:
        for page in self.pages:
            if page.uid == page_uid:
                page.load_content(workspace_path)
                return

    def to_dict(self) -> dict:
        return {
            "uid": self.uid,
            "title": self.title,
            "created_at": self.created_at,
            "modified_at": self.modified_at,
            "hidden": self.hidden,
            "parent_uid": self.parent_uid,
            "default_template": self.default_template,
            "pages": [p.to_dict() for p in self.pages],
        }

    @classmethod
    def from_dict(cls, d: dict) -> Self:
        section = cls(
            uid=d["uid"],
            title=d.get("title", "Untitled Section"),
            created_at=d.get("created_at", 0.0),
            modified_at=d.get("modified_at", 0.0),
            hidden=bool(d.get("hidden", False)),
            parent_uid=d.get("parent_uid") or None,
            default_template=str(d.get("default_template") or ""),
        )
        section.pages = [Page.from_dict(pd) for pd in d.get("pages", [])]
        return section
