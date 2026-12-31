"""MainWindow's side of the settings window.

Building the window and keeping it in step with the app, the switches in it
that act at once (render quality, math suggestions, autosave), and the update
check that lives on its rail.
"""

from __future__ import annotations

import contextlib
import os
from typing import TYPE_CHECKING

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

from ...core import feature_use, motion
from ...core.glass_dialog import glass_confirm, glass_warn
from ...core.media_item_graphics import set_dark_pdfs
from ...core.paper_background import set_ruling_strength
from ...core.preferences import get_pref, set_pref

if TYPE_CHECKING:
    from ..settings_popup import SettingsPopup
    from ..settings_window import SettingsWindow


class SettingsMixin:
    def _open_settings_window(self, category: str = "") -> None:
        self._hide_settings_popup()  # not _dismiss_settings: we are the window
        self._show_canvas()
        window = self._ensure_settings_window()
        window.set_theme(self._theme)
        self._sync_settings_window_from_state()
        self._refresh_gh_account()
        page = self._scene.current_page
        window.set_return_label(page.title if page is not None and page.title else "")
        if category:
            window.show_category(category)
        # It covers the window, so there is no "elsewhere" to click away to.
        self._present_overlay(
            window, self._position_settings_window, click_away=False
        )

    def _ensure_settings_window(self) -> SettingsWindow:
        window = self._settings_window
        if window is not None:
            return window

        from ...ui.settings_window import SettingsWindow

        # Over the toolbar and sidebar too, not just the canvas: it is a place
        # you go to, the way the Start page is, not a card on the page.
        window = SettingsWindow(self.centralWidget())
        window.hide()
        window.closed.connect(self._on_settings_window_closed)
        window.autosave_interval_changed.connect(self._set_autosave_interval)
        window.snapshot_interval_changed.connect(self._on_history_interval_changed)
        window.history_retention_changed.connect(
            lambda days: self._set_history_pref("history_retention_days", days)
        )
        window.history_budget_changed.connect(
            lambda mb: self._set_history_pref("history_max_mb", mb)
        )
        window.history_external_toggled.connect(self._on_history_external_toggled)
        window.snapshot_now_requested.connect(self._on_snapshot_now)
        window.trash_retention_changed.connect(self._on_trash_retention_changed)
        window.antialiasing_toggled.connect(self._on_antialiasing_toggled)
        window.smooth_images_toggled.connect(self._on_smooth_images_toggled)
        window.dark_pdfs_toggled.connect(self._on_dark_pdfs_toggled)
        window.render_mode_changed.connect(self._on_render_mode_changed)
        window.page_layout_changed.connect(self._on_page_layout_changed)
        window.stroke_recognition_mode_changed.connect(
            self._on_stroke_recognition_mode_changed
        )
        window.pen_stabilization_changed.connect(self._on_pen_stabilization_changed)
        window.pressure_smoothing_changed.connect(self._on_pressure_smoothing_changed)
        window.stylus_button_changed.connect(self._on_stylus_button_changed)
        window.ignore_touch_while_pen_active_toggled.connect(
            self._on_ignore_touch_while_pen_active_toggled
        )
        window.theme_mode_changed.connect(self._on_theme_mode_changed)
        window.transparency_changed.connect(self._on_transparency_changed)
        window.accent_changed.connect(self._on_accent_changed)
        window.sidebar_side_changed.connect(self._on_sidebar_side_changed)
        window.page_map_mode_changed.connect(self._on_page_map_mode_changed)
        window.motion_mode_changed.connect(self._on_motion_mode_changed)
        window.grid_strength_changed.connect(self._on_grid_strength_changed)
        window.note_font_changed.connect(self._on_note_font_changed)
        window.graph_plotter_requested.connect(self._open_graph_plotter)
        window.graph_view_requested.connect(self._open_graph_view)
        window.presentation_panel_requested.connect(self._open_presentation_panel)
        window.year_in_ink_requested.connect(self._open_year_in_ink)
        window.shortcuts_requested.connect(self._open_shortcuts_dialog)
        window.guide_requested.connect(self._open_guide)
        window.templates_requested.connect(self._open_templates)
        window.example_pages_requested.connect(self._add_example_pages)
        window.hints_toggled.connect(lambda on: set_pref("hints_enabled", bool(on)))
        window.math_suggestions_toggled.connect(self._on_math_suggestions_toggled)
        window.math_source_toggled.connect(lambda on: set_pref("math_source", bool(on)))
        # Read by text boxes as the caret enters each cell.
        window.table_cell_glow_toggled.connect(
            lambda enabled: set_pref("table_cell_glow", bool(enabled))
        )
        # Read by the selection overlay as each drag starts.
        window.alignment_guides_toggled.connect(
            lambda enabled: set_pref("alignment_guides", bool(enabled))
        )
        window.template_offer_toggled.connect(
            lambda enabled: set_pref("template_offer", bool(enabled))
        )
        window.event_reminders_toggled.connect(self._on_event_reminders_toggled)
        window.event_reminder_lead_changed.connect(self._on_event_reminder_lead_changed)
        window.conflict_notices_toggled.connect(self._on_conflict_notices_toggled)
        window.todo_reminders_toggled.connect(self._on_todo_reminders_toggled)
        window.todo_reminder_time_changed.connect(self._on_todo_reminder_time_changed)
        window.start_page_on_launch_toggled.connect(
            lambda enabled: set_pref("start_page_on_launch", bool(enabled))
        )
        window.voice_assistant_toggled.connect(self._on_voice_assistant_toggled)
        window.plots_3d_toggled.connect(self._on_plots_3d_toggled)
        window.handwriting_search_toggled.connect(
            self._on_handwriting_search_toggled
        )
        window.handwriting_reindex_requested.connect(
            self._on_handwriting_reindex_requested
        )
        window.mcp_access_toggled.connect(self._on_mcp_access_toggled)
        window.mcp_read_only_toggled.connect(self._on_mcp_read_only_toggled)
        window.mcp_add_to_claude_requested.connect(self._add_mcp_to_claude_code)
        window.ai_studio_toggled.connect(self._on_ai_studio_switch)
        window.ai_setup_requested.connect(self._studio_setup_from_settings)
        window.ai_provider_removed.connect(self._studio_remove_provider)
        window.cloud_connect_requested.connect(self._cloud_connect)
        window.cloud_sync_now_requested.connect(self._cloud.sync_now)
        window.cloud_disconnect_requested.connect(self._cloud_disconnect)
        window.cloud_open_requested.connect(self._cloud_open)
        window.cloud_forget_requested.connect(self._cloud_forget)
        window.cloud_interval_changed.connect(self._cloud_interval)
        window.cloud_mode_changed.connect(self._cloud_mode)
        window.cloud_wifi_only_changed.connect(self._cloud_wifi_only)
        self._connect_calendar_settings(window)
        window.publish_requested.connect(self._publish_to_web)
        window.publish_preview_requested.connect(self._preview_site)
        window.unpublish_requested.connect(self._unpublish_site)
        window.publish_status_requested.connect(self._check_published_site)
        window.publish_text_mode_changed.connect(self._on_publish_text_mode_changed)
        window.publish_private_toggled.connect(self._on_publish_private_toggled)
        window.update_check_requested.connect(self._on_update_check_requested)
        window.update_apply_requested.connect(self._on_update_apply_requested)
        window.remove_app_requested.connect(self._on_remove_app_requested)
        window.update_check_on_launch_toggled.connect(
            self._on_update_check_on_launch_toggled
        )
        self._settings_window = window
        return window

    def _position_settings_window(self) -> None:
        window = self._settings_window
        if window is None:
            return
        if not window.isVisible():
            return
        window.resize(self.centralWidget().size())
        window.move_card(0, 0)
        window.raise_()
        for panel in (self._shortcuts_panel, self._templates_panel):
            if panel is not None and panel.parent() is window.parent() and panel.isVisible():
                panel.raise_()  # opened from here, so it stays on top

    def _on_settings_window_closed(self) -> None:
        self._release_overlay_filter()
        self._return_focus_to_canvas()

    # ── Updates ──────────────────────────────────────────────────────
    def _push_update_status(self) -> None:
        window = self._settings_window
        if window is None:
            return
        window.set_update_status(
            self._update_checker.status,
            busy=self._update_checker.busy,
            pending_version=self._update_checker.pending_version(),
            busy_text=self._update_checker.busy_text,
        )

    def _on_update_status(self, status) -> None:
        # From the remembered version, not this answer: a check that could not
        # reach the remote must not take down the dot for a known update.
        self._toolbar.set_update_available(bool(self._update_checker.pending_version()))
        self._push_update_status()

    def _on_update_busy_changed(self, _busy: bool) -> None:
        self._push_update_status()

    def _on_update_check_requested(self) -> None:
        self._update_checker.check(force=True)

    def _on_update_check_on_launch_toggled(self, enabled: bool) -> None:
        set_pref("update_check_on_launch", enabled)

    def _on_update_apply_requested(self) -> None:
        """Hand the update to a process that outlives us, then quit.

        The app never rewrites its own source while running — see
        :mod:`src.updater`. closeEvent is what saves the notebook, the session
        and a history anchor, and the runner waits for this process to exit
        before it touches a file, so quitting *is* the save step.
        """
        from ...updater import (
            FROZEN,
            RELEASES_URL,
            SELF_UPDATING,
            request_update_on_quit,
        )

        status = self._update_checker.status
        if SELF_UPDATING and status is not None and status.download_url:
            self._update_checker.download(status.download_url)
            return
        if FROZEN:
            QDesktopServices.openUrl(QUrl(RELEASES_URL))
            return
        if not request_update_on_quit():
            glass_warn(
                self,
                "Could not start the update",
                "Penultimate could not launch the updater.",
                detail="Run `penultimate update` in a terminal instead.",
            )
            return
        self._update_checker.forget_pending()
        self.close()

    def _on_update_downloaded(self, ok: bool, message: str) -> None:
        """The update is downloaded: quit, and let it take over from us."""
        if not ok:
            glass_warn(self, "Could not update", message)
            return
        from ...updater import restart_into_update

        self._update_checker.forget_pending()
        restart_into_update(os.getpid())
        self.close()

    def _keep_menu_entry(self, may_ask: bool) -> bool:
        """AppImage only: offer a menu entry once, repoint it if the file moved.

        True when it asked, which is this launch's one nudge.
        """
        from ...updater import APPIMAGE

        if not APPIMAGE:
            return False
        from ...core import desktop_entry

        found = desktop_entry.state(APPIMAGE)
        if found == "moved":
            with contextlib.suppress(OSError):
                desktop_entry.write(APPIMAGE)
            return False
        if found not in ("absent", "other") or not may_ask or get_pref("menu_entry_offered"):
            return False
        set_pref("menu_entry_offered", True)
        follows = (
            "If you move this file, open it once from its new place and the "
            "entry follows it."
        )
        if found == "absent":
            title, words, confirm = (
                "Add Penultimate to your apps?",
                "Then it has its icon and shows up in search, like any other app. " + follows,
                "Add to apps",
            )
        else:
            title, words, confirm = (
                "Open this copy from your apps?",
                "Your apps open another copy of Penultimate, maybe an older one. "
                "Switch them to this file? " + follows,
                "Use this copy",
            )
        if glass_confirm(
            self, title, words, confirm=confirm, cancel="Not now", destructive=False
        ):
            try:
                desktop_entry.write(APPIMAGE)
            except OSError as exc:
                glass_warn(self, "Could not add Penultimate to your apps", str(exc))
        return True

    def _set_autosave_interval(self, interval_ms: int) -> None:
        self._autosave_interval_ms = interval_ms
        set_pref("autosave_interval_ms", interval_ms)
        if interval_ms <= 0:
            self._autosave_timer.stop()
            return
        self._autosave_timer.start(interval_ms)

    def _on_antialiasing_toggled(self, enabled: bool) -> None:
        self._antialiasing_enabled = enabled
        set_pref("antialiasing", enabled)
        self._refresh_canvas_settings()

    def _on_dark_pdfs_toggled(self, enabled: bool) -> None:
        set_pref("dark_pdfs", enabled)
        set_dark_pdfs(enabled)
        for pane in self._panes:
            pane.scene.update()  # each PDF card asks for its page again
        self._page_map_source.invalidate()

    def _on_smooth_images_toggled(self, enabled: bool) -> None:
        self._smooth_images_enabled = enabled
        set_pref("smooth_images", enabled)
        self._refresh_canvas_settings()

    def _apply_render_mode(self) -> None:
        self._refresh_canvas_settings()

    def _on_render_mode_changed(self, mode: str) -> None:
        self._render_mode = mode
        set_pref("render_mode", mode)
        # Kept in step so a downgrade to an older build still starts up sane:
        # there, "compatibility" has to land on the one setting that was safe.
        set_pref("full_redraw", mode == "compatibility")
        self._apply_render_mode()

    def _on_motion_mode_changed(self, mode: str) -> None:
        self._motion_mode = mode
        set_pref("motion", mode)
        motion.set_mode(mode)

    def _on_grid_strength_changed(self, strength: float) -> None:
        self._grid_strength = float(strength)
        set_pref("grid_strength", self._grid_strength)
        set_ruling_strength(self._grid_strength)
        for pane in self._panes:
            pane.scene.refresh_paper()
        self._page_map_source.invalidate()

    def _on_note_font_changed(self, family: str) -> None:
        self._note_font = family
        set_pref("note_font", family)
        for pane in self._panes:
            pane.scene.set_default_text_family(family)
        if self._settings_window is not None:
            self._settings_window.set_note_font(family)

    def _on_math_suggestions_toggled(self, enabled: bool) -> None:
        # Read live from QSettings by each text box when an equation edit starts.
        self._math_suggestions_enabled = bool(enabled)
        set_pref("math_suggestions", self._math_suggestions_enabled)

    def _open_settings_popup(self) -> None:
        feature_use.note("menu_opened")
        popup = self._ensure_settings_popup()
        popup.open_at(self._toolbar.settings_anchor_pos())
        self._ring_in_menu(popup)

    def _ensure_settings_popup(self) -> SettingsPopup:
        popup = self._settings_popup
        if popup is not None:
            return popup

        from ...ui.settings_popup import SettingsPopup

        popup = SettingsPopup(self)
        popup.new_notebook_requested.connect(self._new_notebook)
        popup.open_notebook_requested.connect(self._on_open_notebook)
        popup.save_notebook_requested.connect(self._save)
        popup.save_as_notebook_requested.connect(self._save_as)
        popup.export_pdf_requested.connect(self._export_pdf)
        popup.print_requested.connect(self._print_notebook)
        popup.export_copy_requested.connect(self._export_workspace_copy)
        popup.settings_requested.connect(self._open_settings_window)
        popup.shortcuts_requested.connect(self._open_shortcuts_dialog)
        popup.guide_requested.connect(self._open_guide)
        self._settings_popup = popup
        popup.set_theme(self._theme)
        return popup

    def _sync_settings_window_from_state(self) -> None:
        window = self._settings_window
        if window is None:
            return

        window.set_hints_enabled(bool(get_pref("hints_enabled")))
        window.set_theme_mode(self._theme_mode)
        window.set_transparency(self._transparency)
        window.set_accent(self._accent)
        window.set_sidebar_side(self._sidebar_side)
        window.set_page_map_mode(self._page_map_mode)
        window.set_motion_mode(self._motion_mode)
        window.set_grid_strength(self._grid_strength)
        window.set_note_font(self._note_font)
        window.set_dark_pdfs(bool(get_pref("dark_pdfs")))
        window.set_render_options(
            antialiasing=self._antialiasing_enabled,
            smooth_images=self._smooth_images_enabled,
        )
        window.set_render_mode(self._render_mode)
        window.set_stroke_recognition_mode(self._stroke_recognition_mode)
        window.set_pen_stabilization(self._pen_stabilization_strength)
        window.set_pressure_smoothing(self._pressure_smoothing_strength)
        window.set_ignore_touch_while_pen_active(self._ignore_touch_while_pen_active)
        window.set_stylus_buttons(**self._stylus_buttons)
        window.set_math_suggestions_enabled(self._math_suggestions_enabled)
        window.set_math_source_enabled(bool(get_pref("math_source")))
        window.set_alignment_guides_enabled(bool(get_pref("alignment_guides")))
        window.set_table_cell_glow(bool(get_pref("table_cell_glow")))
        window.set_template_offer(bool(get_pref("template_offer")))
        self._show_reminder_settings()
        window.set_start_page_on_launch(bool(get_pref("start_page_on_launch")))
        # The plotter carries the same 3D switch and writes the preference
        # itself, so the preference — not what we last heard — is what the chip
        # has to show.
        self._plots_3d_enabled = bool(get_pref("experimental_3d_plots"))
        window.set_experimental(
            self._voice_enabled, self._plots_3d_enabled, self._handwriting_enabled
        )
        self._push_handwriting_state()
        self._push_mcp_state()
        self._push_ai_state()
        self._push_publish_state()
        self._push_cloud_state()
        self._calendars.set_workspace(self.current_workspace_path)
        self._push_calendar_state()
        self._push_history_options()
        window.set_update_check_on_launch(bool(get_pref("update_check_on_launch")))
        self._push_update_status()

        page = self._scene.current_page
        if page is None:
            return
        window.set_page_layout(page.layout)
        self._sync_background_controls_from_current_page()
