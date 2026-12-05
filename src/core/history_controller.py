"""Version history: what a page used to say, and getting back to it.

Third of the shared controllers. Two stores answer the same question here and
so live together:

- **History** — snapshots this device took of the whole folder, addressed by
  content digest. An undo that survives restarts.
- **Conflicts** — copies of one page that arrived from another device, which
  sync parked rather than overwrite. Also "a version of this page that is not
  the one on screen", which is why the panel shows both in one list.

The shell tells them apart by a key: a conflict's is the file path behind
:data:`CONFLICT_KEY`, a snapshot's is a bare digest. Everything below takes
either, so the shell never branches on which store a row came from.

Same seam as the controllers before it. Nothing here asks the user anything —
:meth:`HistoryController.restore_page` will replace a page's entire contents
without a word, because the confirmation is the shell's and is asked before
calling in. What this half will not do is fail silently: history is derived
data, so a snapshot that cannot be written must never interrupt the drawing
that triggered it, and every path here says so by returning None rather than
raising.

Nothing here imports a widget.
"""

from __future__ import annotations

import shutil
import time
from dataclasses import fields as dataclass_fields
from pathlib import Path

from .preferences import get_pref, set_pref
from ..io import sync
from ..io.file_io import save_page, save_workspace_metadata_checkpoint
from ..io.history import (
    OVERRULED_LABEL,
    history_dir,
    keep_page_version,
    list_snapshots,
    page_versions,
    prune,
    read_object,
    restore_page as history_restore_page,
    snapshot,
    usage_bytes,
)
from ..model.page import Page

#: Prefix marking a history key as a copy from another device rather than a
#: snapshot digest. The rest of the key is the conflict file's path.
CONFLICT_KEY = "conflict:"

#: Fields a restore does not own. The first four are the page's identity, when
#: it was made, and where on disk it lives.
#:
#: The last two are why a restore used to leave a phantom conflict behind.
#: ``disk_stamp``/``disk_digest`` are what the live page last read or wrote,
#: and the write guard compares them against the file to tell "nobody touched
#: this" from "another device landed its copy here". They are deliberately kept
#: out of ``to_dict()``, so a version read back has them as None — copying that
#: onto the live page told the guard the file was a stranger's, and the next
#: save parked a copy of the page the user had just replaced. Keeping the live
#: page's own stamps is also the answer that stays right when another device
#: *did* write underneath: the guard then still sees a mismatch and stashes.
_NOT_A_RESTORES_TO_GIVE = {
    "uid",
    "created_at",
    "file_path",
    "is_loaded",
    "disk_stamp",
    "disk_digest",
}


