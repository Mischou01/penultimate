"""Where notes come in from, and how they land in the open notebook.

One entry in :data:`SOURCES` per format we can read. The chooser in the main
window is drawn from that list rather than from a hand-written menu, so a new
format is one entry plus a reader — the UI needs no changes to offer it.

An import never replaces the open notebook. It arrives as new sections beside
what is already there, which is the only shape in which importing a folder of
253 files means anything: the second file must not discard the first.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from ..model.notebook import Notebook
from ..model.page import Page
from ..model.section import Section


@dataclass(frozen=True)
class ImportSource:
    """One format the app can read notes out of."""

    key: str
    label: str  # what the chooser lists
    note: str  # the dim line under it
    suffixes: tuple[str, ...]  # what a file of this format is called
    dialog_filter: str  # for QFileDialog

    @property
    def glob(self) -> tuple[str, ...]:
        return tuple(f"*{suffix}" for suffix in self.suffixes)


SOURCES: list[ImportSource] = [
    ImportSource(
        key="xopp",
        label="Xournal++",
        note="Handwriting, highlighter, text and PDF backgrounds",
        suffixes=(".xopp",),
        dialog_filter="Xournal++ notes (*.xopp)",
    ),
    ImportSource(
        key="note",
        label="Penultimate notebook",
        note="A .note bundle written by an older version",
        suffixes=(".note",),
        dialog_filter="Penultimate notebooks (*.note)",
    ),
]


def source_for(key: str) -> ImportSource | None:
    return next((source for source in SOURCES if source.key == key), None)


@dataclass
class ImportResult:
    sections: list[Section] = field(default_factory=list)
    files: int = 0
    failures: list[tuple[str, str]] = field(default_factory=list)  # (name, reason)

    @property
    def pages(self) -> int:
        return sum(len(section.pages) for section in self.sections)


def find_files(source: ImportSource, folder: Path) -> list[Path]:
    """Every file of this format under *folder*, deepest paths last."""
    found: list[Path] = []
    for pattern in source.glob:
        found.extend(path for path in folder.rglob(pattern) if path.is_file())
    return sorted(set(found))


def common_root(paths: list[Path]) -> Path:
    """The deepest folder that contains every one of *paths*.

    What bounds asset reading for files picked by hand: they can come from
    anywhere, and each one's PDF background is named by a path that may point
    outside its own folder.
    """
    if not paths:
        return Path.cwd()
    folders = [path.parent.resolve().parts for path in paths]
    shared: list[str] = []
    for group in zip(*folders):
        if len(set(group)) != 1:
            break
        shared.append(group[0])
    return Path(*shared) if shared else paths[0].parent.resolve()


def read_files(
    source: ImportSource,
    paths: Iterable[Path],
    *,
    root: Path,
    on_progress: Callable[[int, int, str], None] | None = None,
) -> ImportResult:
    """Read *paths* into sections, one per folder they came from.

    A folder is the only grouping the source gives us that means anything —
    it is how the notes were filed in the first place — so ``physics/`` becomes
    a section called physics, and its files become that section's pages in
    name order. One file's pages stay together and in order inside it.

    A file that cannot be read is recorded and stepped over: half of a folder
    is worth having, and the report names what did not arrive.
    """
    paths = list(paths)
    result = ImportResult(files=len(paths))
    sections: dict[str, Section] = {}
    shared = _shared_depth(paths, root)

    for index, path in enumerate(paths):
        if on_progress is not None:
            on_progress(index, len(paths), path.name)
        try:
            pages = _read_one(source, path, root)
        except Exception as exc:  # a bad file must not take the folder with it
            result.failures.append((path.name, _reason(exc)))
            continue

        title = _section_title(path.parent, root, shared)
        section = sections.get(title)
        if section is None:
            section = Section(title=title)
            sections[title] = section
            result.sections.append(section)
        for page in pages:
            section.add_page(page)

    result.sections = [section for section in result.sections if section.pages]
    return result


def _read_one(source: ImportSource, path: Path, root: Path) -> list[Page]:
    if source.key == "xopp":
        from .xopp_import import read_xopp_pages

        pages = list(read_xopp_pages(path, media_root=root))
        return _title_pages(pages, path.stem)

    if source.key == "note":
        from .file_io import load_notebook

        notebook = load_notebook(path)
        pages = [page for section in notebook.sections for page in section.pages]
        # A .note's pages are already named; only fall back to the file's own
        # name for the ones that never were.
        for number, page in enumerate(pages, start=1):
            if not (page.title or "").strip():
                page.title = _numbered(path.stem, number, len(pages))
        return pages

    raise ValueError(f"No reader for {source.key}")


def _title_pages(pages: list[Page], stem: str) -> list[Page]:
    for number, page in enumerate(pages, start=1):
        page.title = _numbered(stem, number, len(pages))
    return pages


def _numbered(stem: str, number: int, total: int) -> str:
    return stem if total <= 1 else f"{stem} — {number}"


def _shared_depth(paths: list[Path], root: Path) -> int:
    """How many leading folders every file has in common.

    Importing ``notes/`` when everything inside it lives under ``Q12/`` should
    not name every section "Q12 · something" — the part they all share tells
    the reader nothing. The last shared folder is always left standing, so
    files sitting directly in it still have a name to land under.
    """
    root = root.resolve()
    folders: list[tuple[str, ...]] = []
    for path in paths:
        try:
            folders.append(path.parent.resolve().relative_to(root).parts)
        except ValueError:
            return 0
    if not folders:
        return 0
    shortest = min(len(parts) for parts in folders)
    if shortest == 0:
        return 0
    depth = 0
    while depth < shortest and len({parts[depth] for parts in folders}) == 1:
        depth += 1
    return min(depth, shortest - 1)


def _section_title(folder: Path, root: Path, shared: int = 0) -> str:
    """Name a section after the folder its pages were filed in.

    Nested folders keep their parents in the name, because two subjects in two
    years are otherwise both called "notes" and land in one heap.
    """
    try:
        parts = folder.resolve().relative_to(root.resolve()).parts[shared:]
    except ValueError:
        return folder.name or "Imported"
    if not parts:
        return folder.name or root.name or "Imported"
    # A separator a directory name may not contain — section titles become
    # directory names, and "/" is stripped out of those.
    return " · ".join(parts)


def merge_into(notebook: Notebook, sections: list[Section]) -> None:
    """Append *sections* to *notebook*, re-keying anything that would collide.

    Importing the same file twice is an ordinary thing to do by accident, and
    two pages sharing a uid is not survivable: the model is addressed by uid
    throughout, so the second would shadow the first everywhere from the
    sidebar to undo. Uids are kept where they are unique — a legacy notebook's
    internal links are by uid too — and replaced only where they clash.
    """
    taken = {section.uid for section in notebook.sections}
    taken |= {page.uid for section in notebook.sections for page in section.pages}

    for section in sections:
        if section.uid in taken:
            section.uid = uuid.uuid4().hex[:12]
        taken.add(section.uid)
        for page in section.pages:
            if page.uid in taken:
                page.uid = uuid.uuid4().hex[:12]
            taken.add(page.uid)
        notebook.sections.append(section)
    notebook.touch()


def _reason(exc: Exception) -> str:
    text = str(exc).strip()
    return text or exc.__class__.__name__
