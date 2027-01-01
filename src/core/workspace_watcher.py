"""Noticing that the workspace folder changed under us.

The write guard in src/io/sync.py keeps a synced folder from *losing* an edit.
This is the other half: seeing another device's edit arrive at all, so a page
the user is not currently drawing on updates itself instead of sitting there
stale until the app is restarted.

Two things make this cheaper than it sounds. Directories are watched rather
than files — every writer here, ours and every sync client's, lands a file by
renaming a temp file over it, which replaces the inode and would leave a file
watch pointing at nothing. And the question "did this change?" is answered
against the page models themselves: each one already remembers the stamp and
digest of what it last read or wrote, so our own autosave is recognised as
ours without any bookkeeping on the side.

Changes arrive in bursts — a sync client landing twenty pages fires twenty
directory notifications — so nothing is scanned until the folder has been
quiet for a moment.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal

from ..io import agenda, sync
from ..io.templates import TEMPLATES_DIR

# Long enough that a burst is one scan, short enough that a page edited on the
# tablet is on screen before you wonder whether it worked.
_SETTLE_MS = 700


class WorkspaceWatcher(QObject):
    """Watches one workspace directory and reports what other devices did."""

    # Page files whose bytes on disk are no longer the ones we hold.
    pages_changed = Signal(object)  # list[Path]
    # A page or section appeared or disappeared, or one was renamed/reordered.
    structure_changed = Signal()
    # How many conflict copies are sitting in the workspace, when that moves.
    conflicts_changed = Signal(int)
    # A file landed in assets/. A sync client sends files in no set order, so a
    # page can arrive before the PDF or picture it shows.
    assets_arrived = Signal()
    # Something in the folder was written, by whoever: what sync sends on.
    folder_written = Signal()
    # agenda.json was written: by sync, or by an assistant over MCP.
    agenda_changed = Signal()

    def __init__(
        self,
        page_stamp: Callable[[Path], tuple[tuple[int, int] | None, str | None] | None],
        parent: QObject | None = None,
    ) -> None:
        """*page_stamp* answers "what do we hold for this file?", or None for
        a file no page in the notebook claims."""
        super().__init__(parent)
        self._page_stamp = page_stamp
        self._root: Path | None = None
        self._known_pages: set[str] = set()
        self._meta: dict[str, tuple[int, int]] = {}
        self._conflicts = 0
        self._assets: set[str] = set()
        self._agenda: tuple[int, int] | None = None
        self._enabled = True

        self._watcher = QFileSystemWatcher(self)
        self._watcher.directoryChanged.connect(self._touch)
        self._watcher.fileChanged.connect(self._touch)

        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(_SETTLE_MS)
        self._settle.timeout.connect(self._rescan)

    # ── Lifecycle ────────────────────────────────────────────────────

    def set_workspace(self, path: str | Path | None) -> None:
        """Point at a workspace, or at nothing. Emits no signal for the scan
        that establishes the baseline — everything there is already ours."""
        self._settle.stop()
        watched = self._watcher.directories() + self._watcher.files()
        if watched:
            self._watcher.removePaths(watched)
        self._root = Path(path) if path else None
        self._known_pages = set()
        self._meta = {}
        self._conflicts = 0
        self._assets = set()
        if self._root is not None:
            self._known_pages, self._meta, self._conflicts = self._scan()
            self._assets = self._scan_assets()
            self._agenda = sync.file_stamp(agenda.path_for(self._root))
            self._arm()

    def pause(self) -> None:
        """Stop reacting — for a stretch where we are the one rewriting the
        folder wholesale, such as a Save As."""
        self._enabled = False
        self._settle.stop()

    def resume(self) -> None:
        self._enabled = True
        if self._root is not None:
            self._touch()

    def conflict_count(self) -> int:
        return self._conflicts

    # ── Watching ─────────────────────────────────────────────────────

    def _arm(self) -> None:
        """(Re-)watch the workspace root and every section directory."""
        root = self._root
        if root is None or not root.is_dir():
            return
        wanted = {str(root)}
        wanted.update(str(child) for child in sync.section_dirs(root))
        wanted.update(str(root / name) for name in ("assets", TEMPLATES_DIR) if (root / name).is_dir())
        current = set(self._watcher.directories())
        gone = current - wanted
        if gone:
            self._watcher.removePaths(sorted(gone))
        fresh = wanted - current
        if fresh:
            self._watcher.addPaths(sorted(fresh))

    def _touch(self, _path: str = "") -> None:
        if self._enabled and self._root is not None:
            self._settle.start()

    # ── Scanning ─────────────────────────────────────────────────────

    def _scan(self) -> tuple[set[str], dict[str, tuple[int, int]], int]:
        """The workspace as it sits on disk: page files, metadata stamps,
        conflict-copy count. Reads no page bodies."""
        root = self._root
        pages: set[str] = set()
        meta: dict[str, tuple[int, int]] = {}
        conflicts = 0
        if root is None:
            return pages, meta, conflicts

        stamp = sync.file_stamp(root / "workspace.json")
        if stamp is not None:
            meta["workspace.json"] = stamp

        for child in sync.section_dirs(root):
            stamp = sync.file_stamp(child / "section.json")
            if stamp is not None:
                meta[f"{child.name}/section.json"] = stamp
            try:
                entries = list(child.glob("*.page"))
            except OSError:
                continue
            for path in entries:
                if sync.is_conflict_name(path.name):
                    conflicts += 1
                else:
                    pages.add(str(path))
        return pages, meta, conflicts

    def _scan_assets(self) -> set[str]:
        if self._root is None:
            return set()
        try:
            entries = list((self._root / "assets").iterdir())
        except OSError:
            return set()
        # Dot-names and .tmp are sync clients' half-written files; the real
        # name only appears once the file is whole.
        return {
            entry.name
            for entry in entries
            if not entry.name.startswith(".") and entry.suffix != ".tmp"
        }

    def _rescan(self) -> None:
        if self._root is None or not self._enabled:
            return

        pages, meta, conflicts = self._scan()
        assets = self._scan_assets()
        arrived = bool(assets - self._assets)
        self._assets = assets
        agenda_stamp = sync.file_stamp(agenda.path_for(self._root))
        agenda_moved = agenda_stamp != self._agenda
        self._agenda = agenda_stamp

        changed: list[Path] = []
        for name in sorted(pages):
            path = Path(name)
            held = self._page_stamp(path)
            if held is None:
                continue  # not a page we hold; the structure diff has it
            stamp, digest = held
            if stamp is not None and sync.file_stamp(path) == stamp:
                continue
            # The stamp moved. Only the bytes can say whether that was an edit
            # or a sync client putting the same content back.
            if digest is not None and sync.file_digest(path) == digest:
                continue
            changed.append(path)

        structural = pages != self._known_pages or meta != self._meta
        self._known_pages = pages
        self._meta = meta
        self._arm()

        if changed:
            self.pages_changed.emit(changed)
        if structural:
            self.structure_changed.emit()
        if conflicts != self._conflicts:
            self._conflicts = conflicts
            self.conflicts_changed.emit(conflicts)
        if arrived:
            self.assets_arrived.emit()
        if agenda_moved:
            self.agenda_changed.emit()
        self.folder_written.emit()


def read_metadata(path: Path) -> dict | None:
    """The JSON object in one of the workspace's small files, or None.

    Used for the ``section.json`` of a section that appeared and for the stub
    fields of a page that did — never to pull a page's ink into memory, which
    is the whole point of a lazy stub. So a page is not even read past its
    header: a sync client landing twenty pages sends every page of the section
    through here, and that used to be a notebook's worth of ink read to learn
    a notebook's worth of titles. A ``section.json`` has no header to find and
    is read whole, which is what it is for.
    """
    data = sync.read_page_header(path)
    if data is not None:
        return data
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None
