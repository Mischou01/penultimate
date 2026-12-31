"""MainWindow's notifications: events, old to-dos (core/reminders), and pages
that wait for a choice between two versions."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt

from ...core.notifier import ConflictNotice, Notifier
from ...core.preferences import get_pref, set_pref
from ...core.reminders import Reminders


class RemindersMixin:
    _notifier: Notifier | None = None

    def _start_reminders(self) -> None:
        self._notifier = Notifier(self)
        self._notifier.clicked.connect(self._on_notice_clicked)
        self._reminders = Reminders(lambda: self.current_workspace_path, self._notifier, self)
        self._reminders.check()

    def _on_event_reminders_toggled(self, on: bool) -> None:
        set_pref("event_reminders", bool(on))
        self._reminders.check()

    def _on_event_reminder_lead_changed(self, minutes: int) -> None:
        set_pref("event_reminder_lead", int(minutes))
        self._show_reminder_settings()
        self._reminders.check()

    def _on_todo_reminders_toggled(self, on: bool) -> None:
        set_pref("todo_reminders", bool(on))
        self._reminders.check()

    def _on_todo_reminder_time_changed(self, minute: int) -> None:
        set_pref("todo_reminder_time", int(minute))
        self._show_reminder_settings()
        self._reminders.check()

    def _on_conflict_notices_toggled(self, on: bool) -> None:
        set_pref("conflict_notices", bool(on))
        self._refresh_conflicts()

    def _tell_conflicts(self, waiting: list[dict]) -> None:
        """Say once about each copy in *waiting*; take it back when none is left."""
        if self._notifier is None:
            return
        names = {Path(entry["path"]).name for entry in waiting}
        told = set(get_pref("conflict_notices_told").splitlines())
        if not get_pref("conflict_notices"):
            self._notifier.withdraw(ConflictNotice.key)
            return
        if names == told:
            return
        if not names:
            self._notifier.withdraw(ConflictNotice.key)
        elif names - told:
            titles = list({entry["page_uid"]: entry["title"] or "Untitled" for entry in waiting}.values())
            self._notifier.show(ConflictNotice(
                f"“{titles[0]}” has two versions" if len(titles) == 1
                else f"{len(titles)} pages have two versions",
                "Choose which one to keep.",
            ))
        set_pref("conflict_notices_told", "\n".join(sorted(names)))

    def _show_reminder_settings(self) -> None:
        if self._settings_window is None:
            return
        self._settings_window.set_event_reminders(
            bool(get_pref("event_reminders")), int(get_pref("event_reminder_lead"))
        )
        self._settings_window.set_todo_reminders(
            bool(get_pref("todo_reminders")), int(get_pref("todo_reminder_time"))
        )
        self._settings_window.set_conflict_notices(bool(get_pref("conflict_notices")))

    def _on_notice_clicked(self, notice) -> None:
        """Bring the window up on what *notice* is about."""
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.raise_()
        self.activateWindow()
        self._dismiss_settings()
        self._show_canvas()
        if isinstance(notice, ConflictNotice):
            self._open_oldest_conflict()
            return
        self._go_to_start_page()
        if not notice.todos:
            self._start_page.today_panel().pick_day(notice.day)
