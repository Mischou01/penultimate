"""MainWindow's notebook lifecycle.

The first run, opening, switching, renaming, deleting and importing notebooks,
saving and autosave, and owning up when something fails. The state itself lives
in WorkspaceController (core/workspace_controller.py); this is the window's
side: dialogs, the sidebar and the canvas.
"""

from __future__ import annotations

from ...core import feature_use

import json
import shutil
import sys
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QFile, QSettings, Qt
from PySide6.QtWidgets import QApplication, QFileDialog

from ...core import crash_guard, platform_paths, recent_notebooks
from ...core.glass_dialog import (
    glass_choose,
    glass_confirm,
    glass_gauntlet,
    glass_info,
    glass_text,
    glass_warn,
)
from ...core.glass_popup import close_active_popups
from ...core.workspace_controller import Opened, default_notebook
from ...io.file_io import save_page, save_workspace, save_workspace_metadata_checkpoint
from ...io.import_sources import (
    SOURCES,
    ImportResult,
    ImportSource,
    build_sections,
    common_root,
    find_files,
    loose_pdfs,
    merge_into,
    read_files,
    source_for,
)
from ..canvas_panes import CanvasPane



@contextmanager
def _busy_cursor():
    # The override cursor is a stack: restoring more often than we set pops
    # whatever the canvas had put there. Dialogs wait until after it is back.
    QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)
    try:
        yield
    finally:
        QApplication.restoreOverrideCursor()