class HistoryController:
    """Snapshots of the workspace, and copies of pages from other devices."""

    def __init__(self, workspace, on_content_replaced=None) -> None:
        #: Where the open folder and notebook are read from — see
        #: :class:`~.workspace_controller.WorkspaceController`.
        self._workspace = workspace
        #: Called with a page uid whose contents were replaced wholesale. The
        #: shell hangs the scene's undo stack off this: commands address models
        #: by identity, and after a restore none of those models are on the
        #: page any more. A collaboration rather than a hook — a shell that
        #: skips it leaves undo pointing at objects that no longer exist.
        self._on_content_replaced = on_content_replaced or (lambda uid: None)
        #: When the last automatic snapshot went, monotonic — the floor between
        #: them, not a timer. None means "never", which is not the same as 0.0:
        #: monotonic() counts from boot, so on a machine up for less than the
        #: interval a 0.0 floor reads as "just now" and holds the first tick
        #: back. Rare, but so is the bug report it would produce.
        self._last_snapshot_at: float | None = None

    @property
    def _path(self) -> str | None:
        return self._workspace.path

    # ── Settings, read where they are used ───────────────────────────

    @property
    def external(self) -> bool:
        """Whether the store sits outside the notebook folder, and so out of
        its sync."""
        return bool(get_pref("history_external"))

    @property
    def interval_min(self) -> int:
        """Minutes between automatic snapshots. 0 turns history off."""
        return int(get_pref("history_interval_min"))

    @property
    def enabled(self) -> bool:
        return self.interval_min > 0

    def set_external(self, external: bool) -> None:
        """Move the store, rather than orphaning what is already recorded."""
        if not self._path or external == self.external:
            return
        source = history_dir(self._path, external=not external)
        target = history_dir(self._path, external=external)
        set_pref("history_external", external)
        if source.is_dir() and not target.exists():
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(source), str(target))
            except OSError as exc:
                print(f"Moving history failed: {exc}")

    def reset_interval_floor(self) -> None:
        """Turning history back on should not wait out a stale floor from the
        last time it ran."""
        self._last_snapshot_at = None

    # ── Recording ────────────────────────────────────────────────────

    def snapshot(self, label: str, *, force: bool = False) -> str | None:
        """Capture the workspace as it sits on disk. Never fatal.

        History is derived data — the live pages are untouched either way — so
        a failure here must not interrupt whatever the user was actually doing.
        Returns the snapshot id, or None if nothing was taken.
        """
        if not self._path:
            return None
        if not force and not self.enabled:
            return None
        self._last_snapshot_at = time.monotonic()
        try:
            return snapshot(self._path, label=label, external=self.external)
        except Exception as exc:
            print(f"Snapshot failed: {exc}")
            return None

    def keep_page_version(self, raw: bytes) -> str | None:
        """Keep a page a sync merge settled a clash against. Never fatal.

        Kept even with history switched off: it may be the only copy left
        of that edit anywhere.
        """
        if not self._path:
            return None
        try:
            return keep_page_version(self._path, raw, label=OVERRULED_LABEL, external=self.external)
        except Exception as exc:
            print(f"Keeping an overruled version failed: {exc}")
            return None

    def snapshot_if_due(self) -> str | None:
        """Snapshot from the autosave tick, at most once per interval."""
        interval = self.interval_min
        if interval <= 0:
            return None
        last = self._last_snapshot_at
        if last is not None and time.monotonic() - last < interval * 60:
            return None
        return self.snapshot("autosave")

    def prune(self) -> None:
        """Age the store down to its retention and size limits. Never fatal."""
        if not self._path or not self.enabled:
            return
        try:
            prune(
                self._path,
                retention_days=int(get_pref("history_retention_days")),
                max_bytes=int(get_pref("history_max_mb")) * 1024 * 1024,
                external=self.external,
            )
        except Exception as exc:
            print(f"History prune failed: {exc}")

    def usage(self) -> tuple[list[dict], int] | None:
        """Snapshots kept and bytes used — the "what is this costing me" line.

        None if the store cannot be read, which is a status line the shell
        leaves blank rather than an error worth raising.
        """
        if not self._path:
            return None
        try:
            external = self.external
            return (
                list_snapshots(self._path, external=external),
                usage_bytes(self._path, external=external),
            )
        except Exception:
            return None

    # ── Listing what there is for one page ───────────────────────────

    def versions(self, page_uid: str) -> list[dict]:
        """Stored versions of one page, newest first. Never fatal."""
        if not self._path:
            return []
        try:
            return page_versions(self._path, page_uid, external=self.external)
        except Exception as exc:
            print(f"Reading history failed: {exc}")
            return []

    def conflicts(self, page_uid: str) -> list[dict]:
        """Copies of one page that arrived from another device, newest first.

        They belong beside the versions because that is where one version of a
        page is compared against another, thumbnail and all — which is the
        whole question a conflict asks.
        """
        if not self._path:
            return []
        return [
            {**entry, "key": CONFLICT_KEY + entry["path"]}
            for entry in sync.list_conflicts(self._path)
            if entry["page_uid"] == page_uid
        ]

    def actionable_conflicts(self) -> list[dict]:
        """Every waiting copy the user could actually decide, oldest last.

        A copy whose page was deleted here has nothing to be compared against.
        Offering a way in that leads nowhere is worse than staying quiet, and
        the file is still sitting in the folder for whoever wants it.
        """
        if not self._path:
            return []
        return [
            entry
            for entry in sync.list_conflicts(self._path)
            if self._workspace.locate_page(entry["page_uid"]) is not None
        ]

    # ── Reading one version back ─────────────────────────────────────

    @staticmethod
    def is_conflict(key: str) -> bool:
        return key.startswith(CONFLICT_KEY)

    @staticmethod
    def conflict_path(key: str) -> Path | None:
        return Path(key[len(CONFLICT_KEY):]) if key.startswith(CONFLICT_KEY) else None

    def read_version(self, key: str) -> dict | None:
        """The stored body behind a key, from whichever store it names.

        None means the version is no longer there — discarded, pruned, or
        resolved on the device it came from while this panel sat open.
        """
        if not self._path:
            return None
        if self.is_conflict(key):
            return sync.read_conflict(self.conflict_path(key))
        if not key:
            return None
        return read_object(self._path, key, external=self.external)

    def version_page(self, key: str) -> Page | None:
        """A version read back as a Page, assets resolved — for a thumbnail.

        The empty key means the live page, which is how the panel shows "now"
        in the same list as everything before it.
        """
        if not self._path:
            return None
        if not key:
            return None
        body = self.read_version(key)
        if body is None:
            return None
        try:
            page = Page.from_dict(body)
        except (KeyError, TypeError, ValueError):
            return None
        page.resolve_assets(self._path)
        return page

    # ── Putting one back ─────────────────────────────────────────────

    # Reading and applying are two calls rather than one because a restore is
    # a conversation: the shell has to know the version is still there before
    # it asks, and has to flush the open page to disk between the answer and
    # the write, so what goes into "pre-restore" history is what was on screen.

    def restorable_body(self, page_uid: str, key: str) -> dict | None:
        """The stored body behind *key*, checked to be this page's.

        Unlike :meth:`read_version` this refuses a digest that belongs to some
        other page — a restore addresses a page, and a content-addressed store
        will happily hand back anything asked for by hash.
        """
        if not self._path:
            return None
        if self.is_conflict(key):
            return sync.read_conflict(self.conflict_path(key))
        return history_restore_page(
            self._path, page_uid, key, external=self.external
        )

    def apply_version(
        self, section_uid: str, page_uid: str, body: dict, key: str = ""
    ) -> bool:
        """Replace a page's contents with a body from :meth:`restorable_body`.

        Does not ask and does not snapshot what it overwrites — both are the
        shell's, because the confirmation needs a screen and the snapshot needs
        the open page flushed first. False means the body could not be read as
        a page and nothing was touched.
        """
        section = self._workspace.find_section(section_uid)
        page = self._workspace.find_page(section_uid, page_uid)
        if not self._path or section is None or page is None:
            return False
        try:
            restored = Page.from_dict(body)
        except (KeyError, TypeError, ValueError):
            return False

        self._apply(page, restored)
        save_page(self._path, section.title, page, section.uid)
        save_workspace_metadata_checkpoint(self._path, self._workspace.notebook)
        # The copy has become the page, so it is no longer a second opinion.
        if self.is_conflict(key):
            sync.discard_conflict(self.conflict_path(key))
        return True

    def _apply(self, page: Page, restored: Page) -> None:
        """Copy a stored version onto the live page object, identity intact.

        The scene, the sidebar and the open tabs all hold this exact object;
        swapping in a new one would leave them pointing at the old content.
        """
        for spec in dataclass_fields(restored):
            if spec.name in _NOT_A_RESTORES_TO_GIVE:
                continue
            setattr(page, spec.name, getattr(restored, spec.name))
        page.modified_at = time.time()  # going back is itself an edit
        # A lazy stub that has just been handed a full body *is* loaded, and
        # save_page silently skips pages that claim otherwise — so restoring
        # onto a page the user has not opened this session would write nothing.
        page.is_loaded = True
        page.resolve_assets(self._path)
        self._on_content_replaced(page.uid)
        if self._workspace.notebook is not None:
            self._workspace.notebook.touch()

    def discard_conflict(self, key: str) -> bool:
        """Throw away one copy from another device.

        It is the only remaining record of what that device had, so the shell
        asks first — this half just does it.
        """
        path = self.conflict_path(key)
        if path is None:
            return False
        sync.discard_conflict(path)
        return True
