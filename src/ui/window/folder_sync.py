"""MainWindow's side of another device writing into the notebook folder.

The workspace is a directory of small files precisely so it can be put in
Syncthing, Dropbox or Nextcloud without a sync service of our own. What that
costs is this file: another device's writes arrive as file changes, and the app
has to take them rather than carry on from a copy of the folder that is no
longer true.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ...core import arrivals
from ...core.text_box_item import canonical_html
from ...core.undo import TEXT
from ...io import sync
from ...model.page import Page
from ..canvas_panes import CanvasPane


def _same_text(one: str, other: str, settled: Callable[[str], str]) -> bool:
    """Whether two spellings of a box's html mean the same text.

    *settled* gives a typed link its page's uid. Opening the page does that to
    ours, and it is no more an edit than the rest of how Qt spells it.
    """
    return one == other or canonical_html(settled(one)) == canonical_html(settled(other))


def _page_without_text(page: Page) -> dict:
    """*page* as it would be written, minus its text boxes and media.

    Everything an assistant cannot touch. Comparing this across two versions
    of a page answers "are text and pictures the only things that differ",
    which is the whole question behind adopting one into the other.
    """
    return {
        k: v for k, v in page.to_dict().items() if k not in ("text_boxes", "media_items")
    }


class FolderSyncMixin:
    def _has_unsaved_edits(self, page: Page) -> bool:
        """Whether this page holds anything the last save did not write.

        Deliberately the same rule autosave uses, dirty flag and save-state
        token both: metadata is assigned with no signal behind it.
        """
        pane = self._pane_for_page(page)
        if pane is None:
            return False  # nobody is holding it, so nobody has edited it
        token = (self.current_workspace_path, page.save_state_token())
        return pane.dirty or token != pane.saved_page_token

    def _on_pages_changed_externally(self, paths: list) -> None:
        """Pages we hold were rewritten by another device. Take what is safe."""
        if not self.current_workspace_path:
            return
        refreshed = False
        for raw in paths:
            page = self._workspace.page_for_file(Path(raw))
            if page is None:
                continue
            pane = self._pane_for_page(page)
            if pane is not None:
                # A page somebody is looking at cannot be swapped out from
                # under them — in either half of a split.
                before = pane.scene.text_snapshot()
                if self._has_unsaved_edits(page):
                    # Unless all it did was add text, which collides with
                    # nothing of theirs and can simply be taken.
                    if not self._adopt_external_text(pane, page, Path(raw)):
                        continue
                else:
                    self._reload_open_page(pane, page)
                # Words appearing with nobody typing are worth pointing at.
                pane.scene.mark_text_arrivals(before, arrivals.written(page.uid))
            else:
                self._workspace.restub_page(page, Path(raw))
            refreshed = True
        if refreshed:
            self._sidebar.refresh()
            self._refresh_start_page()

    def _on_assets_arrived(self) -> None:
        """A PDF or picture landed after the page that shows it. Draw it now."""
        if not self.current_workspace_path or self._notebook is None:
            return
        for section in self._notebook.sections:
            for page in section.pages:
                arrived = page.resolve_missing_assets(self.current_workspace_path)
                pane = self._pane_for_page(page) if arrived else None
                if pane is not None:
                    pane.scene.show_arrived_media(arrived)
        self._refresh_start_page(redraw=True)

    def _adopt_external_text(self, pane: CanvasPane, page: Page, path: Path) -> bool:
        """Take an external edit that only *added* text into the open page.

        The write guard would otherwise park it as a conflict copy at our next
        save — precisely when someone is working alongside an assistant, which
        is the one time the two edits are certain not to collide. An assistant
        only ever appends, so there is nothing to reconcile: what it wrote is
        text nobody here was touching.

        A diagram an assistant drew or redrew is taken the same way, by the
        same three-way rule (:meth:`_mergeable_media`).

        Only additions are taken. Anything else on the page differing — a
        stroke drawn on the other device, a box removed, a title changed — is
        a real conflict and stays the guard's business, so someone who was
        drawing rather than typing still gets the copy parked for them.

        Returns whether the page now holds what the file does.
        """
        # What the user has typed may still be sitting in the items; the
        # comparison below is against the models.
        pane.scene.sync_text_items_to_model()
        try:
            disk = Page.from_dict(json.loads(path.read_bytes()))
        except (OSError, ValueError, TypeError):
            return False

        additions = self._mergeable_text(pane, page, disk)
        if additions is None:
            return False
        media = self._mergeable_media(page, disk)
        if media is None:
            return False
        # Written before the page that shows it, so it is there to read.
        disk.resolve_assets(self.current_workspace_path)

        for held, incoming in additions:
            if held is None:
                pane.scene.adopt_text_box(incoming)
            else:
                held.html = incoming.html
                held.equations = incoming.equations
                pane.scene.refresh_text_box(held)
        for held, incoming in media:
            if held is None:
                pane.scene.adopt_media_item(incoming)
            else:
                pane.scene.take_media_changes(held, incoming)
        # Their edit is the newer one; our next write must not carry an older stamp over it.
        page.modified_at = max(page.modified_at, disk.modified_at)

        # The guard compares these against the file; without them our next
        # save would still park the version we just took as a conflict. The
        # baseline follows the file too, not us — the boxes we kept are still
        # ahead of what is written there.
        page.disk_stamp = sync.file_stamp(path)
        page.disk_digest = sync.file_digest(path)
        page.note_disk_text(disk.text_boxes, disk.media_items)
        return True

    def _mergeable_text(
        self, pane: CanvasPane, page: Page, disk: Page
    ) -> list[tuple[Any, Any]] | None:
        """The file's text we can take, or None if taking any of it would lose
        something.

        Three-way, against what the file held when we last agreed with it
        (``Page.disk_text``). Per box: if the file's html is the one we started
        from, the writer left that box alone and ours — typed since, unsaved —
        is the newer of the two. If ours is the one we started from, we are the
        ones who left it alone, and the file's version is simply taken. If
        neither is, both sides wrote in the same box and no rule here can say
        whose words come first.

        Compared through :func:`canonical_html`, never raw: a box's html is
        rewritten by Qt the moment an item is built from it, so the same text
        is spelled one way in the file and another in memory.

        A baseline is required. Without one there is no way to tell an edit of
        ours from an edit of theirs, and guessing would defeat the guard this
        stands in front of.
        """
        if _page_without_text(page) != _page_without_text(disk):
            return None
        base = page.disk_text()
        if not base and page.text_boxes:
            return None

        held = {box.uid: box for box in page.text_boxes}
        mergeable: list[tuple[Any, Any]] = []
        for incoming in disk.text_boxes:
            mine = held.pop(incoming.uid, None)
            if mine is None:
                mergeable.append((None, incoming))
                continue
            if mine.html == incoming.html:
                continue
            origin = base.get(mine.uid)
            if origin is None:
                return None
            if _same_text(incoming.html, origin, pane.scene.settled_links):
                continue  # untouched there; ours is the newer
            if not _same_text(mine.html, origin, pane.scene.settled_links):
                return None  # both of us wrote in this box
            item = pane.scene.item_for(TEXT, mine)
            if item is not None and item.is_editing():
                return None  # replacing the document would eat the caret
            mergeable.append((mine, incoming))
        if held:
            # A box we hold that the file does not: either one the user has
            # just made, or one deleted on another device. Nothing here can
            # tell those apart, and guessing wrong loses somebody's work.
            return None
        return mergeable

    def _mergeable_media(self, page: Page, disk: Page) -> list[tuple[Any, Any]] | None:
        """The file's media we can take, or None if taking it would lose something.

        Three-way against ``Page.disk_media``, like text. Unlike a text box, a
        card the file lacks is not ambiguous: missing from the baseline too,
        it is one we have added since, and it simply stays.
        """
        base = page.disk_media()
        held = {m.uid: m for m in page.media_items}
        mergeable: list[tuple[Any, Any]] = []
        for incoming in disk.media_items:
            theirs = incoming.disk_state()
            origin = base.get(incoming.uid)
            mine = held.pop(incoming.uid, None)
            if mine is None:
                if origin is None:
                    mergeable.append((None, incoming))  # new over there
                elif theirs != origin:
                    return None  # we removed what they changed
                continue
            ours = mine.disk_state()
            if ours == theirs or theirs == origin:
                continue  # nothing new there; ours stands
            if ours != origin:
                return None  # both of us changed this one
            mergeable.append((mine, incoming))
        if any(uid in base for uid in held):
            return None  # removed over there, kept here: whose call is it?
        return mergeable

    def _reload_open_page(self, pane: CanvasPane, page: Page) -> None:
        """Re-read an open page off disk and put it back on its canvas."""
        if not self._workspace.refresh_page(page):
            return
        pane.scene.load_page(page)
        pane.saved_page_token = (
            self.current_workspace_path,
            page.save_state_token(),
        )
        pane.dirty = pane.edited = False
        if pane is self._pane:
            self._mark_clean()
            self._sync_background_controls_from_current_page()
            self._toolbar.set_ruler_style(page.ruler_style)

    def _on_workspace_structure_changed(self) -> None:
        """Pages or sections came or went in the folder; see
        :meth:`WorkspaceController.reconcile_structure`. A page on either
        canvas is not a page that has gone."""
        if self._workspace.reconcile_structure(
            lambda page: self._pane_for_page(page) is not None
        ):
            self._sidebar.refresh()
            self._drop_orphaned_pane()
            self._refresh_start_page()
