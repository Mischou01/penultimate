"""MainWindow's trash, sync conflicts and page history.

The trash panel and its retention, the conflict copies a sync left behind,
snapshots taken before a risky change, and the page history panel with its
thumbnails. The records themselves are TrashController and HistoryController's
(core/).
"""

from __future__ import annotations

from ...core import feature_use

from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QGraphicsItem

from ...core import page_export
from ...core.canvas_scene import CanvasScene
from ...core.glass_dialog import glass_confirm, glass_info, glass_warn
from ...core.preferences import get_pref, set_pref
from ...core.trash_controller import Restore
from ...core.undo import MEDIA
from ...io.templates import seed_starters
from ...model.page import Page


def _format_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.0f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


#: How long after a workspace opens its history snapshot is taken. Long enough
#: that the window is up and drawn first — the snapshot compresses the whole
#: notebook, which is the single biggest thing between launch and a usable
#: window.
_HISTORY_ON_OPEN_DELAY_MS = 1_200


class HistoryMixin:
    _trash_templates_only = False  # what the trash panel was opened for

    def _trash_retention_days(self) -> int:
        return int(get_pref("trash_retention_days"))

    def _trash_window_note(self) -> str:
        """How long a delete stays undoable, in the words of the setting."""
        days = self._trash_retention_days()
        if days <= 0:
            return "It moves to this notebook's trash, and is kept there."
        window = "a day" if days == 1 else f"{days} days"
        return (
            f"It moves to this notebook's trash, where it can be restored for "
            f"{window}. After that it is gone."
        )

    def _purge_expired_trash(self) -> None:
        """Age out old entries, then refresh the sidebar's count."""
        self._trash.purge_expired(self._trash_retention_days())
        self._refresh_trash_count()

    def _refresh_trash_count(self) -> None:
        entries = self._trash.entries()
        self._sidebar.set_trash_count(len(entries))
        if self._trash_panel is not None and self._trash_panel.isVisible():
            self._trash_panel.set_entries(
                entries,
                retention_days=self._trash_retention_days(),
                templates_only=self._trash_templates_only,
            )
            self._position_trash_panel()

    def _refresh_conflicts(self) -> list[dict]:
        """Re-read the waiting copies and label the sidebar's way in.

        Only the ones the user can actually decide are counted. A copy whose
        page was deleted here has nowhere to be compared against — offering a
        way in that leads nowhere is worse than staying quiet, and the file is
        still sitting in the folder for whoever wants it.
        """
        actionable = self._history.actionable_conflicts()
        self._sidebar.set_conflict_count(len(actionable))
        self._tell_conflicts(actionable)
        return actionable

    def _on_conflicts_changed(self, _count: int) -> None:
        """A copy landed in the folder, or one stopped being there.

        If the panel for that very page is open, the row has to appear under
        the user rather than the next time they go looking.
        """
        self._refresh_conflicts()
        self._refresh_history_panel()

    def _open_oldest_conflict(self) -> None:
        """Take the user to the page one of the waiting copies belongs to.

        There is no list of its own: a conflict is only ever decided against
        the page it is a copy of, and that comparison already has a home. The
        longest-waiting one goes first, so repeated clicks work down the pile.
        """
        for entry in reversed(self._refresh_conflicts()):
            location = self._workspace.locate_page(entry["page_uid"])
            if location is not None:
                self._sidebar.select_page(*location)
                self._open_history_panel(*location)
                return

    def _open_removed_templates(self) -> None:
        if self._templates_panel is not None:
            self._templates_panel.close_animated()
        self._open_trash_panel(templates_only=True)

    def _open_trash_panel(self, *, templates_only: bool = False) -> None:
        self._trash_templates_only = templates_only
        self._dismiss_settings()
        self._show_canvas()
        if self._trash_panel is None:
            from ...ui.trash_panel import TrashPanel

            self._trash_panel = TrashPanel(self._view.viewport())
            self._trash_panel.hide()
            self._trash_panel.closed.connect(self._on_trash_closed)
            self._trash_panel.restore_requested.connect(self._restore_trash_entry)
            self._trash_panel.purge_requested.connect(self._purge_trash_entry)
            self._trash_panel.empty_requested.connect(self._empty_trash)
        panel = self._trash_panel
        panel.set_theme(self._theme)
        panel.set_entries(
            self._trash.entries(),
            retention_days=self._trash_retention_days(),
            templates_only=templates_only,
        )
        self._present_overlay(panel, self._position_trash_panel)

    def _position_trash_panel(self) -> None:
        self._center_card(self._trash_panel, 220)

    def _on_trash_closed(self) -> None:
        self._release_overlay_filter()
        self._return_focus_to_canvas()

    def _restore_trash_entry(self, uid: str) -> None:
        if not self.current_workspace_path:
            return
        result = self._trash.restore(uid)
        if result.outcome is Restore.GONE:
            glass_warn(self, "Restore", "That item is no longer in the trash.")
            self._refresh_trash_count()
            return
        if not result.ok:
            glass_warn(self, "Restore", "That item could not be restored.")
            return
        self._sidebar.refresh()
        self._refresh_trash_count()
        if result.template_uid:
            self._trash_panel.close_animated()
            self._open_templates()
            self._templates_panel.select(result.template_uid)
            self._check_rules()
            return
        if result.location is not None:
            self._sidebar.select_page(*result.location)

    def _purge_trash_entry(self, uid: str) -> None:
        if not self.current_workspace_path:
            return
        name = self._trash.entry_title(uid)
        if not glass_confirm(
            self,
            "Delete Permanently",
            f'Permanently delete "{name}"? This cannot be undone.',
        ):
            return
        self._trash.discard(uid)
        self._refresh_trash_count()

    def _empty_trash(self) -> None:
        count = self._trash.count()
        if count == 0:
            return
        label = "item" if count == 1 else "items"
        if not glass_confirm(
            self,
            "Empty Trash",
            f"Permanently delete {count} {label}? This cannot be undone.",
        ):
            return
        self._trash.empty()
        self._refresh_trash_count()

    # ── Version history ──────────────────────────────────────────────
    def _snapshot_before(self, label: str) -> None:
        """Capture the state a destructive bulk op is about to overwrite.

        Snapshots read the *disk*, so the current page has to be flushed first
        or the version that survives is the one from the last autosave.
        """
        if not self.current_workspace_path:
            return
        self._autosave()
        self._history.snapshot(label)

    def _on_workspace_ready(self) -> None:
        """Housekeeping for a workspace that has just been opened or created."""
        # The one place every arrival passes through — launch, switch and open
        # alike — so the switcher never marks the wrong notebook as current.
        self._sidebar.set_workspace_path(self.current_workspace_path)
        self._purge_expired_trash()
        self._watcher.set_workspace(self.current_workspace_path or None)
        self._cloud.set_workspace(self.current_workspace_path or None)
        self._refresh_conflicts()
        seed_starters(self.current_workspace_path)
        self._studio_workspace_changed()
        workspace = self.current_workspace_path
        QTimer.singleShot(
            _HISTORY_ON_OPEN_DELAY_MS, lambda: self._snapshot_opened(workspace)
        )

    def _snapshot_opened(self, workspace: Path | str | None) -> None:
        """Record and tidy the history of a workspace that has just opened.

        Deferred rather than done in _on_workspace_ready: compressing a large
        notebook is a good fraction of a second, and paying it before the first
        frame makes launch feel slow for a file nobody has looked at yet.
        Skipped when the workspace moved on while we waited.

        Snapshot *then* prune: the other order expires the whole history of a
        notebook left alone for a fortnight before it records what it looks
        like now.
        """
        if workspace is None or workspace != self.current_workspace_path:
            return
        self._history.snapshot("open")
        self._history.prune()

    # ── Page history panel ───────────────────────────────────────────
    def _open_history_panel(self, section_uid: str, page_uid: str) -> None:
        if not self.current_workspace_path:
            return
        page = self._workspace.find_page(section_uid, page_uid)
        if page is None:
            return
        self._dismiss_settings()
        self._show_canvas()
        self._history_page = (section_uid, page_uid)

        if self._history_panel is None:
            from ...ui.history_panel import HistoryPanel

            self._history_panel = HistoryPanel(self._view.viewport())
            self._history_panel.hide()
            self._history_panel.closed.connect(self._on_history_closed)
            self._history_panel.restore_requested.connect(self._restore_page_version)
            self._history_panel.discard_requested.connect(self._discard_page_conflict)
            self._history_panel.preview_requested.connect(self._queue_history_preview)
        self._history_panel.set_theme(self._theme)
        # Refreshing the list is what positions it.
        self._present_overlay(self._history_panel, self._refresh_history_panel)

    def _refresh_history_panel(self) -> None:
        """Rebuild the open panel's list where it stands.

        The counterpart of :meth:`_refresh_trash_count`, and used for the same
        reason: a list that changed under an open panel — a copy discarded, or
        one arriving from another device — is a new list, not a new panel.
        """
        panel = self._history_panel
        if panel is None or not panel.isVisible() or self._history_page is None:
            return
        section_uid, page_uid = self._history_page
        page = self._workspace.find_page(section_uid, page_uid)
        if page is None:
            return
        panel.set_versions(
            page.title or "Untitled",
            self._history.versions(page_uid),
            retention_days=int(get_pref("history_retention_days")),
            conflicts=self._history.conflicts(page_uid),
        )
        self._position_history_panel()

        # Thumbnails are rendered one per event-loop turn, and only once the
        # card has arrived: the panel has to be on screen immediately, a week
        # of versions is a lot of page renders, and each one is a frame the
        # entrance would otherwise drop.
        self._history_thumb_queue = []
        for digest in panel.version_hashes():
            cached = self._history_thumbs.get(self._history_thumb_key(digest))
            if cached is not None:
                panel.set_thumbnail(digest, cached)
            else:
                self._history_thumb_queue.append(digest)
        panel.when_settled(self._render_next_history_thumb)

    def _history_thumb_key(self, digest: str) -> tuple:
        return (digest, self._theme_is_dark, self.devicePixelRatioF())

    def _position_history_panel(self) -> None:
        """Nearly the whole canvas: the preview is the point of the card."""
        panel = self._history_panel
        if panel is None or not panel.isVisible():
            return
        viewport = panel.parentWidget()
        width = min(panel.MAX_W, max(viewport.width() - 56, min(panel.MIN_W, viewport.width() - 24)))
        self._center_card(panel, 260, height=viewport.height() - 56, width=width)

    def _queue_history_preview(self, digest: str) -> None:
        """Draw the picked version at the preview's size, a tick later so a
        run of arrow-key presses only draws the one it stops on."""
        self._history_preview_wanted = digest
        QTimer.singleShot(0, self._render_history_preview)

    def _render_history_preview(self) -> None:
        panel = self._history_panel
        digest = getattr(self, "_history_preview_wanted", None)
        self._history_preview_wanted = None
        if panel is None or digest is None or not panel.isVisible() or panel.selected() != digest:
            return
        size = panel.preview_size()
        if size.width() < 40 or size.height() < 40:
            return
        key = (self._history_thumb_key(digest), size.width(), size.height())
        pixmap = self._history_previews.get(key) if digest else None
        if pixmap is None:
            pixmap = self._render_history_thumb(digest, size.width() - 2, size.height() - 2)
            if pixmap is None:
                return
            if digest:  # the live page changes; a stored version doesn't
                if len(self._history_previews) >= 12:
                    del self._history_previews[next(iter(self._history_previews))]
                self._history_previews[key] = pixmap
        panel.set_preview(digest, pixmap)
        self._release_thumbnail_scene()

    def _on_history_closed(self) -> None:
        self._history_thumb_queue = []
        self._release_thumbnail_scene()
        self._release_overlay_filter()
        self._return_focus_to_canvas()

    def _release_thumbnail_scene(self) -> None:
        if self._thumb_scene is not None:
            self._thumb_scene.clear_active_page()
            self._thumb_scene = None

    def _render_next_history_thumb(self) -> None:
        panel = self._history_panel
        if panel is None or not panel.isVisible() or not self._history_thumb_queue:
            self._release_thumbnail_scene()
            return
        digest = self._history_thumb_queue.pop(0)
        pixmap = self._render_history_thumb(digest)
        if pixmap is not None:
            panel.set_thumbnail(digest, pixmap)
            if digest:  # the live page ("") changes; a stored version doesn't
                if len(self._history_thumbs) >= 128:
                    del self._history_thumbs[next(iter(self._history_thumbs))]
                self._history_thumbs[self._history_thumb_key(digest)] = pixmap
        QTimer.singleShot(0, self._render_next_history_thumb)

    def _render_history_thumb(
        self, digest: str, width: int | None = None, height: int | None = None
    ) -> QPixmap | None:
        """Draw one version — or, for the empty digest, the live page — at
        thumbnail size unless told otherwise."""
        if not self.current_workspace_path or self._history_page is None:
            return None
        section_uid, page_uid = self._history_page
        try:
            if digest:
                page = self._history.version_page(digest)
                if page is None:
                    return None
            else:
                page = self._workspace.find_page(section_uid, page_uid)
                if page is None:
                    return None
                if self._scene.current_page is page:
                    # Already built on the canvas: building it again in a
                    # second scene was the slowest thumbnail of the lot.
                    return self._paint_thumbnail(self._scene, page, width, height)
                if not page.is_loaded:
                    page.load_content(self.current_workspace_path)
            return self._render_page_thumbnail(page, width, height)
        except Exception as exc:
            print(f"History thumbnail failed: {exc}")
            return None

    def _render_page_thumbnail(
        self, page: Page, width: int | None = None, height: int | None = None
    ) -> QPixmap:
        """Render *page* small, in a scene of its own."""
        scene = self._thumb_scene
        if scene is None:
            scene = CanvasScene()
            scene.set_theme_mode(dark=self._theme_is_dark)
            scene._suppress_interactive_foreground = True
            scene._suppress_media_badges = True
            scene._suppress_ui_affordances = True
            self._thumb_scene = scene

        scene.load_page(page)
        scene._is_offscreen_render_target = True
        for item in scene.items():
            item.setCacheMode(QGraphicsItem.CacheMode.NoCache)
        return self._paint_thumbnail(scene, page, width, height)

    def _paint_thumbnail(
        self,
        scene: CanvasScene,
        page: Page,
        width: int | None = None,
        height: int | None = None,
    ) -> QPixmap:
        """The paper, then what is written on it, as the page map draws it.

        The same way for the live scene and the thumbnail scene, so "now" and
        the stored versions look alike. Not prepare_media_for_export: that
        rasters every PDF card at print resolution, for a picture 92 px wide.
        """
        from ...ui.history_panel import THUMB_H, THUMB_W

        w, h = width or THUMB_W, height or THUMB_H
        source = page_export.export_rect(scene, page)
        scale = min(w / max(source.width(), 1.0), h / max(source.height(), 1.0))
        target = QRectF(0, 0, source.width() * scale, source.height() * scale)
        target.moveCenter(QRectF(0, 0, w, h).center())
        dpr = self.devicePixelRatioF()
        for media in page.media_items:
            wake = getattr(scene.item_for(MEDIA, media), "ensure_preview_render", None)
            if wake is not None:
                wake(media.width * scale * dpr)

        surround, sheets, paper = scene.paper_regions(source)
        pixmap = QPixmap(round(w * dpr), round(h * dpr))
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.save()
        painter.translate(target.topLeft())
        painter.scale(scale, scale)
        painter.translate(-source.topLeft())
        painter.fillRect(source, surround)
        for sheet in sheets:
            painter.fillRect(sheet, paper)
        painter.restore()
        scene.render_content(painter, target, source)
        painter.end()
        return pixmap

    def _restore_page_version(self, digest: str) -> None:
        if not self.current_workspace_path or self._history_page is None:
            return
        section_uid, page_uid = self._history_page
        page = self._workspace.find_page(section_uid, page_uid)
        if page is None:
            return

        conflict = self._history.is_conflict(digest)
        body = self._history.restorable_body(page_uid, digest)
        if conflict:
            prompt = (
                f'Replace "{page.title}" with the copy from another device? '
                "What is here now is saved to history first, so this can be "
                "undone."
            )
        else:
            prompt = (
                f'Replace "{page.title}" with this earlier version? '
                "The current one is saved to history first, so this can be undone."
            )
        if body is None:
            glass_warn(self, "Restore", "That version is no longer available.")
            self._refresh_history_panel()
            return
        if not glass_confirm(
            self, "Restore Version", prompt, confirm="Restore", destructive=False
        ):
            return

        self._snapshot_before("pre-restore")
        if not self._history.apply_version(section_uid, page_uid, body, digest):
            glass_warn(self, "Restore", "That version could not be read.")
            return
        # Away first: what follows rebuilds the sidebar and reloads the canvas,
        # and none of it should be able to leave the card standing over a page
        # that has already changed.
        if self._history_panel is not None:
            self._history_panel.close_animated()
        if conflict:
            self._refresh_conflicts()
        if (
            self._scene.current_page is not None
            and self._scene.current_page.uid == page.uid
        ):
            self._scene.load_page(page)
        self._sidebar.refresh()
        self._sidebar.select_page(section_uid, page_uid)
        self._mark_clean()

    def _discard_page_conflict(self, key: str) -> None:
        """Throw away one copy from another device, with a confirmation.

        It is the only remaining record of what that device had, so this asks —
        and it is deliberately the small button, not the obvious one.
        """
        if not self._history.is_conflict(key) or self._history_page is None:
            return
        if not glass_confirm(
            self,
            "Discard Copy",
            "Throw away the copy that arrived from another device? "
            "What is on this page now is kept.",
            confirm="Discard",
        ):
            return
        self._history.discard_conflict(key)
        self._refresh_conflicts()
        self._refresh_history_panel()

    def _open_current_page_history(self) -> None:
        page = self._scene.current_page
        if page is not None:
            self._open_page_history(page.uid)

    def _open_page_history(self, page_uid: str) -> None:
        feature_use.mark("page_history")
        location = self._workspace.locate_page(page_uid)
        if location is not None:
            self._open_history_panel(*location)

    # ── History settings (Settings ▸ Saving & Sharing) ──────────────
    def _push_history_options(self) -> None:
        window = self._settings_window
        if window is None:
            return
        window.set_history_options(
            autosave_ms=self._autosave_interval_ms,
            interval_min=self._history.interval_min,
            retention_days=int(get_pref("history_retention_days")),
            budget_mb=int(get_pref("history_max_mb")),
            external=self._history.external,
            trash_retention_days=self._trash_retention_days(),
        )
        self._refresh_history_status()

    def _set_history_pref(self, key: str, value: int) -> None:
        set_pref(key, value)
        self._history.prune()
        self._refresh_history_status()

    def _on_history_interval_changed(self, minutes: int) -> None:
        set_pref("history_interval_min", minutes)
        self._history.reset_interval_floor()
        self._refresh_history_status()

    def _on_history_external_toggled(self, external: bool) -> None:
        self._history.set_external(external)
        self._refresh_history_status()

    def _on_snapshot_now(self) -> None:
        self._autosave()
        taken = self._history.snapshot("manual", force=True)
        self._refresh_history_status()
        if taken is None:
            glass_info(
                self,
                "Version History",
                "Nothing has changed since the last version was stored.",
            )

    def _on_trash_retention_changed(self, days: int) -> None:
        set_pref("trash_retention_days", days)
        self._purge_expired_trash()
        self._refresh_history_status()

    def _refresh_history_status(self) -> None:
        """The "what is this costing me" line: the honest answer, measured."""
        panel = self._settings_window
        if panel is None:
            return
        if not self.current_workspace_path:
            panel.set_history_status("Open a notebook to store versions.")
            return
        if not self._history.enabled:
            panel.set_history_status("History is off. No versions are being stored.")
            return
        usage = self._history.usage()
        if usage is None:
            panel.set_history_status("")
            return
        entries, used = usage
        if not entries:
            panel.set_history_status("No versions stored yet.")
            return
        from ...ui.trash_panel import format_age

        kept = "1 snapshot" if len(entries) == 1 else f"{len(entries)} snapshots"
        panel.set_history_status(
            f"Last saved {format_age(entries[0]['created_at'])} · "
            f"{kept} kept · using {_format_bytes(used)}"
        )
