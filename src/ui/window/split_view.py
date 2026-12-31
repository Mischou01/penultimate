"""MainWindow's split view: two pages side by side.

Opening and closing the second pane, choosing the page for it, and dragging a
selection across the seam from one page onto the other. Each pane is a
CanvasPane (ui/canvas_panes.py); one Page is never on two canvases at once.
"""

from __future__ import annotations

from ...core import feature_use

from PySide6.QtCore import QPoint, QTimer

from ...core.canvas_view import CanvasView
from ...core.glass_dialog import glass_info
from ...model.page import Page, PageLayout
from ..canvas_panes import CanvasPane, make_pane
from ..connections_popup import Candidate, ConnectionsPopup


class SplitViewMixin:
    def _is_split(self) -> bool:
        return len(self._panes) > 1

    def _toggle_split_view(self) -> None:
        """Ctrl+\\: fold an open split away, or ask what to open beside.

        Opening asks rather than guesses. Which page you want next to this one
        is the whole reason to split, and no rule about open tabs or page
        order can know it — so the shortcut leads to a picker, and the choice
        is made once instead of corrected afterwards.
        """
        feature_use.mark("split_view")
        if self._is_split():
            self._set_split(False)
        else:
            self._open_split_picker()

    def _set_split(self, on: bool, target: tuple[str, str] | None = None) -> None:
        if on == self._is_split() or self._split_transition:
            return
        if on and target is None:
            return  # the other half is a page you chose, never a guess
        self._split_transition = True
        try:
            self._dismiss_settings()
            self._show_canvas()
            if on:
                self._finish_template_edit()  # a template is edited on one canvas
                self._open_split(target)
            else:
                self._close_split()
        finally:
            self._split_transition = False

    def _split_candidates(self) -> list[Candidate]:
        """Every page the other half could open on.

        Never one already on a canvas: two live scenes over one Page model
        would both be editing the same lists, and whichever saved last would
        win.
        """
        on_screen = {
            pane.scene.current_page.uid
            for pane in self._panes
            if pane.scene.current_page is not None
        }
        return [
            Candidate("page", f"{section.uid}|{page.uid}", page.title, section.title)
            for section in self._notebook.sections
            if not section.hidden
            for page in section.pages
            if page.uid not in on_screen
        ]

    def _open_split_picker(self) -> None:
        """The list Ctrl+\\ opens: which page goes in the other half."""
        if self._scene.current_page is None:
            glass_info(
                self,
                "Split view",
                "Open a page first — the split puts a second one beside it.",
            )
            return
        candidates = self._split_candidates()
        if not candidates:
            glass_info(
                self,
                "Split view",
                "There is only one page to show. Add another and the second "
                "half has something to open.",
            )
            return
        if self._scene.is_text_editing_active():
            self._scene.finalize_active_text_item()
        self._dismiss_settings()
        popup = self._split_popup
        if popup is None:
            popup = ConnectionsPopup(self)
            popup.chosen.connect(self._on_split_page_chosen)
            self._split_popup = popup
        popup.set_theme(self._theme)
        top_left = self.mapToGlobal(self.rect().topLeft())
        anchor = QPoint(
            top_left.x() + (self.width() - popup.CARD_W) // 2,
            top_left.y() + max(48, int(self.height() * 0.13)),
        )
        popup.open_at(
            anchor,
            candidates,
            set(),
            placeholder="Open a page in the other half",
            coin_tags=False,
        )

    def _on_split_page_chosen(self, _kind: str, token: str) -> None:
        section_uid, _sep, page_uid = token.partition("|")
        # Next tick: the popup still holds the mouse and keyboard grab, and
        # anything this opens would come up frozen behind it.
        QTimer.singleShot(0, lambda: self._open_page_beside(section_uid, page_uid))

    def _open_page_beside(self, section_uid: str, page_uid: str) -> None:
        """Show a page in the other half, keeping the one you are on.

        The sidebar's "Open Beside", and the reason the split is worth having:
        you pick both halves rather than taking whatever the split opened on.
        """
        page = self._notebook.find_page(section_uid, page_uid)
        if page is None:
            return
        self._dismiss_settings()
        if self._scene.current_page is None:
            # Nothing to put it beside — just open it.
            self._sidebar.select_page(section_uid, page_uid)
            return
        self._show_canvas()
        if not self._is_split():
            self._set_split(True, (section_uid, page_uid))
            return
        other = self._panes[1 - self._active_pane]  # only ever two halves
        if other.scene.current_page is not page:
            if self._scene.current_page is page:
                return  # it is already the half you are writing in
            self._load_page_into_pane(other, page)
        self._set_active_pane(self._panes.index(other))

    def _frame_page(self, pane: CanvasPane) -> None:
        """Where a page sits when it arrives on a canvas.

        Half the width is not half a page: at 1.0 a sheet that filled the
        window is cropped down the middle, which is what a split that "zooms
        wrong" looks like. Split, a fixed sheet is fitted to the half it landed
        in; on one canvas the old 1.0 stands, because there it already fits.
        """
        page = pane.scene.current_page
        if page is None or page.size_px is None:
            pane.view.zoom_to(1.0)
            if page is not None and page.layout == PageLayout.SEMI_INFINITE:
                pane.view.scroll_to_start()
            elif page is not None:
                pane.view.scroll_to_title()
        elif self._is_split():
            pane.view.fit_to_page()
        else:
            pane.view.center_on_page()

    def _refit_pane(self, pane: CanvasPane) -> None:
        """The pane's width changed under a page already on it.

        Only a fixed sheet is re-framed: an infinite canvas has no width to
        fit, so opening or closing the split beside it must leave the zoom
        somebody chose exactly where they left it.
        """
        page = pane.scene.current_page
        if page is not None and page.size_px is not None:
            self._frame_page(pane)

    def _load_page_into_pane(self, pane: CanvasPane, page: Page) -> None:
        """Put *page* on *pane*'s canvas, having written what it held first."""
        self._autosave_pane(pane)
        if not page.is_loaded and self.current_workspace_path:
            page.load_content(self.current_workspace_path)
        pane.scene.load_page(page)
        self._frame_page(pane)
        # Opened, not edited: without this the next autosave tick would find no
        # record of the page and rewrite a file nothing has changed.
        pane.dirty = pane.edited = False
        pane.saved_page_token = (
            self.current_workspace_path,
            page.save_state_token(),
        )

    def _open_split(self, target: tuple[str, str]) -> None:
        current = self._scene.current_page
        if current is None:
            return
        page = self._notebook.find_page(*target)
        if page is None or page is current:
            return
        self._autosave()  # the first pane's page, before anything else moves

        pane = make_pane()
        self._panes.append(pane)
        pane.scene.context_extras = self._panes[0].scene.context_extras
        pane.scene.ask_about_selection = self._panes[0].scene.ask_about_selection
        self._wire_pane(pane)
        # A canvas arrives with the library's defaults and no tool. Both are
        # settled before it is on screen, so the second half is never a frame
        # of the wrong theme or a press with nothing to draw with.
        self._apply_canvas_settings(pane)
        self._apply_tool()
        self._canvas_split.addWidget(pane.frame)
        width = max(self._canvas_split.width(), 2)
        self._canvas_split.setSizes([width // 2, width - width // 2])
        self._load_page_into_pane(pane, page)
        self._refit_pane(self._panes[0])  # it just lost half its width as well
        self._set_active_pane(len(self._panes) - 1)
        self._sync_pane_frames()

    def _close_split(self) -> None:
        """Fold back to one canvas, keeping the page you were last writing on.

        Pane 0 is the one that survives, always: the presentation controller,
        the search panel and the fullscreen dock were all handed its view when
        the window was built, and re-seating them is a far worse trade than
        moving one page across.
        """
        self._autosave()
        keep = self._panes[self._active_pane]
        primary = self._panes[0]
        page = keep.scene.current_page
        # An infinite canvas has no width to fit, so the magnification the page
        # was being read at travels across with it. A fixed sheet is re-framed
        # to the whole window instead — that is what it lost when the split
        # opened.
        carried = (
            keep.view.zoom_level
            if page is not None and page.size_px is None
            else None
        )
        # The panels are children of *a* viewport, and the one they are
        # sitting on may be the one about to be deleted — a child dies with
        # its parent, and the next _reseat_overlays would then be asking a
        # freed C++ object who its parent is. Move them home first.
        self._active_pane = 0
        self._reseat_overlays(closed=True)
        for pane in self._panes[1:]:
            pane.scene.clear_active_page()
            pane.frame.setParent(None)
            pane.frame.deleteLater()
        del self._panes[1:]
        if keep is not primary and page is not None:
            self._load_page_into_pane(primary, page)
            if carried is not None:
                primary.view.zoom_to(carried)
        else:
            self._refit_pane(primary)  # a whole window to fill again
        # …and _adopt_active_pane puts the sidebar highlight on whatever
        # survived, along with everything else that follows the canvas.
        self._adopt_active_pane()
        self._sync_pane_frames()

    def _drop_orphaned_pane(self) -> None:
        """Fold the split when the half you are not in shows a page that is gone.

        Deleting, moving or losing a page to another device leaves the pane
        holding it pointing at something the notebook no longer has. The active
        half is reselected by whoever did the deleting; the other half has
        nothing to fall back to that would not be a guess, so it closes.
        """
        if not self._is_split():
            return
        for index, pane in enumerate(self._panes):
            page = pane.scene.current_page
            if index == self._active_pane or page is None:
                continue
            if self._workspace.locate_page(page.uid) is None:
                self._set_split(False)
                return

    # ── Dragging a selection across the seam ─────────────────────────

    def _pane_under_global(self, global_pos: QPoint) -> CanvasPane | None:
        for pane in self._panes:
            viewport = pane.view.viewport()
            if not viewport.isVisible():
                continue
            if viewport.rect().contains(viewport.mapFromGlobal(global_pos)):
                return pane
        return None

    def _hover_dragged_selection(
        self, view: CanvasView, global_pos: QPoint | None
    ) -> None:
        """Light the half a selection would land in if it were let go now."""
        target = None if global_pos is None else self._pane_under_global(global_pos)
        for pane in self._panes:
            pane.frame.set_drop_target(
                pane is target and pane.view is not view
            )

    def _take_dragged_selection(self, view: CanvasView, global_pos: QPoint) -> bool:
        """Move a selection let go over the other half onto that half's page.

        Two panes are two scenes with two undo stacks, so this is a lift and a
        landing rather than one move: undo in the half it arrived in takes it
        back off, undo in the half it left puts it back. The drag itself is
        abandoned first — the page it is leaving must not record a move of
        something that is no longer on it.
        """
        for pane in self._panes:
            pane.frame.set_drop_target(False)
        target = self._pane_under_global(global_pos)
        source = next((pane for pane in self._panes if pane.view is view), None)
        if source is None or target is None or target is source:
            return False
        if target.scene.current_page is None:
            return False

        view.abandon_selection_drag()
        payload, bounds = source.scene.selection_payload()
        if not payload:
            view.refresh_selection_overlay()
            return False
        source.scene.delete_selected_items()
        view.refresh_selection_overlay()

        viewport = target.view.viewport()
        at = target.view.mapToScene(viewport.mapFromGlobal(global_pos))
        target.scene.drop_payload(payload, bounds, at)
        self._mark_dirty_for(source)
        self._mark_dirty_for(target)
        # The landing decides where you are working next — you dragged it here
        # to carry on with it — and the handles have to be the arriving canvas'.
        self._set_active_pane(self._panes.index(target))
        target.view.refresh_selection_overlay()
        return True
