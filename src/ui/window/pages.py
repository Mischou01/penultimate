"""MainWindow's page and section actions.

Selecting a page, and creating, moving, duplicating, renaming and deleting
pages and sections, from the sidebar, the canvas and the page header. The
notebook model does the bookkeeping; this is the window's side: prompts, the
sidebar, and which page is open afterwards.
"""

from __future__ import annotations

from pathlib import Path

from ...core import feature_use
from ...core.glass_dialog import glass_confirm, glass_info
from ...io.file_io import (
    delete_page_file,
    delete_section_dir,
    move_page_file,
    rename_page,
    rename_section,
    save_page,
    save_workspace,
    save_workspace_metadata_checkpoint,
    section_dir_name,
    store_asset,
)
from ...model.page import NEW_PAGE_LAYOUT, BackgroundStyle, Page, PageLayout
from ...model.section import Section


class PageActionsMixin:
    def _on_page_layout_changed(self, layout: PageLayout) -> None:
        page = self._scene.current_page
        if page is None or page.layout == layout:
            self._sync_background_controls_from_current_page()
            return
        if page.change_layout(layout):
            # Earlier steps still hold the old coordinates.
            self._scene.discard_undo_history(page.uid)
        self._notebook.touch()
        self._save_current_page_metadata(page)
        self._scene.load_page(page)
        if page.size_px is not None:
            self._view.fit_to_page()
        elif layout == PageLayout.SEMI_INFINITE:
            self._view.scroll_to_start()
        else:
            self._view.scroll_to_title()
        self._sync_background_controls_from_current_page()
        self._sync_settings_window_from_state()

    def _on_page_selected(self, section_uid: str, page_uid: str) -> None:
        page = self._notebook.find_page(section_uid, page_uid)
        # Tell the walker before anything loads: it must never close the page
        # somebody is about to look at.
        if self._ink_indexer is not None:
            self._ink_indexer.set_current_page(page_uid)
            self._ink_indexer.note_activity()
        if page is not None:
            holder = self._pane_for_page(page)
            if holder is not None and holder is not self._pane:
                # The other half already has it. Go there, rather than put one
                # Page model on two live canvases — both would edit the same
                # lists and whichever saved last would win.
                self._set_active_pane(self._panes.index(holder))
                return
            # Already on this canvas — re-selecting it in the sidebar, or the
            # split handing the highlight back, must not rebuild the scene
            # under a caret or a press in flight. Everything below still runs:
            # the toolbar has to agree with the page either way.
            if self._scene.current_page is not page:
                # Write the page being left behind first. Autosave only ever
                # writes what is open, so the edits of the last few seconds
                # would otherwise sit in memory with nothing left to write
                # them — and a page held unsaved is also a page another device
                # cannot safely update underneath us.
                self._autosave()
                self._load_page_into_pane(self._pane, page)
            self._sync_background_controls_from_current_page()
            self._toolbar.set_ruler_style(page.ruler_style)
            self._sync_settings_window_from_state()
            self._persist_session()
            if any(media.kind == "pdf" for media in page.media_items):
                feature_use.note("pdf_page_opened")
            # A page switch is a pause, so a hint waiting for one may show.
            feature_use.note("page_shown", page.uid)
            # In fullscreen the sidebar is summoned for one errand; picking the
            # page is the errand finishing, so give the canvas its width back.
            if self._is_fullscreen and self._sidebar.isVisible():
                self._set_sidebar_visible(False, persist=False)

    def _on_no_page_selected(self) -> None:
        # Written first: the Start page draws its thumbnails from the files.
        self._autosave()
        self._scene.clear_active_page()
        self._sync_background_controls_from_current_page()
        self._sync_settings_window_from_state()

    def _on_new_section(self) -> None:
        section = self._notebook.add_section(
            Section(title=f"Section {len(self._notebook.sections) + 1}")
        )
        if self.current_workspace_path:
            save_workspace(self.current_workspace_path, self._notebook)
        self._sidebar.refresh()
        self._sidebar.select_section(section.uid)

    def _on_new_subsection(self, parent_uid: str) -> None:
        parent = self._notebook.find_section(parent_uid)
        if parent is None:
            return
        child_count = len(self._notebook.child_sections(parent_uid))
        section = self._notebook.add_section(
            Section(title=f"Subsection {child_count + 1}")
        )
        # Nested by set_section_parent rather than by hand, so the flat list is
        # put in the order the sidebar draws it at the same time.
        self._notebook.set_section_parent(section.uid, parent_uid)
        if self.current_workspace_path:
            save_workspace(self.current_workspace_path, self._notebook)
        self._sidebar.refresh()
        self._sidebar.select_section(section.uid)

    def _on_move_section_requested(
        self, section_uid: str, parent_uid: str, before_uid: str = ""
    ) -> None:
        if not self._notebook.move_section(
            section_uid, parent_uid or None, before_uid or None
        ):
            return
        if parent_uid:
            feature_use.mark("nest_sections")
        if self.current_workspace_path:
            save_workspace_metadata_checkpoint(
                self.current_workspace_path, self._notebook
            )
        self._sidebar.refresh()
        # Moving a section is not a request to read it: the open page stays
        # open, and the section is only unfolded into view where it landed.
        current = self._scene.current_page
        location = self._workspace.locate_page(current.uid) if current else None
        if location is None:
            self._sidebar.select_section(section_uid)
            return
        self._sidebar.select_page(*location)
        self._sidebar.reveal_section(section_uid)

    def _on_new_page(self, section_uid: str) -> None:
        section = self._notebook.find_section(section_uid)
        if section is None:
            return

        title = f"Page {len(section.pages) + 1}"
        shaped = self._page_from_section_template(section, title)
        page = self._notebook.add_page(
            shaped or Page(title=title, layout=NEW_PAGE_LAYOUT), section_uid=section_uid
        )
        if self.current_workspace_path:
            save_page(self.current_workspace_path, section.title, page, section.uid)
        self._sidebar.refresh()
        self._examples_page_added(section)
        self._sidebar.select_page(section_uid, page.uid)
        if shaped is None:
            self._offer_templates(section, page)
        else:
            self._start_in_title_blank(page)

    def _on_add_page_below_requested(self, layout_value: str = "") -> None:
        page = self._scene.current_page
        if page is None:
            return

        # The button only exists on fixed layouts, and it always stacks another
        # sheet onto *this* page — never a new page in the section. An empty
        # layout_value repeats the page's own format; anything else stacks a
        # sheet at that format's real size.
        if page.size_px is None:
            return

        requested_layout: PageLayout | None = None
        if layout_value:
            try:
                requested_layout = PageLayout(layout_value)
            except ValueError:
                requested_layout = None

        page.add_sheet(requested_layout)
        self._notebook.touch()
        self._save_current_page_metadata(page)
        self._scene.recalculate_scene_rect()
        self._scene.update()

    def _on_remove_last_sheet_requested(self) -> None:
        page = self._scene.current_page
        if page is None or page.size_px is None:
            return
        if not page.remove_last_sheet():
            return
        self._notebook.touch()
        self._save_current_page_metadata(page)
        self._scene.recalculate_scene_rect()
        self._scene.update()

    def _save_current_page_metadata(self, page: Page) -> None:
        # Everything that reaches here is the user reshaping the page itself —
        # its layout, a sheet added or taken away — so it is an edit whether or
        # not there is a workspace to write it to yet.
        page.touch()
        if not self.current_workspace_path:
            return
        section = next(
            (s for s in self._notebook.sections if any(p.uid == page.uid for p in s.pages)),
            None,
        )
        if section is not None:
            save_page(self.current_workspace_path, section.title, page, section.uid)

    def _on_delete_current_page_from_canvas(self) -> None:
        page = self._scene.current_page
        if page is None:
            return
        for section in self._notebook.sections:
            for candidate in section.pages:
                if candidate.uid == page.uid:
                    self._on_delete_page_requested(section.uid, page.uid)
                    return

    def _reselect_after_delete(
        self,
        *,
        keep_page_uid: str | None,
        fallback_section_uid: str | None,
        fallback_page_uid: str | None,
    ) -> None:
        self._sidebar.refresh()

        if keep_page_uid is not None:
            keep_location = self._workspace.locate_page(keep_page_uid)
            if keep_location is not None:
                self._sidebar.select_page(*keep_location)
                self._drop_orphaned_pane()
                return

        if fallback_section_uid is not None and fallback_page_uid is not None:
            if (
                self._notebook.find_page(fallback_section_uid, fallback_page_uid)
                is not None
            ):
                self._sidebar.select_page(fallback_section_uid, fallback_page_uid)
                self._drop_orphaned_pane()
                return

        if self._sidebar.select_first_page():
            self._drop_orphaned_pane()
            return
        self._scene.clear_active_page()
        self._drop_orphaned_pane()
        self._sync_settings_window_from_state()

    def _on_delete_page_requested(self, section_uid: str, page_uid: str) -> None:
        section = self._notebook.find_section(section_uid)
        page = self._notebook.find_page(section_uid, page_uid)
        if section is None or page is None:
            return

        if not glass_confirm(self, "Delete Page", f'Delete page "{page.title}"?'):
            return

        current_page_uid = (
            self._scene.current_page.uid
            if self._scene.current_page is not None
            else None
        )
        keep_page_uid = current_page_uid if current_page_uid != page_uid else None

        deleted_index = next(
            (
                index
                for index, candidate in enumerate(section.pages)
                if candidate.uid == page_uid
            ),
            -1,
        )
        fallback_page_uid: str | None = None
        if deleted_index >= 0 and len(section.pages) > 1:
            if deleted_index + 1 < len(section.pages):
                fallback_page_uid = section.pages[deleted_index + 1].uid
            else:
                fallback_page_uid = section.pages[deleted_index - 1].uid

        if not self._notebook.remove_page(section_uid, page_uid):
            return

        if self.current_workspace_path:
            delete_page_file(
                self.current_workspace_path, section.title, page_uid, section.uid
            )
            self._refresh_trash_count()

        self._reselect_after_delete(
            keep_page_uid=keep_page_uid,
            fallback_section_uid=section_uid,
            fallback_page_uid=fallback_page_uid,
        )

    def _on_delete_section_requested(self, section_uid: str) -> None:
        section = self._notebook.find_section(section_uid)
        if section is None:
            return

        doomed = self._notebook.section_subtree(section_uid)
        page_count = sum(len(candidate.pages) for candidate in doomed)
        nested = len(doomed) - 1
        if nested:
            body = (
                f"The section goes, with the {nested} "
                f"{'subsection' if nested == 1 else 'subsections'} inside it "
                f"and all {page_count} {'page' if page_count == 1 else 'pages'}."
            )
        else:
            label = "page goes" if page_count == 1 else "pages go"
            body = f"The section goes, and its {page_count} {label} with it."
        if not glass_confirm(
            self,
            f"Delete “{section.title}”?",
            body,
            detail=self._trash_window_note(),
        ):
            return

        self._snapshot_before("delete-section")

        current_page_uid = (
            self._scene.current_page.uid
            if self._scene.current_page is not None
            else None
        )
        # Against the whole branch, not just its root: the open page may be in
        # a subsection, and that goes too.
        doomed_uids = {candidate.uid for candidate in doomed}
        keep_page_uid = None
        if current_page_uid is not None:
            keep_location = self._workspace.locate_page(current_page_uid)
            if keep_location is not None and keep_location[0] not in doomed_uids:
                keep_page_uid = current_page_uid

        fallback_page_uid: str | None = None
        fallback_section_uid: str | None = None
        section_index = next(
            (
                index
                for index, candidate in enumerate(self._notebook.sections)
                if candidate.uid == section_uid
            ),
            -1,
        )
        if section_index >= 0:
            neighbor_sections = (
                self._notebook.sections[section_index + 1 :]
                + self._notebook.sections[:section_index]
            )
            for candidate in neighbor_sections:
                if candidate.uid in doomed_uids:
                    continue
                if candidate.pages:
                    fallback_section_uid = candidate.uid
                    fallback_page_uid = candidate.pages[0].uid
                    break

        if not self._notebook.remove_section_tree(section_uid):
            return

        if self.current_workspace_path:
            # Outermost first, so a subsection is in the trash before the branch
            # it hung off stops being able to name it.
            for candidate in doomed:
                delete_section_dir(
                    self.current_workspace_path, candidate.title, candidate.uid
                )
            self._refresh_trash_count()

        self._reselect_after_delete(
            keep_page_uid=keep_page_uid,
            fallback_section_uid=fallback_section_uid,
            fallback_page_uid=fallback_page_uid,
        )

    def _on_duplicate_page_requested(self, section_uid: str, page_uid: str) -> None:
        feature_use.note("page_duplicated")
        page = self._notebook.find_page(section_uid, page_uid)
        if page is not None and not page.is_loaded and self.current_workspace_path:
            page.load_content(self.current_workspace_path)

        duplicate = self._notebook.duplicate_page(section_uid, page_uid)
        if duplicate is None:
            return

        if self.current_workspace_path:
            section = self._notebook.find_section(section_uid)
            if section is not None:
                save_page(
                    self.current_workspace_path, section.title, duplicate, section.uid
                )

        self._sidebar.refresh()
        self._sidebar.select_page(section_uid, duplicate.uid)

    def _on_move_page_requested(
        self, page_uid: str, target_section_uid: str, index: int = -1
    ) -> None:
        current_page_uid = (
            self._scene.current_page.uid
            if self._scene.current_page is not None
            else None
        )
        old_location = self._workspace.locate_page(page_uid)
        moved_location = self._notebook.move_page_to_section(
            page_uid, target_section_uid, index
        )
        if moved_location is None:
            return

        if (
            old_location is not None
            and old_location[0] != target_section_uid
            and self.current_workspace_path
        ):
            old_section = self._notebook.find_section(old_location[0])
            target_section = self._notebook.find_section(target_section_uid)
            if old_section is not None and target_section is not None:
                move_page_file(
                    self.current_workspace_path,
                    page_uid,
                    old_section.title,
                    target_section.title,
                    old_section.uid,
                    target_section.uid,
                )

        moved_page = self._notebook.find_page(*moved_location)
        if moved_page is not None and self.current_workspace_path:
            target_section = self._notebook.find_section(target_section_uid)
            if target_section is not None:
                dir_name = section_dir_name(
                    self.current_workspace_path,
                    target_section.title,
                    target_section.uid,
                )
                moved_page.file_path = str(
                    (
                        Path(self.current_workspace_path)
                        / dir_name
                        / f"{page_uid}.page"
                    ).resolve()
                )

        self._sidebar.refresh()
        if current_page_uid == page_uid:
            self._sidebar.select_page(*moved_location)
            return

        if current_page_uid is not None:
            keep_location = self._workspace.locate_page(current_page_uid)
            if keep_location is not None:
                self._sidebar.select_page(*keep_location)
                return

        self._sidebar.select_page(*moved_location)

    def _on_page_renamed(self, section_uid: str, page_uid: str, new_title: str) -> None:
        page = self._notebook.find_page(section_uid, page_uid)
        if page:
            page.title = new_title
            # A title is the one part of a page that can be rewritten without
            # the canvas hearing about it: the rename signals carry no
            # content_changed, so autosave would never stamp this one.
            page.touch()
            self._notebook.touch()
            current = self._scene.current_page
            if current is not None and current.uid == page_uid:
                self._scene.set_page_header_title(new_title, emit_signal=False)
            self._refresh_text_links()
        if self.current_workspace_path and page:
            section = self._notebook.find_section(section_uid)
            if section is not None:
                rename_page(
                    self.current_workspace_path, section.title, page, section.uid
                )

    def _on_section_renamed(self, section_uid: str, new_title: str) -> None:
        if self.current_workspace_path:
            section = self._notebook.find_section(section_uid)
            if section is not None:
                rename_section(
                    self.current_workspace_path, section.title, new_title, section.uid
                )

    def _on_delete_empty_sections_requested(self) -> None:
        # A page-less section that still holds subsections is a folder, not a
        # leftover — the model decides which is which.
        doomed_uids = set(self._notebook.empty_section_uids())
        empty_sections = [
            section for section in self._notebook.sections
            if section.uid in doomed_uids
        ]
        if not empty_sections:
            glass_info(
                self, "Delete Empty Sections", "No empty sections found."
            )
            return

        count = len(empty_sections)
        label = "section" if count == 1 else "sections"
        if not glass_confirm(
            self, "Delete Empty Sections", f"Delete {count} empty {label}?"
        ):
            return

        self._snapshot_before("delete-empty-sections")

        current_page_uid = (
            self._scene.current_page.uid
            if self._scene.current_page is not None
            else None
        )
        removed_uids = self._notebook.remove_empty_sections()
        if not removed_uids:
            return

        if self.current_workspace_path:
            for empty_section in empty_sections:
                delete_section_dir(
                    self.current_workspace_path, empty_section.title, empty_section.uid
                )
            self._refresh_trash_count()

        self._sidebar.refresh()
        if current_page_uid is not None:
            keep_location = self._workspace.locate_page(current_page_uid)
            if keep_location is not None:
                self._sidebar.select_page(*keep_location)
                return
        if self._sidebar.select_first_page():
            self._drop_orphaned_pane()
            return
        self._scene.clear_active_page()
        self._drop_orphaned_pane()
        self._sync_settings_window_from_state()

    def _on_scene_page_title_changed(self, title: str) -> None:
        page = self._scene.current_page
        if page is None:
            return
        page.title = title
        page.touch()
        self._notebook.touch()
        self._refresh_text_links()

        section = None
        for s in self._notebook.sections:
            if any(candidate.uid == page.uid for candidate in s.pages):
                section = s
                break
        if section is None:
            return

        self._sidebar.update_page_title(section.uid, page.uid, title)
        if self.current_workspace_path:
            rename_page(self.current_workspace_path, section.title, page, section.uid)

    def _on_background_style_changed(self, style: BackgroundStyle) -> None:
        page = self._scene.current_page
        if page is None:
            self._sync_background_controls_from_current_page()
            return
        if page.background == style and not (
            style != BackgroundStyle.CUSTOM and page.background_image_path is not None
        ):
            self._sync_background_controls_from_current_page()
            return
        page.background = style
        if style != BackgroundStyle.CUSTOM:
            page.background_image_path = None
        self._notebook.touch()
        self._sync_background_controls_from_current_page()
        self._scene.update()

    def _on_custom_background_requested(self) -> None:
        page = self._scene.current_page
        if page is None:
            self._sync_background_controls_from_current_page()
            return
        path = self._pick_media_file(
            "Choose Background Image", "Images (*.png *.jpg *.jpeg *.bmp *.webp)"
        )
        if not path:
            self._sync_background_controls_from_current_page()
            return
        if self.current_workspace_path:
            # A copy in the notebook travels with it; the picked path would not.
            try:
                path = store_asset(self.current_workspace_path, path)
            except OSError:
                pass
            page.notebook_dir = str(self.current_workspace_path)
        if (
            page.background == BackgroundStyle.CUSTOM
            and page.background_image_path == path
        ):
            self._sync_background_controls_from_current_page()
            return
        page.background = BackgroundStyle.CUSTOM
        page.background_image_path = path
        self._notebook.touch()
        self._sync_background_controls_from_current_page()
        self._scene.update()

    def _sync_background_controls_from_current_page(self) -> None:
        page = self._scene.current_page
        if page is None:
            self._toolbar.set_page_layout(None)
            return
        self._toolbar.set_background_style(page.background)
        self._toolbar.set_page_layout(page.layout)
