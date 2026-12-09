"""MainWindow's open tabs, and what the window opens on.

The tabs you had open come back on the next launch unless the app sat idle long
enough for that to be a new session, which starts on the Start page instead (or,
with "Show Start on launch" off, on the page you were last on).
"""

from __future__ import annotations

from ...core import feature_use

import hashlib
from datetime import datetime, timedelta

from PySide6.QtCore import QSettings

from ...core.preferences import get_pref
from ...io.file_io import save_workspace_metadata_checkpoint

# Open tabs are a "what am I working on right now" list, not history: a gap this
# long (app closed, or machine asleep) means the next launch starts fresh.
_SESSION_MAX_IDLE = timedelta(hours=6)


class SessionMixin:
    def _load_initial_selection(self) -> None:
        """Pick up where you left off, or open on the Start page.

        A session still fresh comes back as it was: its tabs, and the page you
        were on. After a long enough gap the tabs are gone and you land on the
        Start page.
        """
        self._unhide_daily_section()
        self._sidebar.restore_open_pages(self._load_persisted_open_pages())
        if not self._select_session_page():
            self._scene.clear_active_page()
            self._sync_settings_window_from_state()

    def _select_session_page(self) -> bool:
        if get_pref("start_page_on_launch") and not self._session_is_fresh():
            return False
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
        return False

    def _unhide_daily_section(self) -> None:
        """Daily pages are gone; the ones already written become a section of
        their own rather than pages nobody can get to."""
        for section in self._notebook.sections:
            if section.hidden and section.title == "Daily" and section.pages:
                section.hidden = False
                if self.current_workspace_path:
                    save_workspace_metadata_checkpoint(
                        self.current_workspace_path, self._notebook
                    )
                self._sidebar.refresh()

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

    def _cycle_page(self, forward: bool) -> None:
        if self._scene.is_text_editing_active():
            return
        self._sidebar.cycle_open_pages(forward)

    def _close_active_tab(self) -> None:
        if self._scene.is_text_editing_active():
            return
        self._sidebar.close_active_open_page()

    def _go_to_start_page(self) -> None:
        """Leave the page for the Start page, keeping its tab open."""
        feature_use.mark("start_page")
        if self._scene.current_page is not None:
            self._sidebar.show_no_page()
