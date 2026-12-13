"""MainWindow's side of other calendars: the feeds behind the Start page's
schedule, and the Calendars group in Settings ▸ Saving & Sharing."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QLineEdit, QVBoxLayout, QWidget

from ...core.calendar_feeds import CalendarFeeds
from ...core.glass_dialog import glass_confirm, glass_form, glass_text, glass_warn
from ...io.calendars import FeedError

_WHERE_LINKS = (
    "In Google Calendar: Settings ▸ the calendar ▸ Secret address in iCal format. "
    "Nextcloud, Infomaniak, iCloud, Outlook and WebUntis share links work too. "
    "WebUntis leaves cancelled lessons out of its link."
)


class CalendarsMixin:
    def _build_calendars(self) -> None:
        self._calendars = CalendarFeeds(self)
        self._calendars.changed.connect(self._on_calendars_changed)
        self._start_page.today_panel().set_outside(self._calendars.events_on)

    def _on_calendars_changed(self) -> None:
        self._start_page.today_panel().outside_changed()
        self._push_calendar_state()

    def _calendars_on_start_shown(self) -> None:
        self._calendars.set_workspace(self.current_workspace_path)
        self._calendars.refresh("open")

    def _connect_calendar_settings(self, window) -> None:
        window.calendar_add_requested.connect(self._add_calendar)
        window.calendar_refresh_requested.connect(lambda: self._calendars.refresh("manual"))
        window.calendar_link_requested.connect(self._paste_calendar_link)
        window.calendar_remove_requested.connect(self._remove_calendar)
        window.calendar_visible_changed.connect(self._calendars.set_visible)
        window.calendar_colour_changed.connect(self._calendars.recolour)
        window.calendar_notebooks_changed.connect(self._calendars.show_in)
        window.calendar_rename_requested.connect(self._rename_calendar)

    def _push_calendar_state(self) -> None:
        window = self._settings_window
        if window is None:
            return
        feeds = self._calendars
        window.set_calendars([
            {
                "account": account.uid,
                "uid": calendar.uid,
                "name": calendar.name,
                "colour": calendar.colour,
                "visible": feeds.visible(calendar.uid),
                "linked": feeds.has_link(account),
                "status": feeds.status(account),
                "notebooks": calendar.notebooks,
            }
            for account, calendar in feeds.calendars().all()
        ], feeds.notebooks())

    def _account(self, uid: str):
        return next((a for a in self._calendars.calendars().accounts if a.uid == uid), None)

    def _keep_link(self, store) -> bool:
        """Run *store(allow_file)*; with no keyring, ask before a private file."""
        if store(False):
            return True
        if not glass_confirm(
            self,
            "No keyring here",
            "Keep the calendar's link in a private file instead?",
            detail="It would sit unencrypted in your settings folder, readable only by you. "
            "Anyone with the link can read the calendar.",
            confirm="Keep it in a file",
            destructive=False,
        ):
            return False
        return bool(store(True))

    def _add_calendar(self) -> None:
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 2, 0, 6)
        layout.setSpacing(6)
        fields = {}
        for key, caption, placeholder in (
            ("link", "ICAL LINK", "https://… or webcal://…"),
            ("name", "NAME", "Taken from the calendar if left empty"),
        ):
            label = QLabel(caption)
            label.setObjectName("dlgCaption")
            layout.addWidget(label)
            field = QLineEdit()
            field.setObjectName("dlgField")
            field.setPlaceholderText(placeholder)
            layout.addWidget(field)
            fields[key] = field
        hint = QLabel(_WHERE_LINKS)
        hint.setObjectName("dlgDetail")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        body.setFocusProxy(fields["link"])
        if glass_form(self, "Add a calendar", body, buttons=[("Cancel", None, "ghost"), ("Add", "add", "primary")]) != "add":
            return
        link, name = fields["link"].text().strip(), fields["name"].text().strip()
        if not link:
            return
        try:
            self._keep_link(lambda allow: self._calendars.add_ical(link, name, allow_file=allow))
        except FeedError as exc:
            glass_warn(self, "Couldn't add the calendar", str(exc))

    def _paste_calendar_link(self, account_uid: str) -> None:
        account = self._account(account_uid)
        if account is None:
            return
        link = glass_text(
            self, "Paste the calendar's link", "The link stays on this computer.",
            placeholder="https://… or webcal://…", confirm="Show it", detail=_WHERE_LINKS, secret=True,
        )
        if not link:
            return
        try:
            self._keep_link(lambda allow: self._calendars.set_link(account, link, allow_file=allow))
        except FeedError as exc:
            glass_warn(self, "Couldn't use that link", str(exc))
        self._push_calendar_state()

    def _rename_calendar(self, calendar_uid: str) -> None:
        found = self._calendars.calendars().find(calendar_uid)
        if found is None:
            return
        name = glass_text(self, "Rename the calendar", value=found[1].name)
        if name:
            self._calendars.rename(calendar_uid, name)

    def _remove_calendar(self, account_uid: str) -> None:
        account = self._account(account_uid)
        if account is None:
            return
        if glass_confirm(
            self,
            f"Remove “{account.calendars[0].name}”?",
            "Its events leave the Start page on every device. The calendar itself isn't touched.",
            confirm="Remove",
        ):
            self._calendars.remove(account_uid)