class NotebookMixin:
    def _init_workspace(self) -> None:
        settings = QSettings("Penultimate", "NoteTaking")
        last = str(settings.value("last_workspace_path", "") or "")
        # A stale last path must not cost the notebooks on the switcher list:
        # the dialog below, cancelled, overwrites it with an empty default.
        candidates = [last] + [entry["path"] for entry in recent_notebooks.entries()]
        for path in dict.fromkeys(candidates):
            if not path or not recent_notebooks.is_notebook(path):
                continue
            result = self._workspace.open(Path(path))
            if not result.ok:
                glass_warn(self, "Error", f"Failed to load workspace:\n{result.error}")
                continue
            self._workspace.path = path  # as listed, never normalised
            self._workspace.remember_path()
            recent_notebooks.remember(path, name=self._notebook.title)
            return

        fallback = platform_paths.documents_dir() / platform_paths.WORKSPACE_DIR_NAME
        if last:
            glass_info(
                self,
                "Notebook Not Found",
                f"The last notebook was at {last}, and it is not there any more. "
                "Please choose where your notebooks are.",
            )
            selected_path = QFileDialog.getExistingDirectory(
                None, "Where would you like to store your notebooks?"
            )
            selected_dir = Path(selected_path) if selected_path else fallback
        else:
            # Only reached without setup (ui/setup_window.py), as in scripts.
            selected_dir = fallback
        selected_dir.mkdir(parents=True, exist_ok=True)

        if not self._load_or_init_workspace(selected_dir):
            # Selected folder wasn't usable (not a workspace, not empty) —
            # fall back to a guaranteed-safe default rather than leaving
            # the app without a notebook.
            selected_dir = fallback
            selected_dir.mkdir(parents=True, exist_ok=True)
            if not self._load_or_init_workspace(selected_dir):
                self._workspace.adopt(selected_dir, default_notebook("My Notebook"))

        self._workspace.path = str(selected_dir)
        self._workspace.remember_path()
        recent_notebooks.remember(selected_dir, name=self._notebook.title)


    def _notebook_dialog_dir(self, *, ensure_notebooks_dir: bool) -> str:
        if self.current_workspace_path:
            return str(Path(self.current_workspace_path).expanduser().parent)

        notes_root = platform_paths.documents_dir() / "notes"
        notebooks_dir = notes_root / "notebooks"

        if ensure_notebooks_dir:
            try:
                notebooks_dir.mkdir(parents=True, exist_ok=True)
                return str(notebooks_dir)
            except OSError:
                return str(notes_root)

        if notebooks_dir.exists():
            return str(notebooks_dir)
        return str(notes_root)

    def _save(self) -> None:
        if not self.current_workspace_path:
            self._save_as()
            return
        # What autosave would write, now: the open pages if they changed, and
        # the notebook's metadata. Every other loaded page was written when it
        # was left, which quitting relies on too. Re-serialising them all
        # froze the canvas — 50 ms with a few pages loaded, half a second
        # once a whole-notebook search had loaded every one.
        self._autosave()

    def _save_as(self) -> None:
        self._scene.sync_text_items_to_model()
        path = QFileDialog.getExistingDirectory(
            self,
            "Save Workspace As",
            self._notebook_dialog_dir(ensure_notebooks_dir=True),
        )
        if path:
            self.current_workspace_path = path
            self._watcher.pause()
            save_workspace(path, self._notebook)
            self._mark_clean()
            settings = QSettings("Penultimate", "NoteTaking")
            settings.setValue("last_workspace_path", path)
            recent_notebooks.remember(path, name=self._notebook.title)
            self.setWindowTitle(f"penultimate — {Path(path).name}")
            self._sidebar.set_workspace_path(path)
            self._watcher.set_workspace(path)
            self._watcher.resume()

    def _load_or_init_workspace(
        self, selected_dir: Path, *, confirm_existing: bool = False
    ) -> bool:
        """Load `selected_dir` as a workspace, or initialize it as a new one if empty.

        Returns False (after showing a message) if the folder is neither a
        valid workspace nor empty enough to become one.
        """
        if (
            confirm_existing
            and self._workspace.holds_workspace(selected_dir)
            and not glass_confirm(
                self,
                "Notebook Already Exists",
                f'"{selected_dir.name}" already contains a notebook. '
                "Open it instead?",
                confirm="Open",
                destructive=False,
            )
        ):
            return False
        result = self._workspace.open(selected_dir)
        if result.outcome is Opened.LOAD_FAILED:
            glass_warn(self, "Error", f"Failed to open workspace:\n{result.error}")
        elif result.outcome is Opened.NOT_A_WORKSPACE:
            note_hint = (
                "\n\nHint: This folder contains .note files. "
                "Use Import notes from another app to bring them in."
                if result.has_legacy_notes
                else ""
            )
            glass_info(
                self,
                "Invalid Workspace",
                "That folder is not a valid workspace, and isn't empty. "
                "Select a folder that contains workspace.json, or an empty "
                f"folder to start a new notebook there.{note_hint}",
            )
        return result.ok

    def _leave_current_notebook(self) -> None:
        """Write the notebook being closed before another takes its place.

        The same hole quitting had: ``_autosave`` runs on a 30 s timer, so the
        last stretch of work only ever reaches the disk because something on
        the way out asks for it. Switching notebook replaces ``self._notebook``
        outright — whatever was in the old one and not yet written had nowhere
        left to be written from.
        """
        if not self.current_workspace_path:
            return
        try:
            self._persist_session()
            self._autosave()
        except Exception:
            pass

    def _adopt_notebook(self, path: str) -> None:
        """Put an already-loaded notebook on screen and remember we were in it."""
        self._workspace.path = path
        self._workspace.remember_path()
        recent_notebooks.remember(path, name=self._notebook.title)
        self.setWindowTitle(f"penultimate — {Path(path).name}")
        self._sidebar.load_notebook(self._notebook)
        self._load_initial_selection()
        self._attach_dirty_callback()
        self._mark_clean()
        self._on_workspace_ready()

    def _switch_to_notebook(self, path: str) -> None:
        """Open one off the recent list, without going through a file dialog."""
        if not path or path == self.current_workspace_path:
            return
        target = Path(path)
        if not recent_notebooks.is_notebook(target):
            if glass_confirm(
                self,
                "Notebook not found",
                f"Nothing that looks like a notebook is at {path}.",
                detail=(
                    "It may be on a drive that is not connected, or it may "
                    "have been moved. Remove it from the list?"
                ),
                confirm="Remove",
            ):
                recent_notebooks.forget(target)
            return
        self._leave_current_notebook()
        if not self._load_or_init_workspace(target):
            return
        self._adopt_notebook(str(target))

    def _on_forget_notebook(self, path: str) -> None:
        """Drop one off the switcher's list. The folder itself is not touched."""
        if not path or path == self.current_workspace_path:
            return
        name = Path(path).name or path
        if not glass_confirm(
            self,
            f"Remove “{name}” from the list?",
            "It stops appearing in the notebook switcher.",
            detail=(
                f"Nothing is deleted — the folder stays at {path}, and Open "
                "Notebook… will find it again."
            ),
            confirm="Remove",
            destructive=False,
        ):
            return
        recent_notebooks.forget(path)

    def _notebook_page_count(self, path: Path) -> int:
        """How many pages are in a notebook we are not in — read off its
        metadata, never by opening every page body (see the launch cost)."""
        try:
            with open(path / "workspace.json", "r", encoding="utf-8") as handle:
                json.load(handle)
        except (OSError, ValueError):
            return 0
        total = 0
        for section_file in path.glob("*/section.json"):
            try:
                with open(section_file, "r", encoding="utf-8") as handle:
                    total += len(json.load(handle).get("page_order", []))
            except (OSError, ValueError):
                continue
        return total

    def _on_rename_notebook(self) -> None:
        """Rename the notebook itself — its name, not the folder holding it.

        The folder keeps the name it was made with on purpose: it is what the
        recent list, every open file handle and any sync client between here
        and another machine identify this notebook by, and none of those should
        move because a title was reworded.
        """
        current = self._notebook.title
        new_title = glass_text(
            self,
            "Rename notebook",
            "",
            value=current,
            detail="The folder on disk keeps the name it has.",
        )
        if new_title is None or new_title == current:
            return

        self._notebook.title = new_title
        self._notebook.touch()
        if self.current_workspace_path:
            save_workspace_metadata_checkpoint(
                self.current_workspace_path, self._notebook
            )
            recent_notebooks.remember(self.current_workspace_path, name=new_title)
        # The title reads off the model, but only refresh() looks — and the
        # tree has not changed, so say it directly instead of rebuilding it.
        self._sidebar.set_notebook_title(self._notebook.title)

    def _on_delete_notebook(self, path: str) -> None:
        """Put a whole notebook folder in the desktop's trash.

        Nothing inside the app can undo this — the notebook *is* the thing that
        holds the trash and the history — so it is the one delete that asks
        properly, and it never touches the notebook currently open.
        """
        if not path or path == self.current_workspace_path:
            return
        target = Path(path)
        name = next(
            (
                entry["name"]
                for entry in recent_notebooks.entries()
                if entry["path"] == str(target)
            ),
            target.name,
        )
        if not recent_notebooks.is_notebook(target):
            glass_warn(
                self,
                "Notebook not found",
                f"Nothing that looks like a notebook is at {path}.",
                detail="Remove it from the list instead — there is nothing here to delete.",
            )
            return

        pages = self._notebook_page_count(target)
        # An empty notebook has no page count worth reciting, and one page is
        # not "all 1 pages" — the wording is the whole point of this prompt.
        if pages == 0:
            inventory = "its sections, its trash and its history"
            acknowledge = "I know the whole folder goes"
        elif pages == 1:
            inventory = "its sections, its one page, its trash and its history"
            acknowledge = "I know this takes its one page with it"
        else:
            inventory = f"its sections, its {pages} pages, its trash and its history"
            acknowledge = f"I know this takes all {pages} pages with it"
        if not glass_gauntlet(
            self,
            f"Delete the notebook “{name}”?",
            f"The whole folder goes — {inventory}.",
            detail=(
                "It goes to your desktop's trash, so your file manager can "
                "still get it back. Nothing in this app can."
            ),
            checks=[acknowledge, "I understand this app cannot undo it"],
            verify=name,
            verify_label=f"Type the notebook's name — {name} — to confirm",
            confirm="Delete notebook",
        ):
            return

        # PySide6's static form drops the trash path; the member form writes it
        # back into fileName().
        trashed = QFile(str(target))
        moved = trashed.moveToTrash()
        destination = trashed.fileName() if moved else ""
        if not moved:
            glass_warn(
                self,
                "Could not delete the notebook",
                f"{name} is still where it was.",
                detail=(
                    "The desktop's trash would not take it — a drive that has "
                    "no trash folder does this. Nothing has been changed."
                ),
            )
            return

        recent_notebooks.forget(target)
        glass_info(
            self,
            "Notebook deleted",
            f"“{name}” is in your desktop's trash.",
            path=destination or "",
        )

    def _on_open_notebook(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self,
            "Open Workspace (or select an empty folder to create one)",
            self._notebook_dialog_dir(ensure_notebooks_dir=False),
        )
        if not path:
            return
        self._leave_current_notebook()
        if not self._load_or_init_workspace(Path(path)):
            return
        self._adopt_notebook(path)

    def _on_import_notes(self) -> None:
        """Bring notes in from another app, beside what is already here.

        Two questions before the file dialog — which app, and one file or a
        folder of them — because a folder is what somebody moving years of
        notes across actually has, and asking afterwards would mean opening
        the wrong dialog first.
        """
        feature_use.mark("import")
        if not self.current_workspace_path:
            glass_warn(
                self,
                "Import",
                "Open or create a notebook first — imported notes land in the "
                "one that is open.",
            )
            return

        key = glass_choose(
            self,
            "Import Notes",
            "Which app are these notes coming from?",
            [(source.label, source.key) for source in SOURCES],
            detail="They arrive as new sections. Nothing already here is touched.",
        )
        source = source_for(key) if key else None
        if source is None:
            return

        scope = glass_choose(
            self,
            f"Import from {source.label}",
            "One file, or everything in a folder?",
            [("Choose files", "files"), ("Choose a folder", "folder")],
            detail=source.note,
            default=1,
        )
        if scope is None:
            return

        start_dir = self._notebook_dialog_dir(ensure_notebooks_dir=False)
        if scope == "folder":
            chosen = QFileDialog.getExistingDirectory(
                self, f"Import every {source.suffixes[0]} in a folder", start_dir
            )
            if not chosen:
                return
            root = Path(chosen)
            paths = find_files(source, root)
            if not paths:
                glass_info(
                    self,
                    "Import",
                    f"No {source.suffixes[0]} files in that folder or below it.",
                )
                return
        else:
            selected, _ = QFileDialog.getOpenFileNames(
                self, f"Import from {source.label}", start_dir, source.dialog_filter
            )
            if not selected:
                return
            paths = [Path(name) for name in selected]
            # Files picked by hand can come from anywhere; each one's own folder
            # is what its assets are allowed to be read from.
            root = common_root(paths)

        self._run_import(source, paths, root, offer_pdfs=scope == "folder")

    def _run_import(
        self,
        source: ImportSource,
        paths: list[Path],
        root: Path,
        *,
        offer_pdfs: bool = False,
    ) -> None:
        """Read *paths* in and save them, with the state to undo it first.

        With *offer_pdfs*, PDFs in the folder that no note was drawn on are
        offered as notes of their own. Only those: a PDF a Xournal++ note was
        written over is already in that note.
        """
        result: ImportResult | None = None
        try:
            with _busy_cursor():
                result = read_files(source, paths, root=root)
            loose = loose_pdfs(result) if offer_pdfs and source.key == "xopp" else []
            if loose and glass_confirm(
                self,
                "Import PDFs Too?",
                f"{len(loose)} PDF{'s' if len(loose) != 1 else ''} in that folder "
                f"{'are' if len(loose) != 1 else 'is'} not part of any "
                f"{source.label} note.",
                detail="Each would arrive as a note of its own, beside the others. "
                "PDFs a note was written over are already in that note.",
                confirm="Import PDFs",
                cancel="Skip",
                destructive=False,
            ):
                with _busy_cursor():
                    read_files(source, loose, root=root, into=result)
            sections = build_sections(result)
            if sections:
                self._snapshot_before("import")
                with _busy_cursor():
                    merge_into(self._notebook, sections)
                    save_workspace(self.current_workspace_path, self._notebook)
        except Exception as exc:
            glass_warn(self, "Import", f"Could not read those notes:\n{exc}")
            return
        if not sections:
            glass_warn(
                self,
                "Import",
                "Nothing could be read from those files.",
                detail=self._import_failure_detail(result) if result else "",
            )
            return

        self._sidebar.load_notebook(self._notebook)
        self._attach_dirty_callback()
        self._mark_clean()
        first = next((section for section in sections if section.pages), sections[0])
        self._sidebar.select_section(first.uid)
        if first.pages:
            self._sidebar.select_page(first.uid, first.pages[0].uid)

        notes = result.pages
        read = result.files - len(result.failures)
        glass_info(
            self,
            "Import Complete",
            f"{notes} note{'s' if notes != 1 else ''} in "
            f"{len(sections)} section{'s' if len(sections) != 1 else ''}"
            f" from {read} file{'s' if read != 1 else ''}.",
            detail=self._import_failure_detail(result),
            tone="warning" if result.failures else "normal",
        )

    @staticmethod
    def _import_failure_detail(result: ImportResult) -> str:
        """Name what did not arrive — never just a count of what did."""
        if not result.failures:
            return ""
        shown = [f"{name} — {reason}" for name, reason in result.failures[:6]]
        if len(result.failures) > len(shown):
            shown.append(f"…and {len(result.failures) - len(shown)} more")
        return "Could not be read:\n" + "\n".join(shown)

    def _new_notebook(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self,
            "New Notebook — choose or create an empty folder",
            self._notebook_dialog_dir(ensure_notebooks_dir=True),
        )
        if not path:
            return
        self._leave_current_notebook()
        if not self._load_or_init_workspace(Path(path), confirm_existing=True):
            return
        self._adopt_notebook(path)

    def _autosave_pane(self, pane: CanvasPane) -> bool:
        """Write one pane's page, if it holds anything the last write did not.
        True when it did.

        Gated per pane rather than per window: with a split open, one global
        "last written" would have every tick decide the other half's page had
        moved and rewrite a file nobody touched.
        """
        pane.scene.sync_text_items_to_model()
        page = pane.scene.current_page
        if page is None:
            return False
        if self._template_edit is not None and page is self._template_edit.page:
            return self._save_template_edit()
        token = (self.current_workspace_path, page.save_state_token())
        if not (pane.dirty or token != pane.saved_page_token):
            return False
        section = next(
            (
                candidate
                for candidate in self._notebook.sections
                if any(p.uid == page.uid for p in candidate.pages)
            ),
            None,
        )
        if section is None:
            return False
        # A token nobody recorded (another notebook was just adopted) says
        # nothing about edits, so only a scene signal counts then.
        moved = pane.saved_page_token is not None and token != pane.saved_page_token
        if pane.edited or moved:
            page.modified_at = time.time()
        conflict = save_page(
            self.current_workspace_path, section.title, page, section.uid
        )
        pane.saved_page_token = token
        # Another device's copy of this page was parked rather than
        # overwritten. Say so where it can be acted on.
        if conflict is not None:
            self._refresh_conflicts()
        return True

    def _autosave(self) -> None:
        """Silent autosave of every open page to the workspace.

        Both writes are gated, because serialising a big page costs hundreds of
        milliseconds on the GUI thread and an idle app was paying it every tick.
        The page is written when the dirty flag is set *or* its save-state token
        moved — the flag alone is not enough, since page metadata is assigned
        with no signal behind it (see ``Page.save_state_token``).
        """
        try:
            if not self.current_workspace_path:
                return

            wrote = False
            for pane in self._panes:
                wrote = self._autosave_pane(pane) or wrote
            checkpoint_token = (
                self.current_workspace_path,
                self._notebook.checkpoint_token(),
            )
            if checkpoint_token != self._saved_checkpoint_token:
                adopted = save_workspace_metadata_checkpoint(
                    self.current_workspace_path, self._notebook
                )
                if adopted:
                    # The write merged in a rename or a reordering from another
                    # device. Re-take the token after it, not before, or the
                    # next tick reads the adoption as our own unsaved change.
                    checkpoint_token = (
                        self.current_workspace_path,
                        self._notebook.checkpoint_token(),
                    )
                    self._sidebar.refresh()
                self._saved_checkpoint_token = checkpoint_token
                wrote = True
            if wrote:
                self._cloud.note_write()
            # Snapshot count should track hours of work, not keystrokes: only a
            # dirty tick is a candidate, and the interval floor does the rest.
            if self._dirty:
                self._history.snapshot_if_due()
            self._mark_clean()
        except Exception as exc:
            self._on_autosave_failed(exc)
        else:
            self._autosave_failure = None

    def _save_before_sync(self) -> None:
        """What is on screen goes along with the round about to start. Not
        while autosave is off: by choice, or for a talk whose annotations may
        yet be thrown away."""
        if self._autosave_timer.isActive():
            self._autosave()

    def _on_autosave_failed(self, exc: Exception) -> None:
        """Say it, rather than write "Autosave failed" to a terminal nobody has open.

        A save that cannot happen is the one failure this app must not keep to
        itself: the pages look saved, the window goes on accepting ink, and the
        notebook on disk quietly stops being the one on screen — a folder on an
        unplugged drive or a full disk is all it takes. Said once per run of
        bad luck and not again until a write works; repeating it every thirty
        seconds would only teach the user to dismiss it.
        """
        first = self._autosave_failure is None
        self._autosave_failure = str(exc)
        print(f"Autosave failed: {exc}", file=sys.stderr)
        if not first or self._closing:
            return
        close_active_popups()
        glass_warn(
            self,
            "Could not save",
            "Your notebook could not be written to disk, so the last few "
            "changes exist only in this window.",
            detail=(
                f"{self.current_workspace_path}\n{exc}\n\n"
                "Check the folder is still there and the disk has room. "
                "Saving keeps being tried."
            ),
        )

    def _on_unexpected_failure(self, summary: str, detail: str) -> None:
        """Something failed where nothing expected it to.

        Registered with :mod:`core.crash_guard`, which is why the window is
        still standing to run this at all. Two things are worth doing and no
        more: get what is open onto the disk before the next failure, and say
        plainly that something went wrong — a window that starts behaving
        oddly with no explanation is worse than one that admits it.
        """
        self._autosave()
        saved = self._autosave_failure is None
        close_active_popups()
        glass_warn(
            self,
            "Something went wrong",
            (
                "Your work has been saved and the app is still running."
                if saved
                else "The app is still running, but your work could not be saved."
            ),
            detail=f"{summary}\n\nWritten down in {crash_guard.log_path()}",
        )

    def _export_workspace_copy(self) -> None:
        """Zip the whole notebook folder — the answer to losing the disk.

        Deliberately not a sync feature: one file, chosen by the user, that any
        backup they already have will pick up.
        """
        if not self.current_workspace_path:
            return
        source = Path(self.current_workspace_path)
        suggested = str(
            Path.home() / f"{source.name}-{datetime.now():%Y%m%d}.zip"
        )
        path, _ = QFileDialog.getSaveFileName(
            self, "Export a Full Copy", suggested, "Zip archives (*.zip)"
        )
        if not path:
            return
        self._autosave()
        target = Path(path)
        if target.suffix.lower() == ".zip":
            target = target.with_suffix("")
        try:
            archive = shutil.make_archive(str(target), "zip", root_dir=str(source))
        except (OSError, shutil.Error) as exc:
            glass_warn(self, "Export Copy", f"Could not write the copy:\n{exc}")
            return
        glass_info(self, "Export Copy", "Copied the notebook to", path=str(archive))
