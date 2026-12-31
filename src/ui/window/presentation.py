"""MainWindow's presentation hosting.

The frames panel, and around a run the toolbar, pacing bar and minimap, the
rehearsal readout and the prompt to keep or drop what was drawn.
"""

from __future__ import annotations

from ...core import feature_use

from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from ...core.tools import ToolType
from ..presentation_minimap import PresentationMinimap
from ..presentation_pacing import PacingBar
from ..presentation_panel import PresentationPanel
from ..presentation_rehearsal import RehearsalPanel, RehearsalReadout
from ..presentation_save_panel import PresentationSavePanel
from ..presentation_toolbar import PresentationToolbar
from ..presenter_view import AudienceView, PresenterStrip, audience_screen


class PresentationMixin:
    def _toggle_presentation_panel(self) -> None:
        if self._presentation.is_presenting():
            return
        if self._presentation_panel is not None and self._presentation_panel.is_open():
            self._presentation_panel.close_animated()
            return
        self._open_presentation_panel()

    def _open_presentation_panel(self) -> None:
        feature_use.mark("frames")
        self._set_split(False)  # frames are drawn on the pane the run uses
        self._dismiss_settings()
        self._show_canvas()
        if self._presentation_panel is None:
            panel = PresentationPanel(self._view.viewport())
            panel.hide()
            panel.closed.connect(self._on_presentation_panel_closed)
            panel.present_requested.connect(
                lambda: self._start_presentation(from_here=False)
            )
            panel.rehearse_requested.connect(
                lambda: self._start_presentation(from_here=False, rehearse=True)
            )
            panel.frame_selected.connect(self._presentation.select_frame)
            panel.auto_frame_requested.connect(self._on_auto_frame_requested)
            panel.frame_activated.connect(self._on_frame_activated)
            panel.delete_requested.connect(self._presentation.delete_frame)
            panel.duplicate_requested.connect(self._on_duplicate_requested)
            panel.reorder_requested.connect(self._presentation.move_frame)
            panel.title_edited.connect(self._presentation.set_frame_title)
            panel.notes_edited.connect(self._presentation.set_frame_notes)
            panel.reveal_toggled.connect(self._presentation.set_frame_reveal)
            panel.total_minutes_edited.connect(self._on_total_minutes_edited)
            panel.duration_edited.connect(self._presentation.set_frame_duration)
            self._presentation_panel = panel

        panel = self._presentation_panel
        panel.set_theme(self._theme)
        self._presentation.set_theme(self._theme.dark, self._theme.accent)
        self._presentation.begin_authoring()
        # Shown before it is filled: _refresh_presentation_panel skips a panel
        # that is not visible, so filling it first left the filmstrip — and the
        # frame-the-deck offer with it — empty until the next edit. The canvas
        # is the working surface here, so a click on it does not dismiss this.
        self._present_overlay(
            panel,
            lambda: (
                self._refresh_presentation_panel(),
                self._position_presentation_panel(),
            ),
            click_away=False,
        )

    def _position_presentation_panel(self) -> None:
        panel = self._presentation_panel
        if panel is None or not panel.isVisible():
            return
        viewport = self._view.viewport()
        # Right edge: the canvas is the working surface here, so the panel stays
        # out of the middle where frames get drawn.
        x = max(12, viewport.width() - panel.CARD_W - 14)
        y = max(12, (viewport.height() - panel.height()) // 2)
        panel.move_card(x, y)
        # A frame picked in the list flies the canvas there; one blur when it
        # lands (_on_flight_finished), not one per tick of the flight.
        if not self._view.is_flying():
            self._refresh_overlay_backdrop(panel)

    def _refresh_presentation_panel(self) -> None:
        panel = self._presentation_panel
        if panel is None or not panel.isVisible():
            return
        selected = self._presentation.selected_frame()
        page = self._scene.current_page
        deck = self._presentation.deck_offer()
        panel.set_frames(
            self._presentation.frames(),
            selected.uid if selected is not None else None,
            page.presentation_minutes if page is not None else 0.0,
            f"Frame each {deck.noun}  ·  {len(deck.rects)}" if deck else "",
        )
        self._position_presentation_panel()

    def _on_total_minutes_edited(self, minutes: float) -> None:
        page = self._scene.current_page
        if page is None or page.presentation_minutes == minutes:
            return
        page.presentation_minutes = minutes
        self._mark_dirty()
        # Every frame's auto share just moved; the editor shows one of them.
        self._refresh_presentation_panel()

    def _on_frames_changed(self) -> None:
        self._mark_dirty()
        self._refresh_presentation_panel()

    def _on_auto_frame_requested(self) -> None:
        """Make the page's own repeat — its PDF cards or its sheets — the deck."""
        if self._presentation.frame_deck() == 0:
            return
        self._presentation.select_frame(self._presentation.frames()[0])

    def _on_duplicate_requested(self, uid: str) -> None:
        """Reuse a frame's exact size for the next slide, and go to it.

        Flying there is what makes repeated clicks a layout tool: the copy is
        the selection, so the next one lands beside *it*, and you watch the row
        being laid out rather than filling the filmstrip with frames you would
        then have to hunt down on the canvas.
        """
        copy = self._presentation.duplicate_frame(uid)
        if copy is not None:
            self._presentation.reveal_frame(copy)

    def _on_frame_selected(self, frame) -> None:
        if self._presentation_panel is not None:
            self._presentation_panel.select_frame(frame)

    def _on_frame_activated(self, uid: str) -> None:
        frame = next(
            (f for f in self._presentation.frames() if f.uid == uid), None
        )
        if frame is not None:
            self._presentation.reveal_frame(frame)

    def _on_presentation_panel_closed(self) -> None:
        self._presentation.end_authoring()
        self._apply_tool()  # back to whatever the toolbar says
        self._return_focus_to_canvas()

    def _start_presentation(self, *, from_here: bool, rehearse: bool = False) -> None:
        # Presenting takes the whole screen, and the controller was handed the
        # first pane's view and scene when the window was built. Fold back to
        # one canvas rather than teach it about two.
        feature_use.mark("rehearse" if rehearse else "present")
        self._set_split(False)
        self._close_template_cards()
        if self._presentation.is_presenting():
            return
        if not self._presentation.can_present():
            self._open_presentation_panel()
            return
        if self._presentation_panel is not None and self._presentation_panel.is_open():
            self._presentation_panel.close_animated()
        self._show_canvas()
        if from_here:
            self._presentation.start_here()
        else:
            self._presentation.start(0, rehearse=rehearse)

    def _on_presentation_started(self) -> None:
        # The render buffer is no longer stood down for the whole talk: the
        # controller now holds that only while the spotlight dim or an ink
        # replay is actually animating (PresentationController._sync_render_
        # bypass), which is what a laser sweep over a still frame needed.
        # Strip the chrome down to bare canvas: fullscreen hides the sidebar,
        # and the toolbar's floating dock has no place in a presentation.
        self._pre_presentation_fullscreen = self._is_fullscreen
        if not self._is_fullscreen:
            self._enter_fullscreen()
        self._toolbar.hide()
        # Fullscreen keeps the sidebar's hover strip for navigation; a talk has
        # its own deck controls and wants nothing on the edge.
        self._set_sidebar_visible(False, persist=False)
        self._hover_strip.setVisible(False)
        # Open with the laser: a talk starts by pointing, not by writing, and
        # the pen is one flick at the bottom edge away.
        self._presentation_tool_type = ToolType.LASER
        self._apply_presentation_tool()

        # Autosave doesn't know a talk is running, and would happily write the
        # annotations to disk before the exit prompt asks whether to keep them.
        self._autosave_timer.stop()

        toolbar = self._ensure_presentation_toolbar()
        toolbar.set_active_tool(self._presentation_tool_type)
        toolbar.set_pen_width(self._pen_width)
        toolbar.set_pen_color(self._pen_color)
        toolbar.set_text_size(self._text_point_size)
        toolbar.begin()

        page = self._scene.current_page
        minutes = page.presentation_minutes if page is not None else 0.0
        clock = self._presentation.rehearsal()
        if clock is not None:
            if self._rehearsal_readout is None:
                self._rehearsal_readout = RehearsalReadout(self._view.viewport())
                self._apply_presentation_theme()
            self._rehearsal_readout.start(clock, self._presentation.frames(), minutes)
        elif minutes > 0:
            bar = self._ensure_pacing_bar()
            if bar.start(self._presentation.frames(), minutes):
                self._position_pacing_bar()
        # Before the first flight, which the controller starts once this
        # returns: with a strip standing on the right, slides land beside it.
        self._open_presenter_view()
        app = QGuiApplication.instance()
        if app is not None:
            app.screenAdded.connect(self._on_screens_changed)
            app.screenRemoved.connect(self._on_screens_changed)
        self._view.setFocus()

    def _on_presentation_stopped(self) -> None:
        # Paired with nothing here any more, but a talk stopped mid-animation
        # leaves the controller's hold behind — this is where it is dropped.
        self._view.end_render_bypass("presentation")
        app = QGuiApplication.instance()
        if app is not None:
            app.screenAdded.disconnect(self._on_screens_changed)
            app.screenRemoved.disconnect(self._on_screens_changed)
        self._close_presenter_view()
        if self._presentation_toolbar is not None:
            self._presentation_toolbar.end()
        if self._pacing_bar is not None:
            self._pacing_bar.stop()
        if self._rehearsal_readout is not None:
            self._rehearsal_readout.stop()
        if self._presentation_minimap is not None:
            # hide(), not close_animated(): the run is already over, so there is
            # nothing to animate away from. Drop the app-wide press filter by
            # hand, since skipping the close animation skips `closed` too.
            self._presentation_minimap.hide()
            self._release_overlay_filter()
        if self._autosave_interval_ms > 0:
            self._autosave_timer.start(self._autosave_interval_ms)

        self._toolbar.show()
        if not self._pre_presentation_fullscreen:
            self._exit_fullscreen()
        else:
            self._hover_strip.setVisible(True)
            self._reposition_dock()
        # The in-run pen options write to the shared _pen_width/_pen_color, so
        # the docked slider and swatch have to be re-read from them or they
        # would show stale ones.
        self._sync_toolbar_for_tool(self._current_tool_type)
        self._apply_tool()
        self._view.setFocus()

    def _on_presentation_index(self, index: int) -> None:
        if self._pacing_bar is not None and self._pacing_bar.is_running():
            self._pacing_bar.set_index(index)
        if self._presentation_minimap is not None:
            self._presentation_minimap.set_current(index)
        self._show_presenter_frame(index)

    def _on_flight_finished(self) -> None:
        # The deck can be walked with the arrows while the minimap is up, and
        # its glass is a snapshot of the canvas taken when it opened — so every
        # arrival leaves it showing the slide we just left. Re-shot here rather
        # than per frame: this is one render + blur of the card's area, and
        # sixty of them a second is not a thing to do behind a moving canvas.
        # (Walking the deck from here is a cut, so "arrival" is the keypress.)
        if self._presentation_minimap is not None and self._presentation_minimap.is_open():
            self._refresh_overlay_backdrop(self._presentation_minimap)
        if self._presentation_panel is not None and self._presentation_panel.is_open():
            self._refresh_overlay_backdrop(self._presentation_panel)

    # ── second screen ────────────────────────────────────────────────
    def _open_presenter_view(self) -> None:
        """Give the room the other screen, and the presenter their notes.

        Nothing changes with one screen: notes on the only screen there is
        would be notes on the projector.
        """
        screen = audience_screen(self)
        if screen is None or self._audience_view is not None:
            return
        feature_use.mark("second_screen")
        strip = self._presenter_strip
        if strip is None:
            strip = PresenterStrip(self._scene, self._view.viewport())
            self._presenter_strip = strip
        strip.set_theme(self._theme)
        strip.start()
        self._position_presenter_strip()
        self._view.set_flight_inset(strip.inset())

        audience = AudienceView(self._view)
        self._audience_view = audience
        audience.show_on(screen)
        self._show_presenter_frame(self._presentation.current_index())
        # Showing a window can hand it the keyboard; the deck keys must stay
        # with the canvas.
        self.activateWindow()
        self._view.setFocus()

    def _close_presenter_view(self) -> None:
        self._view.set_flight_inset(0)
        if self._presenter_strip is not None:
            self._presenter_strip.stop()
        audience, self._audience_view = self._audience_view, None
        if audience is not None:
            audience.close_view()

    def _on_screens_changed(self, *_args) -> None:
        """A projector plugged in or pulled out mid-talk: land the slide again."""
        if not self._presentation.is_presenting():
            return
        self._close_presenter_view()
        self._open_presenter_view()
        self._presentation.goto(self._presentation.current_index())

    def _show_presenter_frame(self, index: int) -> None:
        frames = self._presentation.frames()
        if self._presenter_strip is not None and self._presenter_strip.isVisible():
            self._presenter_strip.show_frame(frames, index)
        if self._audience_view is not None:
            self._audience_view.set_frame(
                frames[index] if 0 <= index < len(frames) else None
            )

    def _position_presenter_strip(self) -> None:
        strip = self._presenter_strip
        if strip is None or not strip.isVisible():
            return
        bar = self._pacing_bar
        strip.pin(bar.height() if bar is not None and bar.isVisible() else 0)

    # ── presentation toolbar ─────────────────────────────────────────
    def _ensure_presentation_toolbar(self) -> PresentationToolbar:
        if self._presentation_toolbar is None:
            bar = PresentationToolbar(self._view, self._view.viewport())
            bar.tool_changed.connect(self._on_presentation_tool_changed)
            bar.width_changed.connect(self._on_presentation_width_changed)
            bar.color_changed.connect(self._on_presentation_color_changed)
            bar.text_size_changed.connect(self._on_presentation_text_size_changed)
            bar.geometry_changed.connect(self._position_presentation_toolbar)
            self._presentation_toolbar = bar
            self._apply_presentation_theme()
        return self._presentation_toolbar

    def _position_presentation_toolbar(self) -> None:
        bar = self._presentation_toolbar
        if bar is None or not bar.isVisible():
            return
        viewport = self._view.viewport()
        card = bar.card_rect()
        x = max(0, (viewport.width() - card.width()) // 2)
        y = max(0, viewport.height() - card.height())
        bar.move_card(x, y)

    def _on_presentation_tool_changed(self, ttype: ToolType) -> None:
        self._presentation_tool_type = ttype
        self._apply_presentation_tool()

    def _on_presentation_width_changed(self, width: float) -> None:
        self._pen_width = width
        if self._presentation_tool_type == ToolType.PEN:
            self._apply_presentation_tool()

    def _on_presentation_color_changed(self, color: str) -> None:
        # Session-only, like the in-run width: the talk's ink carries back to
        # the docked toolbar on the way out, but a colour reached for because
        # one slide's diagram was red is not a preference worth persisting.
        self._pen_color = color
        self._pen_color_auto = False
        if self._presentation_tool_type == ToolType.PEN:
            self._apply_presentation_tool()

    def _on_presentation_text_size_changed(self, size: int) -> None:
        self._on_text_size_changed(int(size))

    # ── pacing bar ───────────────────────────────────────────────────
    def _ensure_pacing_bar(self) -> PacingBar:
        if self._pacing_bar is None:
            self._pacing_bar = PacingBar(self._view.viewport())
            self._apply_presentation_theme()
        return self._pacing_bar

    def _position_pacing_bar(self) -> None:
        bar = self._pacing_bar
        if bar is None or not bar.isVisible():
            return
        viewport = self._view.viewport()
        bar.setFixedWidth(viewport.width())
        bar.move(0, 0)

    # ── minimap ──────────────────────────────────────────────────────
    def _ensure_minimap(self) -> PresentationMinimap:
        if self._presentation_minimap is None:
            minimap = PresentationMinimap(
                self._view, self._scene, self._view.viewport()
            )
            minimap.frame_chosen.connect(self._on_minimap_chosen)
            minimap.closed.connect(self._on_minimap_closed)
            self._presentation_minimap = minimap
            self._apply_presentation_theme()
        return self._presentation_minimap

    def _toggle_minimap(self) -> None:
        if not self._presentation.is_presenting():
            return
        minimap = self._ensure_minimap()
        # isVisible(), not is_open(): a map still fading out is not "open", but
        # a second Escape during the fade must not be read as "open it again".
        if minimap.isVisible():
            minimap.close_animated()
            return
        # Land any replay first: a thumbnail is rendered from the live scene and
        # cached against a signature that a half-revealed frame doesn't change,
        # so one shot of it now would misrepresent that slide for the whole run.
        self._presentation.finish_replay()
        self._presentation.set_browsing(True)
        minimap.open_for(
            self._presentation.frames(), self._presentation.current_index()
        )
        self._position_presentation_minimap()
        self._refresh_overlay_backdrop(minimap)
        minimap.play_open()
        # Watch every press in the app so a click anywhere else dismisses us —
        # and, more to the point, doesn't land on the page as a stroke.
        QApplication.instance().installEventFilter(self)

    def _position_presentation_minimap(self) -> None:
        minimap = self._presentation_minimap
        if minimap is None or not minimap.isVisible():
            return
        viewport = self._view.viewport()
        x = max(0, (viewport.width() - minimap.card_rect().width()) // 2)
        y = max(0, (viewport.height() - minimap.card_rect().height()) // 2)
        minimap.move_card(x, y)

    def _on_minimap_closed(self) -> None:
        self._presentation.set_browsing(False)
        self._release_overlay_filter()
        self._return_focus_to_canvas()

    def _on_minimap_chosen(self, index: int) -> None:
        if self._presentation_minimap is not None:
            self._presentation_minimap.close_animated()
        # Before the goto, not on the `closed` that lands a fade later: this one
        # frame the room does see us fly to, so it gets the flight.
        self._presentation.set_browsing(False)
        self._presentation.goto(index)
        self._view.setFocus()

    # ── save-annotations prompt ──────────────────────────────────────
    def _on_annotations_made(self, by_frame: dict) -> None:
        # stop() emits this from inside an app-wide key filter and the window
        # is still tearing down fullscreen; defer so the card opens against the
        # chrome the user will actually be looking at.
        QTimer.singleShot(0, lambda: self._open_save_panel(by_frame))

    def _open_save_panel(self, by_frame: dict) -> None:
        if not by_frame:
            return
        if self._rehearsal_panel is not None and self._rehearsal_panel.isVisible():
            # One card at a time: the marks are asked about once the times are.
            self._pending_annotations = by_frame
            return
        if self._save_panel is None:
            panel = PresentationSavePanel(self._view.viewport())
            panel.discard_requested.connect(self._on_annotations_discarded)
            panel.keep_requested.connect(self._on_annotations_kept)
            panel.closed.connect(self._on_save_panel_closed)
            self._save_panel = panel
            self._apply_presentation_theme()
        self._save_panel.open_for(by_frame, self._presentation.frames())
        self._position_prompts()
        self._refresh_overlay_backdrop(self._save_panel)
        self._save_panel.play_open()
        # Dismissing by clicking away means "keep" — the marks are already in
        # the page. The filter also swallows that press, so answering the
        # prompt can't leave a stray stroke behind.
        QApplication.instance().installEventFilter(self)

    def _on_save_panel_closed(self) -> None:
        self._release_overlay_filter()
        self._return_focus_to_canvas()

    def _position_prompts(self) -> None:
        """The end-of-talk cards: the rehearsal's times and the kept marks."""
        viewport = self._view.viewport()
        for panel in (self._save_panel, self._rehearsal_panel):
            if panel is None or not panel.isVisible():
                continue
            x = max(0, (viewport.width() - panel.card_rect().width()) // 2)
            y = max(12, (viewport.height() - panel.card_rect().height()) // 3)
            panel.move_card(x, y)

    # ── rehearsal times ──────────────────────────────────────────────
    def _on_rehearsal_finished(self, seconds: list) -> None:
        # Deferred for the same reason as the annotations prompt, and queued
        # before it: stop() emits this first, so the times are asked first.
        QTimer.singleShot(0, lambda: self._open_rehearsal_panel(seconds))

    def _open_rehearsal_panel(self, seconds: list) -> None:
        if self._rehearsal_panel is None:
            panel = RehearsalPanel(self._view.viewport())
            panel.apply_requested.connect(self._on_rehearsal_applied)
            panel.closed.connect(self._on_rehearsal_panel_closed)
            self._rehearsal_panel = panel
            self._apply_presentation_theme()
        page = self._scene.current_page
        self._rehearsal_panel.open_for(
            seconds,
            self._presentation.frames(),
            page.presentation_minutes if page is not None else 0.0,
        )
        self._position_prompts()
        self._refresh_overlay_backdrop(self._rehearsal_panel)
        self._rehearsal_panel.play_open()
        # Clicking away is "Not now", and must not land on the page as ink.
        QApplication.instance().installEventFilter(self)

    def _on_rehearsal_panel_closed(self) -> None:
        self._release_overlay_filter()
        pending, self._pending_annotations = self._pending_annotations, None
        if pending:
            self._open_save_panel(pending)
        else:
            self._return_focus_to_canvas()

    def _on_rehearsal_applied(self, seconds: list) -> None:
        page = self._scene.current_page
        if page is None:
            return
        page.presentation_minutes = self._presentation.apply_rehearsal(seconds)
        self._mark_dirty()
        self._refresh_presentation_panel()

    def _on_annotations_kept(self) -> None:
        self._mark_dirty()
        self._view.setFocus()

    def _on_annotations_discarded(self, items: list) -> None:
        live = [item for item in items if item.scene() is self._scene]
        if live:
            self._scene.delete_selected_items(targets=live)
        self._mark_dirty()
        self._view.setFocus()

    def _apply_presentation_theme(self) -> None:
        for surface in (
            self._presentation_toolbar,
            self._presentation_minimap,
            self._save_panel,
            self._rehearsal_panel,
            self._rehearsal_readout,
            self._pacing_bar,
            self._presenter_strip,
        ):
            if surface is not None:
                surface.set_theme(self._theme)
