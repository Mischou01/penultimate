"""The trash: what was deleted, how long it stays, and putting it back.

Second of the shared controllers. The window used to do the restore itself —
read the entry, rebuild a Page or a Section out of JSON, find somewhere to put
it, write it, and raise a dialog at each place that could go wrong. None of
that is window work; only the dialogs were.

The seam is the one :mod:`.workspace_controller` set: **this module decides
what happened, the shell decides what to say about it.** A restore that cannot
find its entry returns :attr:`Restore.GONE` rather than raising a message box,
so the compact shell can answer with a toast and a test can answer with
nothing. The one question that is genuinely the user's — "permanently delete
this, are you sure?" — is asked by the shell *before* calling in, which is why
:meth:`TrashController.discard` and :meth:`TrashController.empty` do the deed
without asking.

Restoring is deliberately forgiving. A page whose section went with it lands
in one named after where it came from; an entry that is already back is left
alone rather than duplicated. Trash holds the only remaining copy of what is in
it, so the failure that matters is losing it, not putting it somewhere slightly
unexpected.

Nothing here imports a widget.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum

from ..io.file_io import save_page, save_workspace_metadata_checkpoint
from ..io.template_rules import list_rules, rule_from_dict, save_rule
from ..io.templates import put_back_template
from ..io.trash import (
    discard_entry,
    empty_trash,
    list_entries,
    purge_expired,
    read_entry,
)
from ..model.notebook import Notebook
from ..model.page import Page
from ..model.section import Section

#: Where a page goes when the section it was deleted from is gone too. The
#: loader already models a section named after the entry, so this is a title
#: rather than a special case.
_FALLBACK_SECTION_TITLE = "Recovered"


class Restore(Enum):
    """How putting one entry back went."""

    DONE = "done"
    #: The entry is no longer in the trash — emptied, purged, or restored twice.
    GONE = "gone"
    #: The entry is there and could not be turned back into a page or section.
    UNREADABLE = "unreadable"


@dataclass
class RestoreResult:
    outcome: Restore
    #: Where the restored thing now lives, for a shell that wants to select it.
    #: A section with no pages in it restores to a section_uid and no page.
    section_uid: str | None = None
    page_uid: str | None = None
    template_uid: str = ""

    @property
    def ok(self) -> bool:
        return self.outcome is Restore.DONE

    @property
    def location(self) -> tuple[str, str] | None:
        """The pair `sidebar.select_page` wants, or None if there is no page."""
        if self.section_uid is None or self.page_uid is None:
            return None
        return self.section_uid, self.page_uid


class TrashController:
    """Deleted pages and sections, and the way back from there.

    Holds no state of its own: the workspace path and the live notebook are
    read through callables so this controller never goes stale when the shell
    opens a different folder.
    """

    def __init__(self, workspace) -> None:
        #: The :class:`~.workspace_controller.WorkspaceController` this reads
        #: the open folder and notebook from. Anything with `.path` and
        #: `.notebook` will do, which is what the tests hand it.
        self._workspace = workspace

    # ── What is in there ─────────────────────────────────────────────

    @property
    def _path(self) -> str | None:
        return self._workspace.path

    @property
    def _notebook(self) -> Notebook | None:
        return self._workspace.notebook

    def entries(self) -> list[dict]:
        """Everything in the trash, newest first. Empty with no workspace."""
        return list_entries(self._path) if self._path else []

    def count(self) -> int:
        return len(self.entries())

    def purge_expired(self, retention_days: int) -> None:
        """Age out entries past *retention_days*. A no-op with no workspace."""
        if self._path:
            purge_expired(self._path, retention_days)

    def entry_title(self, uid: str) -> str:
        """What to call an entry in a confirmation the shell is about to show."""
        entry = read_entry(self._path, uid) if self._path else None
        return (entry or {}).get("title", "this item")

    # ── Back out again ───────────────────────────────────────────────

    def restore(self, uid: str) -> RestoreResult:
        """Put one entry back into the live notebook and onto disk."""
        if not self._path or self._notebook is None:
            return RestoreResult(Restore.GONE)
        entry = read_entry(self._path, uid)
        if entry is None:
            return RestoreResult(Restore.GONE)

        if entry.get("kind") == "template":
            return self._restore_template(uid, entry)
        restored = (
            self._restore_section(entry)
            if entry.get("kind") == "section"
            else self._restore_page(entry)
        )
        if restored is None:
            return RestoreResult(Restore.UNREADABLE)

        # Only now: an entry whose restore failed is the last copy of it, and
        # must stay in the trash for a second try.
        discard_entry(self._path, uid)
        save_workspace_metadata_checkpoint(self._path, self._notebook)
        section_uid, page_uid = restored
        return RestoreResult(Restore.DONE, section_uid, page_uid)

    def _restore_template(self, uid: str, entry: dict) -> RestoreResult:
        """The template, the sections that started from it where they have not
        been given another since, and the times it started by itself."""
        data = entry.get("template")
        if not isinstance(data, dict) or not data.get("name"):
            return RestoreResult(Restore.UNREADABLE)
        put_back_template(self._path, uid, data)
        for section_uid in entry.get("sections") or ():
            section = self._notebook.find_section(section_uid)
            if section is not None and not section.default_template:
                section.default_template = uid
        there = {rule.uid for rule in list_rules(self._path)}
        for kept in entry.get("rules") or ():
            rule = rule_from_dict(kept.get("uid", ""), kept)
            if rule is not None and rule.uid and rule.uid not in there:
                # From now on, not for what came round while it was away.
                now = datetime.now().isoformat()
                save_rule(self._path, replace(rule, done=now))
        discard_entry(self._path, uid)
        save_workspace_metadata_checkpoint(self._path, self._notebook)
        return RestoreResult(Restore.DONE, template_uid=uid)

    def _restore_page(self, entry: dict) -> tuple[str, str | None] | None:
        page_dict = entry.get("page")
        if not isinstance(page_dict, dict):
            return None
        try:
            page = Page.from_dict(page_dict)
        except (KeyError, TypeError, ValueError):
            return None

        section = self._section_for(entry)

        # A page uid already present means this was restored twice, or never
        # really left; either way the live copy wins.
        if not any(p.uid == page.uid for p in section.pages):
            index = entry.get("page_index")
            if isinstance(index, int) and 0 <= index <= len(section.pages):
                section.pages.insert(index, page)
                section.touch()
            else:
                section.add_page(page)
        self._notebook.touch()
        save_page(self._path, section.title, page, section.uid)
        return section.uid, page.uid

    def _section_for(self, entry: dict) -> Section:
        """Where a restored page goes: home if it is still there, else near it.

        Rather than guess when the section went too, put the page somewhere
        named after where it came from — and reuse that section on the second
        restore rather than making a pile of them.
        """
        origin_uid = entry.get("section_uid")
        if origin_uid:
            section = self._notebook.find_section(origin_uid)
            if section is not None:
                return section
        title = entry.get("section_title") or _FALLBACK_SECTION_TITLE
        existing = next(
            (s for s in self._notebook.sections if s.title == title), None
        )
        return existing or self._notebook.add_section(Section(title=title))

    def _restore_section(self, entry: dict) -> tuple[str, str | None] | None:
        section_dict = entry.get("section")
        if not isinstance(section_dict, dict):
            return None
        try:
            section = Section.from_dict({**section_dict, "pages": []})
        except (KeyError, TypeError, ValueError):
            return None

        pages_by_uid: dict[str, Page] = {}
        for page_dict in entry.get("pages", []):
            try:
                page = Page.from_dict(page_dict)
            except (KeyError, TypeError, ValueError):
                continue
            pages_by_uid[page.uid] = page
        section.pages = [
            pages_by_uid[uid]
            for uid in section_dict.get("page_order", [])
            if uid in pages_by_uid
        ]

        if self._notebook.find_section(section.uid) is not None:
            return None
        self._notebook.add_section(section)
        # A subsection can outlive the section it hung off — deleting a branch
        # trashes every part of it separately, and only this one was asked back.
        # It comes back to the top level rather than to a parent that is gone.
        self._notebook.normalize_section_parents()
        for page in section.pages:
            save_page(self._path, section.title, page, section.uid)
        first = section.pages[0].uid if section.pages else None
        return section.uid, first

    # ── Gone for good ────────────────────────────────────────────────
    # Both of these are irreversible and neither asks. The confirmation is the
    # shell's — it is the half that has a screen to put it on.

    def discard(self, uid: str) -> None:
        """Delete one entry permanently."""
        if self._path:
            discard_entry(self._path, uid)

    def empty(self) -> int:
        """Delete everything in the trash. Returns how many entries went."""
        return empty_trash(self._path) if self._path else 0
