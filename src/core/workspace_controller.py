"""The workspace: which folder is open, what is in it, and what changed on disk.

First of the controllers the two shells share. The window used to own this — it
opened folders, looked pages up, and took the writes another device made — and
none of that is window work. What is left in the shell is the part that is
genuinely a window's: showing a message, refreshing a sidebar, putting a
reloaded page back on a canvas.

The rule that keeps it that way: **this module decides what happened, the shell
decides what to say about it.** Every path that used to raise a dialog mid-way
returns an outcome instead, so a compact shell can answer the same question with
a bottom sheet, and a test can answer it with nothing at all. Where a decision
genuinely belongs to the user — "this folder already has a notebook, open it?" —
the shell asks *before* calling in, with :meth:`WorkspaceController.holds_workspace`
to tell it whether the question applies.

Nothing here imports a widget, and that is worth keeping true.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable, Iterator

from PySide6.QtCore import QSettings

from . import platform_paths
from .workspace_watcher import read_metadata
from ..io import sync
from ..io.file_io import load_workspace, refresh_workspace_metadata, save_workspace
from ..model.notebook import Notebook
from ..model.page import NEW_PAGE_LAYOUT, Page
from ..model.section import Section

# Files a folder can contain and still count as empty enough to become a new
# workspace: every desktop leaves at least one of these lying around, and
# Syncthing marks a folder it shares before anything has arrived in it.
_JUNK_FILES = {".DS_Store", "Thumbs.db", ".stfolder", ".stignore", ".stversions"}


class Opened(Enum):
    """How opening a particular folder went."""

    LOADED = "loaded"
    CREATED = "created"
    LOAD_FAILED = "load_failed"
    #: Not a workspace, and not empty enough to become one.
    NOT_A_WORKSPACE = "not_a_workspace"


@dataclass
class OpenResult:
    outcome: Opened
    error: str = ""
    #: The folder holds legacy .note files — the shell points at the importer.
    has_legacy_notes: bool = False

    @property
    def ok(self) -> bool:
        return self.outcome in (Opened.LOADED, Opened.CREATED)


class WorkspaceController:
    """The open notebook and the folder it lives in."""

    def __init__(self) -> None:
        self.notebook: Notebook | None = None
        self.path: str | None = None

    # ── Opening ──────────────────────────────────────────────────────

    @staticmethod
    def holds_workspace(directory: Path) -> bool:
        """Whether *directory* already contains a notebook."""
        return (directory / "workspace.json").is_file()

    @staticmethod
    def is_empty_enough(directory: Path) -> bool:
        """Whether *directory* could become a new workspace."""
        try:
            return not any(
                entry.name not in _JUNK_FILES for entry in directory.iterdir()
            )
        except OSError:
            return False

    def open(self, directory: Path) -> OpenResult:
        """Open *directory* as a workspace, or make it into one if it is empty.

        A folder that already holds a notebook is opened without asking. The
        question of whether the user *meant* to open an existing one belongs to
        the caller — see :meth:`holds_workspace`. Nothing changes on failure.
        """
        if self.holds_workspace(directory):
            try:
                notebook = load_workspace(directory)
            except Exception as exc:
                return OpenResult(Opened.LOAD_FAILED, str(exc))
            self.adopt(directory, notebook)
            return OpenResult(Opened.LOADED)

        if not self.is_empty_enough(directory):
            return OpenResult(
                Opened.NOT_A_WORKSPACE,
                has_legacy_notes=any(directory.glob("*.note")),
            )

        # The default folder's name is a path, not a name anybody chose; on the
        # first launch it would title the notebook "Penultimate".
        if directory.name in (
            platform_paths.WORKSPACE_DIR_NAME,
            platform_paths.LEGACY_WORKSPACE_DIR_NAME,
        ):
            title = "My Notebook"
        else:
            title = directory.name or "New Notebook"
        notebook = default_notebook(title)
        save_workspace(directory, notebook)
        self.adopt(directory, notebook)
        return OpenResult(Opened.CREATED)

    def adopt(self, directory: Path | str, notebook: Notebook) -> None:
        self.notebook = notebook
        self.path = str(directory)

    def remember_path(self) -> None:
        """Persist the open folder as the one to restore next launch."""
        if self.path:
            QSettings("Penultimate", "NoteTaking").setValue(
                "last_workspace_path", self.path
            )

    # ── Finding things in the notebook ───────────────────────────────
    # "Where is this page?" is a question about the open notebook, and this is
    # the half that owns it. The alternative was the same five-line scan copied
    # into every controller that needs one, which is how two of them end up
    # disagreeing about what a hidden section is.

    def find_section(self, section_uid: str) -> Section | None:
        return self.notebook.find_section(section_uid) if self.notebook else None

    def find_page(self, section_uid: str, page_uid: str) -> Page | None:
        """The page at a known location, or None if either half is wrong."""
        if self.notebook is None:
            return None
        return self.notebook.find_page(section_uid, page_uid)

    def locate_page(self, page_uid: str) -> tuple[str, str] | None:
        """Search every section for a page: the pair a sidebar selects by."""
        for section, page in self.pages():
            if page.uid == page_uid:
                return section.uid, page.uid
        return None

    def pages(self) -> Iterator[tuple[Section, Page]]:
        """Every page in the notebook, with the section it sits in."""
        if self.notebook is None:
            return
        for section in self.notebook.sections:
            for page in section.pages:
                yield section, page

    # ── Pages, by the file behind them ───────────────────────────────

    def page_for_file(self, path: Path) -> Page | None:
        target = str(path.resolve())
        return next(
            (page for _, page in self.pages() if page.file_path == target), None
        )

    def held_page_stamp(self, path: Path):
        """What we hold for a page file — the watcher's "is this ours?"."""
        page = self.page_for_file(path)
        if page is None:
            return None
        return (page.disk_stamp, page.disk_digest)

    # ── The folder changing under us ─────────────────────────────────
    # The workspace is a directory of small files precisely so it can be put
    # in Syncthing, Dropbox or Nextcloud without a sync service of our own.
    # What that costs is this section: another device's writes arrive as file
    # changes, and the app has to take them rather than carry on from a copy
    # of the folder that is no longer true.

    def refresh_page(self, page: Page) -> bool:
        """Re-read a page's own file into it, content and all."""
        data = read_metadata(Path(page.file_path)) if page.file_path else None
        if data is None:
            return False
        page.apply_stub_fields(data)
        page.is_loaded = False
        page.load_content(self.path)
        return True

    def restub_page(self, page: Page, path: Path) -> bool:
        """Put a page nobody is looking at back to a lazy stub of the new file.

        Cheaper than reloading it, and it is what keeps the stale copy in
        memory from being written back over the new one: a stub has nothing to
        write, and the next open reads the file as it now stands.
        """
        data = read_metadata(path)
        if data is None:
            return False
        page.apply_stub_fields(data)
        page.strokes = []
        page.text_boxes = []
        page.media_items = []
        page.frames = []
        page.is_loaded = False
        page.disk_stamp = sync.file_stamp(path)
        page.disk_digest = sync.file_digest(path)
        return True

    def reconcile_structure(self, is_open: Callable[[Page], bool]) -> bool:
        """Pages or sections came or went in the folder — or were renamed or
        reordered there, which is the same signal and the same answer.

        A diff against what we hold rather than a fresh load_workspace(): the
        ordinary case is that *we* were the writer, and a page we just created
        is already both on disk and in the notebook, so comparing the two makes
        our own work a no-op — no muting the watcher around every operation.
        *is_open* says which pages are on a canvas: those are never dropped.

        Returns whether anything actually moved, so the shell knows whether it
        has a sidebar to refresh.
        """
        if not self.path or self.notebook is None:
            return False
        root = Path(self.path)
        if not root.is_dir():
            return False

        changed = False
        by_uid = {section.uid: section for section in self.notebook.sections}
        seen_sections: set[str] = set()

        for child in sync.section_dirs(root):
            meta = read_metadata(child / "section.json")
            if meta is None:
                continue
            uid = meta.get("uid") or child.name
            seen_sections.add(uid)
            section = by_uid.get(uid)
            if section is None:
                section = Section(
                    uid=uid,
                    title=meta.get("title", "Untitled Section"),
                    created_at=meta.get("created_at", 0.0),
                    modified_at=meta.get("modified_at", 0.0),
                    hidden=bool(meta.get("hidden", False)),
                )
                self.notebook.sections.append(section)
                by_uid[uid] = section
                changed = True
            if self._reconcile_section_pages(section, child, meta, is_open):
                changed = True

        for section in list(self.notebook.sections):
            if section.uid in seen_sections:
                continue
            if any(is_open(page) for page in section.pages):
                continue
            # A page with no file was made here and not written yet — it is not
            # missing from disk, it has never been there.
            if all(page.file_path for page in section.pages):
                self.notebook.sections.remove(section)
                changed = True

        # Last, so a section that only just arrived can still be placed by the
        # order the file it came with names.
        if refresh_workspace_metadata(root, self.notebook):
            changed = True

        return changed

    def _reconcile_section_pages(
        self,
        section: Section,
        section_dir: Path,
        meta: dict,
        is_open: Callable[[Page], bool],
    ) -> bool:
        """Add pages that arrived in *section_dir*, drop ones that left."""
        on_disk: dict[str, tuple[Path, dict]] = {}
        for path in sync.page_files(section_dir):
            data = read_metadata(path)
            uid = (data or {}).get("uid")
            if uid:
                on_disk[uid] = (path, data)

        # Where the section.json that came with them says they go. Appending
        # instead would read, to the next merge of that file, as a place
        # somebody here chose for them — see sync.merge_metadata.
        order = meta.get("page_order") or []
        rank = {uid: index for index, uid in enumerate(order)}
        here = {page.uid for page in section.pages}
        arrived = sorted(
            (uid for uid in on_disk if uid not in here),
            key=lambda uid: rank.get(uid, len(rank)),
        )

        changed = bool(arrived)
        for uid in arrived:
            path, data = on_disk[uid]
            page = Page(uid=uid)
            page.apply_stub_fields(data)
            page.file_path = str(path.resolve())
            page.is_loaded = False
            page.disk_stamp = sync.file_stamp(path)
            page.disk_digest = sync.file_digest(path)
            place = rank.get(uid, len(rank))
            at = next(
                (
                    index
                    for index, held in enumerate(section.pages)
                    if rank.get(held.uid, -1) > place
                ),
                len(section.pages),
            )
            section.pages.insert(at, page)

        for page in list(section.pages):
            if page.uid in on_disk or not page.file_path:
                continue
            if is_open(page):
                continue
            section.pages.remove(page)
            changed = True
        return changed


def default_notebook(title: str) -> Notebook:
    """A notebook with somewhere to write in it — one section, one page."""
    notebook = Notebook(title=title)
    section = notebook.add_section(Section(title="Section 1"))
    notebook.add_page(Page(title="Page 1", layout=NEW_PAGE_LAYOUT), section_uid=section.uid)
    return notebook
