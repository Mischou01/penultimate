"""MainWindow's open tabs and daily pages.

The tabs you had open come back on the next launch unless the app sat idle long
enough for that to be a new session. Daily pages live in a hidden section, one
per day, seeded from a template.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta

from PySide6.QtCore import QSettings

from ...core.preferences import set_pref
from ...io.file_io import save_page, save_workspace_metadata_checkpoint
from ...io.templates import FillIns, find_template, page_from_template
from ...model.page import BackgroundStyle, Page
from ...model.section import Section
from ...model.text_box import TextBox

# Open tabs are a "what am I working on right now" list, not history: a gap this
# long (app closed, or machine asleep) means the next launch starts fresh.
_SESSION_MAX_IDLE = timedelta(hours=6)

# Daily-note template text box: left edge sits under the centred page heading.
_DAILY_TEXTBOX_X = -65.0
_DAILY_TEXTBOX_Y = 90.0


class DailyMixin:
    def _load_initial_selection(self) -> None:
        """Restore open tabs, then open the daily note or the last active page."""
        self._sidebar.restore_open_pages(self._load_persisted_open_pages())
        if self._daily_pages_enabled and self._maybe_open_daily_page():
            return
        if not self._select_session_or_first():
            self._scene.clear_active_page()
            self._sync_settings_window_from_state()

    def _select_session_or_first(self) -> bool:
        active = self._load_persisted_active_page()
        if active is not None:
            self._sidebar.select_page(*active)
            if self._scene.current_page is not None:
                return True
        open_pages = self._sidebar.open_pages_state()
        if open_pages:
            self._sidebar.select_page(*open_pages[0])
            if self._scene.current_page is not None:
                return True
        return self._sidebar.select_first_page()

    def _session_key(self, suffix: str) -> str | None:
        if not self.current_workspace_path:
            return None
        wp_hash = hashlib.md5(
            str(self.current_workspace_path).encode("utf-8")
        ).hexdigest()[:12]
        return f"session/{wp_hash}/{suffix}"

    def _persist_session(self) -> None:
        settings = QSettings("Penultimate", "NoteTaking")
        open_key = self._session_key("open_pages")
        if open_key is not None:
            tokens = [
                f"{section_uid}|{page_uid}"
                for section_uid, page_uid in self._sidebar.open_pages_state()
            ]
            settings.setValue(open_key, tokens)
        active_key = self._session_key("active_page")
        if active_key is not None:
            page = self._scene.current_page
            location = (
                self._workspace.locate_page(page.uid) if page is not None else None
            )
            settings.setValue(
                active_key, f"{location[0]}|{location[1]}" if location else ""
            )
        seen_key = self._session_key("last_seen")
        if seen_key is not None:
            settings.setValue(seen_key, datetime.now().isoformat())

    def _session_is_fresh(self) -> bool:
        """True if this workspace was in use recently enough to keep its tabs."""
        seen_key = self._session_key("last_seen")
        if seen_key is None:
            return False
        raw = str(QSettings("Penultimate", "NoteTaking").value(seen_key, "") or "")
        try:
            last_seen = datetime.fromisoformat(raw)
        except ValueError:
            return False
        return datetime.now() - last_seen < _SESSION_MAX_IDLE

    def _session_tick(self) -> None:
        """A wall-clock jump means the machine slept — start the day fresh."""
        now = datetime.now()
        gap = now - self._session_seen_at
        self._session_seen_at = now
        if gap > _SESSION_MAX_IDLE:
            self._begin_new_session()

    def _begin_new_session(self) -> None:
        """Drop the previous session's tabs, keeping only where we are now."""
        page = self._scene.current_page
        location = (
            self._workspace.locate_page(page.uid) if page is not None else None
        )
        self._sidebar.restore_open_pages([location] if location else [])
        self._persist_session()
        if self._daily_pages_enabled:
            self._maybe_open_daily_page()

    def _load_persisted_open_pages(self) -> list[tuple[str, str]]:
        open_key = self._session_key("open_pages")
        if open_key is None or not self._session_is_fresh():
            return []
        raw = QSettings("Penultimate", "NoteTaking").value(open_key, [])
        if isinstance(raw, str):
            raw = [raw] if raw else []
        result: list[tuple[str, str]] = []
        for token in raw or []:
            if "|" not in token:
                continue
            section_uid, page_uid = token.split("|", 1)
            if self._notebook.find_page(section_uid, page_uid) is not None:
                result.append((section_uid, page_uid))
        return result

    def _load_persisted_active_page(self) -> tuple[str, str] | None:
        active_key = self._session_key("active_page")
        if active_key is None:
            return None
        token = str(
            QSettings("Penultimate", "NoteTaking").value(active_key, "") or ""
        )
        if "|" not in token:
            return None
        section_uid, page_uid = token.split("|", 1)
        if self._notebook.find_page(section_uid, page_uid) is not None:
            return (section_uid, page_uid)
        return None

    def _maybe_open_daily_page(self) -> bool:
        """Open today's daily note on every startup. Returns True if shown."""
        today = date.today().isoformat()
        section = self._find_or_create_daily_section()
        page = self._ensure_daily_page(section, today)
        self._sidebar.refresh()
        self._on_page_selected(section.uid, page.uid)
        return self._scene.current_page is not None

    def _find_or_create_daily_section(self) -> Section:
        for section in self._notebook.sections:
            if section.title == "Daily":
                if not section.hidden:
                    # Migrate the legacy visible "Daily" section to storage-only.
                    section.hidden = True
                    if self.current_workspace_path:
                        save_workspace_metadata_checkpoint(
                            self.current_workspace_path, self._notebook
                        )
                return section
        section = Section(title="Daily", hidden=True)
        self._notebook.add_section(section)
        if self.current_workspace_path:
            save_workspace_metadata_checkpoint(
                self.current_workspace_path, self._notebook
            )
        return section

    def _ensure_daily_page(self, section: Section, today_iso: str) -> Page:
        for page in section.pages:
            if page.title == today_iso:
                if not page.is_loaded and self.current_workspace_path:
                    page.load_content(self.current_workspace_path)
                # A page from the user's own template is theirs as it stands.
                if (
                    not section.default_template
                    and self._migrate_daily_page(page, today_iso)
                    and self.current_workspace_path
                ):
                    save_page(self.current_workspace_path, section.title, page, section.uid)
                return page
        template = find_template(self.current_workspace_path, section.default_template)
        if template is not None:
            fill = FillIns(
                when=date.fromisoformat(today_iso),
                section=section.title,
                n=len(section.pages) + 1,
            )
            page = page_from_template(template, today_iso, fill)
            page.title = today_iso  # today's page is found by its title
        else:
            page = Page(title=today_iso, background=BackgroundStyle.DOT_GRID)
            page.text_boxes.append(self._daily_template_textbox(today_iso))
        self._notebook.add_page(page, section_uid=section.uid)
        if self.current_workspace_path:
            save_page(self.current_workspace_path, section.title, page, section.uid)
            save_workspace_metadata_checkpoint(
                self.current_workspace_path, self._notebook
            )
        return page

    def _migrate_daily_page(self, page: Page, today_iso: str) -> bool:
        """Bring an un-annotated daily page in line with the current template
        (blank-style background, heading-aligned text box). Returns True if the
        page changed and should be re-saved. Never touches annotated pages."""
        if page.strokes or page.media_items:
            return False
        changed = False
        old_html = page.text_boxes[0].html if page.text_boxes else ""
        if "Stundenplan" in (old_html or ""):
            page.text_boxes = [self._daily_template_textbox(today_iso)]
            changed = True
        if page.background == BackgroundStyle.LINED:
            page.background = BackgroundStyle.DOT_GRID
            changed = True
        # Re-align an unmoved template text box under the centred heading.
        if len(page.text_boxes) == 1:
            tb = page.text_boxes[0]
            at_old_origin = abs(tb.x - 60.0) < 6.0 and abs(tb.y - _DAILY_TEXTBOX_Y) < 6.0
            if at_old_origin and abs(tb.x - _DAILY_TEXTBOX_X) > 0.5:
                tb.x = _DAILY_TEXTBOX_X
                changed = True
        return changed

    def _daily_template_textbox(self, today_iso: str) -> TextBox:
        return TextBox(
            x=_DAILY_TEXTBOX_X, y=_DAILY_TEXTBOX_Y, width=660.0, height=720.0,
            auto_width=False,  # the template's width is deliberate
            html=self._daily_template_html(
                self._daily_schedule_start, self._daily_schedule_end
            ),
        )

    def _daily_template_html(self, start_hour: int = 8, end_hour: int = 18) -> str:
        slots = tuple(f"{h:02d}:00" for h in range(start_hour, end_hour + 1))
        schedule_rows = "".join(
            f"<tr>"
            f"<td style='color:#aaaaaa;padding:5px 18px 5px 0;"
            f"white-space:nowrap;font-size:90%'>{t}</td>"
            f"<td style='padding:5px 0;min-width:360px;"
            f"border-bottom:1px solid #e0ddd6'>&nbsp;</td>"
            f"</tr>"
            for t in slots
        )
        return (
            "<p style='margin:0 0 6px 0'><b>Priorities</b></p>"
            "<ol style='margin:0 0 20px 0;padding-left:20px'>"
            "<li>&nbsp;</li><li>&nbsp;</li><li>&nbsp;</li>"
            "</ol>"
            "<p style='margin:0 0 6px 0'><b>Schedule</b></p>"
            f"<table cellspacing='0' cellpadding='0'"
            f" style='border-collapse:collapse;margin-bottom:20px'>"
            f"{schedule_rows}</table>"
            "<p style='margin:0 0 6px 0'><b>To-do</b></p>"
            "<ul style='margin:0 0 20px 0;padding-left:20px'>"
            "<li>&nbsp;</li><li>&nbsp;</li>"
            "</ul>"
            "<p style='margin:0 0 6px 0'><b>Notes</b></p>"
            "<p style='margin:0'>&nbsp;</p>"
        )

    def _on_daily_pages_toggled(self, enabled: bool) -> None:
        self._daily_pages_enabled = bool(enabled)
        set_pref("daily_pages_enabled", self._daily_pages_enabled)
        if self._settings_window is not None:
            self._settings_window.set_daily_pages_enabled(self._daily_pages_enabled)

    def _cycle_page(self, forward: bool) -> None:
        if self._scene.is_text_editing_active():
            return
        self._sidebar.cycle_open_pages(forward)

    def _close_active_tab(self) -> None:
        if self._scene.is_text_editing_active():
            return
        self._sidebar.close_active_open_page()

    def _open_today_daily_page(self) -> None:
        if not self._daily_pages_enabled:
            self._daily_pages_enabled = True
        section = self._find_or_create_daily_section()
        today = date.today().isoformat()
        page = self._ensure_daily_page(section, today)
        self._sidebar.refresh()
        # The daily section is hidden from the sidebar, so load the page directly
        # rather than via the (absent) tree item.
        self._on_page_selected(section.uid, page.uid)
