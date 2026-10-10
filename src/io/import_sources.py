"""Where notes come in from, and how they land in the open notebook.

One entry in :data:`SOURCES` per format we can read. The chooser in the main
window is drawn from that list rather than from a hand-written menu, so a new
format is one entry plus a reader — the UI needs no changes to offer it.

An import never replaces the open notebook. It arrives as new sections beside
what is already there, which is the only shape in which importing a folder of
253 files means anything: the second file must not discard the first.
"""

from __future__ import annotations

import ctypes
import os
import re
import struct
import sys
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time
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
    root: Path
    notes: list[tuple[Path, Page]] = field(default_factory=list)  # (file, note)
    files: int = 0
    failures: list[tuple[str, str]] = field(default_factory=list)  # (name, reason)
    # Every PDF a note drew a background from — already inside a note, so
    # importing it again on its own would only say the same thing twice.
    pdfs_used: set[Path] = field(default_factory=set)

    @property
    def pages(self) -> int:
        return len(self.notes)


def find_files(source: ImportSource, folder: Path) -> list[Path]:
    """Every file of this format under *folder*, deepest paths last."""
    return _walk(folder, source.suffixes)


def loose_pdfs(result: ImportResult) -> list[Path]:
    """PDFs under the import's folder that no imported note was drawn on.

    Not those sitting in a container — a folder that only holds the folders
    that became sections. One there (a term's exam plan beside the course
    folders) would turn the container into a section and push every course
    one level down.
    """
    root = result.root.resolve()
    used = {path.resolve() for path in result.pdfs_used}
    note_dirs = {path.parent.resolve() for path, _ in result.notes}
    containers = {
        parent
        for folder in note_dirs
        for parent in folder.parents
        if parent == root or root in parent.parents
    } - note_dirs
    return [
        path
        for path in _walk(root, (".pdf",))
        if path.resolve() not in used and path.parent.resolve() not in containers
    ]


def _walk(folder: Path, suffixes: tuple[str, ...]) -> list[Path]:
    """Files under *folder* ending in one of *suffixes*, any case.

    Hidden files are left out, except an autosave whose note is gone, which
    is then the only copy of it. Hidden folders and Python environments are not notes, and a notes folder
    with a project in it can hold tens of thousands of files in them — a
    matplotlib install alone ships a dozen PDFs.
    """
    found: list[Path] = []
    for current, dirs, files in os.walk(folder):
        dirs[:] = [
            name
            for name in dirs
            if not name.startswith(".")
            and name not in _NOT_NOTES
            and not (Path(current) / name / "pyvenv.cfg").exists()
        ]
        found.extend(
            Path(current) / name
            for name in files
            if name.lower().endswith(suffixes)
            and (not name.startswith(".") or _orphaned_autosave(Path(current) / name))
        )
    return sorted(found)


_NOT_NOTES = frozenset({"__pycache__", "node_modules", "site-packages"})
_AUTOSAVE = ".autosave"


def _orphaned_autosave(path: Path) -> bool:
    """Xournal++ keeps ``.name.autosave.xopp`` beside ``name.xopp``."""
    return path.stem.endswith(_AUTOSAVE) and not (
        path.with_name(note_name(path) + path.suffix).exists()
    )


def note_name(path: Path) -> str:
    """The name a note goes by: an autosave's is its original's."""
    stem = path.stem
    if stem.startswith(".") and stem.endswith(_AUTOSAVE):
        return stem[1 : -len(_AUTOSAVE)]
    return stem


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
    into: ImportResult | None = None,
) -> ImportResult:
    """Read *paths* into notes — one per file — adding to *into* if given.

    A file that cannot be read is recorded and stepped over: half of a folder
    is worth having, and the report names what did not arrive.
    """
    paths = list(paths)
    result = into if into is not None else ImportResult(root=root)
    result.files += len(paths)

    for index, path in enumerate(paths):
        if on_progress is not None:
            on_progress(index, len(paths), path.name)
        try:
            pages = _read_one(source, path, root, result.pdfs_used)
        except Exception as exc:  # a bad file must not take the folder with it
            result.failures.append((path.name, _reason(exc)))
            continue
        result.notes.extend((path, page) for page in pages)
    return result


def build_sections(result: ImportResult) -> list[Section]:
    """File the notes into sections shaped like the folders they came from.

    A folder holding notes is a section, and every folder below it with notes
    somewhere inside is a subsection. A folder above all of that, holding only
    other folders (``Q12/`` with a folder per course), is a container and not
    a section itself: its folders stand at the top. Notes in a section run
    oldest first; sections sit in name order. Depth-first, as
    ``Notebook.sections`` keeps them.
    """
    root = result.root.resolve()
    by_folder: dict[tuple[str, ...], list[Page]] = {}
    for path, page in result.notes:
        try:
            key = path.parent.resolve().relative_to(root).parts
        except ValueError:
            key = (path.parent.name,)
        by_folder.setdefault(key, []).append(page)

    folders = {key[:depth] for key in by_folder for depth in range(len(key) + 1)}
    sections: dict[tuple[str, ...], Section] = {}
    ordered: list[Section] = []
    for key in sorted(folders, key=lambda parts: [part.casefold() for part in parts]):
        if not any(key[:depth] in by_folder for depth in range(len(key) + 1)):
            continue  # a container: nothing filed at or above it
        parent = sections.get(key[:-1]) if key else None
        section = Section(
            title=key[-1] if key else (root.name or "Imported"),
            parent_uid=parent.uid if parent else None,
        )
        pages = by_folder.get(key, [])
        pages.sort(key=lambda page: (page.created_at, page.title.casefold()))
        for page in pages:
            section.add_page(page)
        sections[key] = section
        ordered.append(section)
    return ordered


def _read_one(
    source: ImportSource, path: Path, root: Path, pdfs_used: set[Path]
) -> list[Page]:
    if path.suffix.lower() == ".pdf":
        from .pdf_import import read_pdf_note

        return [_dated(read_pdf_note(path), path)]

    if source.key == "xopp":
        from .xopp_import import read_xopp_note

        note = read_xopp_note(path, media_root=root, pdfs_used=pdfs_used)
        note.title = note_name(path)
        return [_dated(note, path)]

    if source.key == "note":
        from .file_io import load_notebook

        notebook = load_notebook(path)
        pages = [page for section in notebook.sections for page in section.pages]
        # A .note's pages are already named; only fall back to the file's own
        # name for the ones that never were.
        for number, page in enumerate(pages, start=1):
            if not (page.title or "").strip():
                page.title = path.stem if len(pages) <= 1 else f"{path.stem} — {number}"
        return pages

    raise ValueError(f"No reader for {source.key}")


def _dated(page: Page, path: Path) -> Page:
    """Stamp *page* with when its file was written, not when it was imported."""
    page.created_at, page.modified_at = file_dates(path)
    return page


def file_dates(path: Path) -> tuple[float, float]:
    """(created, modified) for *path*.

    A date written in the file name wins: it is the day the note was for,
    and survives the copies and later edits that move the file's own times.
    Otherwise created is the earlier of birth time and modified time. A copy —
    off another disk, out of a sync client — is born the day it was copied,
    but usually keeps the modified time it came with, and a file cannot have
    been written before it existed. Where no birth time is to be had, modified
    it is.
    """
    stat = path.stat()
    birth = getattr(stat, "st_birthtime", None) or _statx_birthtime(path)
    created = min(birth, stat.st_mtime) if birth else stat.st_mtime
    named = name_date(note_name(path))
    if named is not None and date.fromtimestamp(created) != named:
        created = datetime.combine(named, time()).timestamp()
    return created, stat.st_mtime


# 12.01.2026, 19.01.26, 2026-01-12 — never a chapter number like 05.3.1 or 4.12.
_NAME_DATE = re.compile(
    r"(?<![\d.])(?:(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})|(\d{4})-(\d{2})-(\d{2}))(?![\d.])"
)


def name_date(stem: str) -> date | None:
    """The first real date written in a file name, if any."""
    for match in _NAME_DATE.finditer(stem):
        day, month, year, iso_year, iso_month, iso_day = match.groups()
        if iso_year:
            year, month, day = iso_year, iso_month, iso_day
        elif len(year) == 2:
            year = "20" + year
        try:
            return date(int(year), int(month), int(day))
        except ValueError:
            continue
    return None


def _statx_birthtime(path: Path) -> float | None:
    """Linux keeps birth times, but ``os.stat`` does not report them before
    Python 3.15 — ``statx`` through libc does."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        buffer = ctypes.create_string_buffer(256)  # sizeof(struct statx)
        if libc.statx(_AT_FDCWD, os.fsencode(path), 0, _STATX_BTIME, buffer) != 0:
            return None
        mask = struct.unpack_from("I", buffer, 0)[0]
        if not mask & _STATX_BTIME:
            return None
        seconds, nanoseconds = struct.unpack_from("qI", buffer, _STX_BTIME_OFFSET)
        return seconds + nanoseconds / 1e9 if seconds > 0 else None
    except (AttributeError, OSError):
        return None


_AT_FDCWD = -100
_STATX_BTIME = 0x800
_STX_BTIME_OFFSET = 80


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
